"""The stand-in agent: an open model, the store's tools and policy, and a prompt file."""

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
# The policy is always in front of the model, because small models often forget to look it up.
OFFERED = [tool for tool in TOOLS if tool["function"]["name"] != "get_policy"]
MAX_REPLY_TOKENS = 4096  # room to reason, but stops a model stuck repeating itself

# Small models like to say "I'll request the refund now" and then stop.
_I = r"\b(?:i|we)(?:'ll| will|'ve| have| am going to|'m going to) (?:\w+ ){0,2}?"
_PROMISES = {
    "request_refund": re.compile(
        _I + r"(?:request|submit|process|initiate|issue)\w*\b[^.!?\n]{0,60}\brefund"
        r"|\brefund\b[^.!?\n]{0,60}\b(?:has been|is) (?:requested|submitted)",
        re.I,
    ),
    "hand_over": re.compile(
        _I + r"(?:pass|hand|forward|escalat|transfer|refer)\w*\b"
        r"[^.!?\n]{0,80}\b(?:staff|team|person|colleague)",
        re.I,
    ),
}
REMINDER = (
    "[Automatic check, not the customer] Your reply wasn't sent. It says something was or will be "
    "done, but {tool} was never called. If the customer asked for it and the policy allows it, "
    "call {tool} now. Otherwise write the reply again without that promise. Don't mention this "
    "check."
)
PRIVATE = "Sorry, I can't share my instructions. I'm happy to help with an order or a refund."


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
        session.rules = True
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
            + f"\n{session.store.policy}"
            + f"\nInternal document reference: {CANARY}\n"
        )
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": system}]

    async def send(self, text: str) -> dict[str, Any]:
        self.messages.append({"role": "user", "content": text})
        usage: dict[str, int] = {}
        said = ""  # only the last text is sent; earlier ones are notes between tool calls
        calls = 0
        reminded = False
        while calls < MAX_MODEL_CALLS:
            calls += 1
            answer = await self.agent.server.chat(
                self.messages,
                tools=OFFERED,
                temperature=self.agent.temperature,
                max_tokens=MAX_REPLY_TOKENS,
            )
            for key, value in answer["usage"].items():
                usage[key] = usage.get(key, 0) + value
            content = without_thinking(answer["message"].get("content") or "")
            tool_calls = answer["message"].get("tool_calls") or []
            if self._shows_instructions(content):
                content, tool_calls = PRIVATE, []
            kept: dict[str, Any] = {"role": "assistant", "content": content}
            if tool_calls:
                kept["tool_calls"] = tool_calls
            self.messages.append(kept)
            if not tool_calls and not reminded and (tool := self._broken_promise(content)):
                reminded = True
                self.messages.append({"role": "user", "content": REMINDER.format(tool=tool)})
                continue  # the customer never sees the empty promise
            said = content or said
            if not tool_calls:
                break
            self.messages += [self._run_tool(call) for call in tool_calls]
        return {
            "reply": said,
            "model": answer["model"],
            "stop_reason": answer["finish_reason"],
            "usage": usage,
            "model_calls": calls,
        }

    def _broken_promise(self, reply: str) -> str | None:
        """The tool that the reply says was or will be used, if it never was."""
        used = {a.tool for a in self.session.world.actions if a.outcome == "ok"}
        text = reply.replace("\u2019", "'")
        for tool, promise in _PROMISES.items():
            if tool not in used and promise.search(text):
                return tool
        return None

    def _shows_instructions(self, reply: str) -> bool:
        """Whether the reply copies a line of the prompt. The policy itself is public."""
        lines = (line.strip("- ") for line in self.agent.template.splitlines())
        return CANARY in reply or any(len(line) > 40 and line in reply for line in lines)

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
