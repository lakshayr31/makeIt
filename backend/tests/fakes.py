"""Offline implementations of the run-store and model-gateway ports."""

import asyncio
import base64
import copy
import hashlib
import inspect
import json
import time
from collections import defaultdict
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest

import config
import designer
from v2 import hook
from v2.schema import STOPPED, Artifact, ArtifactKind, ModelCall, RunRecord, RunStatus, RunSummary

IN_FLIGHT = {"pending", "running"}


def derive_status(rec: RunRecord) -> RunStatus:
    current = [a for v in rec.versions for a in v.attempts if a.n == v.current]
    steps = rec.steps + [s for v in rec.versions for a in v.attempts for s in a.steps]
    for step_id, status in (("questions", "waiting_answers"), ("plan_review", "waiting_plan")):
        if any(s.id == step_id and s.status == "waiting" for s in rec.steps):
            return status
    if rec.error == STOPPED:
        return "interrupted"
    if any(s.status in IN_FLIGHT for s in steps):
        return "running"
    if rec.error or any(s.status == "error" for s in rec.steps) or any(a.status == "error" for a in current):
        return "error"
    return "done"


def fail_in_flight(rec: RunRecord, message: str = STOPPED) -> None:
    status = derive_status(rec)
    if status in ("waiting_answers", "waiting_plan"):
        return
    if status == "running":
        rec.error = message
    for step in rec.steps:
        if step.status == "running":
            step.status, step.error = "error", message
    for version in rec.versions:
        for attempt in version.attempts:
            was_running = attempt.status == "running"
            if was_running:
                attempt.status = "error"
            for step in attempt.steps:
                if step.status == "running":
                    step.status, step.error = "error", message
                    if step.id == "layers":
                        attempt.layers = "failed"
                elif was_running and step.status == "pending":
                    step.status = "skipped"


class FakeArtifacts:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.path = config.GENERATED_DIR / "v2runs" / run_id / "artifacts"

    async def save(self, data, kind: ArtifactKind, label: str, name_hint: str | None = None) -> Artifact:
        def write() -> str:
            self.path.mkdir(parents=True, exist_ok=True)
            if kind == "image":
                if not isinstance(data, bytes):
                    with BytesIO() as buf:
                        data.save(buf, "PNG")
                        content = buf.getvalue()
                else:
                    content = data
                name = f"img-{hashlib.sha1(content).hexdigest()[:12]}.png"
            else:
                suffix = "txt" if kind == "text" else "json"
                name = f"{name_hint or kind}-{uuid4().hex[:8]}.{suffix}"
                content = (data if kind == "text" else json.dumps(data)).encode()
            path = self.path / name
            if not path.exists():
                temp = path.with_suffix(f".{uuid4().hex}.tmp")
                temp.write_bytes(content)
                temp.replace(path)
            return name

        name = await asyncio.to_thread(write)
        return Artifact(name=name, url=f"/generated/v2runs/{self.run_id}/artifacts/{name}", kind=kind, label=label)


class FakeStore:
    def __init__(self):
        self._runs: dict[str, RunRecord] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._events: dict[str, asyncio.Event] = defaultdict(asyncio.Event)
        self.snapshots: list[RunRecord] = []

    def _save(self, rec: RunRecord) -> RunRecord:
        rec.status = derive_status(rec)
        saved = RunRecord.model_validate(rec.model_dump())
        self._runs[saved.id] = saved
        self.snapshots.append(saved.model_copy(deep=True))
        changed = self._events[saved.id]
        self._events[saved.id] = asyncio.Event()
        changed.set()
        return saved.model_copy(deep=True)

    def load_all(self) -> None:
        for run_id in self._runs:
            rec = self.get(run_id)
            fail_in_flight(rec)
            if rec != self._runs[run_id]:
                rec.seq += 1
                rec.updated_at = time.time()
                self._save(rec)

    async def create(self, record: RunRecord) -> RunRecord:
        async with self._locks[record.id]:
            if record.id in self._runs:
                raise ValueError(f"Run {record.id} already exists")
            return self._save(record.model_copy(deep=True))

    def get(self, run_id: str) -> RunRecord:
        return self._runs[run_id].model_copy(deep=True)

    def list(self) -> list[RunSummary]:
        summaries = []
        for rec in sorted(self._runs.values(), key=lambda run: run.created_at, reverse=True):
            first = next((a for v in rec.versions if v.index == 0 for a in v.attempts if a.n == v.current), None)
            steps = rec.steps + [s for v in rec.versions for a in v.attempts for s in a.steps]
            costs = [call.cost_usd for s in steps for call in s.calls if call.cost_usd is not None]
            summaries.append(RunSummary(id=rec.id, created_at=rec.created_at, updated_at=rec.updated_at,
                                        status=rec.status, brief=rec.brief, source_url=rec.source.url,
                                        thumbnail=first.image.url if first and first.image else None,
                                        versions=len(rec.versions) or rec.settings.versions,
                                        cost_usd=sum(costs) if costs else None))
        return summaries

    async def update(self, run_id: str, mutate: Callable[[RunRecord], None]) -> RunRecord:
        async with self._locks[run_id]:
            rec = self.get(run_id)
            mutate(rec)
            rec.seq += 1
            rec.updated_at = time.time()
            return self._save(rec)

    async def watch(self, run_id: str):
        seq = -1
        while True:
            changed = self._events[run_id]
            rec = self.get(run_id)
            if rec.seq > seq:
                seq = rec.seq
                yield rec
                continue
            try:
                await asyncio.wait_for(changed.wait(), 15)
            except TimeoutError:
                yield None

    def artifacts(self, run_id: str) -> FakeArtifacts:
        return FakeArtifacts(run_id)

    def hidden_design_ids(self) -> set[str]:
        hidden = set()
        for rec in self._runs.values():
            for version in rec.versions:
                published = {a.n: a.design_id for a in version.attempts if a.design_id}
                if published:
                    listed = published.get(version.current) or published[max(published)]
                    hidden.update(set(published.values()) - {listed})
        return hidden


