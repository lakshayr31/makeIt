"""Which provider and model each step uses, from backend/models.json (docs/v2/tdd.md §4.1).

CONTRACT STUB — owned by the `gateway` task, which replaces every body and keeps these signatures.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from v2.schema import ModelStep, RunSettings

CallKind = Literal["chat", "image"]
MODELS_JSON = Path(__file__).resolve().parent.parent / "models.json"


@dataclass(frozen=True)
class Route:
    step: str  # the models.json step that answered (e.g. "layers_text" for a chat call in the layers step)
    kind: CallKind
    provider: str
    model: str
    params: dict = field(default_factory=dict)  # quality, timeout, max_retries …


class Registry:
    def __init__(self, config: dict) -> None:
        self.config = config

    @classmethod
    def load(cls, path: Path = MODELS_JSON) -> "Registry":
        raise NotImplementedError("gateway task")

    def route(self, step: str, kind: CallKind, settings: RunSettings) -> Route:
        """Raises hook.RouteMissing when the step has no model of that kind."""
        raise NotImplementedError("gateway task")

    def client(self, provider: str):
        """Cached AsyncOpenAI for a provider; a missing env var raises RuntimeError naming it."""
        raise NotImplementedError("gateway task")

    def status(self) -> list[ModelStep]:
        raise NotImplementedError("gateway task")

    def image_models(self) -> list[str]:
        raise NotImplementedError("gateway task")

    def price(self, route: Route, tokens_in: int | None, tokens_out: int | None) -> float | None:
        raise NotImplementedError("gateway task")
