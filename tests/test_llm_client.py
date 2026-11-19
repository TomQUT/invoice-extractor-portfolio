"""DeepSeekClient request building and response handling, with a mocked OpenAI client."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import openai
import pytest

from invoice_extractor.errors import LLMError
from invoice_extractor.llm_client import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MAX_TOKENS_WITH_THINKING,
    DEFAULT_MODEL,
    DeepSeekClient,
    LLMSettings,
    build_system_prompt,
    parse_json_answer,
)
from invoice_extractor.profiles import get_profile

PROFILE = get_profile("distributors")


def fake_response(content: str, finish_reason: str = "stop") -> Any:
    message = SimpleNamespace(content=content)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish_reason)])


class FakeCompletions:
    """Records each request and replays queued responses (or raises queued errors)."""

    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> Any:
        self.requests.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_client(
    outcomes: list[Any], thinking: bool = False
) -> tuple[DeepSeekClient, FakeCompletions]:
    completions = FakeCompletions(outcomes)
    openai_client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    settings = LLMSettings(api_key="test", thinking=thinking, max_tokens=1234)
    return DeepSeekClient(settings, openai_client=openai_client), completions


class FakeAPIError(openai.OpenAIError):
    """Stands in for an API error without depending on the SDK's HTTP internals."""


def bad_request(message: str) -> FakeAPIError:
    return FakeAPIError(message)


def test_request_defaults(distributors_answer: dict[str, Any]) -> None:
    client, completions = make_client([fake_response(json.dumps(distributors_answer))])
    raw = client.extract("invoice text", PROFILE)

    request = completions.requests[0]
    assert request["model"] == DEFAULT_MODEL
    assert request["temperature"] == 0
    assert request["max_tokens"] == 1234
    assert request["response_format"] == {"type": "json_object"}
    assert request["extra_body"] == {"thinking": {"type": "disabled"}}
    assert request["messages"][1]["content"].endswith("invoice text")
    assert raw.invoice_number == "9900123"


def test_thinking_flag_enables_thinking() -> None:
    client, completions = make_client([fake_response('{"lines": []}')], thinking=True)
    client.extract("text", PROFILE)
    request = completions.requests[0]
    assert request["extra_body"] == {"thinking": {"type": "enabled"}}
    assert "temperature" not in request


def test_system_prompt_has_rules_profile_instructions_and_schema() -> None:
    prompt = build_system_prompt(PROFILE)
    assert "NEVER calculate" in prompt
    assert "Document No" in prompt
    assert '"line_total_inc_gst"' in prompt
    assert "JSON" in prompt  # DeepSeek JSON mode requires the word "json" in the prompt


def test_truncated_answer_raises_clear_error() -> None:
    client, _ = make_client([fake_response('{"lines": [', finish_reason="length")])
    with pytest.raises(LLMError, match="cut off.*DEEPSEEK_MAX_TOKENS"):
        client.extract("text", PROFILE)


def test_retries_once_without_response_format() -> None:
    rejection = bad_request("response_format type json_object is not supported")
    client, completions = make_client([rejection, fake_response('{"lines": []}')])
    client.extract("text", PROFILE)
    assert len(completions.requests) == 2
    assert "response_format" in completions.requests[0]
    assert "response_format" not in completions.requests[1]


def test_other_api_errors_are_not_retried() -> None:
    client, completions = make_client([bad_request("invalid api key")])
    with pytest.raises(LLMError, match="request failed"):
        client.extract("text", PROFILE)
    assert len(completions.requests) == 1


def test_blank_answer_raises() -> None:
    client, _ = make_client([fake_response("   ")])
    with pytest.raises(LLMError, match="empty"):
        client.extract("text", PROFILE)


def test_parse_json_strips_code_fence() -> None:
    assert parse_json_answer('```json\n{"lines": []}\n```') == {"lines": []}


def test_parse_json_rejects_garbage() -> None:
    with pytest.raises(LLMError):
        parse_json_answer("not json")


def test_answer_without_lines_raises() -> None:
    client, _ = make_client([fake_response('{"invoice_number": "1"}')])
    with pytest.raises(LLMError, match="lines"):
        client.extract("text", PROFILE)


def test_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MAX_TOKENS", raising=False)
    assert LLMSettings.from_environment().max_tokens == DEFAULT_MAX_TOKENS
    assert (
        LLMSettings.from_environment(thinking=True).max_tokens == DEFAULT_MAX_TOKENS_WITH_THINKING
    )

    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-pro")
    monkeypatch.setenv("DEEPSEEK_MAX_TOKENS", "999")
    settings = LLMSettings.from_environment()
    assert settings.model == "deepseek-v4-pro"
    assert settings.max_tokens == 999


def test_missing_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(LLMError, match="DEEPSEEK_API_KEY"):
        LLMSettings.from_environment()
