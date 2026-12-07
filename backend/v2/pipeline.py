"""The state-driven run pipeline (docs/v2/tdd.md §4.4). Satisfies ports.PipelinePort.

CONTRACT STUB — owned by the `pipeline` task, which replaces every body and keeps these signatures.
"""

from collections.abc import Callable
from typing import Any

from v2.ports import RunStorePort
from v2.schema import Plan, RedoFrom, RunRecord, RunSettings, VersionPlan


class Pipeline:
    def __init__(self, store: RunStorePort, toolkit_factory: Callable[..., Any] | None = None) -> None:
        self.store, self.toolkit_factory = store, toolkit_factory

    def kick(self, run_id: str) -> None:
        """Make sure one advance loop runs for this run (never two)."""
        raise NotImplementedError("pipeline task")

    async def create(self, image: bytes | None, ext: str, brief: str, settings: RunSettings) -> RunRecord:
        raise NotImplementedError("pipeline task")

    async def answer(self, run_id: str, answers: list[str]) -> RunRecord:
        raise NotImplementedError("pipeline task")

    async def update_plan(self, run_id: str, plan: Plan) -> RunRecord:
        raise NotImplementedError("pipeline task")

    async def approve(self, run_id: str) -> RunRecord:
        raise NotImplementedError("pipeline task")

    async def redo(self, run_id: str, version: int, from_step: RedoFrom, *, plan: VersionPlan | None = None,
                   instruction: str | None = None, based_on: int | None = None) -> int:
        raise NotImplementedError("pipeline task")

    async def use_attempt(self, run_id: str, version: int, attempt: int) -> RunRecord:
        raise NotImplementedError("pipeline task")

    async def retry(self, run_id: str) -> RunRecord:
        raise NotImplementedError("pipeline task")
