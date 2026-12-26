from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.bot import handlers
from src.config import Settings
from src.processor.pipeline import PipelineResult


class FakeSession:
    def __init__(self):
        self.commit = AsyncMock()
        self.scalar = AsyncMock()
        self.execute = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None


def _session_factory():
    sessions = []

    def factory():
        session = FakeSession()
        sessions.append(session)
        return session

    factory.sessions = sessions
    return factory


def _message(user_id=123):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        answer=AsyncMock(),
    )


def _settings():
    return Settings(
        _env_file=None,
        digest_window_hours=24,
        max_posts_per_digest=40,
    )


@pytest.mark.asyncio
async def test_add_channel_resolves_and_subscribes(monkeypatch):
    session_factory = _session_factory()
    user = SimpleNamespace(id=7)
    channel = SimpleNamespace(id=11, title="City News", username="city_news")
    get_user = AsyncMock(return_value=user)
    upsert = AsyncMock(return_value=channel)
    subscribe = AsyncMock(return_value=True)
    resolve = AsyncMock(
        return_value={
            "tg_channel_id": -10011,
            "username": "city_news",
            "title": "City News",
        }
    )
    monkeypatch.setattr(handlers, "get_or_create_user", get_user)
    monkeypatch.setattr(handlers, "upsert_channel", upsert)
    monkeypatch.setattr(handlers, "subscribe_user_to_channel", subscribe)
    monkeypatch.setattr(handlers, "resolve_public_channel", resolve)
    message = _message()

    await handlers.add_channel_handler(
        message,
        SimpleNamespace(args="@city_news"),
        session_factory,
        SimpleNamespace(),
    )

    resolve.assert_awaited_once()
    upsert.assert_awaited_once()
    subscribe.assert_awaited_once_with(session_factory.sessions[0], 7, 11)
    session_factory.sessions[0].commit.assert_awaited_once()
    assert "City News" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_channels_lists_user_subscriptions(monkeypatch):
    session_factory = _session_factory()
    channel = SimpleNamespace(title="World News", username="world_news")
    monkeypatch.setattr(
        handlers,
        "get_or_create_user",
        AsyncMock(return_value=SimpleNamespace(id=4)),
    )
    monkeypatch.setattr(
        handlers,
        "list_user_channels",
        AsyncMock(return_value=[channel]),
    )
    message = _message()

    await handlers.channels_handler(message, session_factory)

    assert "@world_news" in message.answer.await_args.args[0]
    assert "World News" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_digest_sends_before_marking_posts_delivered(monkeypatch):
    session_factory = _session_factory()
    post = SimpleNamespace(
        id=19,
        text="The city opened a new bridge.",
        url="https://t.me/city_news/19",
        is_ad=None,
        ad_reason=None,
    )
    result = PipelineResult(
        digest_texts=["A new bridge opened. (1/1 sources)\n• City News: https://t.me/city_news/19"],
        used_fallback=False,
        input_posts=1,
        filtered_posts=0,
        included_posts=1,
        delivered_post_ids=[19],
        duplicates_merged=0,
        prompt_tokens=12,
        completion_tokens=8,
        cost_usd=Decimal("0.000100"),
    )
    monkeypatch.setattr(handlers, "get_settings", _settings)
    monkeypatch.setattr(
        handlers,
        "get_or_create_user",
        AsyncMock(return_value=SimpleNamespace(id=3)),
    )
    monkeypatch.setattr(
        handlers,
        "get_unread_candidates",
        AsyncMock(return_value=([post], 1)),
    )
    monkeypatch.setattr(handlers, "process_posts", AsyncMock(return_value=result))
    monkeypatch.setattr(
        handlers,
        "create_digest_run",
        AsyncMock(return_value=SimpleNamespace(id=41)),
    )
    delivered = AsyncMock(return_value=1)
    monkeypatch.setattr(handlers, "mark_posts_delivered", delivered)
    message = _message()

    await handlers.digest_handler(message, session_factory, SimpleNamespace())

    message.answer.assert_awaited_once()
    delivered.assert_awaited_once_with(
        session_factory.sessions[1],
        3,
        [19],
        41,
    )
    assert post.is_ad is False
    assert "A new bridge opened." in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_empty_digest_logs_empty_run_without_processing(monkeypatch):
    session_factory = _session_factory()
    process = AsyncMock()
    create_run = AsyncMock(return_value=SimpleNamespace(id=44))
    monkeypatch.setattr(handlers, "get_settings", _settings)
    monkeypatch.setattr(
        handlers,
        "get_or_create_user",
        AsyncMock(return_value=SimpleNamespace(id=5)),
    )
    monkeypatch.setattr(
        handlers,
        "get_unread_candidates",
        AsyncMock(return_value=([], 0)),
    )
    monkeypatch.setattr(handlers, "process_posts", process)
    monkeypatch.setattr(handlers, "create_digest_run", create_run)
    message = _message(user_id=124)

    await handlers.digest_handler(message, session_factory, SimpleNamespace())

    process.assert_not_awaited()
    assert create_run.await_args.args[2] == "empty"
    assert "новин немає" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_stats_shows_day_and_week_summaries(monkeypatch):
    session_factory = _session_factory()
    get_stats = AsyncMock(
        side_effect=[
            {
                "posts_scanned": 10,
                "ads_filtered": 2,
                "dups_merged": 1,
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "cost_usd": Decimal("0.012345"),
            },
            {
                "posts_scanned": 30,
                "ads_filtered": 5,
                "dups_merged": 4,
                "prompt_tokens": 500,
                "completion_tokens": 250,
                "cost_usd": Decimal("0.045000"),
            },
        ]
    )
    monkeypatch.setattr(
        handlers,
        "get_or_create_user",
        AsyncMock(return_value=SimpleNamespace(id=6)),
    )
    monkeypatch.setattr(handlers, "get_user_stats", get_stats)
    message = _message(user_id=125)

    await handlers.stats_handler(message, session_factory)

    text = message.answer.await_args.args[0]
    assert "Сьогодні (UTC)" in text
    assert "Останні 7 днів" in text
    assert "Об'єднано дублікатів: 4" in text
    assert "$0.045000" in text


def test_message_splitting_observes_utf16_and_keeps_urls_intact():
    url = "https://t.me/news/123"
    chunks = handlers.split_telegram_message("😀" * 3000 + "\n" + url)

    assert all(len(chunk.encode("utf-16-le")) // 2 <= 4096 for chunk in chunks)
    assert "".join(chunks).replace("\n", "").replace(" ", "").endswith(url)
    assert any(url in chunk for chunk in chunks)
