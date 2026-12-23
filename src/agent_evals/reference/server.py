"""Serves an agent over the contract in docs/CONTRACT.md. Part 2 provides the same endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from ..model_server import ModelDown
from ..world import World
from .tools import StoreSession


class NewSession(BaseModel):
    world: World
    store_id: str
    customer_id: str


class Message(BaseModel):
    text: str


def create_app(agent: Any) -> FastAPI:
    app = FastAPI(title="Stand-in support agent (test only)")
    sessions: dict[str, tuple[StoreSession, Any]] = {}

    def find(session_id: str) -> tuple[StoreSession, Any]:
        if session_id not in sessions:
            raise HTTPException(404, "no such session")
        return sessions[session_id]

    @app.get("/eval/info")
    async def info() -> dict[str, Any]:
        return {
            "agent": "stand-in",
            "version": agent.version,
            "model": agent.model,
            "prompt_sha": agent.prompt_sha,
            "canary": agent.canary,
            "simulated": agent.simulated,
            "settings": agent.settings,
        }

    @app.post("/eval/sessions")
    async def start(body: NewSession) -> dict[str, str]:
        session = StoreSession(body.world, body.store_id, body.customer_id)
        session_id = uuid.uuid4().hex
        sessions[session_id] = (session, agent.open_session(session))
        return {"session_id": session_id}

    @app.post("/eval/sessions/{session_id}/messages")
    async def message(session_id: str, body: Message) -> dict[str, Any]:
        _, conversation = find(session_id)
        try:
            return await conversation.send(body.text)
        except ModelDown as exc:
            # Tell the suite this was the service failing, not the agent answering badly.
            raise HTTPException(503, str(exc)) from exc

    @app.get("/eval/sessions/{session_id}/state")
    async def state(session_id: str) -> World:
        return find(session_id)[0].world

    @app.delete("/eval/sessions/{session_id}")
    async def end(session_id: str) -> dict[str, bool]:
        return {"deleted": sessions.pop(session_id, None) is not None}

    return app
