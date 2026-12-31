"""What the Cortex is told about the device: the full, compact input in normal use, and the
January 2026 input in benchmark runs (audit A9, benchmarks/README.md)."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from minitap.mobile_use.agents.cortex import cortex as cx
from minitap.mobile_use.config import AblationConfig
from minitap.mobile_use.graph.state import State

HIERARCHY = [{"text": "Wi-Fi", "content-desc": "", "clickable": "true", "checked": "false"}]
DEVICE = "Here are my device info:\nandroid device\n"
DATE = "Device date: Fri Dec 25\n"
FOCUSED_APP = "Focused app info: com.android.settings\n"


@pytest.fixture
def cortex_input(monkeypatch):
    """Run one Cortex turn and return the human messages sent to the LLM."""
    llm = MagicMock()
    structured = llm.with_structured_output.return_value
    structured.ainvoke = AsyncMock(
        return_value=cx.CortexOutput(
            decisions=None,
            decisions_reason="nothing to do",
            goals_completion_reason=None,
            complete_subgoals_by_ids=[],
        )
    )
    monkeypatch.setattr(cx, "get_llm", lambda **kw: llm)
    monkeypatch.setattr(cx, "format_tools_list", lambda **kw: "tools")

    ctx = MagicMock()
    ctx.loop_detector = None
    ctx.get_ablation_config.return_value = AblationConfig(use_vision=False)
    ctx.device.mobile_platform.value = "android"
    ctx.device.to_str.return_value = "android device\n"
    ctx.on_plan_changes = None
    ctx.on_agent_thought = None
    ctx.execution_setup = None
    ctx.video_recording_enabled = False

    def run(*, benchmark: bool, date: str | None, focused_app: str | None) -> list[str]:
        monkeypatch.setattr(cx, "get_runtime", lambda: MagicMock() if benchmark else None)
        state = State(
            messages=[],
            initial_goal="turn on wifi",
            latest_ui_hierarchy=HIERARCHY,
            latest_screenshot=None,
            focused_app_info=focused_app,
            device_date=date,
            structured_decisions=None,
            complete_subgoals_by_ids=[],
            executor_messages=[],
            cortex_last_thought=None,
            agents_thoughts=[],
            subgoal_plan=[],
        )
        asyncio.run(cx.CortexNode(ctx)(state))
        messages = structured.ainvoke.await_args.args[0]
        return [str(m.content) for m in messages if isinstance(m, cx.HumanMessage)]

    return run


@pytest.mark.parametrize(
    ("date", "focused_app", "expected"),
    [
        ("Fri Dec 25", "com.android.settings", DEVICE + DATE + FOCUSED_APP),
        ("Fri Dec 25", None, DEVICE + DATE),
        (None, "com.android.settings", DEVICE + FOCUSED_APP),
        (None, None, DEVICE),
    ],
)
def test_normal_use_sends_every_known_device_detail(cortex_input, date, focused_app, expected):
    device, hierarchy = cortex_input(benchmark=False, date=date, focused_app=focused_app)
    assert device == expected
    assert hierarchy == (
        "Here is the UI hierarchy (omitted attributes are false or empty):\n"
        '[{"text":"Wi-Fi","clickable":"true"}]'
    )


@pytest.mark.parametrize(
    ("date", "focused_app", "expected"),
    [
        ("Fri Dec 25", "com.android.settings", DEVICE + DATE),
        ("Fri Dec 25", None, DEVICE + DATE),
        (None, "com.android.settings", FOCUSED_APP),
        (None, None, ""),
    ],
)
def test_benchmark_runs_keep_the_january_input(cortex_input, date, focused_app, expected):
    device, hierarchy = cortex_input(benchmark=True, date=date, focused_app=focused_app)
    assert device == expected
    assert hierarchy == "Here is the UI hierarchy:\n" + json.dumps(
        HIERARCHY, indent=2, ensure_ascii=False
    )
