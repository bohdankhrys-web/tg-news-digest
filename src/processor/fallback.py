from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit

TELEGRAM_MESSAGE_LIMIT = 4096
HEADER = "Резервний дайджест"
TRUNCATION_MARKER = "\n…"


def _value(post: Any, name: str) -> Any:
    if isinstance(post, Mapping):
        return post.get(name)
    return getattr(post, name, None)


def _source_label(post: Any, url: str | None) -> str:
    for name in ("channel_title", "channel_name", "channel_username", "username"):
        value = _value(post, name)
        if value:
            return str(value)

    channel = _value(post, "channel")
    if channel:
        label = getattr(channel, "title", None) or getattr(channel, "username", None)
        if label:
            return str(label)
        if isinstance(channel, str):
            return channel

    source = _value(post, "source")
    if source:
        return str(source)

    if url:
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


def _headline(post: Any) -> str:
    title = _value(post, "title")
    text = title if isinstance(title, str) and title.strip() else _value(post, "text")
    if not isinstance(text, str):
        return "Повідомлення без тексту"

    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    headline = " ".join(first_line.split())
    return headline or "Повідомлення без тексту"


def _shorten(text: str, length: int) -> str:
    if length <= 0:
        return ""
    if _telegram_length(text) <= length:
        return text
    if length == 1:
        return "…"

    shortened: list[str] = []
    used_length = 0
    for character in text:
        character_length = _telegram_length(character)
        if used_length + character_length > length - 1:
            break
        shortened.append(character)
        used_length += character_length
    return f"{''.join(shortened).rstrip()}…"


def _telegram_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _collect_entries(
    posts: Iterable[Any],
) -> dict[str, list[tuple[str, str | None]]]:
    groups: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    for post in posts:
        raw_url = _value(post, "url")
        url = raw_url.strip() if isinstance(raw_url, str) and raw_url.strip() else None
        source = _source_label(post, url)
        groups[source].append((_headline(post), url))
    return groups


def _render(groups: dict[str, list[tuple[str, str | None]]]) -> str:
    lines = [HEADER]
    for source in sorted(groups, key=str.casefold):
        for index, (headline, url) in enumerate(groups[source]):
            lines.append(f"\n\n{source}\n" if index == 0 else "\n")
            lines.append(f"• {headline}")
            if url:
                lines.append(f"\n  {url}")
    return "".join(lines)


def format_fallback_digest(
    posts: Iterable[Any],
    max_length: int = TELEGRAM_MESSAGE_LIMIT,
) -> str:
    if max_length <= 0:
        raise ValueError("max_length must be positive")
    limit = min(max_length, TELEGRAM_MESSAGE_LIMIT)
    groups = _collect_entries(posts)
    if not groups:
        return _shorten("Немає нових новин для дайджесту.", limit)

    digest = _render(groups)
    if _telegram_length(digest) <= limit:
        return digest

    content_limit = limit - _telegram_length(TRUNCATION_MARKER)
    lines = [HEADER]
    sources_started: set[str] = set()
    for source in sorted(groups, key=str.casefold):
        for headline, url in groups[source]:
            section = (
                f"\n\n{source}\n" if source not in sources_started else "\n"
            )
            link_line = f"\n  {url}" if url else ""
            full_entry = f"• {headline}{link_line}"
            if (
                _telegram_length("".join(lines))
                + _telegram_length(section)
                + _telegram_length(full_entry)
                <= content_limit
            ):
                lines.extend((section, full_entry))
                sources_started.add(source)
                continue

            current_length = _telegram_length("".join(lines))
            title_budget = (
                content_limit
                - current_length
                - _telegram_length(section)
                - _telegram_length("• ")
                - _telegram_length(link_line)
            )
            minimum_link_entry = (
                _telegram_length(section)
                + _telegram_length("• …")
                + _telegram_length(link_line)
                if url
                else 0
            )
            if url and title_budget >= 1 and minimum_link_entry <= (
                content_limit - current_length
            ):
                lines.extend(
                    (
                        section,
                        f"• {_shorten(headline, title_budget)}{link_line}",
                    )
                )
                sources_started.add(source)
            elif not url and title_budget >= 1:
                lines.extend((section, f"• {_shorten(headline, title_budget)}"))
                sources_started.add(source)
            elif not sources_started:
                raise ValueError(
                    "max_length is too small to preserve a source link"
                )

            result = "".join(lines) + TRUNCATION_MARKER
            if _telegram_length(result) > limit:
                raise ValueError("max_length is too small to format a digest")
            return result

    return "".join(lines)
