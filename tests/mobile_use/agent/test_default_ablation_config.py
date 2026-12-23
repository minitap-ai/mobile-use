from pathlib import Path

import pytest

from minitap.mobile_use.config import (
    ABLATION_CONFIG_PATH_ENV,
    AblationConfig,
    get_default_ablation_config,
    load_ablation_config_file,
    parse_ablation_config,
    without_adb_features,
)
from minitap.mobile_use.tools.p2_tools import p2_tool_wrappers

REPO = Path(__file__).resolve().parents[3]
OFF_BY_DEFAULT = {"p2_step_screenshots", "legacy_v1_android_bugs"}
IMPROVEMENTS = {
    name for name in AblationConfig.model_fields if name.startswith("p2_")
} - OFF_BY_DEFAULT | {"use_loop_detector", "use_text_match_check", "use_goal_verification"}


def test_normal_use_turns_every_improvement_on(monkeypatch):
    monkeypatch.delenv(ABLATION_CONFIG_PATH_ENV, raising=False)
    config = parse_ablation_config()
    assert {name for name, on in config.model_dump().items() if not on} == OFF_BY_DEFAULT
    assert config == get_default_ablation_config()


def test_devices_without_adb_are_not_offered_adb_tools():
    tools = p2_tool_wrappers(without_adb_features(get_default_ablation_config()))
    assert len(tools) == 1  # calculate, the only one that does not read the device
    assert len(p2_tool_wrappers(get_default_ablation_config())) == 4


@pytest.mark.parametrize(
    "path", sorted((REPO / "ablation-configs").glob("*.jsonc")), ids=lambda p: p.stem
)
def test_study_configs_pin_the_improvements_off(path):
    config = load_ablation_config_file(path)
    assert IMPROVEMENTS <= config.model_fields_set
    assert not any(getattr(config, name) for name in IMPROVEMENTS)
