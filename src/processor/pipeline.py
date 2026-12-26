import asyncio
import logging
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from src.config import Settings, get_settings
from src.processor.ad_filter import classify_ad
from src.processor.fallback import format_fallback_digest
from src.processor.llm_client import (
    LLMError,
    LLMSummary,
    summarize_posts,
)

logger = logging.getLogger(__name__)

TELEGRAM_MESSAGE_LIMIT = 4096
DIGEST_HEADER = "Дайджест новин"
CONTINUATION_HEADER = "Дайджест новин (продовження)"


@dataclass(frozen=True, slots=True)
class PipelineResult:
    digest_texts: list[str]
    used_fallback: bool
    input_posts: int
    filtered_posts: int
    included_posts: int
    delivered_post_ids: list[int]
    duplicates_merged: int = 0
    ad_reasons: dict[str, int] = field(default_factory=dict)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = Decimal("0")


def _value(post: Any, name: str) -> Any:
    if isinstance(post, Mapping):
        return post.get(name)
    return getattr(post, name, None)


def _source_label(post: Any) -> str:
    for name in ("channel_title", "channel_name", "channel_username", "username"):
        source = _value(post, name)
        if source:
            return str(source)

    channel = _value(post, "channel")
    if channel:
        source = getattr(channel, "title", None) or getattr(channel, "username", None)
        if source:
            return str(source)
        if isinstance(channel, str):
            return channel

    source = _value(post, "source")
    if source:
        return str(source)

    url = _value(post, "url")
    if isinstance(url, str):
        parsed = urlsplit(url)
        parts = [part for part in parsed.path.split("/") if part]
        if parsed.hostname and parsed.hostname.lower() in {
            "t.me",
            "www.t.me",
            "telegram.me",
            "www.telegram.me",
        }:
            if parts and parts[0].lower() == "s":
                parts.pop(0)
            if parts:
                return f"@{parts[0]}"

    channel_id = _value(post, "channel_id")
    return f"Канал {channel_id}" if channel_id is not None else "Невідоме джерело"


def _source_key(post: Any) -> str:
    channel_id = _value(post, "channel_id")
    if channel_id is not None:
        return f"id:{channel_id}"
    for name in ("channel_username", "username"):
        username = _value(post, name)
        if username:
            return f"username:{str(username).lstrip('@').casefold()}"
    return _source_label(post).casefold()


def _telegram_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _shorten(text: str, max_units: int) -> str:
    if max_units <= 0:
        return ""
    if _telegram_length(text) <= max_units:
        return text
    if max_units == 1:
        return "…"

    shortened: list[str] = []
    used_units = 0
    for character in text:
        units = _telegram_length(character)
        if used_units + units > max_units - 1:
            break
        shortened.append(character)
        used_units += units
    return f"{''.join(shortened).rstrip()}…"


def _event_blocks(posts: list[Any], summary: LLMSummary) -> list[str]:
    total_sources = max(len({_source_key(post) for post in posts}), 1)
    blocks: list[str] = []
    for event in summary.events:
        source_keys = {_source_key(posts[index]) for index in event.source_indices}

        summary_line = (
            f"{event.summary} ({len(source_keys)}/{total_sources} sources)"
        )
        lines = [summary_line]
        seen_links: set[str] = set()
        for index in event.source_indices:
            post = posts[index]
            url = _value(post, "url")
            url = url.strip() if isinstance(url, str) and url.strip() else None
            source = _source_label(post)
            if url:
                if url in seen_links:
                    continue
                seen_links.add(url)
                lines.append(f"• {source}: {url}")
            else:
                lines.append(f"• {source}")
        blocks.append("\n".join(lines))
    return blocks


def _bounded_source_line(line: str, max_units: int) -> str:
    if _telegram_length(line) <= max_units:
        return line
    source, separator, url = line.rpartition(": ")
    if separator and url.startswith(("http://", "https://")):
        budget = max_units - _telegram_length(f": {url}")
        if budget <= 0:
            raise ValueError("A source URL exceeds Telegram's message length limit")
        return f"{_shorten(source, budget)}: {url}"
    return _shorten(line, max_units)


