"""The one seam every model call of a v2 run goes through: route, record, replay (docs/v2/tdd.md §4.1).

CONTRACT STUB — owned by the `gateway` task, which replaces every body and keeps these signatures.
"""

from typing import Any, Protocol

from v2.ports import ArtifactSink
from v2.registry import Registry, Route
from v2.schema import RunSettings


class Provider(Protocol):
    """Answers one call. Returns (result, usage) where usage is (tokens_in, tokens_out) or None."""

    async def chat_json(self, route: Route, messages: list[dict], timeout: float | None) -> tuple[dict, Any]: ...

    async def image_edit(self, route: Route, images: list[tuple[str, Any]], prompt: str, size: str,
                         background: str | None, timeout: float | None) -> tuple[Any, Any]: ...


class Gateway:
    """Satisfies hook.ModelGateway. One per run (built by the pipeline's toolkit)."""

    def __init__(self, registry: Registry, settings: RunSettings, artifacts: ArtifactSink,
                 provider: Provider | None = None) -> None:
        self.registry, self.settings, self.artifacts, self.provider = registry, settings, artifacts, provider

    async def chat_json(self, messages: list[dict], *, timeout: float | None = None,
                        model_hint: str = "flash") -> dict:
        raise NotImplementedError("gateway task")

    async def image_edit(self, images: list[tuple[str, Any]], prompt: str, *, size: str,
                         background: str | None = None, timeout: float | None = None) -> Any:
        raise NotImplementedError("gateway task")
