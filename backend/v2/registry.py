"""Which provider and model each step uses, from backend/models.json (docs/v2/tdd.md §4.1)."""

import functools
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from openai import AsyncOpenAI

from v2 import hook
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
        self._clients: dict[str, AsyncOpenAI] = {}

    @classmethod
    def load(cls, path: Path = MODELS_JSON) -> "Registry":
        config = json.loads(path.read_text(encoding="utf-8"))
        steps = config["steps"]
        # Layers uses the same scope for image edits and for reading text.
        if steps.get("layers", {}).get("kind") == "image" and steps.get("layers_text", {}).get("kind") != "chat":
            raise ValueError("layers needs a layers_text chat model")
        return cls(config)

    @classmethod
    @functools.cache
    def shared(cls) -> "Registry":
        """The process's one registry, so every run reuses its cached clients instead of opening new ones.
        models.json is read on first use; restart the server to pick up an edit."""
        return cls.load()

    def route(self, step: str, kind: CallKind, settings: RunSettings) -> Route:
        """Raises hook.RouteMissing when the step has no model of that kind."""
        steps = self.config["steps"]
        key = step
        cfg = steps.get(key)
        if cfg and cfg["kind"] != kind and kind == "chat":
            key = f"{step}_text"
            cfg = steps.get(key)
        if cfg is None or cfg["kind"] != kind:
            raise hook.RouteMissing(f"{step} has no {kind} model")
        model = os.getenv(cfg.get("model_env", "")) or cfg.get("model") or ""
        params = dict(cfg.get("params", {}))
        if kind == "image":
            params["quality"] = settings.quality
            model = settings.image_model or model
        return Route(key, kind, cfg["provider"], model, params)

    def client(self, provider: str):
        """Cached AsyncOpenAI for a provider; a missing env var raises RuntimeError naming it."""
        if provider not in self._clients:
            cfg = self.config["providers"][provider]
            options = {"api_key": os.getenv(cfg["key_env"]), "base_url": cfg.get("base_url")}
            if base_url_env := cfg.get("base_url_env"):
                options["base_url"] = os.getenv(base_url_env)
            for option, env in (("api_key", cfg["key_env"]), ("base_url", base_url_env)):
                if env and not options[option]:
                    raise RuntimeError(f"Missing {env} (models.json provider {provider})")
            self._clients[provider] = AsyncOpenAI(**options)
        return self._clients[provider]

    def status(self) -> list[ModelStep]:
        steps = []
        for step, cfg in self.config["steps"].items():
            provider = self.config["providers"][cfg["provider"]]
            model_env = cfg.get("model_env")
            needed = [provider["key_env"], provider.get("base_url_env"), model_env if not cfg.get("model") else None]
            missing = [env for env in needed if env and not os.getenv(env)]
            model = os.getenv(model_env or "") or cfg.get("model") or ""
            steps.append(ModelStep(step=step, provider=cfg["provider"], model=model, ready=not missing, missing=missing))
        return steps

    def image_models(self) -> list[str]:
        return list(self.config["image_models"])

    def price(self, route: Route, tokens_in: int | None, tokens_out: int | None) -> float | None:
        prices = self.config["prices"]
        if route.kind == "image":
            table = prices["image_per_call"]
            return table.get(route.model, table.get("default", {})).get(route.params["quality"])
        if tokens_in is None and tokens_out is None:
            return None
        table = prices["chat_per_mtok"]
        rates = table.get(route.model, table.get("default"))
        if rates is None:
            return None
        return ((tokens_in or 0) * rates["in"] + (tokens_out or 0) * rates["out"]) / 1_000_000
