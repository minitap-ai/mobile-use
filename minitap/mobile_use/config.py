import json
import os
from pathlib import Path
from typing import Annotated, Any, Literal

import google.auth
from dotenv import load_dotenv
from google.auth.exceptions import DefaultCredentialsError
from pydantic import AliasChoices, BaseModel, Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings

from minitap.mobile_use.utils.file import load_jsonc
from minitap.mobile_use.utils.logger import get_logger

### Environment Variables

load_dotenv(verbose=True)
logger = get_logger(__name__)


class Settings(BaseSettings):
    OPENAI_API_KEY: SecretStr | None = None
    GOOGLE_API_KEY: SecretStr | None = None
    XAI_API_KEY: SecretStr | None = None
    # Both spellings are accepted. The benchmark runner (minitap.mobile_use.benchmark)
    # explicitly re-reads OPENROUTER_API_KEY from the process environment so that a key
    # found in a local .env file can never silently replace the benchmark key.
    OPEN_ROUTER_API_KEY: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("OPEN_ROUTER_API_KEY", "OPENROUTER_API_KEY"),
    )
    ANTHROPIC_API_KEY: SecretStr | None = None
    AZURE_API_KEY: SecretStr | None = None
    MINIMAX_API_KEY: SecretStr | None = None
    REQUESTY_API_KEY: SecretStr | None = None
    MINITAP_API_KEY: SecretStr | None = None

    OPENAI_BASE_URL: str | None = None
    AZURE_BASE_URL: str | None = None
    REQUESTY_BASE_URL: str = "https://router.requesty.ai/v1"
    MINITAP_API_BASE_URL: str = "https://platform.minitap.ai/api/v1"

    ADB_HOST: str | None = None
    ADB_PORT: int | None = None

    MOBILE_USE_TELEMETRY_ENABLED: bool | None = None

    PROJECT_NAME: str | None = None

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()


def prepare_output_files() -> tuple[str | None, str | None]:
    events_output_path = os.getenv("EVENTS_OUTPUT_PATH") or None
    results_output_path = os.getenv("RESULTS_OUTPUT_PATH") or None

    def validate_and_prepare_file(file_path: str) -> str | None:
        if not file_path:
            return None

        path_obj = Path(file_path)

        if path_obj.exists() and path_obj.is_dir():
            logger.error(f"Error: Path '{file_path}' points to an existing directory, not a file.")
            return None

        if not path_obj.suffix or file_path.endswith(("/", "\\")):
            logger.error(f"Error: Path '{file_path}' appears to be a directory path, not a file.")
            return None

        try:
            path_obj.parent.mkdir(parents=True, exist_ok=True)
            path_obj.touch(exist_ok=True)
            return file_path
        except OSError as e:
            logger.error(f"Error creating file '{file_path}': {e}")
            return None

    validated_events_path = (
        validate_and_prepare_file(events_output_path) if events_output_path else None
    )
    validated_results_path = (
        validate_and_prepare_file(results_output_path) if results_output_path else None
    )

    return validated_events_path, validated_results_path


def record_events(output_path: Path | None, events: list[str] | BaseModel | Any):
    if not output_path:
        return

    if isinstance(events, str):
        events_content = events
    elif isinstance(events, BaseModel):
        events_content = events.model_dump_json(indent=2)
    else:
        events_content = json.dumps(events, indent=2)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(events_content)


### LLM Configuration

LLMProvider = Literal[
    "openai",
    "google",
    "openrouter",
    "xai",
    "vertexai",
    "minitap",
    "anthropic",
    "azure",
    "minimax",
    "requesty",
]
LLMUtilsNode = Literal["outputter", "hopper", "video_analyzer"]
LLMUtilsNodeWithFallback = LLMUtilsNode
AgentNode = Literal[
    "planner",
    "orchestrator",
    "contextor",
    "cortex",
    "executor",
    "monolithic",
    "monolithic_contextor",
]
AgentNodeWithFallback = AgentNode

