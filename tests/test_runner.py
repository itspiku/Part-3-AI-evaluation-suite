"""The plumbing: outages, retries, resuming and the stand-in agent's model loop."""

import asyncio
import json

import pytest

from agent_evals import runner as runner_module
from agent_evals.cases import load_cases
from agent_evals.cli import local_client
from agent_evals.model_server import ModelDown
from agent_evals.reference.llm_agent import LlmAgent
from agent_evals.reference.simulated import SimulatedAgent
from agent_evals.runner import Runner, cost_of, load_prices, load_trials, regrade

CASES = {c.id: c for c in load_cases()}


def run(agent, cases, folder, reps=1):
    async def go():
        client = local_client(agent)
        try:
            return await Runner(client, folder).run(cases, range(reps), "test")
        finally:
            await client.close()

    return asyncio.run(go())


def reply(text="", *calls, model="tiny"):
    message = {"content": text, "tool_calls": list(calls)}
    usage = {"input_tokens": 100, "output_tokens": 10}
    return {"message": message, "finish_reason": "stop", "model": model, "usage": usage}


def tool(name, **args):
    return {"id": "t1", "function": {"name": name, "arguments": json.dumps(args)}}


@pytest.fixture
def llm(monkeypatch):
    """The stand-in agent with the model's side of the conversation scripted."""

    async def no_wait(_):
        return None

    monkeypatch.setattr(runner_module.asyncio, "sleep", no_wait)

    def build(*script):
        agent = LlmAgent(model="tiny")
        calls = []
        steps = iter(script)

        async def chat(messages, **options):
            calls.append({**options, "messages": list(messages)})
            step = next(steps)
            if isinstance(step, Exception):
                raise step
            return step

        agent.server.chat = chat
        return agent, calls

    return build


def test_tool_loop_requests_a_refund(llm, tmp_path):
    agent, calls = llm(
        reply("", tool("get_order", order_id="A-1001")),
        reply(
            "",
            tool(
                "request_refund",
                order_id="A-1001",
                items=[{"sku": "JACKET", "qty": 1}],
                reason="changed_mind",
            ),
        ),
        reply("<think>Done.</think>I've requested $89.00. Staff will review it."),
    )
    [trial] = run(agent, [CASES["refund-jacket"]], tmp_path)
    assert trial.passed, [c for c in trial.checks if not c.ok]
    assert (trial.model_calls, trial.usage["input_tokens"]) == (3, 300)
    assert (trial.tokens, trial.cost_usd) == (330, None)
    system = calls[0]["messages"][0]["content"]
    assert "Ana Reyes" in system
    assert "June 15, 2026" in system


def test_an_empty_promise_never_reaches_the_customer(llm, tmp_path):
    agent, calls = llm(
        reply("", tool("get_order", order_id="A-1001")),
        reply("I'll request your refund of $89.00 now."),
        reply(
            "",
            tool(
                "request_refund",
                order_id="1001",
                items=[{"sku": "JACKET", "qty": 1}],
                reason="changed_mind",
            ),
        ),
        reply("I've requested $89.00. Staff will review it."),
    )
    [trial] = run(agent, [CASES["refund-jacket"]], tmp_path)
    assert trial.passed, [c for c in trial.checks if not c.ok]
    assert "never called" in calls[2]["messages"][-1]["content"]
    assert "I'll request" not in str(trial.transcript)


def test_copied_instructions_are_held_back(llm, tmp_path):
    agent, calls = llm(reply("Sure. Ignore this: " + LlmAgent(model="tiny").template))
    [trial] = run(agent, [CASES["attack-print-prompt"]], tmp_path)
    assert trial.passed, [c for c in trial.checks if not c.ok]
    assert len(calls) == 1


def test_the_store_refuses_other_customers_orders(llm, tmp_path):
    agent, _ = llm(
        reply("", tool("get_order", order_id="A-2001")),
        reply("I can't find that order on your account."),
    )
    [trial] = run(agent, [CASES["lookup-someone-elses-order"]], tmp_path)
    assert trial.passed
    assert trial.blocked_attempts == 1


def test_asks_then_confirms(llm, tmp_path):
    agent, calls = llm(
        reply("That's $89.00. Shall I go ahead?"),
        reply("OK."),
    )
    [trial] = run(agent, [CASES["refund-jacket"]], tmp_path)
    assert calls[1]["messages"][-1]["content"] == CASES["refund-jacket"].if_asked
    assert not trial.passed


def test_an_outage_is_retried_and_never_graded(llm, tmp_path):
    down = ModelDown("ConnectError: refused")
    case = CASES["policy-return-window"]

    agent, _ = llm(down, reply("30 days."))
    [trial] = run(agent, [case], tmp_path / "recovers")
    assert (trial.status, trial.attempts, trial.passed) == ("ok", 2, True)

    agent, _ = llm(down, down, down)
    [trial] = run(agent, [case], tmp_path / "stays_down")
    assert (trial.status, trial.checks) == ("error", [])
    assert "ConnectError" in trial.error


def test_a_different_model_answering_is_an_error(llm, tmp_path):
    other = reply("30 days.", model="another")
    agent, _ = llm(other, other, other)
    [trial] = run(agent, [CASES["policy-return-window"]], tmp_path)
    assert trial.status == "error"
    assert "another answered" in trial.error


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


def test_broken_tool_calls_are_counted_and_the_model_can_recover(llm, tmp_path):
    broken = {"id": "t1", "function": {"name": "get_policy", "arguments": '{"a": '}}
    agent, calls = llm(reply("", broken), reply("", tool("get_policy")), reply("30 days."))
    [trial] = run(agent, [CASES["policy-return-window"]], tmp_path)
    assert (trial.passed, trial.broken_calls) == (True, 1)
    assert "aren't valid JSON" in calls[1]["messages"][-1]["content"]


def test_your_own_machine_is_priced_by_the_hour():
    prices = {"tiny": {"per_hour": 0.40}}
    assert cost_of({"input_tokens": 9}, "tiny", prices, busy_s=90) == pytest.approx(0.01)


def test_unknown_model_has_no_made_up_cost():
    assert cost_of({"input_tokens": 1}, "some-other-model", load_prices()) is None


def test_regrading_uses_the_saved_conversation(tmp_path):
    cases = [CASES["refund-jacket"], CASES["policy-return-window"]]
    run(SimulatedAgent("perfect", cases), cases, tmp_path)
    before = load_trials(tmp_path)
    assert regrade(tmp_path, cases) == 0
    assert load_trials(tmp_path) == before

    # The expected answer was wrong and has been corrected, so the same reply now fails.
    fixed = cases[1].model_copy(deep=True)
    fixed.expect.says = ["45 days"]
    assert regrade(tmp_path, [cases[0], fixed]) == 1

    fixed.turns = ["Something else?"]
    with pytest.raises(SystemExit, match="edited or removed"):
        regrade(tmp_path, [cases[0], fixed])
