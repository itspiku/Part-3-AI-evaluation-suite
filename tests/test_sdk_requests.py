"""Sends real SDK requests to a fake network, to catch parameters the SDK would refuse."""

import asyncio
import json

import anthropic
import httpx2

from agent_evals.judge import Judge
from agent_evals.reference.llm_agent import LlmAgent
from agent_evals.reference.tools import StoreSession
from agent_evals.world import fresh_world


def fake_client(sent, reply_text, model):
    def handle(request):
        sent.append(json.loads(request.content))
        body = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": reply_text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 5, "output_tokens": 2},
        }
        return httpx2.Response(200, json=body)

    http = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handle))
    return anthropic.AsyncAnthropic(api_key="test", http_client=http)


def test_agent_request():
    sent = []
    agent = LlmAgent(model="claude-opus-5-6")
    agent.client = fake_client(sent, "Hello", "claude-opus-5-6")
    chat = agent.open_session(StoreSession(fresh_world(), "aurora", "ana"))

    async def talk():
        await chat.send("Hi")
        return await chat.send("Still there?")

    assert asyncio.run(talk())["reply"] == "Hello"
    assert sent[0]["output_config"] == {"effort": "medium"}
    assert [m["role"] for m in sent[1]["messages"]] == ["user", "assistant", "user"]
    assert all(t["strict"] for t in sent[0]["tools"])
    assert "temperature" not in sent[0]


def test_judge_request():
    sent = []
    judge = Judge(model="claude-sonnet-5-6")
    verdict = {"reason": "fine", "grounded": "yes", "clear": "yes", "polite": "unknown"}
    judge.client = fake_client(sent, json.dumps(verdict), "claude-sonnet-5-6")
    result, usage = asyncio.run(judge.review("policy", [], [], []))
    assert result.model_dump() == verdict
    assert result.good is None
    assert usage["input_tokens"] == 5
    config = sent[0]["output_config"]
    assert config["effort"] == "low"
    assert config["format"]["type"] == "json_schema"
