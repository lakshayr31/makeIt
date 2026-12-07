"""Durable run records saved as one run.json per run (docs/v2/tdd.md §4.2)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import uuid4

from PIL import Image
from pydantic import ValidationError

from config import GENERATED_DIR
from v2.ports import ArtifactSink
from v2.schema import (
    STOPPED,
    Artifact,
    ArtifactKind,
    Attempt,
    RunRecord,
    RunStatus,
    RunSummary,
    StepRecord,
    VersionRecord,
)

KEEPALIVE_SECS = 15
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_MODES = {"1", "L", "LA", "I;16", "I;16B", "P", "RGB", "RGBA"}
_TRAILING_STEPS = {"review", "layers"}
_LOG = logging.getLogger(__name__)


def _current_attempt(version: VersionRecord) -> Attempt | None:
    for attempt in version.attempts:
        if attempt.n == version.current:
            return attempt
    return version.attempts[-1] if version.attempts else None


def _all_steps(rec: RunRecord) -> Iterator[StepRecord]:
    yield from rec.steps
    for version in rec.versions:
        for attempt in version.attempts:
            yield from attempt.steps


def derive_status(rec: RunRecord) -> RunStatus:
    """The run's status, worked out from its steps (never set by hand). Order (first match wins):
    questions waiting → waiting_answers; plan_review waiting → waiting_plan; rec.error == STOPPED →
    interrupted; any step (run or try) running or pending → running; rec.error, a failed run step or
    a version whose current try failed → error; otherwise done."""
    waiting = {step.id for step in rec.steps if step.status == "waiting"}
    if "questions" in waiting:
        return "waiting_answers"
    if "plan_review" in waiting:
        return "waiting_plan"
    if rec.error == STOPPED:
        return "interrupted"
    if any(step.status in ("running", "pending") for step in _all_steps(rec)):
        return "running"
    if rec.error is not None or any(step.status == "error" for step in rec.steps):
        return "error"
    for version in rec.versions:
        current = _current_attempt(version)
        if current is not None and current.status == "error":
            return "error"
    return "done"


def fail_in_flight(rec: RunRecord, message: str = STOPPED) -> None:
    """Mark everything that was in flight as failed with `message` (startup sweep and crash handler)."""
    before = derive_status(rec)
    if before in ("waiting_answers", "waiting_plan"):
        return

    for step in rec.steps:
        if step.status == "running":
            step.status, step.error = "error", message
    for version in rec.versions:
        for attempt in version.attempts:
            _fail_attempt_steps(attempt, message)

    if before == "running":
        rec.error = message
    rec.status = derive_status(rec)


def _fail_attempt_steps(attempt: Attempt, message: str) -> None:
    for step in attempt.steps:
        trailing = attempt.status == "done" and step.id in _TRAILING_STEPS
        # A pending trailing step on a finished try has lost the task that would run it; Stopped lets
        # Resume set it back to pending and start it again.
        if step.status == "running" or (trailing and step.status == "pending"):
            step.status, step.error = "error", message
            if trailing and attempt.layers == "pending":
                attempt.layers = "failed"
        elif attempt.status == "running" and step.status == "pending":
            step.status = "skipped"
    if attempt.status == "running":
        attempt.status = "error"


def _atomic_write(path: Path, data: bytes, *, dedupe: bool = False) -> None:
    if dedupe and path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".tmp-", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
        if dedupe:
            # Claim the name atomically so simultaneous saves cannot replace the first image.
            try:
                os.link(tmp_path, path)
            except FileExistsError:
                pass
        else:
            os.replace(tmp_path, path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _encode_png(image: Image.Image) -> bytes:
    if image.mode not in _PNG_MODES:
        if image.mode == "La":
            image = image.convert("LA")
        image = image.convert("RGBA")
    with io.BytesIO() as buffer:
        image.save(buffer, format="PNG")
        return buffer.getvalue()


def _png_bytes(data: Any) -> bytes:
    if isinstance(data, Image.Image):
        return _encode_png(data)
    if not isinstance(data, bytes):
        raise TypeError("Image artifacts require a PIL image or bytes")
    if data.startswith(_PNG_SIGNATURE):
        return data
    with Image.open(io.BytesIO(data)) as image:
        return _encode_png(image)


class _RunArtifactSink:
    def __init__(self, root: Path, run_id: str) -> None:
        self._directory = root / run_id / "artifacts"
        self._url = f"/generated/v2runs/{run_id}/artifacts"

    async def save(self, data: Any, kind: ArtifactKind, label: str, name_hint: str | None = None) -> Artifact:
        return await asyncio.to_thread(self._save, data, kind, label, name_hint)

    def _save(self, data: Any, kind: ArtifactKind, label: str, name_hint: str | None) -> Artifact:
        if kind == "image":
            content = _png_bytes(data)
            digest = hashlib.sha1(content).hexdigest()[:12]
            name = f"img-{digest}.png"
        else:
            if kind == "text" and isinstance(data, str):
                content, extension = data.encode("utf-8"), "txt"
            elif kind == "json" and isinstance(data, (dict, list)):
                content, extension = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"), "json"
            else:
                raise TypeError(f"Invalid data for a {kind} artifact")
            hint = re.sub(r"[^a-z0-9_-]", "-", (name_hint or label or kind).lower()).strip("-_") or kind
            name = f"{hint}-{uuid4().hex[:8]}.{extension}"
        _atomic_write(self._directory / name, content, dedupe=kind == "image")
        return Artifact(name=name, url=f"{self._url}/{name}", kind=kind, label=label)


def _summary(rec: RunRecord) -> RunSummary:
    first = next((version for version in rec.versions if version.index == 0), None)
    current = _current_attempt(first) if first is not None else None
    thumbnail = current.image.url if current is not None and current.image is not None else None
    plan_count = len(rec.plan.versions) if rec.plan is not None else 0
    cost = None
    for step in _all_steps(rec):
        for call in step.calls:
            if call.cost_usd is not None:
                cost = (0.0 if cost is None else cost) + call.cost_usd
    return RunSummary(
        id=rec.id,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
        status=rec.status,
        brief=rec.brief,
        source_url=rec.source.url,
        thumbnail=thumbnail,
        versions=len(rec.versions) or plan_count or rec.settings.versions,
        cost_usd=cost,
    )


class RunStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or GENERATED_DIR / "v2runs"
        self.root.mkdir(parents=True, exist_ok=True)
        self._runs: dict[str, RunRecord] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._creating: set[str] = set()

    def load_all(self) -> None:
        for path in self.root.glob("*/run.json"):
            try:
                rec = RunRecord.model_validate_json(path.read_bytes())
            except (OSError, ValidationError) as exc:
                _LOG.warning("Could not load run at %s: %s", path, exc)
                continue
            before = rec.model_dump_json()
            fail_in_flight(rec)
            rec.status = derive_status(rec)
            if rec.model_dump_json() != before:
                rec.seq += 1
                rec.updated_at = time.time()
                _atomic_write(path, rec.model_dump_json().encode("utf-8"))
            self._remember(rec)

    async def create(self, record: RunRecord) -> RunRecord:
        rec = record.model_copy(deep=True)
        if rec.id in self._runs or rec.id in self._creating:
            raise ValueError(f"Run already exists: {rec.id}")
        self._creating.add(rec.id)
        try:
            rec.status = derive_status(rec)
            await self._commit(rec, rec.model_dump_json())
            return rec.model_copy(deep=True)
        finally:
            self._creating.remove(rec.id)

    def get(self, run_id: str) -> RunRecord:
        return self._runs[run_id].model_copy(deep=True)

    def list(self) -> list[RunSummary]:
        return [_summary(rec) for rec in sorted(self._runs.values(), key=lambda rec: rec.created_at, reverse=True)]

    async def update(self, run_id: str, mutate: Callable[[RunRecord], None]) -> RunRecord:
        async with self._locks[run_id]:
            stored = self._runs[run_id]
            rec = stored.model_copy(deep=True)
            mutate(rec)
            rec.status = derive_status(rec)
            rec.seq = stored.seq + 1
            rec.updated_at = time.time()
            payload = rec.model_dump_json()
            validated = RunRecord.model_validate_json(payload)
            await self._commit(validated, payload)
            return validated.model_copy(deep=True)

    def watch(self, run_id: str) -> AsyncIterator[RunRecord | None]:
        if run_id not in self._runs:
            raise KeyError(run_id)

        async def snapshots() -> AsyncIterator[RunRecord | None]:
            latest = self.get(run_id)
            last_seq = latest.seq
            yield latest

            while True:
                if self._runs[run_id].seq > last_seq:
                    latest = self.get(run_id)
                    last_seq = latest.seq
                    yield latest
                    continue
                try:
                    await asyncio.wait_for(self._events[run_id].wait(), KEEPALIVE_SECS)
                except TimeoutError:
                    if self._runs[run_id].seq == last_seq:
                        yield None

        return snapshots()

    def artifacts(self, run_id: str) -> ArtifactSink:
        return _RunArtifactSink(self.root, run_id)

    def hidden_design_ids(self) -> set[str]:
        """Designs of a version's other published tries are hidden from /api/designs so each version
        appears once. The listed one is the current try's design, or the latest published try's when
        the current try has none (e.g. it is still running or failed)."""
        hidden: set[str] = set()
        # A snapshot: /api/designs calls this from a worker thread while the event loop may add runs.
        for rec in list(self._runs.values()):
            for version in rec.versions:
                published = [attempt for attempt in version.attempts if attempt.design_id]
                listed = _current_attempt(version)
                if listed is None or not listed.design_id:
                    listed = max(published, key=lambda attempt: attempt.n, default=None)
                for attempt in published:
                    if attempt is not listed and attempt.design_id is not None:
                        hidden.add(attempt.design_id)
        return hidden

    def _remember(self, rec: RunRecord) -> None:
        """Keep rec as the run's latest record. Wake every watcher of this run by setting its current
        event, then give new waiters a fresh one; the per-run lock is created once, on first sight."""
        self._runs[rec.id] = rec
        if rec.id in self._events:
            self._events[rec.id].set()
        else:
            self._locks[rec.id] = asyncio.Lock()
        self._events[rec.id] = asyncio.Event()

    async def _commit(self, rec: RunRecord, payload: str) -> None:
        path = self.root / rec.id / "run.json"
        write = asyncio.create_task(asyncio.to_thread(_atomic_write, path, payload.encode("utf-8")))
        cancelled = None
        # A cancelled caller must keep its write reservation until disk and memory agree.
        while not write.done():
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError as exc:
                cancelled = exc
        write.result()
        self._remember(rec)
        if cancelled is not None:
            raise cancelled
