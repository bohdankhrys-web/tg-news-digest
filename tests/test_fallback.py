from datetime import UTC, datetime

import pytest

from src.processor.fallback import format_fallback_digest


def test_fallback_groups_posts_by_source_and_preserves_links():
    posts = [
        {
            "text": "First headline\nAdditional detail",
            "url": "https://t.me/zeta/2",
        },
        {
            "text": "Another headline",
            "url": "https://t.me/alpha/1",
            "published_at": datetime(2026, 12, 26, tzinfo=UTC),
        },
        {
            "text": "Second update",
            "url": "https://t.me/zeta/3",
        },
    ]

    digest = format_fallback_digest(posts)

    assert digest.startswith("Резервний дайджест")
    assert digest.index("@alpha") < digest.index("@zeta")
    assert "• First headline" in digest
    assert "Additional detail" not in digest
    for post in posts:
        assert post["url"] in digest
    assert digest == format_fallback_digest(posts)


def test_fallback_truncates_long_headline_but_keeps_source_and_link():
    url = "https://t.me/news_channel/123"
    digest = format_fallback_digest(
        [{"text": "🚨" * 1000, "url": url}],
        max_length=120,
    )

    assert len(digest.encode("utf-16-le")) // 2 <= 120
    assert "@news_channel" in digest
    assert url in digest
    assert "…" in digest


def test_fallback_handles_missing_text_and_empty_posts():
    digest = format_fallback_digest(
        [{"channel_id": 7, "text": "", "url": None}],
    )

    assert "Канал 7" in digest
    assert "Повідомлення без тексту" in digest
    assert format_fallback_digest([]) == "Немає нових новин для дайджесту."


def test_fallback_rejects_impossible_lengths():
    with pytest.raises(ValueError, match="positive"):
        format_fallback_digest([], max_length=0)

    with pytest.raises(ValueError, match="preserve a source link"):
        format_fallback_digest(
            [{"text": "News", "url": "https://t.me/channel/1"}],
            max_length=20,
        )
