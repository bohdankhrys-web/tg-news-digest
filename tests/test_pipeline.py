from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from src.config import Settings
from src.processor import pipeline
from src.processor.llm_client import (
    DigestEvent,
    LLMSummary,
    LLMTimeoutError,
)


def _settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def _post(post_id: int, text: str, username: str) -> dict[str, object]:
    return {
        "id": post_id,
        "channel_id": post_id,
        "username": username,
        "text": text,
        "url": f"https://t.me/{username}/{post_id}",
    }


@pytest.mark.asyncio
async def test_pipeline_filters_ads_and_formats_llm_sources(monkeypatch):
    posts = [
        _post(1, "The city opened a new bridge today.", "city_news"),
        _post(2, "#реклама Купуйте зараз!", "shop_news"),
        _post(3, "A new bridge opened in the city.", "local_report"),
    ]
    summary = LLMSummary(
        events=[DigestEvent(summary="A new bridge opened.", source_indices=[0, 1])],
        prompt_tokens=40,
        completion_tokens=12,
        cost_usd=Decimal("0.000100"),
    )
    summarize = AsyncMock(return_value=summary)
    monkeypatch.setattr(pipeline, "summarize_posts", summarize)

    result = await pipeline.process_posts(
        posts,
        settings=_settings(llm_api_key="test-key", llm_model="gpt-4o-mini"),
    )

    assert result.used_fallback is False
    assert result.input_posts == 3
    assert result.filtered_posts == 1
    assert result.included_posts == 2
    assert result.delivered_post_ids == [1, 3]
    assert result.ad_reasons == {"sponsored_marker": 1}
    assert result.prompt_tokens == 40
    assert "(2/2 sources)" in result.digest_texts[0]
    assert "https://t.me/city_news/1" in result.digest_texts[0]
    assert "https://t.me/local_report/3" in result.digest_texts[0]
    summarize.assert_awaited_once()
    assert summarize.await_args.args[0] == [posts[0], posts[2]]


@pytest.mark.asyncio
async def test_missing_api_key_uses_deterministic_fallback(monkeypatch):
    summarize = AsyncMock()
    monkeypatch.setattr(pipeline, "summarize_posts", summarize)
    posts = [_post(5, "The library reopened after renovations.", "town_news")]

    result = await pipeline.process_posts(posts, settings=_settings())

    assert result.used_fallback is True
    assert "The library reopened after renovations." in result.digest_texts[0]
    assert "https://t.me/town_news/5" in result.digest_texts[0]
    assert result.delivered_post_ids == [5]
    summarize.assert_not_awaited()


@pytest.mark.asyncio
async def test_llm_timeout_uses_fallback(monkeypatch):
    summarize = AsyncMock(side_effect=LLMTimeoutError("request timed out"))
    monkeypatch.setattr(pipeline, "summarize_posts", summarize)

    result = await pipeline.process_posts(
        [_post(6, "The museum added weekend hours.", "museum_news")],
        settings=_settings(llm_api_key="test-key", llm_model="gpt-4o"),
    )

    assert result.used_fallback is True
    assert "The museum added weekend hours." in result.digest_texts[0]
    assert result.prompt_tokens == 0


@pytest.mark.asyncio
async def test_empty_input_returns_no_news_without_calling_llm(monkeypatch):
    summarize = AsyncMock()
    monkeypatch.setattr(pipeline, "summarize_posts", summarize)

    result = await pipeline.process_posts([], settings=_settings())

    assert result.digest_texts == ["Нових новин немає."]
    assert result.input_posts == result.filtered_posts == result.included_posts == 0
    assert result.delivered_post_ids == []
    assert result.used_fallback is False
    summarize.assert_not_awaited()
