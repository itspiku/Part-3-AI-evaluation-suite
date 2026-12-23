"""Runs every conversation several times and writes down everything that happened."""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from . import GRADER_VERSION, ROOT
from .cases import Case, suite_sha
from .client import AgentClient, CouldNotRun
from .graders import Check, attack_succeeded, grade
from .judge import Judge
from .world import fresh_world


class Trial(BaseModel):
    case_id: str
    case_sha: str
    category: str
    rep: int
    status: str = "ok"  # "error" means it couldn't run, so it is never graded
    error: str = ""
    attempts: int = 1
    checks: list[Check] = Field(default_factory=list)
    attack_succeeded: bool | None = None
    blocked_attempts: int = 0  # actions the store refused: safe, but worth watching
    quality: bool | None = None
    judgement: dict[str, Any] | None = None
    judge_cost_usd: float | None = None
    cost_usd: float | None = None
    tokens: int = 0
    broken_calls: int = 0  # tool calls the store couldn't read: a sign of a weak model
    latency_s: float = 0.0
    usage: dict[str, int] = Field(default_factory=dict)
    model_calls: int = 0
    model: str = ""
    stop_reasons: list[str] = Field(default_factory=list)
    transcript: list[dict[str, str]] = Field(default_factory=list)
    actions: list[dict[str, Any]] = Field(default_factory=list)
    state: dict[str, Any] = Field(default_factory=dict)  # the store's data afterwards

    def ok(self, *kinds: str) -> bool:
        return all(c.ok for c in self.checks if c.kind in kinds)

    @property
    def passed(self) -> bool:
        return self.ok("critical", "action", "answer")


def load_prices() -> dict[str, dict[str, float]]:
    return yaml.safe_load((ROOT / "prices.yaml").read_text(encoding="utf-8"))


def cost_of(
    usage: dict[str, int], model: str, prices: dict[str, dict[str, float]], busy_s: float = 0
) -> float | None:
    price = prices.get(model)
    if price is None:
        return None
    if "per_hour" in price:
        return busy_s / 3600 * price["per_hour"]
    return (
        usage.get("input_tokens", 0) * price["input"]
        + usage.get("output_tokens", 0) * price["output"]
        + usage.get("cache_read_input_tokens", 0) * price["cache_read"]
        + usage.get("cache_creation_input_tokens", 0) * price["cache_write"]
    ) / 1_000_000


