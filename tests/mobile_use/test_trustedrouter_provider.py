"""Tests for the TrustedRouter LLM provider."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import SecretStr

from minitap.mobile_use.config import DEFAULT_LLM_CONFIG_FILENAME, LLM, ROOT_DIR, LLMConfig
from minitap.mobile_use.utils.file import load_jsonc


@pytest.fixture
def preset() -> LLMConfig:
    with open(ROOT_DIR / DEFAULT_LLM_CONFIG_FILENAME) as f:
        return LLMConfig.model_validate(load_jsonc(f)["trustedrouter"])


def test_preset_only_uses_trustedrouter(preset):
    nodes = [
        preset.planner,
        preset.orchestrator,
        preset.contextor,
        preset.cortex,
        preset.executor,
        preset.utils.outputter,
        preset.utils.hopper,
    ]
    assert {llm.provider for n in nodes for llm in (n, n.fallback)} == {"trustedrouter"}


@pytest.mark.parametrize("use_fallback", [False, True])
@patch("minitap.mobile_use.services.llm.ChatOpenAI")
@patch("minitap.mobile_use.services.llm.settings")
def test_get_llm_sends_only_the_trustedrouter_key(
    mock_settings, mock_chat_openai, preset, use_fallback
):
    from minitap.mobile_use.services.llm import get_llm

    key = SecretStr("tr-key")
    mock_settings.TRUSTEDROUTER_API_KEY = key
    mock_settings.OPEN_ROUTER_API_KEY = SecretStr("or-key")
    mock_settings.OPENAI_API_KEY = SecretStr("oa-key")
    ctx = SimpleNamespace(llm_config=preset)
    get_llm(ctx=ctx, name="cortex", use_fallback=use_fallback)  # type: ignore[arg-type]

    expected = preset.cortex.fallback if use_fallback else preset.cortex
    mock_chat_openai.assert_called_once_with(
        model=expected.model,
        api_key=key,
        temperature=1,
        base_url="https://api.trustedrouter.com/v1",
        default_headers={"X-Title": "mobile-use"},
    )


@patch("minitap.mobile_use.config.settings")
def test_validate_provider_requires_the_trustedrouter_key(mock_settings):
    llm = LLM(provider="trustedrouter", model="openai/gpt-6-luna")
    mock_settings.TRUSTEDROUTER_API_KEY = None
    with pytest.raises(Exception, match="Planner requires TRUSTEDROUTER_API_KEY"):
        llm.validate_provider("Planner")
    mock_settings.TRUSTEDROUTER_API_KEY = SecretStr("tr-key")
    llm.validate_provider("Planner")
