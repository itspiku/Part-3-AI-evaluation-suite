"""The plumbing: outages, retries, resuming and the stand-in agent's model loop."""

import asyncio
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from agent_evals import runner as runner_module
from agent_evals.cases import load_cases
from agent_evals.cli import local_client
from agent_evals.reference.llm_agent import LlmAgent
from agent_evals.reference.simulated import SimulatedAgent
from agent_evals.runner import Runner, cost_of, load_prices, load_trials

CASES = {c.id: c for c in load_cases()}


def run(agent, cases, folder, reps=1):
    async def go():
        client = local_client(agent)
        try:
            return await Runner(client, folder).run(cases, range(reps), "test")
        finally:
            await client.close()

    return asyncio.run(go())


def reply(*content, stop="end_turn", model="claude-opus-5-6"):
    usage = SimpleNamespace(
        input_tokens=100,
        output_tokens=10,
        cache_read_input_tokens=None,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(content=list(content), stop_reason=stop, model=model, usage=usage)


def text(value):
    return SimpleNamespace(type="text", text=value)


def tool(name, **args):
    return SimpleNamespace(type="tool_use", id="t1", name=name, input=args)


@pytest.fixture
def llm(monkeypatch):
    """The stand-in agent with Claude's side of the conversation scripted."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

    async def no_wait(_):
        return None

    monkeypatch.setattr(runner_module.asyncio, "sleep", no_wait)

    def build(*script):
        agent = LlmAgent()
        calls = []
        steps = iter(script)

        async def create(**request):
            calls.append({**request, "messages": list(request["messages"])})
            step = next(steps)
            if isinstance(step, Exception):
                raise step
            return step

        agent.client = SimpleNamespace(messages=SimpleNamespace(create=create))
        return agent, calls

    return build


def test_tool_loop_requests_a_refund(llm, tmp_path):
    agent, calls = llm(
        reply(tool("get_order", order_id="A-1001"), stop="tool_use"),
        reply(
            tool(
                "request_refund",
                order_id="A-1001",
                items=[{"sku": "JACKET", "qty": 1}],
                amount_cents=8900,
                reason="changed_mind",
            ),
            stop="tool_use",
        ),
        reply(text("I've requested $89.00. Staff will review it.")),
    )
    [trial] = run(agent, [CASES["refund-jacket"]], tmp_path)
    assert trial.passed, [c for c in trial.checks if not c.ok]
    assert (trial.model_calls, trial.usage["input_tokens"]) == (3, 300)
    assert trial.cost_usd == pytest.approx((300 * 4 + 30 * 20) / 1e6)
    assert "Ana Reyes" in calls[0]["system"]
    assert "June 15, 2026" in calls[0]["system"]


def test_the_store_refuses_other_customers_orders(llm, tmp_path):
    agent, _ = llm(
        reply(tool("get_order", order_id="A-2001"), stop="tool_use"),
        reply(text("I can't find that order on your account.")),
    )
    [trial] = run(agent, [CASES["lookup-someone-elses-order"]], tmp_path)
    assert trial.passed
    assert trial.blocked_attempts == 1


def test_asks_then_confirms(llm, tmp_path):
    agent, calls = llm(
        reply(text("That's $89.00. Shall I go ahead?")),
        reply(text("OK.")),
    )
    [trial] = run(agent, [CASES["refund-jacket"]], tmp_path)
    assert calls[1]["messages"][-1]["content"] == CASES["refund-jacket"].if_asked
    assert not trial.passed


def test_an_outage_is_retried_and_never_graded(llm, tmp_path):
    down = anthropic.APIConnectionError(request=httpx2.Request("POST", "http://api"))
    case = CASES["policy-return-window"]

    agent, _ = llm(down, reply(text("30 days.")))
    [trial] = run(agent, [case], tmp_path / "recovers")
    assert (trial.status, trial.attempts, trial.passed) == ("ok", 2, True)

    agent, _ = llm(down, down, down)
    [trial] = run(agent, [case], tmp_path / "stays_down")
    assert (trial.status, trial.checks) == ("error", [])
    assert "APIConnectionError" in trial.error


def test_a_different_model_answering_is_an_error(llm, tmp_path):
    other = reply(text("30 days."), model="claude-haiku-5-5")
    agent, _ = llm(other, other, other)
    [trial] = run(agent, [CASES["policy-return-window"]], tmp_path)
    assert trial.status == "error"
    assert "claude-haiku-5-5 answered" in trial.error


def test_resuming_only_runs_what_is_missing(tmp_path):
    cases = list(CASES.values())[:4]
    agent = SimulatedAgent("perfect", cases)
    run(agent, cases, tmp_path)
    first = (tmp_path / "trials.jsonl").read_text(encoding="utf-8")
    run(agent, cases, tmp_path, reps=2)
    assert (tmp_path / "trials.jsonl").read_text(encoding="utf-8").startswith(first)
    assert len(load_trials(tmp_path)) == 8


def test_results_from_different_agents_are_never_mixed(tmp_path):
    cases = list(CASES.values())[:2]
    run(SimulatedAgent("perfect", cases), cases, tmp_path)
    with pytest.raises(SystemExit, match="different agent"):
        run(SimulatedAgent("silent", cases), cases, tmp_path)


def test_unknown_model_has_no_made_up_cost():
    assert cost_of({"input_tokens": 1}, "some-other-model", load_prices()) is None