def _chunk_digest(blocks: list[str]) -> list[str]:
    chunks: list[str] = []
    current = DIGEST_HEADER
    for block in blocks:
        candidate = f"{current}\n\n{block}"
        if _telegram_length(candidate) <= TELEGRAM_MESSAGE_LIMIT:
            current = candidate
            continue

        for line in block.splitlines():
            separator = "\n\n" if current in {
                DIGEST_HEADER,
                CONTINUATION_HEADER,
            } else "\n"
            candidate = f"{current}{separator}{line}"
            if _telegram_length(candidate) <= TELEGRAM_MESSAGE_LIMIT:
                current = candidate
                continue

            if current not in {DIGEST_HEADER, CONTINUATION_HEADER}:
                chunks.append(current)
            current = CONTINUATION_HEADER
            line = _bounded_source_line(
                line,
                TELEGRAM_MESSAGE_LIMIT - _telegram_length(current) - 1,
            )
            candidate = f"{current}\n{line}"
            if _telegram_length(candidate) > TELEGRAM_MESSAGE_LIMIT:
                raise ValueError("A digest line exceeds Telegram's message limit")
            current = candidate

    if current not in {DIGEST_HEADER, CONTINUATION_HEADER} or not chunks:
        chunks.append(current)
    return chunks


def _delivered_post_ids(posts: Iterable[Any]) -> list[int]:
    ids: list[int] = []
    for post in posts:
        post_id = _value(post, "id")
        if post_id is None:
            post_id = _value(post, "post_id")
        if isinstance(post_id, int):
            ids.append(post_id)
    return ids


def _llm_is_configured(settings: Settings) -> bool:
    return bool(
        settings.llm_api_key
        and settings.llm_api_key.get_secret_value().strip()
        and settings.llm_model
        and settings.llm_model.strip()
    )


def _result(
    posts: list[Any],
    *,
    digest_texts: list[str],
    used_fallback: bool,
    filtered_posts: int,
    included_posts: list[Any],
    ad_reasons: Counter[str],
    summary: LLMSummary | None = None,
) -> PipelineResult:
    return PipelineResult(
        digest_texts=digest_texts,
        used_fallback=used_fallback,
        input_posts=len(posts),
        filtered_posts=filtered_posts,
        included_posts=len(included_posts),
        delivered_post_ids=_delivered_post_ids(included_posts),
        duplicates_merged=(
            max(0, len(included_posts) - len(summary.events)) if summary else 0
        ),
        ad_reasons=dict(ad_reasons),
        prompt_tokens=summary.prompt_tokens if summary else 0,
        completion_tokens=summary.completion_tokens if summary else 0,
        cost_usd=summary.cost_usd if summary else Decimal("0"),
    )


async def process_posts(
    posts: Iterable[Any],
    *,
    settings: Settings | None = None,
) -> PipelineResult:
    input_posts = list(posts)
    reasons: Counter[str] = Counter()
    if not input_posts:
        return _result(
            input_posts,
            digest_texts=["Нових новин немає."],
            used_fallback=False,
            filtered_posts=0,
            included_posts=[],
            ad_reasons=reasons,
        )

    included_posts = []
    for post in input_posts:
        result = classify_ad(
            _value(post, "text") or "",
            is_forwarded=bool(_value(post, "is_forwarded")),
        )
        if result.is_ad:
            reasons[result.reason] += 1
        else:
            included_posts.append(post)

    if not included_posts:
        return _result(
            input_posts,
            digest_texts=["Нових новин немає."],
            used_fallback=False,
            filtered_posts=len(input_posts),
            included_posts=[],
            ad_reasons=reasons,
        )

    settings = settings or get_settings()
    used_fallback = not _llm_is_configured(settings)
    summary: LLMSummary | None = None
    if not used_fallback:
        try:
            summary = await summarize_posts(included_posts, settings=settings)
            digest_texts = _chunk_digest(_event_blocks(included_posts, summary))
        except (LLMError, asyncio.TimeoutError, ValueError) as error:
            logger.warning("LLM digest unavailable; using fallback: %s", error)
            used_fallback = True

    if used_fallback:
        digest_texts = [format_fallback_digest(included_posts)]

    return _result(
        input_posts,
        digest_texts=digest_texts,
        used_fallback=used_fallback,
        filtered_posts=sum(reasons.values()),
        included_posts=included_posts,
        ad_reasons=reasons,
        summary=summary if not used_fallback else None,
    )
