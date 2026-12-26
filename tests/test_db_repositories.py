from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql

from src.db.models import Post
from src.db.repositories import bulk_insert_posts, get_unread_candidates


@pytest.mark.asyncio
async def test_unread_candidates_apply_freshness_and_delivery_filters():
    post = Post(id=7, channel_id=3, tg_message_id=12, text="News")
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=5),
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [post])),
    )

    posts, total = await get_unread_candidates(session, 9, 24, 2)

    assert posts == [post]
    assert total == 5
    count_query = session.scalar.await_args.args[0]
    count_statement = count_query.compile(dialect=postgresql.dialect())
    count_sql = str(count_statement)
    candidates_sql = str(
        session.scalars.await_args.args[0].compile(dialect=postgresql.dialect())
    )
    for predicate in (
        "posts.published_at >= now()",
        "posts.published_at >= user_channels.added_at",
        "posts.is_ad IS NOT true",
        "NOT (EXISTS",
    ):
        assert predicate in count_sql
    assert timedelta(hours=24) in count_statement.params.values()
    assert 9 in count_statement.params.values()
    assert "JOIN user_channels" in count_sql
    assert "ORDER BY posts.published_at DESC, posts.id DESC" in candidates_sql
    assert "LIMIT" in candidates_sql


@pytest.mark.asyncio
async def test_bulk_insert_posts_is_idempotent_and_empty_batch_is_noop():
    result = SimpleNamespace(rowcount=1)
    session = SimpleNamespace(execute=AsyncMock(return_value=result))
    post = {
        "channel_id": 3,
        "tg_message_id": 12,
        "text": "News",
        "published_at": datetime.now(UTC),
    }

    inserted = await bulk_insert_posts(session, [post])

    assert inserted == 1
    statement = str(
        session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    )
    assert (
        "ON CONFLICT (channel_id, tg_message_id) DO NOTHING" in statement
    )
    session.execute.reset_mock()
    assert await bulk_insert_posts(session, []) == 0
    session.execute.assert_not_awaited()
