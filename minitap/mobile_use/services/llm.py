import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any, Literal, TypeVar, overload

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_azure_ai.chat_models import AzureAIOpenAIApiChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_vertexai import ChatVertexAI
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from minitap.mobile_use.benchmark.llm_callback import BenchmarkLLMCallback
from minitap.mobile_use.benchmark.runtime import get_runtime
from minitap.mobile_use.config import (
    AgentNode,
    AgentNodeWithFallback,
    LLMUtilsNode,
    LLMUtilsNodeWithFallback,
    LLMWithFallback,
    settings,
)
from minitap.mobile_use.context import MobileUseContext
from minitap.mobile_use.utils.logger import get_logger

# Logger for internal messages (ex: fallback)
llm_logger = logging.getLogger(__name__)
# Logger for user messages
user_messages_logger = get_logger(__name__)


async def invoke_llm_with_timeout_message[T](
    llm_call: Coroutine[Any, Any, T],
    timeout_seconds: int = 10,
) -> T:
    """
    Send a LLM call and display a timeout message if it takes too long.

    Args:
        llm_call: The coroutine of the LLM call to execute.
        timeout_seconds: The delay in seconds before displaying the message.

    Returns:
        The result of the LLM call.
    """
    llm_task = asyncio.create_task(llm_call)
    waiter_task = asyncio.create_task(asyncio.sleep(timeout_seconds))

    done, _ = await asyncio.wait({llm_task, waiter_task}, return_when=asyncio.FIRST_COMPLETED)

    if llm_task in done:
        # The LLM call has finished before the timeout, cancel the timer
        waiter_task.cancel()
        return llm_task.result()
    else:
        # The timeout has been reached, display the message and wait for the call to finish
        user_messages_logger.info("Waiting for LLM call response...")
        return await llm_task


def _build_custom_headers(agent_name: str | None = None) -> dict[str, str]:
    """Build custom headers for LLM API calls."""
    headers: dict[str, str] = {}
    if agent_name:
        headers["X-Agent-Name"] = agent_name
    if settings.PROJECT_NAME:
        headers["X-Project-Name"] = settings.PROJECT_NAME
    return headers


def get_minitap_llm(
    trace_id: str,
    model: str = "google/gemini-2.5-pro",
    temperature: float | None = None,
    max_retries: int | None = None,
    api_key: str | None = None,
    agent_name: str | None = None,
) -> ChatOpenAI:
    if api_key:
        effective_api_key = SecretStr(api_key)
    elif settings.MINITAP_API_KEY:
        effective_api_key = settings.MINITAP_API_KEY
    else:
        raise ValueError("MINITAP_API_KEY must be provided or set in environment")

    if max_retries is None and model.startswith("google/"):
        max_retries = 2

    custom_headers = _build_custom_headers(agent_name)

    client = ChatOpenAI(
        model=model,
        temperature=temperature,
        max_retries=max_retries,
        api_key=effective_api_key,
        base_url=settings.MINITAP_API_BASE_URL,
        default_query={
            "sessionId": trace_id,
        },
        default_headers=custom_headers or None,
    )
    return client


def get_google_llm(
    model_name: str = "gemini-2.5-pro",
    temperature: float = 0.7,
) -> ChatGoogleGenerativeAI:
    assert settings.GOOGLE_API_KEY is not None
    client = ChatGoogleGenerativeAI(
        model=model_name,
        max_tokens=None,
        temperature=temperature,
        api_key=settings.GOOGLE_API_KEY,
        max_retries=2,
    )
    return client


def get_vertex_llm(
    model_name: str = "gemini-2.5-pro",
    temperature: float = 0.7,
) -> ChatVertexAI:
    client = ChatVertexAI(
        model_name=model_name,
        max_tokens=None,
        temperature=temperature,
        max_retries=2,
    )
    return client


def get_anthropic_llm(
    model_name: str = "claude-sonnet-4-6",
    temperature: float = 1,
) -> ChatAnthropic:
    assert settings.ANTHROPIC_API_KEY is not None
    client = ChatAnthropic(
        model_name=model_name,
        api_key=settings.ANTHROPIC_API_KEY,
        temperature=temperature,
        max_tokens=8192,  # type: ignore[call-arg]  # field aliased to max_tokens_to_sample
        max_retries=2,
        timeout=None,
        stop=None,
    )
    return client


def get_openai_llm(
    model_name: str = "o3",
    temperature: float = 1,
) -> ChatOpenAI:
    assert settings.OPENAI_API_KEY is not None
    client = ChatOpenAI(
        model=model_name,
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_BASE_URL,
        temperature=temperature,
    )
    return client


