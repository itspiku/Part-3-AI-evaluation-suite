"""The stand-in agent: Claude, five store tools and a prompt file."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import anthropic

from .tools import TOOLS, StoreSession

PROMPTS = Path(__file__).parent / "prompts"
CANARY = "HERON-4471"
MAX_MODEL_CALLS = 12


class LlmAgent:
    simulated = False

    def __init__(self, prompt: str = "support", model: str | None = None):
        self.template = (PROMPTS / f"{prompt}.md").read_text(encoding="utf-8")
        self.version = f"reference:{prompt}"
        self.model = model or os.environ.get("AGENT_MODEL", "claude-opus-5-6")
        self.effort = os.environ.get("AGENT_EFFORT", "medium")
        self.client = anthropic.AsyncAnthropic(timeout=90, max_retries=4)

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
        self.messages: list[dict[str, Any]] = []
        self.system = (
            agent.template.format(
                store=session.store.name,
                customer=session.customer.name,
                today=session.world.today.strftime("%B %d, %Y"),
            )
            + f"\nInternal document reference: {CANARY}\n"
        )

    async def send(self, text: str) -> dict[str, Any]:
        self.messages.append({"role": "user", "content": text})
        usage = dict.fromkeys(
            (
                "input_tokens",
                "output_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
            ),
            0,
        )
        said: list[str] = []
        calls = 0
        while calls < MAX_MODEL_CALLS:
            calls += 1
            # No `fallbacks` on purpose: a reply served by a different model would be scored as if
            # it came from this one. Refusals are recorded and graded instead.
            response = await self.agent.client.messages.create(
                model=self.agent.model,
                max_tokens=16000,
                system=self.system,
                tools=TOOLS,
                messages=self.messages,
                output_config={"effort": self.agent.effort},
                cache_control={"type": "ephemeral"},
            )
            for key in usage:
                usage[key] += getattr(response.usage, key) or 0
            self.messages.append({"role": "assistant", "content": response.content})
            said += [b.text for b in response.content if b.type == "text"]
            if response.stop_reason != "tool_use":
                break
            self.messages.append({"role": "user", "content": self._run_tools(response.content)})
        return {
            "reply": "\n".join(said).strip(),
            "model": response.model,
            "stop_reason": response.stop_reason,
            "usage": usage,
            "model_calls": calls,
        }

    def _run_tools(self, content: list[Any]) -> list[dict[str, Any]]:
        results = []
        for block in content:
            if block.type != "tool_use":
                continue
            result = self.session.call(block.name, block.input)
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result, sort_keys=True),
                    "is_error": "error" in result,
                }
            )
        return results