ROOT_DIR = Path(__file__).parent.parent.parent
DEFAULT_LLM_CONFIG_FILENAME = "llm-config.defaults.jsonc"
OVERRIDE_LLM_CONFIG_FILENAME = "llm-config.override.jsonc"


def validate_vertex_ai_credentials():
    try:
        _, project = google.auth.default()
        if not project:
            raise Exception("VertexAI requires a Google Cloud project to be set.")
    except DefaultCredentialsError as e:
        raise Exception(
            f"VertexAI requires valid Google Application Default Credentials (ADC): {e}"
        )


class LLM(BaseModel):
    provider: LLMProvider
    model: str
    # Optional OpenRouter provider-routing preferences, sent as the `provider` request field
    # (see https://openrouter.ai/docs/features/provider-routing). Only used when
    # provider == "openrouter". Merged on top of the benchmark-wide defaults.
    openrouter_provider: dict[str, Any] | None = None

    def validate_provider(self, name: str):
        match self.provider:
            case "azure":
                if not settings.AZURE_BASE_URL:
                    raise Exception(f"{name} requires AZURE_BASE_URL in .env")
            case "openai":
                if not settings.OPENAI_API_KEY:
                    raise Exception(f"{name} requires OPENAI_API_KEY in .env")
            case "google":
                if not settings.GOOGLE_API_KEY:
                    raise Exception(f"{name} requires GOOGLE_API_KEY in .env")
            case "vertexai":
                validate_vertex_ai_credentials()
            case "openrouter":
                if not settings.OPEN_ROUTER_API_KEY:
                    raise Exception(f"{name} requires OPEN_ROUTER_API_KEY in .env")
            case "xai":
                if not settings.XAI_API_KEY:
                    raise Exception(f"{name} requires XAI_API_KEY in .env")
            case "minitap":
                if not settings.MINITAP_API_KEY:
                    raise Exception(f"{name} requires MINITAP_API_KEY in .env")
            case "anthropic":
                if not settings.ANTHROPIC_API_KEY:
                    raise Exception(f"{name} requires ANTHROPIC_API_KEY in .env")
            case "minimax":
                if not settings.MINIMAX_API_KEY:
                    raise Exception(f"{name} requires MINIMAX_API_KEY in .env")
            case "requesty":
                if not settings.REQUESTY_API_KEY:
                    raise Exception(f"{name} requires REQUESTY_API_KEY in .env")

    def __str__(self):
        return f"{self.provider}/{self.model}"


class LLMWithFallback(LLM):
    fallback: LLM

    def __str__(self):
        return f"{self.provider}/{self.model} (fallback: {self.fallback})"


class LLMConfigUtils(BaseModel):
    outputter: LLMWithFallback
    hopper: LLMWithFallback
    video_analyzer: LLMWithFallback | None = None


class LLMConfig(BaseModel):
    planner: LLMWithFallback
    orchestrator: LLMWithFallback
    contextor: LLMWithFallback
    cortex: LLMWithFallback
    executor: LLMWithFallback
    utils: LLMConfigUtils

    def validate_providers(self):
        self.planner.validate_provider("Planner")
        self.orchestrator.validate_provider("Orchestrator")
        self.contextor.validate_provider("Contextor")
        self.cortex.validate_provider("Cortex")
        self.executor.validate_provider("Executor")
        self.utils.outputter.validate_provider("Outputter")
        self.utils.hopper.validate_provider("Hopper")
        if self.utils.video_analyzer:
            self.utils.video_analyzer.validate_provider("VideoAnalyzer")

    def __str__(self):
        return f"""
📃 Planner: {self.planner}
🎯 Orchestrator: {self.orchestrator}
🔍 Contextor: {self.contextor}
🧠 Cortex: {self.cortex}
🛠️ Executor: {self.executor}
🧩 Utils:
    🔽 Hopper: {self.utils.hopper}
    📝 Outputter: {self.utils.outputter}
    🎬 Video Analyzer: {self.utils.video_analyzer or "Not configured"}
"""

    def get_agent(self, item: AgentNode) -> LLMWithFallback:
        return getattr(self, item)

    def get_utils(self, item: LLMUtilsNode) -> LLMWithFallback:
        value = getattr(self.utils, item)
        if value is None:
            raise ValueError(
                f"Utils '{item}' is not configured. "
                f"Please add it to your LLM config or enable it via AgentConfigBuilder."
            )
        return value


