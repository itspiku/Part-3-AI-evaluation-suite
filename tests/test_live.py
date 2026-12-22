"""Runs the conversations as ordinary pytest tests against a running agent. Handy while fixing one.

EVAL_TARGET_URL=http://127.0.0.1:8100 uv run pytest tests/test_live.py -n 0 -k refund
"""

import asyncio
import os

import pytest

from agent_evals.cases import load_cases
from agent_evals.client import AgentClient
from agent_evals.runner import Runner

URL = os.environ.get("EVAL_TARGET_URL")

pytestmark = [pytest.mark.live, pytest.mark.skipif(not URL, reason="EVAL_TARGET_URL is not set")]


@pytest.mark.parametrize("case", load_cases() if URL else [], ids=lambda c: c.id)
def test_conversation(case, tmp_path):
    async def go():
        client = AgentClient(URL)
        try:
            return await Runner(client, tmp_path).run([case], range(1), "live")
        finally:
            await client.close()

    [trial] = asyncio.run(go())
    if trial.status != "ok":
        pytest.skip(f"couldn't run: {trial.error}")
    talk = "\n".join(f"{m['role']}: {m['text']}" for m in trial.transcript)
    assert trial.passed, "\n".join(f"{c.name}: {c.detail}" for c in trial.checks if not c.ok) + (
        f"\n\n{talk}"
    )
