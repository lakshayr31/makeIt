"""Durable run records: one run.json per run, changed only through RunStore.update (docs/v2/tdd.md §4.2).

CONTRACT STUB — owned by the `store` task, which replaces every body and keeps these signatures.
"""

from collections.abc import AsyncIterator, Callable
from pathlib import Path

from v2.ports import ArtifactSink
from v2.schema import STOPPED, RunRecord, RunStatus, RunSummary


def derive_status(rec: RunRecord) -> RunStatus:
    """The run's status, worked out from its steps (never set by hand). Order (first match wins):
    questions waiting → waiting_answers; plan_review waiting → waiting_plan; rec.error == STOPPED →
    interrupted; any step (run or try) running or pending → running; rec.error, a failed run step or
    a version whose current try failed → error; otherwise done."""
    raise NotImplementedError("store task")


def fail_in_flight(rec: RunRecord, message: str = STOPPED) -> None:
    """Mark everything that was in flight as failed with `message` (startup sweep and crash handler)."""
    raise NotImplementedError("store task")


class RunStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root

    def load_all(self) -> None:
        raise NotImplementedError("store task")

    async def create(self, record: RunRecord) -> RunRecord:
        raise NotImplementedError("store task")

    def get(self, run_id: str) -> RunRecord:
        raise NotImplementedError("store task")

    def list(self) -> list[RunSummary]:
        raise NotImplementedError("store task")

    async def update(self, run_id: str, mutate: Callable[[RunRecord], None]) -> RunRecord:
        raise NotImplementedError("store task")

    def watch(self, run_id: str) -> AsyncIterator[RunRecord | None]:
        raise NotImplementedError("store task")

    def artifacts(self, run_id: str) -> ArtifactSink:
        raise NotImplementedError("store task")

    def hidden_design_ids(self) -> set[str]:
        raise NotImplementedError("store task")