def get_default_llm_config() -> LLMConfig:
    try:
        if not os.path.exists(ROOT_DIR / DEFAULT_LLM_CONFIG_FILENAME):
            raise Exception("Default llm config not found")
        with open(ROOT_DIR / DEFAULT_LLM_CONFIG_FILENAME) as f:
            default_config_dict = load_jsonc(f)
        return LLMConfig.model_validate(default_config_dict["default"])
    except Exception as e:
        logger.error(f"Failed to load default llm config: {e}. Falling back to hardcoded config")
        return LLMConfig(
            planner=LLMWithFallback(
                provider="openai",
                model="gpt-5-nano",
                fallback=LLM(provider="openai", model="gpt-5-mini"),
            ),
            orchestrator=LLMWithFallback(
                provider="openai",
                model="gpt-5-nano",
                fallback=LLM(provider="openai", model="gpt-5-mini"),
            ),
            contextor=LLMWithFallback(
                provider="openai",
                model="gpt-5-nano",
                fallback=LLM(provider="openai", model="gpt-5-mini"),
            ),
            cortex=LLMWithFallback(
                provider="openai",
                model="gpt-5",
                fallback=LLM(provider="openai", model="o4-mini"),
            ),
            executor=LLMWithFallback(
                provider="openai",
                model="gpt-5-nano",
                fallback=LLM(provider="openai", model="gpt-5-mini"),
            ),
            utils=LLMConfigUtils(
                outputter=LLMWithFallback(
                    provider="openai",
                    model="gpt-5-nano",
                    fallback=LLM(provider="openai", model="gpt-5-mini"),
                ),
                hopper=LLMWithFallback(
                    provider="openai",
                    model="gpt-5-nano",
                    fallback=LLM(provider="openai", model="gpt-5-mini"),
                ),
            ),
        )


def get_default_minitap_llm_config(validate: bool = True) -> LLMConfig | None:
    """
    Returns a default LLM config using the Minitap provider.
    Only returns a config if MINITAP_API_KEY is available.

    Returns:
        LLMConfig with minitap provider if API key is available, None otherwise
    """
    if validate and not settings.MINITAP_API_KEY:
        return None

    return LLMConfig(
        planner=LLMWithFallback(
            provider="minitap",
            model="meta-llama/llama-4-scout",
            fallback=LLM(provider="minitap", model="meta-llama/llama-4-maverick"),
        ),
        orchestrator=LLMWithFallback(
            provider="minitap",
            model="openai/gpt-oss-120b",
            fallback=LLM(provider="minitap", model="meta-llama/llama-4-maverick"),
        ),
        contextor=LLMWithFallback(
            provider="minitap",
            model="meta-llama/llama-3.1-8b-instruct",
            fallback=LLM(provider="minitap", model="meta-llama/llama-3.3-70b-instruct"),
        ),
        cortex=LLMWithFallback(
            provider="minitap",
            model="google/gemini-3-pro-preview",
            fallback=LLM(provider="minitap", model="openai/gpt-5"),
        ),
        executor=LLMWithFallback(
            provider="minitap",
            model="meta-llama/llama-3.3-70b-instruct",
            fallback=LLM(provider="minitap", model="openai/gpt-5-mini"),
        ),
        utils=LLMConfigUtils(
            outputter=LLMWithFallback(
                provider="minitap",
                model="openai/gpt-5-nano",
                fallback=LLM(provider="minitap", model="openai/gpt-5-mini"),
            ),
            hopper=LLMWithFallback(
                provider="minitap",
                model="openai/gpt-5-nano",
                fallback=LLM(provider="minitap", model="openai/gpt-5-mini"),
            ),
        ),
    )


