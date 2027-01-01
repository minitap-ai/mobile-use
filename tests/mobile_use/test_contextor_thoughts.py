"""The app-lock check must see what the agents did last, not only how the run began."""

from types import SimpleNamespace

import pytest

from minitap.mobile_use.agents.contextor import contextor as module


class FakeLlm:
    def with_structured_output(self, _schema):
        return self


@pytest.mark.asyncio
@pytest.mark.parametrize("total,first_seen", [(3, 0), (25, 0), (40, 15)])
async def test_app_lock_prompt_has_the_latest_thoughts(monkeypatch, total, first_seen):
    prompts = []

    async def capture(main_call, fallback_call):
        await main_call()

    async def invoke(call):
        return await call

    FakeLlm.ainvoke = lambda self, messages: _record(prompts, messages)
    monkeypatch.setattr(module, "get_llm", lambda **_: FakeLlm())
    monkeypatch.setattr(module, "with_fallback", capture)
    monkeypatch.setattr(module, "invoke_llm_with_timeout_message", invoke)

    node = module.ContextorNode(SimpleNamespace())
    await node._invoke_contextor_llm(
        "goal", [], [f"thought-{i:02}" for i in range(total)], "a", "b"
    )

    seen = [i for i in range(total) if f"thought-{i:02}" in prompts[0]]
    assert seen == list(range(first_seen, total))


async def _record(prompts, messages):
    prompts.append(messages[0].content)