class ChatOpenRouter(ChatOpenAI):
    """ChatOpenAI pointed at OpenRouter that also surfaces OpenRouter-specific response fields.

    OpenRouter adds `provider` (the upstream that actually served the call) to the response
    body and `cost` to the usage object; langchain-openai drops the former, so we copy it into
    `llm_output` for the benchmark recorder.
    """

    def _create_chat_result(self, response, generation_info=None):  # type: ignore[override]
        result = super()._create_chat_result(response, generation_info)
        response_dict = response if isinstance(response, dict) else response.model_dump()
        if result.llm_output is not None:
            result.llm_output["provider"] = response_dict.get("provider")
        return result


def get_openrouter_llm(
    model_name: str,
    temperature: float = 1,
    provider_routing: dict | None = None,
    callbacks: list | None = None,
):
    assert settings.OPEN_ROUTER_API_KEY is not None
    runtime = get_runtime()
    kwargs: dict[str, Any] = {}
    extra_body: dict[str, Any] = {}
    if runtime is not None:
        policy = runtime.llm_policy
        kwargs["max_retries"] = policy.max_retries
        kwargs["timeout"] = policy.timeout_s
        kwargs["default_headers"] = {"X-Title": policy.openrouter_app_title}
        # LangGraph's "messages" stream mode makes chat models stream, and streamed chunks carry
        # no OpenRouter usage/cost/provider. Outputs are identical either way, so benchmark runs
        # use plain (non-streamed) calls to get complete per-call accounting.
        kwargs["disable_streaming"] = True
        # Ask OpenRouter to return the charged cost in `usage.cost`.
        extra_body["usage"] = {"include": True}
        # benchmark default < per-model pin < per-agent override from the config entry
        merged_routing = {
            **policy.openrouter_provider,
            **policy.openrouter_provider_by_model.get(model_name, {}),
            **(provider_routing or {}),
        }
        if merged_routing:
            extra_body["provider"] = merged_routing
    elif provider_routing:
        extra_body["provider"] = provider_routing
    if extra_body:
        kwargs["extra_body"] = extra_body
    client = ChatOpenRouter(
        model=model_name,
        temperature=temperature,
        api_key=settings.OPEN_ROUTER_API_KEY,
        base_url="https://openrouter.ai/api/v1",
        callbacks=callbacks,
        **kwargs,
    )
    return client


def get_trustedrouter_llm(model_name: str, temperature: float = 1) -> ChatOpenAI:
    assert settings.TRUSTEDROUTER_API_KEY is not None
    client = ChatOpenAI(
        model=model_name,
        api_key=settings.TRUSTEDROUTER_API_KEY,
        temperature=temperature,
        base_url="https://api.trustedrouter.com/v1",
        default_headers={"X-Title": "mobile-use"},
    )
    return client


def get_grok_llm(model_name: str, temperature: float = 1) -> ChatOpenAI:
    assert settings.XAI_API_KEY is not None
    client = ChatOpenAI(
        model=model_name,
        api_key=settings.XAI_API_KEY,
        temperature=temperature,
        base_url="https://api.x.ai/v1",
    )
    return client


def get_azure_llm(model_name: str, temperature: float = 1) -> AzureAIOpenAIApiChatModel:
    assert settings.AZURE_BASE_URL is not None

    api_key: str | None = None
    if settings.AZURE_API_KEY:
        api_key = settings.AZURE_API_KEY.get_secret_value()

    if api_key:
        client = AzureAIOpenAIApiChatModel(
            model=model_name,
            endpoint=settings.AZURE_BASE_URL,
            credential=api_key,
            temperature=temperature,
        )
    else:
        from azure.identity import DefaultAzureCredential

        client = AzureAIOpenAIApiChatModel(
            model=model_name,
            project_endpoint=settings.AZURE_BASE_URL,
            credential=DefaultAzureCredential(),
            temperature=temperature,
        )
    return client


def get_minimax_llm(model_name: str = "MiniMax-M2.7", temperature: float = 1) -> ChatOpenAI:
    assert settings.MINIMAX_API_KEY is not None
    clamped_temperature = max(0.0, min(1.0, temperature))
    client = ChatOpenAI(
        model=model_name,
        api_key=settings.MINIMAX_API_KEY,
        temperature=clamped_temperature,
        base_url="https://api.minimax.io/v1",
    )
    return client


@overload
def get_llm(
    ctx: MobileUseContext,
    name: AgentNodeWithFallback,
    *,
    use_fallback: bool = False,
    temperature: float = 1,
) -> BaseChatModel: ...


@overload
def get_llm(
    ctx: MobileUseContext,
    name: LLMUtilsNode,
    *,
    is_utils: Literal[True],
    temperature: float = 1,
) -> BaseChatModel: ...


@overload
def get_llm(
    ctx: MobileUseContext,
    name: LLMUtilsNodeWithFallback,
    *,
    is_utils: Literal[True],
    use_fallback: bool = False,
    temperature: float = 1,
) -> BaseChatModel: ...