def deep_merge_llm_config(default: LLMConfig, override: dict) -> LLMConfig:
    def _deep_merge_dict(base: dict, extra: dict, path: str = ""):
        for key, value in extra.items():
            current_path = f"{path}.{key}" if path else key

            if key not in base:
                logger.warning(
                    f"Unsupported config key '{current_path}' found in override config. "
                    f"Ignoring this key."
                )
                continue

            if isinstance(value, dict) and isinstance(base[key], dict):
                _deep_merge_dict(base[key], value, current_path)
            else:
                base[key] = value

    merged_dict = default.model_dump()
    _deep_merge_dict(merged_dict, override)
    return LLMConfig.model_validate(merged_dict)


def parse_llm_config() -> LLMConfig:
    if not os.path.exists(ROOT_DIR / DEFAULT_LLM_CONFIG_FILENAME):
        return get_default_llm_config()

    override_config_dict = {}
    if os.path.exists(ROOT_DIR / OVERRIDE_LLM_CONFIG_FILENAME):
        logger.info("Loading custom llm config...")
        with open(ROOT_DIR / OVERRIDE_LLM_CONFIG_FILENAME) as f:
            override_config_dict = load_jsonc(f)
    else:
        logger.warning("Custom llm config not found, loading default config")

    try:
        default_config = get_default_llm_config()
        return deep_merge_llm_config(default_config, override_config_dict)

    except ValidationError as e:
        logger.error(f"Invalid llm config: {e}. Falling back to default config")
        return get_default_llm_config()


def initialize_llm_config() -> LLMConfig:
    llm_config = parse_llm_config()
    llm_config.validate_providers()
    logger.success("LLM config initialized")
    return llm_config


### Output config


class OutputConfig(BaseModel):
    structured_output: Annotated[
        type[BaseModel] | dict | None,
        Field(
            default=None,
            description=(
                "Optional structured schema (as a BaseModel or dict) to shape the output. "
                "If provided, it takes precedence over 'output_description'."
            ),
        ),
    ]
    output_description: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Optional natural language description of the expected output format. "
                "Used only if 'structured_output' is not provided. "
                "Example: 'Output a JSON with 3 keys: color, price, websiteUrl'."
            ),
        ),
    ]

    def __str__(self):
        s_builder = ""
        if self.structured_output:
            s_builder += f"Structured Output: {self.structured_output}\n"
        if self.output_description:
            s_builder += f"Output Description: {self.output_description}\n"
        if self.output_description and self.structured_output:
            s_builder += (
                "Both 'structured_output' and 'output_description' are provided. "
                "'structured_output' will take precedence.\n"
            )
        return s_builder

    @model_validator(mode="after")
    def warn_if_both_outputs_provided(self):
        if self.structured_output and self.output_description:
            import warnings

            warnings.warn(
                "Both 'structured_output' and 'output_description' are provided. "
                "'structured_output' will take precedence.",
                stacklevel=2,
            )
        return self

    def needs_structured_format(self):
        return self.structured_output or self.output_description


### Ablation Configuration

DEFAULT_ABLATION_CONFIG_FILENAME = "ablation-config.defaults.jsonc"
OVERRIDE_ABLATION_CONFIG_FILENAME = "ablation-config.override.jsonc"