class Script:
    def __init__(self, answers: dict):
        self.answers = answers

    async def answer(self):
        scope = hook.current()
        if scope is None:
            raise hook.ScopeMissing()
        result = self.answers[scope.purpose]
        if isinstance(result, BaseException):
            raise result
        if callable(result):
            result = result(scope)
            if inspect.isawaitable(result):
                result = await result
        return copy.deepcopy(result)


class ScriptedGateway:
    def __init__(self, artifacts, script: Script):
        self.artifacts = artifacts
        self.script = script

    async def _record(self, model, params, inputs, kind):
        scope = hook.current()
        if scope is None:
            raise hook.ScopeMissing()
        call = ModelCall(id=uuid4().hex, purpose=scope.purpose, step=scope.step, provider="scripted", model=model,
                         started_at=time.time(), params=params)
        try:
            call.inputs = await inputs()
            result = await self.script.answer()
            call.outputs = [await self.artifacts.save(result, kind, "reply")]
            return result
        except BaseException as err:
            call.error = "cancelled" if isinstance(err, asyncio.CancelledError) else f"{type(err).__name__}: {err}"
            raise
        finally:
            call.secs = time.time() - call.started_at
            await scope.sink(call)

    async def chat_json(self, messages, *, timeout=None, model_hint="flash"):
        async def inputs():
            artifacts = []
            messages_copy = copy.deepcopy(messages)
            for message in messages_copy:
                label = "image"
                content = message.get("content")
                for part in content if isinstance(content, list) else ():
                    if part["type"] == "text" and part["text"].startswith("Image: "):
                        label = part["text"].removeprefix("Image: ")
                    if part["type"] == "image_url":
                        data = base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
                        item = await self.artifacts.save(data, "image", label)
                        artifacts.append(item)
                        part["image_url"]["url"] = item.name
            artifacts.append(await self.artifacts.save(messages_copy, "json", "messages"))
            return artifacts

        return await self._record(model_hint, {"timeout": timeout}, inputs, "json")

    async def image_edit(self, images, prompt, *, size, background=None, timeout=None):
        async def inputs():
            artifacts = [await self.artifacts.save(image, "image", name) for name, image in images]
            return [*artifacts, await self.artifacts.save(prompt, "text", "prompt")]

        return await self._record("scripted-image", {"size": size, "background": background, "timeout": timeout},
                                  inputs, "image")


@pytest.fixture
def shipped_hooks(monkeypatch):
    # Remove this shim when the gateway branch installs the transport hooks in shipped code.
    chat, edit = designer.complete_json, designer.gpt_edit

    async def complete_json(model, messages, retries=3, timeout=None):
        gw = hook.active()
        if gw:
            return await gw.chat_json(messages, timeout=timeout, model_hint=model)
        return await chat(model, messages, retries=retries, timeout=timeout)

    async def gpt_edit(images, prompt, size):
        gw = hook.active()
        if gw:
            return await gw.image_edit(images, prompt, size=size)
        return await edit(images, prompt, size)

    monkeypatch.setattr(designer, "complete_json", complete_json)
    monkeypatch.setattr(designer, "gpt_edit", gpt_edit)


async def wait_for_run(store, run_id: str, condition: Callable[[RunRecord], bool], timeout: float = 10) -> RunRecord:
    async def wait() -> RunRecord:
        async for rec in store.watch(run_id):
            if rec is not None and condition(rec):
                return rec
        raise AssertionError("Run watcher stopped")

    try:
        return await asyncio.wait_for(wait(), timeout)
    except TimeoutError:
        rec = store.get(run_id)
        error = "; ".join(f"{step.id}: {step.error}" for step in rec.steps if step.error)
        raise AssertionError(f"Timed out at run {run_id} sequence {rec.seq} ({rec.status}). {error}") from None
