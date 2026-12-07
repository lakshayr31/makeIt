"""Offline provider replies and bounded waits for pipeline integration tests."""

import asyncio
import copy
import inspect
from collections.abc import Callable
from typing import Any

from v2 import hook
from v2.ports import RunStorePort
from v2.registry import Route
from v2.schema import RunRecord


class ScriptedProvider:
    def __init__(self, answers: dict[str, Any]):
        self.answers = answers

    async def _answer(self) -> tuple[Any, None]:
        scope = hook.current()
        if scope is None:
            raise hook.ScopeMissing("A scripted call has no step scope")
        result = self.answers[scope.purpose]
        if isinstance(result, BaseException):
            raise result
        if callable(result):
            result = result(scope)
            if inspect.isawaitable(result):
                result = await result
        return copy.deepcopy(result), None

    async def chat_json(self, route: Route, messages: list[dict], timeout: float | None) -> tuple[dict, None]:
        return await self._answer()

    async def image_edit(self, route: Route, images: list[tuple[str, Any]], prompt: str, size: str,
                         background: str | None, timeout: float | None) -> tuple[Any, None]:
        return await self._answer()


async def wait_for_run(store: RunStorePort, run_id: str, condition: Callable[[RunRecord], bool],
                       timeout: float = 10) -> RunRecord:
    async def wait() -> RunRecord:
        async for rec in store.watch(run_id):
            if rec is not None and condition(rec):
                return rec
        raise AssertionError("Run watcher stopped")

    try:
        return await asyncio.wait_for(wait(), timeout)
    except TimeoutError:
        rec = store.get(run_id)
        steps = rec.steps + [step for version in rec.versions for attempt in version.attempts for step in attempt.steps]
        error = "; ".join(f"{step.id}: {step.error}" for step in steps if step.error)
        raise AssertionError(f"Timed out at run {run_id} sequence {rec.seq} ({rec.status}). {error}") from None