class AblationConfig(BaseModel):
    """
    Configuration for ablation study feature toggles.

    Each feature can be independently enabled/disabled to measure its contribution
    to the overall system performance. When all features are enabled, this represents
    the full mobile-use system.
    """

    # Unknown keys are rejected: a typo in a flag name must fail loudly, never silently
    # fall back to the default value of the flag.
    model_config = {"extra": "forbid"}

    # Architecture features
    use_multi_agent: bool = Field(
        default=True,
        description="Use multi-agent graph (6 agents) vs single monolithic agent",
    )
    use_sequential_execution: bool = Field(
        default=True,
        description="Execute tools sequentially with abort-on-failure vs parallel execution",
    )

    # Input/Output features
    use_post_validation: bool = Field(
        default=True,
        description="Validate text input results after execution",
    )
    use_deterministic_text: bool = Field(
        default=True,
        description="Use deterministic state machine for text input vs simple input",
    )

    # Vision and reasoning features
    use_vision: bool = Field(
        default=True,
        description="Include screenshots in Cortex agent prompts",
    )
    use_meta_reasoning: bool = Field(
        default=True,
        description="Enable agent_thoughts injection and meta-reasoning prompts",
    )

    # Memory and context features
    use_scratchpad: bool = Field(
        default=True,
        description="Enable save_note/read_note/list_notes tools for persistent memory",
    )
    use_video_recording: bool = Field(
        default=True,
        description="Enable video recording for debugging and analysis",
    )

    # Prompt features
    use_data_fidelity_prompts: bool = Field(
        default=True,
        description="Include data fidelity instructions in Cortex prompts (section 5)",
    )

    # Features added on paper/androidworld-rework (not part of the January 2026 system).
    # Off in this class so a partial config file keeps the paper-era behaviour;
    # get_default_ablation_config() turns them on for normal use.
    use_loop_detector: bool = Field(
        default=False,
        description=(
            "Deterministic loop detector: hashes (UI state, executed action) pairs and, "
            "on repetition / no-progress / oscillation, injects an explicit warning into "
            "the Cortex context and can force a replan. Also a stall detector: after "
            "`loop_detector.stall_rounds` (4) consecutive Cortex turns without a device "
            "action (Orchestrator rounds without the Executor), it forces a replan. "
            "Multi-agent graph only."
        ),
    )
    use_text_match_check: bool = Field(
        default=False,
        description=(
            "After focus_and_input_text, deterministically compare the read-back field "
            "value with the intended text and return MATCH/MISMATCH to the Cortex."
        ),
    )

    use_goal_verification: bool = Field(
        default=False,
        description=(
            "Before the task ends, a verifier (Cortex model, fresh screen) checks every "
            "requirement of the goal; unmet requirements go back to the Planner (max 2 per "
            "task). Fix round, failure class M1. Multi-agent graph only."
        ),
    )

    # P2 robustness fixes (version B). Off in this class so every version-A config
    # (full.jsonc ...) stays unchanged; get_default_ablation_config() turns them on for normal use.
    p2_coverage: bool = Field(
        default=False,
        description=(
            "P2 F1: `read_full_list` tool (deterministic scroll-to-end reader), rules to read "
            "lists/sources to their end and check filters, full read for the goal verifier."
        ),
    )
    p2_tally: bool = Field(
        default=False,
        description=(
            "P2 F2: calendar context derived from the device date, `calculate` tool, written "
            "tally before any count/sum/duration answer."
        ),
    )
    p2_checklist: bool = Field(
        default=False,
        description=(
            "P2 F3: goal -> requirement checklist (Cortex model, once), per-requirement "
            "goal verification on device evidence, 3 rejections max."
        ),
    )
    p2_final_state: bool = Field(
        default=False,
        description=(
            "P2 F4: verbatim names checked as stored, controls driven to their extreme, "
            "no action when the goal state already holds, soft keyboard hidden at the end."
        ),
    )
    p2_disambiguation: bool = Field(
        default=False,
        description=(
            "P2 F5: exact target identity (full name, entity type, all fields for duplicates), "
            "never infer order from position."
        ),
    )
    p2_no_redo: bool = Field(
        default=False,
        description=(
            "P2 F6: re-observe an unchanged screen before deciding, never repeat an "
            "add/delete/save without proof it failed, replans keep completed subgoals."
        ),
    )
    p2_tool_fixes: bool = Field(
        default=False,
        description=(
            "P2 F7: live target resolution for taps (stale bounds), Unicode-safe typing, "
            "video analyzer size limit, strategy switch after repeated identical tool failures."
        ),
    )
    p2_executor_completion: bool = Field(
        default=False,
        description=(
            "P2 (architecture-adjacent, disclosed): when the Executor LLM emits fewer tool "
            "calls than the Cortex decided (incl. none), dispatch the missing ones from the "
            "Cortex's JSON, in order, stopping after a screen-changing action."
        ),
    )
    p2_step_screenshots: bool = Field(
        default=False,
        description=(
            "P2 recordings (measurement only): in a benchmark run, save the screenshot each "
            "Contextor turn captured as steps/NNNN.jpg. Never changes what the agent sees."
        ),
    )

    # Opt-in reproduction of the v1 (January 2026, as shipped) Android behaviour. Not an ablated
    # "feature": it restores bugs A10/A11 for the `v1-as-shipped` reference row only.
    legacy_v1_android_bugs: bool = Field(
        default=False,
        description=(
            "Restore the v1 Android bugs fixed on paper/androidworld-rework: resource-id "
            "lookup and bounds parsing that never match UIAutomator2 elements (inert "
            "post-validation, focus-by-id always falls back), the never-awaited focus tap, "
            "and swipes failing when the model omits `duration` (A10, A11)."
        ),
    )

    def __str__(self):
        return f"""
Ablation Configuration:
  Multi-agent graph: {self.use_multi_agent}
  Sequential execution: {self.use_sequential_execution}
  Post-validation: {self.use_post_validation}
  Deterministic text input: {self.use_deterministic_text}
  Vision (screenshots): {self.use_vision}
  Meta-reasoning: {self.use_meta_reasoning}
  Scratchpad (notes): {self.use_scratchpad}
  Video recording: {self.use_video_recording}
  Data fidelity prompts: {self.use_data_fidelity_prompts}
  Loop detector: {self.use_loop_detector}
  Text match check: {self.use_text_match_check}
  Goal verification: {self.use_goal_verification}
  Legacy v1 Android bugs: {self.legacy_v1_android_bugs}
"""

    def get_enabled_features(self) -> list[str]:
        """Return list of enabled feature names."""
        features = []
        if self.use_multi_agent:
            features.append("multi_agent")
        if self.use_sequential_execution:
            features.append("sequential_execution")
        if self.use_post_validation:
            features.append("post_validation")
        if self.use_deterministic_text:
            features.append("deterministic_text")
        if self.use_vision:
            features.append("vision")
        if self.use_meta_reasoning:
            features.append("meta_reasoning")
        if self.use_scratchpad:
            features.append("scratchpad")
        if self.use_video_recording:
            features.append("video_recording")
        if self.use_data_fidelity_prompts:
            features.append("data_fidelity_prompts")
        if self.use_loop_detector:
            features.append("loop_detector")
        if self.use_text_match_check:
            features.append("text_match_check")
        if self.use_goal_verification:
            features.append("goal_verification")
        return features

    def get_disabled_features(self) -> list[str]:
        """Return list of disabled feature names."""
        features = []
        if not self.use_multi_agent:
            features.append("multi_agent")
        if not self.use_sequential_execution:
            features.append("sequential_execution")
        if not self.use_post_validation:
            features.append("post_validation")
        if not self.use_deterministic_text:
            features.append("deterministic_text")
        if not self.use_vision:
            features.append("vision")
        if not self.use_meta_reasoning:
            features.append("meta_reasoning")
        if not self.use_scratchpad:
            features.append("scratchpad")
        if not self.use_video_recording:
            features.append("video_recording")
        if not self.use_data_fidelity_prompts:
            features.append("data_fidelity_prompts")
        if not self.use_loop_detector:
            features.append("loop_detector")
        if not self.use_text_match_check:
            features.append("text_match_check")
        if not self.use_goal_verification:
            features.append("goal_verification")
        return features


