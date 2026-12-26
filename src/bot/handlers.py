import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from telethon import TelegramClient
from telethon.errors import RPCError

from src.bot.keyboards import DIGEST_BUTTON_TEXT, main_keyboard
from src.collector.telethon_collector import resolve_public_channel
from src.config import get_settings
from src.db.models import Channel, DigestRun
from src.db.repositories import (
    create_digest_run,
    get_or_create_user,
    get_unread_candidates,
    get_user_stats,
    list_user_channels,
    mark_posts_delivered,
    subscribe_user_to_channel,
    unsubscribe_user_from_channel,
    upsert_channel,
)
from src.processor.ad_filter import classify_ad
from src.processor.pipeline import PipelineResult, process_posts

logger = logging.getLogger(__name__)
router = Router(name="news_digest")
_DIGEST_LOCKS: dict[int, asyncio.Lock] = {}
_URL_PATTERN = re.compile(r"https?://[^\s]+", re.IGNORECASE)
TELEGRAM_MESSAGE_LIMIT = 4096


def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _prefix_within_limit(value: str, limit: int) -> int:
    units = 0
    for index, character in enumerate(value):
        character_units = _utf16_length(character)
        if units + character_units > limit:
            return index
        units += character_units
    return len(value)


def split_telegram_message(
    text: str,
    max_length: int = TELEGRAM_MESSAGE_LIMIT,
) -> list[str]:
    if max_length <= 0:
        raise ValueError("max_length must be positive")
    limit = min(max_length, TELEGRAM_MESSAGE_LIMIT)
    if not text:
        return []

    chunks: list[str] = []
    remaining = text.strip()
    while _utf16_length(remaining) > limit:
        boundary = _prefix_within_limit(remaining, limit)
        split_at = max(
            remaining.rfind("\n", 0, boundary),
            remaining.rfind(" ", 0, boundary),
        )
        if split_at <= 0:
            split_at = boundary

        for match in _URL_PATTERN.finditer(remaining):
            if match.start() < split_at < match.end():
                if match.start() > 0:
                    split_at = match.start()
                elif _utf16_length(remaining[: match.end()]) <= limit:
                    split_at = match.end()
                else:
                    raise ValueError("A URL exceeds Telegram's message length limit")
                break

        if split_at <= 0:
            raise ValueError("Unable to split the Telegram message safely")
        chunk = remaining[:split_at].rstrip()
        if not chunk:
            raise ValueError("Unable to split the Telegram message safely")
        chunks.append(chunk)
        remaining = remaining[split_at:].lstrip()

    if remaining:
        chunks.append(remaining)
    return chunks


def _message_user_id(message: Message) -> int | None:
    return message.from_user.id if message.from_user is not None else None


@router.message(Command("start"))
async def start_handler(message: Message) -> None:
    await message.answer(
        "Вітаю! Додавайте публічні канали й отримуйте дайджест лише за запитом.",
        reply_markup=main_keyboard(),
    )


@router.message(Command("help"))
async def help_handler(message: Message) -> None:
    await message.answer(
        "Команди:\n"
        "/add <канал> — підписатися на публічний канал\n"
        "/remove <канал> — відписатися від каналу\n"
        "/channels — список каналів\n"
        "/digest — отримати нові новини\n"
        "/stats — статистика за день і тиждень\n"
        "Дайджест надсилається тільки після вашого запиту."
    )


@router.message(Command("add"))
async def add_channel_handler(
    message: Message,
    command: Any,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_client: TelegramClient,
) -> None:
    identifier = (command.args or "").strip()
    if not identifier:
        await message.answer("Вкажіть канал: /add @назва_каналу")
        return

    try:
        metadata = await resolve_public_channel(telegram_client, identifier)
    except (ValueError, RPCError):
        await message.answer("Не вдалося знайти цей публічний канал.")
        return

    user_id = _message_user_id(message)
    if user_id is None:
        return
    async with session_factory() as session:
        user = await get_or_create_user(session, user_id)
        channel = await upsert_channel(
            session,
            tg_channel_id=metadata["tg_channel_id"],
            title=metadata["title"],
            username=metadata["username"],
        )
        added = await subscribe_user_to_channel(session, user.id, channel.id)
        await session.commit()

    action = "Додано" if added else "Канал уже є у вашому списку"
    await message.answer(f"{action}: {channel.title} (@{channel.username}).")


@router.message(Command("remove"))
async def remove_channel_handler(
    message: Message,
    command: Any,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_client: TelegramClient,
) -> None:
    identifier = (command.args or "").strip()
    if not identifier:
        await message.answer("Вкажіть канал: /remove @назва_каналу")
        return
    try:
        metadata = await resolve_public_channel(telegram_client, identifier)
    except (ValueError, RPCError):
        await message.answer("Не вдалося знайти цей публічний канал.")
        return

    user_id = _message_user_id(message)
    if user_id is None:
        return
    async with session_factory() as session:
        user = await get_or_create_user(session, user_id)
        channel = await session.scalar(
            select(Channel).where(Channel.tg_channel_id == metadata["tg_channel_id"])
        )
        if channel is None:
            removed = False
        else:
            removed = await unsubscribe_user_from_channel(
                session,
                user.id,
                channel.id,
            )
        await session.commit()

    if removed:
        await message.answer(f"Відписано від каналу @{metadata['username']}.")
    else:
        await message.answer("Цього каналу немає у вашому списку.")


