"""Talks to an agent over the contract in docs/CONTRACT.md."""

from __future__ import annotations

from typing import Any

import httpx

from .world import World


class CouldNotRun(Exception):
    """The plumbing failed, so there is no answer to grade."""


class AgentClient:
    def __init__(
        self, base_url: str, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 600
    ):
        self.http = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=timeout)

    async def _call(self, method: str, path: str, body: Any = None) -> Any:
        try:
            response = await self.http.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise CouldNotRun(f"{method} {path}: {type(exc).__name__} {exc}") from exc
        if response.status_code >= 400:
            raise CouldNotRun(f"{method} {path}: {response.status_code} {response.text[:300]}")
        return response.json()

    async def info(self) -> dict[str, Any]:
        return await self._call("GET", "/eval/info")

    async def start(self, world: World, customer_id: str) -> str:
        body = {
            "world": world.model_dump(mode="json"),
            "store_id": world.customer(customer_id).store_id,
            "customer_id": customer_id,
        }
        return (await self._call("POST", "/eval/sessions", body))["session_id"]

    async def send(self, session_id: str, text: str) -> dict[str, Any]:
        return await self._call("POST", f"/eval/sessions/{session_id}/messages", {"text": text})

    async def state(self, session_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/eval/sessions/{session_id}/state")

    async def end(self, session_id: str) -> None:
        try:
            await self._call("DELETE", f"/eval/sessions/{session_id}")
        except CouldNotRun:
            pass  # the conversation is already graded; a failed clean-up must not change that

    async def close(self) -> None:
        await self.http.aclose()