def without_adb_features(config: AblationConfig) -> AblationConfig:
    """Turn off the features whose tools read the device through adb (iOS, cloud without adb)."""
    return config.model_copy(update={"p2_coverage": False, "p2_disambiguation": False})


def get_default_ablation_config() -> AblationConfig:
    """The full mobile-use system: every feature that improves task success is on."""
    return AblationConfig(
        use_multi_agent=True,
        use_sequential_execution=True,
        use_post_validation=True,
        use_deterministic_text=True,
        use_vision=True,
        use_meta_reasoning=True,
        use_scratchpad=True,
        use_video_recording=True,
        use_data_fidelity_prompts=True,
        use_loop_detector=True,
        use_text_match_check=True,
        use_goal_verification=True,
        p2_coverage=True,
        p2_tally=True,
        p2_checklist=True,
        p2_final_state=True,
        p2_disambiguation=True,
        p2_no_redo=True,
        p2_tool_fixes=True,
        p2_executor_completion=True,
    )


ABLATION_CONFIG_PATH_ENV = "MOBILE_USE_ABLATION_CONFIG"


def load_ablation_config_file(path: Path) -> AblationConfig:
    """Load a complete ablation config from an explicit file (strict: unknown keys fail)."""
    with open(path) as f:
        data = load_jsonc(f)
    return AblationConfig.model_validate(data, strict=True)