@router.message(Command("channels"))
async def channels_handler(
    message: Message,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = _message_user_id(message)
    if user_id is None:
        return
    async with session_factory() as session:
        user = await get_or_create_user(session, user_id)
        channels = await list_user_channels(session, user.id)
        await session.commit()

    if not channels:
        await message.answer("Ви ще не підписалися на канали. Додайте: /add @канал")
        return
    lines = [
        f"• {channel.title} (@{channel.username})"
        if channel.username
        else f"• {channel.title}"
        for channel in channels
    ]
    await message.answer("Ваші канали:\n" + "\n".join(lines))


def _empty_pipeline_result() -> PipelineResult:
    return PipelineResult(
        digest_texts=["Нових новин немає."],
        used_fallback=False,
        input_posts=0,
        filtered_posts=0,
        included_posts=0,
        delivered_post_ids=[],
    )


async def _mark_digest_run_error(
    session_factory: async_sessionmaker[AsyncSession],
    digest_run_id: int,
) -> None:
    async with session_factory() as session:
        await session.execute(
            update(DigestRun)
            .where(DigestRun.id == digest_run_id)
            .values(status="error")
        )
        await session.commit()


async def _send_digest(
    message: Message,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_client: TelegramClient,
) -> None:
    user_id = _message_user_id(message)
    if user_id is None:
        return
    settings = get_settings()
    async with session_factory() as session:
        user = await get_or_create_user(session, user_id)
        user_db_id = user.id
        candidates, total = await get_unread_candidates(
            session,
            user_db_id,
            settings.digest_window_hours,
            settings.max_posts_per_digest,
        )
        await session.commit()

        result = (
            await process_posts(candidates, settings=settings)
            if candidates
            else _empty_pipeline_result()
        )
        for post in candidates:
            classification = classify_ad(
                post.text,
                is_forwarded=bool(getattr(post, "is_forwarded", False)),
            )
            post.is_ad = classification.is_ad
            post.ad_reason = classification.reason if classification.is_ad else None

        if not result.included_posts:
            status = "empty"
        elif result.used_fallback:
            status = "fallback"
        else:
            status = "ok"
        digest_run = await create_digest_run(
            session,
            user_db_id,
            status,
            posts_scanned=result.input_posts,
            ads_filtered=result.filtered_posts,
            dups_merged=result.duplicates_merged,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cost_usd=result.cost_usd,
        )
        await session.commit()
        digest_run_id = digest_run.id

    digest_texts = list(result.digest_texts) or ["Нових новин немає."]
    if total > len(candidates):
        digest_texts[-1] += (
            f"\n\nОброблено останні {len(candidates)} із {total} постів "
            f"за {settings.digest_window_hours} год."
        )
    chunks = [
        chunk
        for digest_text in digest_texts
        for chunk in split_telegram_message(digest_text)
    ]
    try:
        for chunk in chunks:
            await message.answer(chunk)
    except TelegramAPIError:
        logger.exception("Telegram failed to send digest for user %s", user_id)
        await _mark_digest_run_error(session_factory, digest_run_id)
        return

    if result.delivered_post_ids:
        async with session_factory() as session:
            await mark_posts_delivered(
                session,
                user_db_id,
                result.delivered_post_ids,
                digest_run_id,
            )
            await session.commit()


async def _digest_request(
    message: Message,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_client: TelegramClient,
) -> None:
    user_id = _message_user_id(message)
    if user_id is None:
        return
    lock = _DIGEST_LOCKS.setdefault(user_id, asyncio.Lock())
    if lock.locked():
        await message.answer("Ваш дайджест уже готується. Зачекайте, будь ласка.")
        return
    async with lock:
        await _send_digest(message, session_factory, telegram_client)


@router.message(Command("digest"))
async def digest_handler(
    message: Message,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_client: TelegramClient,
) -> None:
    await _digest_request(message, session_factory, telegram_client)


@router.message(F.text == DIGEST_BUTTON_TEXT)
async def digest_button_handler(
    message: Message,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_client: TelegramClient,
) -> None:
    await _digest_request(message, session_factory, telegram_client)


def _stats_section(title: str, stats: dict[str, Any]) -> str:
    cost = Decimal(str(stats.get("cost_usd", "0")))
    tokens = stats.get("prompt_tokens", 0) + stats.get("completion_tokens", 0)
    return (
        f"{title}\n"
        f"Переглянуто дописів: {stats.get('posts_scanned', 0)}\n"
        f"Відфільтровано реклами: {stats.get('ads_filtered', 0)}\n"
        f"Об'єднано дублікатів: {stats.get('dups_merged', 0)}\n"
        f"Токенів: {tokens}\n"
        f"Орієнтовна вартість: ${cost:.6f}"
    )


@router.message(Command("stats"))
async def stats_handler(
    message: Message,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = _message_user_id(message)
    if user_id is None:
        return
    now = datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = now - timedelta(days=7)
    async with session_factory() as session:
        user = await get_or_create_user(session, user_id)
        day_stats = await get_user_stats(session, user.id, day_start)
        week_stats = await get_user_stats(session, user.id, week_start)
        await session.commit()

    await message.answer(
        f"{_stats_section('Сьогодні (UTC)', day_stats)}\n\n"
        f"{_stats_section('Останні 7 днів', week_stats)}"
    )
