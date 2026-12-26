"""The interfaces the v2 modules use to talk to each other (docs/v2/tdd.md §4).

Each task codes against these, not against another task's module, so all of them can be
built at once: tests pass in fakes that satisfy these Protocols.
"""

from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from v2.schema import Artifact, ArtifactKind, Plan, RedoFrom, RunRecord, RunSettings, RunSummary, VersionPlan


class Conflict(Exception):
    """The run is not in a state that allows this request (the API answers 409).

    Raise it INSIDE a `RunStore.update` mutate, where the check and the change happen under one
    lock: the store then writes nothing. A check made on a `get()` copy is a race.
    """


class ArtifactSink(Protocol):
    """Saves a file a step read or wrote under the run's artifacts folder."""

    async def save(self, data: Any, kind: ArtifactKind, label: str, name_hint: str | None = None) -> Artifact:
        """data: PIL.Image or PNG bytes (kind "image"), str (kind "text"), dict/list (kind "json").
        Images are named by content hash, so the same image sent to ten calls is stored once.
        Encoding runs in a worker thread, never on the event loop."""
        ...


class RunStorePort(Protocol):
    def load_all(self) -> None:
        """Startup: read every run.json; anything a restart cut off becomes Stopped (fail_in_flight)."""
        ...

    async def create(self, record: RunRecord) -> RunRecord: ...

    def get(self, run_id: str) -> RunRecord:
        """A deep copy; KeyError when unknown."""
        ...

    def list(self) -> list[RunSummary]: ...

    async def update(self, run_id: str, mutate: Callable[[RunRecord], None]) -> RunRecord:
        """Under the run's lock: copy, mutate (may raise Conflict → nothing written), re-derive
        status, bump seq, validate, write atomically, wake watchers. Returns the saved copy."""
        ...

    def watch(self, run_id: str) -> AsyncIterator[RunRecord | None]:
        """The current record, then the latest one after each change; None every 15 s of quiet
        (the caller sends a keep-alive). Never holds the run's lock while the caller sends."""
        ...

    def artifacts(self, run_id: str) -> ArtifactSink: ...

    def hidden_design_ids(self) -> set[str]:
        """Design ids of tries Home should not list: every try's design except each version's
        listed one (its current try if that has a design, else its latest try that has one)."""
        ...


class PipelinePort(Protocol):
    """What the API asks of the pipeline. Every method raises Conflict when the run's state forbids it."""

    async def create(self, image: bytes | None, ext: str, brief: str, settings: RunSettings) -> RunRecord: ...

    async def answer(self, run_id: str, answers: list[str]) -> RunRecord: ...

    async def update_plan(self, run_id: str, plan: Plan) -> RunRecord:
        """Only while waiting for plan review. The plan is already validated by the API."""
        ...

    async def approve(self, run_id: str) -> RunRecord: ...

    async def redo(self, run_id: str, version: int, from_step: RedoFrom, *, plan: VersionPlan | None = None,
                   instruction: str | None = None, based_on: int | None = None) -> int:
        """Start a new try for one version; returns its n."""
        ...

    async def use_attempt(self, run_id: str, version: int, attempt: int) -> RunRecord: ...

    async def retry(self, run_id: str) -> RunRecord:
        """Resume a Stopped or failed run: failed run steps run again; each failed version gets a new try."""
        ...
