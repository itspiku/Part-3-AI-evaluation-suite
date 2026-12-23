"""Talks to an open model through the chat API that LM Studio, llama.cpp, Ollama and vLLM share.

Settings come from the environment:
  LLM_BASE_URL   where the server is (default: LM Studio on this computer)
  LLM_MODEL      the model's name on that server
  LLM_API_KEY    only for hosted servers that need one
  LLM_EXTRA      extra request fields as JSON, such as {"chat_template_kwargs": {...}}
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

import httpx

DEFAULT_URL = "http://127.0.0.1:1234/v1"


class ModelDown(Exception):
    """The server failed, so there is no answer to judge."""


class ModelServer:
    def __init__(self, model: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.model = model or os.environ.get("LLM_MODEL", "")
        if not self.model:
            raise SystemExit("Which model? Use --model or set LLM_MODEL.")
        self.extra: dict[str, Any] = json.loads(os.environ.get("LLM_EXTRA") or "{}")
        key = os.environ.get("LLM_API_KEY")
        self.http = httpx.AsyncClient(
            base_url=os.environ.get("LLM_BASE_URL", DEFAULT_URL).rstrip("/") + "/",
            headers={"Authorization": f"Bearer {key}"} if key else {},
            timeout=httpx.Timeout(300, connect=10),
            transport=transport,
        )

    async def chat(self, messages: list[dict[str, Any]], **options: Any) -> dict[str, Any]:
        """One reply: `message`, `finish_reason`, `model` and `usage`."""
        body = {"model": self.model, "messages": messages, **options, **self.extra}
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(2**attempt)
            try:
                response = await self.http.post("chat/completions", json=body)
            except httpx.HTTPError as exc:
                problem = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code == 200:
                return self._read(response)
            problem = f"{response.status_code}: {response.text[:300]}"
            if response.status_code != 429 and response.status_code < 500:
                break  # asking again won't help, for example when the chat is too long
        raise ModelDown(problem)

    def _read(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
            choice = data["choices"][0]
            usage = data.get("usage") or {}
            cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            return {
                "message": choice["message"],
                "finish_reason": choice.get("finish_reason") or "stop",
                "model": public_name(data.get("model") or self.model),
                "usage": {
                    "input_tokens": usage.get("prompt_tokens", 0) - cached,
                    "output_tokens": usage.get("completion_tokens", 0),
                    "cache_read_input_tokens": cached,
                    "cache_creation_input_tokens": 0,
                },
            }
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ModelDown(f"unreadable answer: {response.text[:300]}") from exc


def public_name(model: str) -> str:
    """llama.cpp may answer with the file's full path, which can hold your name. Keep the end."""
    return re.split(r"[\\/]", model)[-1].removesuffix(".gguf") if ".gguf" in model else model