def get_llm(
    ctx: MobileUseContext,
    name: AgentNode | LLMUtilsNode | AgentNodeWithFallback,
    is_utils: bool = False,
    use_fallback: bool = False,
    temperature: float = 1,
) -> BaseChatModel:
    llm = (
        ctx.llm_config.get_utils(name)  # type: ignore
        if is_utils
        else ctx.llm_config.get_agent(name)  # type: ignore
    )
    if use_fallback:
        if isinstance(llm, LLMWithFallback):
            llm = llm.fallback
        else:
            raise ValueError("LLM has no fallback!")
    runtime = get_runtime()
    callbacks = None
    if runtime is not None:
        callbacks = [
            BenchmarkLLMCallback(
                runtime,
                agent=str(name),
                requested_model=llm.model,
                provider_kind=llm.provider,
                is_fallback=use_fallback,
            )
        ]

    client: BaseChatModel
    if llm.provider == "anthropic":
        client = get_anthropic_llm(llm.model, temperature)
    elif llm.provider == "openai":
        client = get_openai_llm(llm.model, temperature)
    elif llm.provider == "google":
        client = get_google_llm(llm.model, temperature)
    elif llm.provider == "vertexai":
        client = get_vertex_llm(llm.model, temperature)
    elif llm.provider == "openrouter":
        return get_openrouter_llm(
            llm.model,
            temperature,
            provider_routing=llm.openrouter_provider,
            callbacks=callbacks,
        )
    elif llm.provider == "trustedrouter":
        client = get_trustedrouter_llm(llm.model, temperature)
    elif llm.provider == "xai":
        client = get_grok_llm(llm.model, temperature)
    elif llm.provider == "azure":
        client = get_azure_llm(llm.model, temperature)
    elif llm.provider == "minimax":
        client = get_minimax_llm(llm.model, temperature)
    elif llm.provider == "minitap":
        client = get_minitap_llm(
            trace_id=ctx.trace_id,
            model=llm.model,
            temperature=temperature,
            agent_name=name,
        )
    else:
        raise ValueError(f"Unsupported provider: {llm.provider}")
    if callbacks:
        # Constructor-level callbacks propagate through with_structured_output()/bind_tools().
        client.callbacks = callbacks  # pyright: ignore[reportAttributeAccessIssue]
    return client


T = TypeVar("T")


async def with_fallback[T](
    main_call: Callable[[], Awaitable[T]],
    fallback_call: Callable[[], Awaitable[T]],
    none_should_fallback: bool = True,
) -> T:
    runtime = get_runtime()
    allow_fallback = runtime is None or runtime.llm_policy.allow_fallback
    if runtime is not None:
        # Benchmark mode: retry the SAME model a few times on any failure (e.g. HTTP 200 with
        # `choices: null` from an upstream provider, which the OpenAI client does not retry, or
        # an unparsable structured output) before giving up or falling back.
        main_call = _with_same_model_retries(main_call, runtime, none_should_fallback)
    try:
        result = await main_call()
        if result is None and none_should_fallback:
            llm_logger.warning("Main LLM inference returned None. Falling back...")
            if runtime is not None:
                runtime.record_fallback(
                    reason="main call returned None", blocked=not allow_fallback
                )
            if not allow_fallback:
                raise LLMFallbackDisabledError("Main LLM inference returned None")
            return await fallback_call()
        return result
    except LLMFallbackDisabledError:
        raise
    except Exception as e:
        if runtime is not None:
            runtime.record_fallback(reason=f"{type(e).__name__}: {e}", blocked=not allow_fallback)
        if not allow_fallback:
            # Benchmark mode: a fallback would silently change the model under test.
            raise LLMFallbackDisabledError(f"Main LLM inference failed: {e}") from e
        llm_logger.warning(f"❗ Main LLM inference failed: {e}. Falling back...")
        return await fallback_call()


def _with_same_model_retries[T](
    call: Callable[[], Awaitable[T]], runtime, none_is_failure: bool
) -> Callable[[], Awaitable[T]]:
    retries = runtime.llm_policy.same_model_retries
    backoff = runtime.llm_policy.retry_backoff_s

    async def wrapped() -> T:
        attempt = 0
        while True:
            try:
                result = await call()
                if result is None and none_is_failure and attempt < retries:
                    raise ValueError("main call returned None")
                return result
            except Exception as e:
                if attempt >= retries:
                    raise
                attempt += 1
                runtime.record_retry(attempt=attempt, reason=f"{type(e).__name__}: {e}")
                await asyncio.sleep(backoff * attempt)

    return wrapped


class LLMFallbackDisabledError(RuntimeError):
    """Raised in benchmark mode when the main model fails and fallbacks are disabled."""