def parse_ablation_config() -> AblationConfig:
    """
    Parse ablation config from files, with override support.

    Loads defaults from ablation-config.defaults.jsonc and merges
    with ablation-config.override.jsonc if it exists.
    """
    explicit_path = os.getenv(ABLATION_CONFIG_PATH_ENV)
    if explicit_path:
        # An explicit file wins over the repo-level defaults/override files, so that a single
        # commit can serve every ablation config (selected by file, not by branch).
        logger.info(f"Loading ablation config from {ABLATION_CONFIG_PATH_ENV}={explicit_path}")
        return load_ablation_config_file(Path(explicit_path))

    default_config = get_default_ablation_config()

    # Try to load defaults file
    if os.path.exists(ROOT_DIR / DEFAULT_ABLATION_CONFIG_FILENAME):
        try:
            with open(ROOT_DIR / DEFAULT_ABLATION_CONFIG_FILENAME) as f:
                defaults_dict = load_jsonc(f)
            default_config = AblationConfig.model_validate(defaults_dict)
        except (ValidationError, Exception) as e:
            logger.warning(f"Failed to load ablation defaults: {e}. Using hardcoded defaults.")

    # Try to load override file
    if os.path.exists(ROOT_DIR / OVERRIDE_ABLATION_CONFIG_FILENAME):
        try:
            with open(ROOT_DIR / OVERRIDE_ABLATION_CONFIG_FILENAME) as f:
                override_dict = load_jsonc(f)
            # Merge override into default
            merged_dict = default_config.model_dump()
            merged_dict.update(override_dict)
            return AblationConfig.model_validate(merged_dict)
        except (ValidationError, Exception) as e:
            logger.warning(f"Failed to load ablation override: {e}. Using defaults.")

    return default_config


def initialize_ablation_config() -> AblationConfig:
    """
    Initialize and return the ablation configuration.
    Logs the configuration for visibility.
    """
    ablation_config = parse_ablation_config()
    disabled = ablation_config.get_disabled_features()

    if disabled:
        logger.warning(f"Ablation mode: {len(disabled)} features DISABLED: {disabled}")
    else:
        logger.success("Ablation config: All features enabled (full system)")

    return ablation_config
