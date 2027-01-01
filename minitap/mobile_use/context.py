"""
Context variables for global state management.

Uses ContextVar to avoid prop drilling and maintain clean function signatures.
"""

from collections.abc import Callable, Coroutine
from enum import StrEnum
from pathlib import Path
from typing import Literal

from adbutils import AdbClient
from openai import BaseModel
from pydantic import ConfigDict

from minitap.mobile_use.agents.planner.types import Subgoal
from minitap.mobile_use.benchmark.loop_detector import LoopDetector
from minitap.mobile_use.benchmark.text_check import TextCheckConfig
from minitap.mobile_use.clients.ios_client import IosClientWrapper
from minitap.mobile_use.clients.poco_client import PocoClient
from minitap.mobile_use.clients.ui_automator_client import UIAutomatorClient
from minitap.mobile_use.config import AblationConfig, AgentNode, LLMConfig
from minitap.mobile_use.controllers.cloud_device_controller import CloudAndroidController


class AppLaunchResult(BaseModel):
    """Result of initial app launch attempt."""

    locked_app_package: str
    locked_app_initial_launch_success: bool | None
    locked_app_initial_launch_error: str | None


class DevicePlatform(StrEnum):
    """Mobile device platform enumeration."""

    ANDROID = "android"
    IOS = "ios"


class DeviceContext(BaseModel):
    host_platform: Literal["WINDOWS", "LINUX"]
    mobile_platform: DevicePlatform
    device_id: str
    device_width: int
    device_height: int

    def to_str(self):
        return (
            f"Host platform: {self.host_platform}\n"
            f"Mobile platform: {self.mobile_platform.value}\n"
            f"Device ID: {self.device_id}\n"
            f"Device width: {self.device_width}\n"
            f"Device height: {self.device_height}\n"
        )


class ExecutionSetup(BaseModel):
    """Execution setup for a task."""

    traces_path: Path | None = None
    trace_name: str | None = None
    app_lock_status: AppLaunchResult | None = None

    def get_locked_app_package(self) -> str | None:
        """
        Get the locked app package name if app locking is enabled.

        Returns:
            The locked app package name, or None if app locking is not enabled.
        """
        if self.app_lock_status:
            return self.app_lock_status.locked_app_package
        return None


IsReplan = bool


class MobileUseContext(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    trace_id: str
    device: DeviceContext
    llm_config: LLMConfig
    adb_client: AdbClient | None = None
    ui_adb_client: UIAutomatorClient | None = None
    ios_client: IosClientWrapper | None = None
    cloud_android_controller: CloudAndroidController | None = None
    poco_client: PocoClient | None = None
    execution_setup: ExecutionSetup | None = None
    on_agent_thought: Callable[[AgentNode, str], Coroutine] | None = None
    on_plan_changes: Callable[[list[Subgoal], IsReplan], Coroutine] | None = None
    video_recording_enabled: bool = False
    ablation_config: AblationConfig | None = None
    # paper/androidworld-rework: per-task loop detector (only when use_loop_detector is on)
    loop_detector: LoopDetector | None = None
    text_check_config: TextCheckConfig | None = None
    # fix round: goal verifications that sent the task back to the Planner (per task)
    goal_verification_rejections: int = 0
    # P2 F3 (version B only): requirement checklist parsed once from the goal
    p2_goal_checklist: list[str] | None = None
    # P2 F6: fingerprint of the previous Contextor capture (stale-screen re-observe)
    p2_last_ui_hash: str | None = None
    # P2 F7: consecutive identical tool failures (tool, error) -> count
    p2_failure_streak: tuple[str, str, int] | None = None
    # P2 F3: UI text of the recent screens (deterministic evidence for the goal verifier)
    p2_screen_log: list[dict] | None = None
    p2_screen_count: int = 0
    # P2 F1/F3: outputs of read_full_list (deterministic tool evidence for the verifier)
    p2_tool_evidence: list[str] | None = None
    # P2 F5: last sort settings seen on screen (deterministic order fact)
    p2_sort_fact: str | None = None
    # P2 F6: the step-budget checkpoint fires once per task
    p2_budget_checkpoint_done: bool = False
    # P2: Cortex turns so far, and the turn at which the Planner last produced a plan
    p2_cortex_turns: int = 0
    p2_plan_turn: int = -1
    # P2 F3: executed tool calls (tool, target, outcome) for the goal verifier
    p2_action_log: list[str] | None = None
    p2_action_ids: set[str] | None = None
    p2_action_count: int = 0
    # D3: an executed action whose target or text names a delete/remove/trash control, and whether the
    # verifier's one-time gate for named-delete goals has fired
    p2_delete_seen: bool = False
    p2_delete_gate_used: bool = False
    # D4 candidates: one-time presence gate for listed deletes; add-goal delete gate
    p2_delete_presence_used: bool = False
    p2_add_delete_gate_used: bool = False
    # D6: completed inspect_rows runs (the duplicate-delete gate requires one before any delete tap)
    p2_inspect_rows_runs: int = 0
    # D6: shutter taps in a single-photo goal, and whether the one-time refusal was given
    p2_shutter_taps: int = 0
    p2_shutter_refused: bool = False
    # D7a: the completion-question verifier re-check ran (once per run)
    p2_completion_recheck_done: bool = False

    def get_adb_client(self) -> AdbClient:
        if self.adb_client is None:
            raise ValueError("No ADB client in context.")
        return self.adb_client  # type: ignore

    def get_ui_adb_client(self) -> UIAutomatorClient:
        if self.ui_adb_client is None:
            raise ValueError("No UIAutomator client in context.")
        return self.ui_adb_client

    def get_ios_client(self) -> IosClientWrapper:
        """Get the iOS client (IDB for simulators, WDA for physical devices)."""
        if self.ios_client is None:
            raise ValueError("No iOS client in context.")
        return self.ios_client

    def get_ablation_config(self) -> AblationConfig:
        """
        Get the ablation configuration.
        Returns a default config with all features enabled if not set.
        """
        if self.ablation_config is None:
            from minitap.mobile_use.config import get_default_ablation_config

            return get_default_ablation_config()
        return self.ablation_config

    def is_feature_enabled(self, feature: str) -> bool:
        """
        Check if a specific ablation feature is enabled.

        Args:
            feature: One of 'multi_agent', 'sequential_execution', 'post_validation',
                    'deterministic_text', 'vision', 'meta_reasoning', 'scratchpad',
                    'video_recording', 'data_fidelity_prompts'

        Returns:
            True if the feature is enabled, False otherwise.
        """
        config = self.get_ablation_config()
        feature_map = {
            "multi_agent": config.use_multi_agent,
            "sequential_execution": config.use_sequential_execution,
            "post_validation": config.use_post_validation,
            "deterministic_text": config.use_deterministic_text,
            "vision": config.use_vision,
            "meta_reasoning": config.use_meta_reasoning,
            "scratchpad": config.use_scratchpad,
            "video_recording": config.use_video_recording,
            "data_fidelity_prompts": config.use_data_fidelity_prompts,
        }
        if feature not in feature_map:
            raise ValueError(f"Unknown ablation feature: {feature}")
        return feature_map[feature]
