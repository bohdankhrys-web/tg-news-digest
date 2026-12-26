from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Channel,
    DeliveredPost,
    DigestRun,
    Post,
    User,
    UserChannel,
)


async def get_or_create_user(session: AsyncSession, tg_user_id: int) -> User:
    statement = (
        insert(User)
        .values(tg_user_id=tg_user_id)
        .on_conflict_do_nothing(index_elements=[User.tg_user_id])
        .returning(User)
    )
    user = await session.scalar(statement)
    if user is not None:
        return user

    return await session.scalar(select(User).where(User.tg_user_id == tg_user_id))


async def upsert_channel(
    session: AsyncSession,
    tg_channel_id: int,
    title: str,
    username: str | None = None,
) -> Channel:
    statement = (
        insert(Channel)
        .values(tg_channel_id=tg_channel_id, title=title, username=username)
        .on_conflict_do_update(
            index_elements=[Channel.tg_channel_id],
            set_={"title": title, "username": username},
        )
        .returning(Channel)
    )
    return await session.scalar(statement)


async def subscribe_user_to_channel(
    session: AsyncSession,
    user_id: int,
    channel_id: int,
) -> bool:
    statement = (
        insert(UserChannel)
        .values(user_id=user_id, channel_id=channel_id)
        .on_conflict_do_nothing(
            index_elements=[UserChannel.user_id, UserChannel.channel_id]
        )
    )
    result = await session.execute(statement)
    return result.rowcount > 0


async def unsubscribe_user_from_channel(
    session: AsyncSession,
    user_id: int,
    channel_id: int,
) -> bool:
    statement = delete(UserChannel).where(
        UserChannel.user_id == user_id,
        UserChannel.channel_id == channel_id,
    )
    result = await session.execute(statement)
    return result.rowcount > 0


async def list_user_channels(session: AsyncSession, user_id: int) -> list[Channel]:
    statement = (
        select(Channel)
        .join(UserChannel, UserChannel.channel_id == Channel.id)
        .where(UserChannel.user_id == user_id)
        .order_by(Channel.title, Channel.id)
    )
    result = await session.scalars(statement)
    return list(result.all())


async def list_active_channels(session: AsyncSession) -> list[Channel]:
    result = await session.scalars(
        select(Channel).where(Channel.is_active.is_(True)).order_by(Channel.id)
    )
    return list(result.all())


async def bulk_insert_posts(
    session: AsyncSession,
    posts: Sequence[Mapping[str, Any]],
) -> int:
    if not posts:
        return 0

    statement = insert(Post).values(list(posts)).on_conflict_do_nothing(
        index_elements=[Post.channel_id, Post.tg_message_id]
    )
    result = await session.execute(statement)
    return result.rowcount


async def get_unread_candidates(
    session: AsyncSession,
    user_id: int,
    window_hours: int,
    limit: int,
) -> tuple[list[Post], int]:
    if window_hours <= 0:
        raise ValueError("window_hours must be positive")
    if limit <= 0:
        raise ValueError("limit must be positive")

    delivered_post_exists = (
        select(literal(1))
        .select_from(DeliveredPost)
        .where(
            DeliveredPost.user_id == user_id,
            DeliveredPost.post_id == Post.id,
        )
        .exists()
    )
    filters = (
        UserChannel.user_id == user_id,
        Post.published_at >= func.now() - timedelta(hours=window_hours),
        Post.published_at >= UserChannel.added_at,
        ~delivered_post_exists,
        Post.is_ad.is_not(True),
    )
    base_query = (
        select(Post)
        .join(UserChannel, UserChannel.channel_id == Post.channel_id)
        .where(*filters)
    )
    total = await session.scalar(
        select(func.count(Post.id))
        .select_from(Post)
        .join(UserChannel, UserChannel.channel_id == Post.channel_id)
        .where(*filters)
    )
    result = await session.scalars(
        base_query.order_by(Post.published_at.desc(), Post.id.desc()).limit(limit)
    )
    return list(result.all()), int(total or 0)


async def create_digest_run(
    session: AsyncSession,
    user_id: int,
    status: str,
    *,
    posts_scanned: int = 0,
    ads_filtered: int = 0,
    dups_merged: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: Decimal = Decimal("0"),
) -> DigestRun:
    digest_run = DigestRun(
        user_id=user_id,
        status=status,
        posts_scanned=posts_scanned,
        ads_filtered=ads_filtered,
        dups_merged=dups_merged,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost_usd,
    )
    session.add(digest_run)
    await session.flush()
    return digest_run


async def mark_posts_delivered(
    session: AsyncSession,
    user_id: int,
    post_ids: Sequence[int],
    digest_run_id: int,
) -> int:
    if not post_ids:
        return 0

    statement = (
        insert(DeliveredPost)
        .values(
            [
                {
                    "user_id": user_id,
                    "post_id": post_id,
                    "digest_run_id": digest_run_id,
                }
                for post_id in post_ids
            ]
        )
        .on_conflict_do_nothing(
            index_elements=[DeliveredPost.user_id, DeliveredPost.post_id]
        )
    )
    result = await session.execute(statement)
    return result.rowcount


async def get_user_stats(
    session: AsyncSession,
    user_id: int,
    since: datetime,
) -> dict[str, int | Decimal]:
    result = await session.execute(
        select(
            func.count(DigestRun.id),
            func.coalesce(func.sum(DigestRun.posts_scanned), 0),
            func.coalesce(func.sum(DigestRun.ads_filtered), 0),
            func.coalesce(func.sum(DigestRun.dups_merged), 0),
            func.coalesce(func.sum(DigestRun.prompt_tokens), 0),
            func.coalesce(func.sum(DigestRun.completion_tokens), 0),
            func.coalesce(func.sum(DigestRun.cost_usd), Decimal("0")),
        ).where(DigestRun.user_id == user_id, DigestRun.created_at >= since)
    )
    (
        runs,
        posts_scanned,
        ads_filtered,
        dups_merged,
        prompt_tokens,
        completion_tokens,
        cost_usd,
    ) = result.one()
    return {
        "runs": runs,
        "posts_scanned": posts_scanned,
        "ads_filtered": ads_filtered,
        "dups_merged": dups_merged,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cost_usd": cost_usd,
    }
