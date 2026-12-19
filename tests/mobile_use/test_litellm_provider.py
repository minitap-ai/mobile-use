"""Tests for the LiteLLM LLM provider."""

import os
from unittest.mock import patch

import litellm
import pytest
from pydantic import BaseModel, SecretStr

from minitap.mobile_use.config import LLM


class Plan(BaseModel):
    steps: list[str]


@patch("minitap.mobile_use.services.llm.settings")
def test_get_litellm_llm_direct(mock_settings):
    """Without a proxy the model string goes to LiteLLM as-is, with provider env creds."""
    from minitap.mobile_use.services.llm import get_litellm_llm

    mock_settings.LITELLM_API_BASE = None
    mock_settings.LITELLM_API_KEY = None
    llm = get_litellm_llm("bedrock/anthropic.claude-sonnet", temperature=0.3)

    assert llm.model == "bedrock/anthropic.claude-sonnet"
    assert llm.temperature == 0.3
    assert llm.api_base is None and llm.api_key is None
    assert llm.model_kwargs == {"drop_params": True}


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("gemini-2.5-flash", "litellm_proxy/gemini-2.5-flash"),
        ("litellm_proxy/gpt-4.1-mini", "litellm_proxy/gpt-4.1-mini"),
    ],
)
@patch("minitap.mobile_use.services.llm.settings")
def test_get_litellm_llm_proxy_alias(mock_settings, alias, expected):
    """Behind a proxy an alias like "gemini-2.5-flash" must not be sent in Gemini's format."""
    from minitap.mobile_use.services.llm import get_litellm_llm

    mock_settings.LITELLM_API_BASE = "http://localhost:4000"
    mock_settings.LITELLM_API_KEY = SecretStr("sk-proxy")
    llm = get_litellm_llm(alias)

    assert llm.model == expected
    assert llm.api_base == "http://localhost:4000"
    assert llm.api_key == "sk-proxy"


@pytest.mark.parametrize(
    ("model", "supports_schema", "method"),
    [
        ("openai/gpt-4.1-mini", True, "json_schema"),
        ("groq/llama-3.1-8b-instant", False, "function_calling"),
    ],
)
@patch("minitap.mobile_use.services.llm.settings")
def test_structured_output_method_follows_model(mock_settings, model, supports_schema, method):
    """json_schema only where LiteLLM knows the model supports it; tool calling otherwise."""
    from langchain_litellm import ChatLiteLLM

    from minitap.mobile_use.services.llm import get_litellm_llm

    mock_settings.LITELLM_API_BASE = None
    mock_settings.LITELLM_API_KEY = None
    llm = get_litellm_llm(model)

    with (
        patch.object(litellm, "supports_response_schema", return_value=supports_schema),
        patch.object(ChatLiteLLM, "with_structured_output", return_value="runnable") as parent,
    ):
        assert llm.with_structured_output(Plan) == "runnable"
        assert parent.call_args.kwargs["method"] == method
        # Non-strict like ChatOpenAI: strict mode rejects schemas with optional fields
        assert parent.call_args.kwargs.get("strict") is (False if method == "json_schema" else None)

        # An explicit method or strictness from the caller is kept
        llm.with_structured_output(Plan, strict=True)
        assert parent.call_args.kwargs["strict"] is True
        llm.with_structured_output(Plan, method="json_mode")
        assert parent.call_args.kwargs["method"] == "json_mode"


@patch("minitap.mobile_use.services.llm.settings")
def test_unknown_model_uses_tool_calling(mock_settings):
    """Proxy aliases are unknown to LiteLLM's model map: fall back to tool calling."""
    from langchain_litellm import ChatLiteLLM

    from minitap.mobile_use.services.llm import get_litellm_llm

    mock_settings.LITELLM_API_BASE = "http://localhost:4000"
    mock_settings.LITELLM_API_KEY = None
    llm = get_litellm_llm("my-alias")

    with (
        patch.object(litellm, "supports_response_schema", side_effect=Exception("not mapped")),
        patch.object(ChatLiteLLM, "with_structured_output") as parent,
    ):
        llm.with_structured_output(Plan)
    assert parent.call_args.kwargs["method"] == "function_calling"


@patch("minitap.mobile_use.services.llm.get_litellm_llm")
def test_get_llm_dispatches_litellm(mock_get_litellm_llm):
    from minitap.mobile_use.services.llm import get_llm

    class Ctx:
        class llm_config:
            @staticmethod
            def get_agent(name):
                return LLM(provider="litellm", model="mistral/mistral-large-latest")

    get_llm(ctx=Ctx(), name="planner", temperature=0.5)  # type: ignore[arg-type]
    mock_get_litellm_llm.assert_called_once_with("mistral/mistral-large-latest", 0.5)


@patch("minitap.mobile_use.config.settings")
def test_validate_rejects_unroutable_model_without_proxy(mock_settings):
    mock_settings.LITELLM_API_BASE = None
    LLM(provider="litellm", model="bedrock/anthropic.claude-sonnet").validate_provider("Planner")

    with pytest.raises(Exception, match="Planner: LiteLLM cannot tell which provider serves"):
        LLM(provider="litellm", model="my-company-model").validate_provider("Planner")


@patch("minitap.mobile_use.config.settings")
def test_validate_accepts_any_alias_behind_proxy(mock_settings):
    mock_settings.LITELLM_API_BASE = "http://localhost:4000"
    LLM(provider="litellm", model="my-company-model").validate_provider("Planner")


@pytest.mark.integration
@patch("minitap.mobile_use.services.llm.settings")
def test_litellm_structured_invoke(mock_settings):
    from minitap.mobile_use.services.llm import get_litellm_llm

    model = os.environ.get("LITELLM_TEST_MODEL")
    if not model:
        pytest.skip("LITELLM_TEST_MODEL not set, skipping integration test")

    mock_settings.LITELLM_API_BASE = os.environ.get("LITELLM_API_BASE")
    key = os.environ.get("LITELLM_API_KEY")
    mock_settings.LITELLM_API_KEY = SecretStr(key) if key else None
    plan = (
        get_litellm_llm(model)
        .with_structured_output(Plan)
        .invoke("List two steps to open the Settings app on Android.")
    )
    assert isinstance(plan, Plan) and plan.steps