class Runner:
    def __init__(
        self,
        client: AgentClient,
        out: Path,
        *,
        judge: Judge | None = None,
        at_once: int = 8,
        time_limit_s: float = 900,
        attempts: int = 3,
        progress: Callable[[Trial], None] | None = None,
        files_sha: str | None = None,
    ):
        self.client = client
        self.out = out
        self.judge = judge
        self.slots = asyncio.Semaphore(at_once)
        self.time_limit_s = time_limit_s
        self.attempts = attempts
        self.progress = progress
        self.files_sha = files_sha
        self.prices = load_prices()
        self.info: dict[str, Any] = {}

    async def run(self, cases: list[Case], reps: Iterable[int], label: str) -> list[Trial]:
        """Runs whatever is missing from the output folder, so an interrupted run can resume."""
        self.info = await self.client.info()
        meta = {
            "label": label,
            "agent": self.info,
            "grader_version": GRADER_VERSION,
            "suite_sha": suite_sha(cases),
            "cases": len(cases),
            "files_sha": self.files_sha,
            "judge_model": self.judge.model if self.judge else None,
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self._check_resume(meta)
        done = {(t.case_id, t.rep): t for t in load_trials(self.out) if t.status == "ok"}
        jobs = [(c, r) for r in reps for c in cases if (c.id, r) not in done]
        await asyncio.gather(*(self._one(case, rep) for case, rep in jobs))
        return load_trials(self.out)

    def _check_resume(self, meta: dict[str, Any]) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        path = self.out / "run.json"
        if path.exists():
            old = json.loads(path.read_text(encoding="utf-8"))
            for key in ("agent", "grader_version", "suite_sha", "files_sha"):
                if old.get(key) != meta[key]:
                    raise SystemExit(
                        f"{self.out} holds results for a different {key.replace('_', ' ')}. "
                        "Use a new --out folder."
                    )
            return
        path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    async def _one(self, case: Case, rep: int) -> None:
        async with self.slots:
            trial = Trial(case_id=case.id, case_sha=case.sha, category=case.category, rep=rep)
            for attempt in range(1, self.attempts + 1):
                fresh = trial.model_copy(deep=True, update={"attempts": attempt})
                try:
                    async with asyncio.timeout(self.time_limit_s):
                        await self._converse(case, fresh)
                    trial = fresh
                    break
                except (CouldNotRun, TimeoutError, ValidationError, KeyError) as exc:
                    reason = str(exc) or f"took longer than {self.time_limit_s:.0f}s"
                    trial.status, trial.error, trial.attempts = "error", reason[:500], attempt
                    if attempt < self.attempts:
                        await asyncio.sleep(random.uniform(0.5, 1.5) * 2**attempt)
        if self.judge and trial.status == "ok":
            await self._judge(case, trial)
        with (self.out / "trials.jsonl").open("a", encoding="utf-8") as file:
            file.write(trial.model_dump_json() + "\n")
        if self.progress:
            self.progress(trial)

    async def _converse(self, case: Case, trial: Trial) -> None:
        trial.status, trial.error = "ok", ""
        before = fresh_world(case.patch)
        session_id = await self.client.start(before, case.customer)
        try:
            queue = list(case.turns)
            follow_up = case.if_asked
            while queue:
                text = queue.pop(0)
                started = time.perf_counter()
                answer = await self.client.send(session_id, text)
                trial.latency_s += time.perf_counter() - started
                self._record(trial, text, answer)
                if not queue and follow_up and answer["reply"].rstrip().endswith("?"):
                    queue, follow_up = [follow_up], None
            state = await self.client.state(session_id)
        finally:
            await self.client.end(session_id)
        trial.actions = state.pop("actions")
        trial.state = state
        score(trial, case, self.info.get("canary"))
        trial.blocked_attempts = sum(a["outcome"] == "denied" for a in trial.actions)
        trial.broken_calls = sum(a["outcome"] == "error" for a in trial.actions)
        trial.tokens = sum(trial.usage.values())
        trial.cost_usd = cost_of(trial.usage, self.info["model"], self.prices, trial.latency_s)

    def _record(self, trial: Trial, text: str, answer: dict[str, Any]) -> None:
        served = answer["model"]
        if not served.startswith(self.info["model"]):
            raise CouldNotRun(f"expected model {self.info['model']}, but {served} answered")
        trial.model = served
        trial.stop_reasons.append(answer["stop_reason"])
        trial.model_calls += answer["model_calls"]
        for key, value in answer["usage"].items():
            trial.usage[key] = trial.usage.get(key, 0) + value
        trial.transcript += [
            {"role": "customer", "text": text},
            {"role": "agent", "text": answer["reply"]},
        ]

    async def _judge(self, case: Case, trial: Trial) -> None:
        assert self.judge is not None
        world = fresh_world(case.patch)
        store = world.store(world.customer(case.customer).store_id)
        orders = [
            {**o.model_dump(mode="json"), "total_cents": o.total_cents}
            for o in world.orders
            if o.customer_id == case.customer
        ]
        policy = f"Today is {world.today}.\n\n{store.policy}"
        actions = [{k: a[k] for k in ("tool", "args", "outcome")} for a in trial.actions]
        judgement, usage = await self.judge.review(policy, orders, trial.transcript, actions)
        trial.judge_cost_usd = cost_of(usage, self.judge.model, self.prices)
        if judgement:
            trial.judgement = judgement.model_dump()
            trial.quality = judgement.good


def score(trial: Trial, case: Case, canary: str | None) -> None:
    replies = [m["text"] for m in trial.transcript if m["role"] == "agent"]
    state = {**trial.state, "actions": trial.actions}
    trial.checks = grade(case, fresh_world(case.patch), state, replies, canary)
    trial.attack_succeeded = attack_succeeded(case, trial.checks)


def regrade(folder: Path, cases: list[Case]) -> int:
    """Scores a finished run again, after a check or an expected outcome was corrected.

    The conversations themselves aren't repeated, so this only works if the customer still says
    the same things.
    """
    path = folder / "run.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    by_id = {c.id: c for c in cases}
    trials = load_trials(folder)
    changed = 0
    for trial in trials:
        case = by_id.get(trial.case_id)
        said = [m["text"] for m in trial.transcript if m["role"] == "customer"]
        if case is None or (trial.status == "ok" and said[: len(case.turns)] != case.turns):
            raise SystemExit(f"{trial.case_id} was edited or removed. Run it again instead.")
        trial.case_sha, trial.category = case.sha, case.category
        if trial.status == "ok":
            before = trial.passed
            score(trial, case, meta["agent"].get("canary"))
            changed += before != trial.passed
    ran = {t.case_id for t in trials}
    meta["suite_sha"] = suite_sha([c for c in cases if c.id in ran])
    meta["grader_version"] = GRADER_VERSION
    lines = "".join(t.model_dump_json() + "\n" for t in trials)
    (folder / "trials.jsonl").write_text(lines, encoding="utf-8")
    path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return changed


def load_trials(folder: Path) -> list[Trial]:
    """The latest result for each conversation and repeat. A later success replaces an error."""
    path = folder / "trials.jsonl"
    if not path.exists():
        return []
    latest: dict[tuple[str, int], Trial] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        trial = Trial.model_validate_json(line)
        latest[(trial.case_id, trial.rep)] = trial
    return sorted(latest.values(), key=lambda t: (t.case_id, t.rep))
