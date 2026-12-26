"""The one seam every model call of a v2 run goes through: route, record, replay (docs/v2/tdd.md §4.1)."""

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import BytesIO
from typing import Any, Protocol
from urllib.parse import unquote_to_bytes
from uuid import uuid4

from PIL import Image

from v2 import hook
from v2.ports import ArtifactSink
from v2.registry import CallKind, Registry, Route
from v2.replay import ReplayProvider
from v2.schema import ModelCall, RunSettings


class Provider(Protocol):
    """Answers one call. Returns (result, usage) where usage is (tokens_in, tokens_out) or None."""

    async def chat_json(self, route: Route, messages: list[dict], timeout: float | None) -> tuple[dict, Any]: ...

    async def image_edit(self, route: Route, images: list[tuple[str, Any]], prompt: str, size: str,
                         background: str | None, timeout: float | None) -> tuple[Any, Any]: ...


class BadReply(ValueError):
    """A chat response that cannot be read as a JSON object."""


class LiveProvider:
    """Sends each gateway call to the configured service. Chat calls never retry inside the SDK (their call
    sites retry); image calls retry as many times as the step's models.json params.max_retries says."""

    def __init__(self, registry: Registry) -> None:
        self.registry = registry

    async def chat_json(self, route: Route, messages: list[dict], timeout: float | None) -> tuple[dict, Any]:
        client = self.registry.client(route.provider).with_options(
            timeout=timeout or route.params.get("timeout"), max_retries=0,
        )
        resp = await client.chat.completions.create(
            model=route.model, messages=messages, response_format={"type": "json_object"},
        )
        content = resp.choices[0].message.content if resp.choices else None
        try:
            reply = json.loads(content or "null")
        except json.JSONDecodeError as err:
            raise BadReply("The chat reply is not a JSON object") from err
        if not isinstance(reply, dict):
            raise BadReply("The chat reply is not a JSON object")
        return reply, self._usage(resp)

    async def image_edit(self, route: Route, images: list[tuple[str, Any]], prompt: str, size: str,
                         background: str | None, timeout: float | None) -> tuple[Any, Any]:
        files = []
        for name, image in images:
            buf = BytesIO()
            image.save(buf, "PNG")
            files.append((f"{name}.png", buf.getvalue(), "image/png"))
        options = {"max_retries": route.params.get("max_retries", 0)}
        effective_timeout = timeout if timeout is not None else route.params.get("timeout")
        if effective_timeout is not None:
            options["timeout"] = effective_timeout
        client = self.registry.client(route.provider).with_options(**options)
        transparency = {"background": "transparent", "output_format": "png"} if background == "transparent" else {}
        resp = await client.images.edit(
            model=route.model, image=files, prompt=prompt, size=size, quality=route.params["quality"], **transparency,
        )
        with Image.open(BytesIO(base64.b64decode(resp.data[0].b64_json))) as image:
            return image.copy(), self._usage(resp)

    @staticmethod
    def _usage(resp: Any) -> tuple[int | None, int | None] | None:
        usage = getattr(resp, "usage", None)
        if usage is None:
            return None
        return (
            getattr(usage, "prompt_tokens", getattr(usage, "input_tokens", None)),
            getattr(usage, "completion_tokens", getattr(usage, "output_tokens", None)),
        )


class Gateway:
    """Satisfies hook.ModelGateway. One per run (built by the pipeline's toolkit)."""

    def __init__(self, registry: Registry, settings: RunSettings, artifacts: ArtifactSink,
                 provider: Provider | None = None) -> None:
        self.registry = registry
        self.settings = settings
        self.artifacts = artifacts
        self.provider = LiveProvider(registry) if provider is None else provider

    async def chat_json(self, messages: list[dict], *, timeout: float | None = None,
                        model_hint: str = "flash") -> dict:
        async with self._recorded_call("chat", timeout, model_hint=model_hint) as (route, call):
            saved_messages = await self._save_message_images(messages, call)
            call.inputs.append(await self.artifacts.save(saved_messages, "json", "messages"))
            reply, usage = await self.provider.chat_json(route, messages, timeout)
            if usage is not None:
                call.tokens_in, call.tokens_out = usage
            call.outputs.append(await self.artifacts.save(reply, "json", "reply"))
            return reply

    async def image_edit(self, images: list[tuple[str, Any]], prompt: str, *, size: str,
                         background: str | None = None, timeout: float | None = None) -> Any:
        async with self._recorded_call("image", timeout, size=size, background=background) as (route, call):
            for name, image in images:
                call.inputs.append(await self.artifacts.save(image, "image", name))
            call.inputs.append(await self.artifacts.save(prompt, "text", "prompt"))
            image, usage = await self.provider.image_edit(route, images, prompt, size, background, timeout)
            if usage is not None:
                call.tokens_in, call.tokens_out = usage
            call.outputs.append(await self.artifacts.save(image, "image", "image"))
            return image

    @asynccontextmanager
    async def _recorded_call(self, kind: CallKind, timeout: float | None,
                             **params: Any) -> AsyncIterator[tuple[Route, ModelCall]]:
        scope = hook.current()
        if scope is None:
            raise hook.ScopeMissing("A model call has no step scope")
        route = self.registry.route(scope.step, kind, self.settings)
        replayed = isinstance(self.provider, ReplayProvider)
        if timeout is None:
            timeout = route.params.get("timeout")
        call = ModelCall(
            id=uuid4().hex, purpose=scope.purpose, step=route.step, provider="replay" if replayed else route.provider,
            model=route.model, started_at=time.time(), params={**route.params, **params, "timeout": timeout},
        )
        started = time.perf_counter()
        try:
            yield route, call
            call.cost_usd = self.registry.price(route, call.tokens_in, call.tokens_out)
        except BaseException as err:
            call.error = "cancelled" if isinstance(err, asyncio.CancelledError) else f"{type(err).__name__}: {err}"[:500]
            raise
        finally:
            call.secs = time.perf_counter() - started
            call.replayed = replayed
            try:
                await scope.sink(call)
            except BaseException:
                # A sink failure cannot replace the error the call site's retry policy sees.
                if call.error is None:
                    raise

    async def _save_message_images(self, messages: list[dict], call: ModelCall) -> list[dict]:
        saved = []
        for message in messages:
            if not isinstance(message.get("content"), list):
                saved.append(message)
                continue
            content = []
            for part in message["content"]:
                url = part["image_url"]["url"] if part.get("type") == "image_url" else ""
                if url.startswith("data:image/"):
                    header, _, payload = url.partition(",")
                    data = unquote_to_bytes(payload)
                    if header.endswith(";base64"):
                        data = base64.b64decode(data)
                    with Image.open(BytesIO(data)) as image:
                        artifact = await self.artifacts.save(image, "image", "image")
                    call.inputs.append(artifact)
                    part = {**part, "image_url": {**part["image_url"], "url": artifact.name}}
                content.append(part)
            saved.append({**message, "content": content})
        return saved
