import asyncio
import logging
import re
from datetime import UTC
from typing import Any
from urllib.parse import urlsplit

from telethon import TelegramClient, types, utils
from telethon.errors import FloodWaitError, RPCError
from telethon.sessions import StringSession

from src.config import Settings, get_settings
from src.db.base import utc_now
from src.db.repositories import bulk_insert_posts, list_active_channels

logger = logging.getLogger(__name__)

INITIAL_FETCH_LIMIT = 100
CHANNEL_PAUSE_SECONDS = 1
MAX_CHANNEL_ERRORS = 3
PUBLIC_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def _extract_public_username(identifier: str) -> str:
    value = identifier.strip()
    if value.startswith("@"):
        username = value[1:]
    else:
        parsed = urlsplit(value if "://" in value else f"//{value}")
        if parsed.hostname:
            if parsed.hostname.lower() not in {
                "t.me",
                "www.t.me",
                "telegram.me",
                "www.telegram.me",
            }:
                raise ValueError("Expected a public @username or t.me link")
            segments = [segment for segment in parsed.path.split("/") if segment]
            if segments and segments[0].lower() == "s":
                segments.pop(0)
            if segments and segments[0].lower() in {"c", "joinchat"}:
                raise ValueError("Private and invite links are not public channels")
            username = segments[0] if segments else ""
        else:
            username = value

    if not PUBLIC_USERNAME.fullmatch(username):
        raise ValueError("The channel identifier must contain a public username")
    return username


def normalize_channel(entity: Any) -> dict[str, int | str]:
    if not isinstance(entity, types.Channel) or not entity.username:
        raise ValueError("The resolved Telegram entity is not a public channel")
    return {
        "tg_channel_id": utils.get_peer_id(entity),
        "username": entity.username,
        "title": entity.title,
    }


async def resolve_public_channel(
    client: TelegramClient,
    identifier: str,
) -> dict[str, int | str]:
    username = _extract_public_username(identifier)
    entity = await client.get_entity(username)
    return normalize_channel(entity)


def normalize_message(message: Any, channel_username: str) -> dict[str, Any] | None:
    text = getattr(message, "message", None) or ""
    if not text.strip():
        return None

    published_at = message.date
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    else:
        published_at = published_at.astimezone(UTC)

    return {
        "tg_message_id": message.id,
        "text": text,
        "url": f"https://t.me/{channel_username.lstrip('@')}/{message.id}",
        "published_at": published_at,
        "has_media": bool(getattr(message, "media", None)),
        "is_forwarded": getattr(message, "fwd_from", None) is not None,
    }


async def fetch_channel_messages(
    client: TelegramClient,
    channel: Any,
) -> tuple[list[dict[str, Any]], int | None]:
    entity = await client.get_entity(channel.username or channel.tg_channel_id)
    channel_username = channel.username or getattr(entity, "username", None)
    if not channel_username:
        raise ValueError("The resolved Telegram entity is not a public channel")
    min_id = channel.last_message_id or 0
    limit = INITIAL_FETCH_LIMIT if channel.last_message_id is None else None
    posts: list[dict[str, Any]] = []
    newest_message_id: int | None = None

    async for message in client.iter_messages(entity, min_id=min_id, limit=limit):
        newest_message_id = max(newest_message_id or message.id, message.id)
        normalized = normalize_message(message, channel_username)
        if normalized is not None:
            posts.append(normalized)

    return posts, newest_message_id


def create_telegram_client(settings: Settings | None = None) -> TelegramClient:
    settings = settings or get_settings()
    if (
        settings.tg_api_id is None
        or settings.tg_api_hash is None
        or settings.tg_string_session is None
    ):
        raise RuntimeError(
            "Set TELETHON_API_ID, TELETHON_API_HASH, and "
            "TELETHON_STRING_SESSION (or their TG_* aliases) before starting "
            "the collector."
        )

    return TelegramClient(
        StringSession(settings.tg_string_session.get_secret_value()),
        settings.tg_api_id,
        settings.tg_api_hash.get_secret_value(),
    )


async def collect_batch(client: TelegramClient, session: Any) -> int:
    channels = await list_active_channels(session)
    inserted_count = 0

    for index, channel in enumerate(channels):
        try:
            posts, newest_message_id = await fetch_channel_messages(client, channel)
            rows = [
                {
                    "channel_id": channel.id,
                    "tg_message_id": post["tg_message_id"],
                    "text": post["text"],
                    "url": post["url"],
                    "published_at": post["published_at"],
                }
                for post in posts
            ]
            inserted_count += await bulk_insert_posts(session, rows)
            if newest_message_id is not None:
                channel.last_message_id = newest_message_id
            channel.last_fetched_at = utc_now()
            channel.error_count = 0
        except FloodWaitError as error:
            channel.error_count += 1
            logger.warning(
                "Telegram flood wait for channel %s; sleeping %s seconds and "
                "skipping this channel for the current batch",
                channel.tg_channel_id,
                error.seconds,
            )
            await asyncio.sleep(error.seconds)
        except (RPCError, ValueError):
            channel.error_count += 1
            if channel.error_count >= MAX_CHANNEL_ERRORS:
                channel.is_active = False
                logger.error(
                    "Disabled inaccessible channel %s after %s errors",
                    channel.tg_channel_id,
                    channel.error_count,
                    exc_info=True,
                )
            else:
                logger.exception(
                    "Telegram error collecting channel %s (%s/%s)",
                    channel.tg_channel_id,
                    channel.error_count,
                    MAX_CHANNEL_ERRORS,
                )

        if index + 1 < len(channels):
            await asyncio.sleep(CHANNEL_PAUSE_SECONDS)

    await session.flush()
    return inserted_count


async def run_collector() -> None:
    settings = get_settings()
    client = create_telegram_client(settings)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError(
                "The Telethon session is not authorized; generate a session "
                "with scripts/generate_session.py."
            )

        from src.db.session import get_session_factory

        session_factory = get_session_factory()
        while True:
            try:
                async with session_factory() as session:
                    await collect_batch(client, session)
                    await session.commit()
            except Exception:
                logger.exception("Collector batch failed")
            await asyncio.sleep(settings.fetch_interval_seconds)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    asyncio.run(run_collector())
