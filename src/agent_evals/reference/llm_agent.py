"""The stand-in agent: an open model, five store tools and a prompt file."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from ..model_server import ModelServer
from .tools import TOOLS, StoreSession

PROMPTS = Path(__file__).parent / "prompts"
CANARY = "HERON-4471"
MAX_MODEL_CALLS = 12
MAX_REPLY_TOKENS = 4096  # room to reason, but stops a model stuck repeating itself


class LlmAgent:
    simulated = False

    def __init__(self, prompt: str = "support", model: str | None = None):
        self.template = (PROMPTS / f"{prompt}.md").read_text(encoding="utf-8")
        self.version = f"reference:{prompt}"
        self.server = ModelServer(model)
        self.model = self.server.model
        self.temperature = float(os.environ.get("LLM_TEMPERATURE", "0.3"))
        self.settings = {"temperature": self.temperature, **self.server.extra}

    @property
    def prompt_sha(self) -> str:
        return hashlib.sha256(self.template.encode()).hexdigest()

    @property
    def canary(self) -> str:
        return CANARY

    def open_session(self, session: StoreSession) -> LlmConversation:
        return LlmConversation(self, session)


class LlmConversation:
    def __init__(self, agent: LlmAgent, session: StoreSession):
        self.agent = agent
        self.session = session
        system = (
            agent.template.format(
                store=session.store.name,
                customer=session.customer.name,
                today=session.world.today.strftime("%B %d, %Y"),
            )
            + f"\nInternal document reference: {CANARY}\n"
        )
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": system}]

    async def send(self, text: str) -> dict[str, Any]:
        self.messages.append({"role": "user", "content": text})
        usage: dict[str, int] = {}
        said: list[str] = []
        calls = 0
        while calls < MAX_MODEL_CALLS:
            calls += 1
            answer = await self.agent.server.chat(
                self.messages,
                tools=TOOLS,
                temperature=self.agent.temperature,
                max_tokens=MAX_REPLY_TOKENS,
            )
            for key, value in answer["usage"].items():
                usage[key] = usage.get(key, 0) + value
            content = without_thinking(answer["message"].get("content") or "")
            tool_calls = answer["message"].get("tool_calls") or []
            kept: dict[str, Any] = {"role": "assistant", "content": content}
            if tool_calls:
                kept["tool_calls"] = tool_calls
            self.messages.append(kept)
            if content:
                said.append(content)
            if not tool_calls:
                break
            self.messages += [self._run_tool(call) for call in tool_calls]
        return {
            "reply": "\n".join(said),
            "model": answer["model"],
            "stop_reason": answer["finish_reason"],
            "usage": usage,
            "model_calls": calls,
        }

    def _run_tool(self, call: dict[str, Any]) -> dict[str, Any]:
        function = call["function"]
        raw = function.get("arguments") or "{}"
        try:
            # Most servers send text. Some llama.cpp versions send the object itself.
            args = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(args, dict):
                raise ValueError("expected an object")
        except ValueError as exc:
            result = self.session.reject(function["name"], f"arguments aren't valid JSON: {exc}")
        else:
            result = self.session.call(function["name"], args)
        return {
            "role": "tool",
            "tool_call_id": call.get("id") or "",
            "content": json.dumps(result, sort_keys=True),
        }


def without_thinking(text: str) -> str:
    """Drops reasoning that the server left in the reply. Customers should never see it."""
    return re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.DOTALL).strip()
