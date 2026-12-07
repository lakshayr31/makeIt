"""Replay a recorded run with no keys and no spend (docs/v2/tdd.md §4.1, PRD R9).

CONTRACT STUB — owned by the `gateway` task, which replaces every body and keeps these signatures.
"""

from pathlib import Path
from typing import Any

from v2.registry import Route
from v2.schema import Review


def list_recordings() -> list[str]:
    raise NotImplementedError("gateway task")


class Recording:
    """Read-only view of GENERATED_DIR/recordings/<id>/. `slot` is 0-based (see slot())."""

    def __init__(self, recording_id: str) -> None:
        self.id = recording_id

    @property
    def path(self) -> Path:
        raise NotImplementedError("gateway task")

    def upload(self) -> tuple[bytes, str]:
        """(bytes, extension) of the recorded competitor ad."""
        raise NotImplementedError("gateway task")

    def plan(self) -> dict:
        raise NotImplementedError("gateway task")

    def copy(self) -> dict | None:
        raise NotImplementedError("gateway task")

    def count(self) -> int:
        """How many finals were recorded."""
        raise NotImplementedError("gateway task")

    def slot(self, version: int, attempt: int) -> int:
        """Which recorded version answers try `attempt` of `version`: (version + attempt - 1) % count()."""
        raise NotImplementedError("gateway task")


class ReplayProvider:
    """Answers calls by hook.current().purpose from a Recording (satisfies gateway.Provider)."""

    def __init__(self, recording: Recording, delay: float | None = None) -> None:
        self.recording, self.delay = recording, delay

    async def chat_json(self, route: Route, messages: list[dict], timeout: float | None) -> tuple[dict, Any]:
        raise NotImplementedError("gateway task")

    async def image_edit(self, route: Route, images: list[tuple[str, Any]], prompt: str, size: str,
                         background: str | None, timeout: float | None) -> tuple[Any, Any]:
        raise NotImplementedError("gateway task")


def replay_layers(recording: Recording, slot: int, design_id: str) -> dict | None:
    """Copy layers_<slot+1>/ to ads/<design_id>/ and return design_<slot+1>'s layout with its srcs
    re-pointed there; None when that slot recorded no layers."""
    raise NotImplementedError("gateway task")


def replay_review(recording: Recording, slot: int) -> Review | None:
    raise NotImplementedError("gateway task")
