"""The connection to an open model, with a scripted server on the other end."""

import asyncio
import json

import httpx
import pytest

from agent_evals import model_server
from agent_evals.judge import Judge
from agent_evals.model_server import ModelDown, ModelServer


def completion(message, finish="stop", **usage):
    return {
        "model": "tiny",
        "choices": [{"message": {"role": "assistant", **message}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10, **usage},
    }


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_EXTRA", "JUDGE_MODEL"):
        monkeypatch.delenv(name, raising=False)

    async def no_wait(_):
        return None

    monkeypatch.setattr(model_server.asyncio, "sleep", no_wait)


def serve(*script):
    """A transport that plays back responses, and the list of requests it saw."""
    seen, steps = [], iter(script)

    def handle(request):
        seen.append(request)
        step = next(steps)
        if isinstance(step, Exception):
            raise step
        return step if isinstance(step, httpx.Response) else httpx.Response(200, json=step)

    return httpx.MockTransport(handle), seen


def chat(transport, **options):
    server = ModelServer("tiny", transport)
    return asyncio.run(server.chat([{"role": "user", "content": "Hi"}], **options))


def test_request_and_usage(monkeypatch):
    monkeypatch.setenv("LLM_EXTRA", '{"chat_template_kwargs": {"enable_thinking": false}}')
    transport, seen = serve(
        completion({"content": "Hello"}, prompt_tokens_details={"cached_tokens": 60})
    )
    answer = chat(transport, temperature=0.3)
    assert str(seen[0].url) == "http://127.0.0.1:1234/v1/chat/completions"
    sent = json.loads(seen[0].content)
    assert sent["model"] == "tiny"
    assert sent["temperature"] == 0.3
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert answer["usage"]["input_tokens"] == 40
    assert answer["usage"]["cache_read_input_tokens"] == 60


def test_a_file_path_never_reaches_the_results():
    path = "C:\\Users\\someone\\models\\Tiny-Q4_K_M.gguf"
    transport, _ = serve({**completion({"content": "Hello"}), "model": path})
    assert chat(transport)["model"] == "Tiny-Q4_K_M"
    assert model_server.public_name("qwen/qwen3-8b") == "qwen/qwen3-8b"


def test_no_key_is_sent_unless_you_set_ours(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "for something else")
    transport, seen = serve(completion({"content": "a"}), completion({"content": "b"}))
    chat(transport)
    assert "authorization" not in seen[0].headers
    monkeypatch.setenv("LLM_API_KEY", "ours")
    chat(transport)
    assert seen[1].headers["authorization"] == "Bearer ours"


def test_a_busy_server_is_tried_again_but_a_bad_request_is_not():
    transport, seen = serve(
        httpx.ConnectError("refused"), httpx.Response(503), completion({"content": "Hello"})
    )
    assert chat(transport)["message"]["content"] == "Hello"
    assert len(seen) == 3

    transport, seen = serve(httpx.Response(400, text="context too long"))
    with pytest.raises(ModelDown, match="context too long"):
        chat(transport)
    assert len(seen) == 1


def test_an_unreadable_answer_is_not_graded():
    transport, _ = serve({"error": "loading"})
    with pytest.raises(ModelDown, match="unreadable"):
        chat(transport)


def test_a_model_must_be_named():
    with pytest.raises(SystemExit, match="Which model"):
        ModelServer()


def judge_with(content):
    transport, seen = serve(completion({"content": content}))
    judge = Judge("tiny")
    judge.server = ModelServer("tiny", transport)
    return asyncio.run(judge.review("policy", [], [], [])), seen


def test_judge():
    verdict = {"reason": "fine", "grounded": "yes", "clear": "yes", "polite": "unknown"}
    (result, usage), seen = judge_with(json.dumps(verdict))
    assert result.model_dump() == verdict
    assert result.good is None
    assert usage["output_tokens"] == 10
    asked = json.loads(seen[0].content)["response_format"]
    assert asked["json_schema"]["schema"]["required"] == list(verdict)

    (result, _), _ = judge_with("I think it's great!")
    assert result is None
