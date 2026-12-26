from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telethon import types, utils
from telethon.errors import FloodWaitError

from src.collector import telethon_collector as collector


async def _message_stream(*items):
    for item in items:
        yield item


@pytest.mark.asyncio
async def test_fetch_channel_messages_uses_incremental_cursor():
    entity = SimpleNamespace(username="news")
    client = SimpleNamespace(
        get_entity=AsyncMock(return_value=entity),
        iter_messages=Mock(
            return_value=_message_stream(
                SimpleNamespace(
                    id=102,
                    message="Newer post",
                    date=datetime.now(UTC),
                    media=None,
                    fwd_from=None,
                ),
                SimpleNamespace(
                    id=101,
                    message="Older post",
                    date=datetime.now(UTC),
                    media=None,
                    fwd_from=None,
                ),
            )
        ),
    )
    channel = SimpleNamespace(
        username="news",
        tg_channel_id=-100123,
        last_message_id=100,
    )

    posts, newest_id = await collector.fetch_channel_messages(client, channel)

    assert newest_id == 102
    assert [post["tg_message_id"] for post in posts] == [102, 101]
    client.iter_messages.assert_called_once_with(
        entity,
        min_id=100,
        limit=None,
    )


@pytest.mark.asyncio
async def test_first_fetch_uses_safe_message_limit():
    entity = SimpleNamespace(username="news")
    client = SimpleNamespace(
        get_entity=AsyncMock(return_value=entity),
        iter_messages=Mock(return_value=_message_stream()),
    )
    channel = SimpleNamespace(
        username="news",
        tg_channel_id=-100123,
        last_message_id=None,
    )

    posts, newest_id = await collector.fetch_channel_messages(client, channel)

    assert posts == []
    assert newest_id is None
    client.iter_messages.assert_called_once_with(
        entity,
        min_id=0,
        limit=collector.INITIAL_FETCH_LIMIT,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "identifier",
    ["@example_news", "https://t.me/example_news/17"],
)
async def test_resolve_public_channel_normalizes_username_and_t_me_link(
    identifier: str,
):
    entity = types.Channel(
        id=123456,
        title="Example News",
        photo=types.ChatPhotoEmpty(),
        date=datetime.now(UTC),
        access_hash=789,
        username="example_news",
    )
    client = SimpleNamespace(get_entity=AsyncMock(return_value=entity))

    channel = await collector.resolve_public_channel(
        client,
        identifier,
    )

    assert channel == {
        "tg_channel_id": utils.get_peer_id(entity),
        "username": "example_news",
        "title": "Example News",
    }
    client.get_entity.assert_awaited_once_with("example_news")


def test_normalize_message_uses_utc_url_and_skips_empty_text():
    message = SimpleNamespace(
        id=17,
        message="  Important update  ",
        date=datetime(2026, 12, 26, 12, 0),
        media=object(),
        fwd_from=object(),
    )

    normalized = collector.normalize_message(message, "example_news")

    assert normalized == {
        "tg_message_id": 17,
        "text": "  Important update  ",
        "url": "https://t.me/example_news/17",
        "published_at": datetime(2026, 12, 26, 12, 0, tzinfo=UTC),
        "has_media": True,
        "is_forwarded": True,
    }
    assert collector.normalize_message(
        SimpleNamespace(message=" \n\t"),
        "example_news",
    ) is None


@pytest.mark.asyncio
async def test_flood_wait_skips_channel_and_continues_batch(monkeypatch):
    channels = [
        SimpleNamespace(
            id=1,
            tg_channel_id=-1001,
            username="first_channel",
            last_message_id=None,
            last_fetched_at=None,
            error_count=0,
            is_active=True,
        ),
        SimpleNamespace(
            id=2,
            tg_channel_id=-1002,
            username="second_channel",
            last_message_id=None,
            last_fetched_at=None,
            error_count=0,
            is_active=True,
        ),
    ]
    list_channels = AsyncMock(return_value=channels)
    fetch_messages = AsyncMock(
        side_effect=[
            FloodWaitError(None, capture=3),
            ([{"tg_message_id": 22, "text": "News", "url": "u",
               "published_at": datetime.now(UTC)}], 22),
        ]
    )
    insert_posts = AsyncMock(return_value=1)
    sleep = AsyncMock()
    monkeypatch.setattr(collector, "list_active_channels", list_channels)
    monkeypatch.setattr(collector, "fetch_channel_messages", fetch_messages)
    monkeypatch.setattr(collector, "bulk_insert_posts", insert_posts)
    monkeypatch.setattr(collector.asyncio, "sleep", sleep)
    session = SimpleNamespace(flush=AsyncMock())

    inserted = await collector.collect_batch(SimpleNamespace(), session)

    assert inserted == 1
    assert fetch_messages.await_count == 2
    assert sleep.await_args_list[0].args == (3,)
    assert channels[0].error_count == 1
    assert channels[1].last_message_id == 22
    insert_posts.assert_awaited_once()
    session.flush.assert_awaited_once()
