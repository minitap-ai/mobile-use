from pathlib import Path

from jinja2 import Template
from langchain_core.messages import HumanMessage, SystemMessage

from minitap.mobile_use.agents.planner.types import PlannerOutput, Subgoal, SubgoalStatus
from minitap.mobile_use.agents.planner.utils import generate_id, one_of_them_is_failure
from minitap.mobile_use.context import MobileUseContext
from minitap.mobile_use.controllers.platform_specific_commands_controller import (
    get_current_foreground_package_async,
)
from minitap.mobile_use.graph.state import State
from minitap.mobile_use.services.llm import get_llm, invoke_llm_with_timeout_message, with_fallback
from minitap.mobile_use.tools.index import (
    EXECUTOR_WRAPPERS_TOOLS,
    VIDEO_RECORDING_WRAPPERS,
    format_tools_list,
)
from minitap.mobile_use.robustness import p2_flags
from minitap.mobile_use.robustness.map_route import map_route_flag
from minitap.mobile_use.robustness.checklist import ensure_goal_checklist
from minitap.mobile_use.robustness.order import insert_order_subgoal
from minitap.mobile_use.robustness.planning import keep_completed_subgoals, p2_human_vars
from minitap.mobile_use.tools.p2_tools import p2_tool_wrappers
from minitap.mobile_use.utils.decorators import wrap_with_callbacks
from minitap.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)


class PlannerNode:
    def __init__(self, ctx: MobileUseContext):
        self.ctx = ctx

    @wrap_with_callbacks(
        before=lambda: logger.info("Starting Planner Agent..."),
        on_success=lambda _: logger.success("Planner Agent"),
        on_failure=lambda _: logger.error("Planner Agent"),
    )
    async def __call__(self, state: State):
        needs_replan = one_of_them_is_failure(state.subgoal_plan)
        await ensure_goal_checklist(self.ctx, state.initial_goal)  # P2 F3; no-op in version A

        current_locked_app_package = (
            self.ctx.execution_setup.get_locked_app_package() if self.ctx.execution_setup else None
        )
        current_foreground_app = await get_current_foreground_package_async(self.ctx)

        executor_wrappers = list(EXECUTOR_WRAPPERS_TOOLS)
        if self.ctx.video_recording_enabled:
            executor_wrappers.extend(VIDEO_RECORDING_WRAPPERS)
        executor_wrappers.extend(p2_tool_wrappers(self.ctx.get_ablation_config()))  # P2 only

        system_message = Template(
            Path(__file__).parent.joinpath("planner.md").read_text(encoding="utf-8")
        ).render(
            platform=self.ctx.device.mobile_platform.value,
            executor_tools_list=format_tools_list(ctx=self.ctx, wrappers=executor_wrappers),
            locked_app_package=current_locked_app_package,
            current_foreground_app=current_foreground_app,
            video_recording_enabled=self.ctx.video_recording_enabled,
            **p2_flags(self.ctx.get_ablation_config()),
            p2_map_route=map_route_flag(self.ctx.get_ablation_config(), state.initial_goal),
        )
        human_message = Template(
            Path(__file__).parent.joinpath("human.md").read_text(encoding="utf-8")
        ).render(
            action="replan" if needs_replan else "plan",
            initial_goal=state.initial_goal,
            previous_plan="\n".join(str(s) for s in state.subgoal_plan),
            agent_thoughts="\n".join(state.agents_thoughts),
            **p2_human_vars(self.ctx, state),
        )
        messages = [
            SystemMessage(content=system_message),
            HumanMessage(content=human_message),
        ]

        llm = get_llm(ctx=self.ctx, name="planner").with_structured_output(PlannerOutput)
        llm_fallback = get_llm(
            ctx=self.ctx, name="planner", use_fallback=True
        ).with_structured_output(PlannerOutput)
        response: PlannerOutput = await with_fallback(
            main_call=lambda: invoke_llm_with_timeout_message(
                llm.ainvoke(messages),
            ),
            fallback_call=lambda: invoke_llm_with_timeout_message(
                llm_fallback.ainvoke(messages),
            ),
        )  # type: ignore
        subgoals_plan = [
            Subgoal(
                id=generate_id(),
                description=subgoal.description,
                status=SubgoalStatus.NOT_STARTED,
                completion_reason=None,
            )
            for subgoal in response.subgoals
        ]
        if not needs_replan and self.ctx.get_ablation_config().p2_disambiguation:
            subgoals_plan = insert_order_subgoal(  # P2 F5: survives the Planner's paraphrasing
                state.initial_goal,
                subgoals_plan,
                lambda d: Subgoal(
                    id=generate_id(),
                    description=d,
                    status=SubgoalStatus.NOT_STARTED,
                    completion_reason=None,
                ),
            )
        self.ctx.p2_plan_turn = self.ctx.p2_cortex_turns  # P2 replan guard
        if needs_replan and self.ctx.get_ablation_config().p2_no_redo:
            subgoals_plan = keep_completed_subgoals(state.subgoal_plan, subgoals_plan)  # P2 F6
        logger.info("📜 Generated plan:")
        logger.info("\n".join(str(s) for s in subgoals_plan))

        if self.ctx.on_plan_changes:
            await self.ctx.on_plan_changes(subgoals_plan, needs_replan)

        return await state.asanitize_update(
            ctx=self.ctx,
            update={
                "subgoal_plan": subgoals_plan,
            },
            agent="planner",
        )
