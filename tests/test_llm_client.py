import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.config import Settings
from src.processor.llm_client import (
    LLMConfigurationError,
    LLMResponseError,
    LLMTimeoutError,
    summarize_posts,
)


def _settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def _api_client(content: str, *, prompt_tokens=100, completion_tokens=50):
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(message=SimpleNamespace(content=content)),
        ],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        ),
    )
    create = AsyncMock(return_value=response)
    return (
        SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=create),
            )
        ),
        create,
    )


@pytest.mark.asyncio
async def test_summarize_posts_validates_json_and_accounts_for_usage():
    client, create = _api_client(
        json.dumps(
            {
                "events": [
                    {"summary": "The council approved the plan.", "source_indices": [0]}
                ]
            }
        )
    )

    result = await summarize_posts(
        [{"id": 4, "text": "Council approved a plan.", "url": "https://t.me/news/2"}],
        settings=_settings(llm_api_key="test-key", llm_model="gpt-4o-mini"),
        api_client=client,
    )

    assert result.events[0].summary == "The council approved the plan."
    assert result.events[0].source_indices == [0]
    assert result.prompt_tokens == 100
    assert result.completion_tokens == 50
    assert result.cost_usd == Decimal("0.000045")
    assert "https://t.me/news/2" in create.await_args.kwargs["messages"][1]["content"]
    assert create.await_args.kwargs["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_missing_api_key_raises_configuration_error():
    with pytest.raises(LLMConfigurationError, match="LLM_API_KEY"):
        await summarize_posts(
            [{"text": "A news report"}],
            settings=_settings(llm_model="gpt-4o-mini"),
        )


@pytest.mark.asyncio
async def test_request_timeout_is_reported():
    async def wait_forever(**kwargs):
        await asyncio.sleep(1)

    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=AsyncMock(side_effect=wait_forever)),
        )
    )

    with pytest.raises(LLMTimeoutError, match="timed out"):
        await summarize_posts(
            [{"text": "A news report"}],
            settings=_settings(llm_api_key="test-key", llm_model="gpt-4o"),
            api_client=client,
            timeout_seconds=0.001,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "invalid digest JSON"),
        (
            '{"events":[{"summary":"News","source_indices":[2]}]}',
            "exactly one event",
        ),
    ],
)
async def test_invalid_json_or_incomplete_source_mapping_is_rejected(
    content,
    message,
):
    client, _ = _api_client(content)

    with pytest.raises(LLMResponseError, match=message):
        await summarize_posts(
            [{"text": "A news report"}],
            settings=_settings(llm_api_key="test-key", llm_model="unknown-model"),
            api_client=client,
        )
