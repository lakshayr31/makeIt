import asyncio
from base64 import b64decode
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, SkipValidation, ValidationError

from v2.catalog import kit_catalog
from v2.hook import ReplayMiss
from v2.pipeline import UnreadableImage
from v2.ports import Conflict, PipelinePort, RunStorePort
from v2.replay import list_recordings
from v2.schema import (
    Catalog,
    ModelStep,
    ModelsInfo,
    Plan,
    RedoFrom,
    RunRecord,
    RunSettings,
    RunSummary,
    VersionPlan,
)
from v2.validate import errors_from_pydantic, plan_errors, validate_plan, validate_version

_MAX_IMAGE_BYTES = 20 * 1024 * 1024
_IMAGE_EXTENSIONS = {
    "data:image/png;base64": "png",
    "data:image/jpeg;base64": "jpg",
    "data:image/webp;base64": "webp",
}


class _Registry(Protocol):
    def status(self) -> list[ModelStep]: ...

    def image_models(self) -> list[str]: ...


class _NewRun(BaseModel):
    image: str | None = None
    brief: str = ""
    settings: RunSettings


class _Answers(BaseModel):
    answers: list[str]


class _Redo(BaseModel):
    from_step: RedoFrom = Field(alias="from")
    plan: SkipValidation[dict | None] = None
    instruction: str | None = None
    based_on: int | None = None


class _UseAttempt(BaseModel):
    attempt: int


@contextmanager
def _run_errors() -> Iterator[None]:
    try:
        yield
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "Run, version or try not found") from exc
    except ReplayMiss as exc:
        raise HTTPException(400, str(exc)) from exc
    except UnreadableImage as exc:
        raise HTTPException(422, str(exc)) from exc


def _decode_image(data_url: str) -> tuple[bytes, str]:
    header, _, payload = data_url.partition(",")
    ext = _IMAGE_EXTENSIONS.get(header)
    if ext is None or not payload:
        raise HTTPException(400, "Add a PNG, JPEG or WebP image")

    too_large = "Image must be 20 MB or smaller"
    # Encoded length can rule out oversized uploads before allocating the decoded bytes.
    if len(payload) > 4 * ((_MAX_IMAGE_BYTES + 2) // 3):
        raise HTTPException(413, too_large)
    try:
        image = b64decode(payload, validate=True)
    except ValueError as exc:
        raise HTTPException(400, "Add a PNG, JPEG or WebP image") from exc
    if len(image) > _MAX_IMAGE_BYTES:
        raise HTTPException(413, too_large)
    return image, ext


# Every stream ends after STREAM_MAX_SECS and the browser's EventSource reconnects by itself after
# RECONNECT_MS, getting the latest record again. A stream that never ends makes uvicorn's graceful
# shutdown (Ctrl+C, --reload) wait forever while any run page is open, and leaves that page talking to
# the old process.
STREAM_MAX_SECS = 10.0
RECONNECT_MS = 1000


async def _events(store: RunStorePort, run_id: str, max_secs: float = STREAM_MAX_SECS) -> AsyncIterator[str]:
    yield f"retry: {RECONNECT_MS}\n\n"
    records = store.watch(run_id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_secs
    try:
        while (left := deadline - loop.time()) > 0:
            try:
                record = await asyncio.wait_for(anext(records), left)
            except (TimeoutError, StopAsyncIteration):
                return
            yield ": keep-alive\n\n" if record is None else f"data: {record.model_dump_json()}\n\n"
    finally:
        if aclose := getattr(records, "aclose", None):
            await aclose()


def make_router(store: RunStorePort, pipeline: PipelinePort, registry: _Registry) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.post("/runs", status_code=201)
    async def create_run(body: _NewRun) -> dict[str, str]:
        if body.image is None:
            if not body.settings.replay:
                raise HTTPException(400, "Add an ad")
            image, ext = None, "png"
        else:
            image, ext = _decode_image(body.image)
        with _run_errors():
            record = await pipeline.create(image, ext, body.brief, body.settings)
        return {"id": record.id}

    @router.get("/runs")
    async def list_runs() -> list[RunSummary]:
        return store.list()

    @router.get("/runs/{run_id}")
    async def get_run(run_id: str) -> RunRecord:
        with _run_errors():
            return store.get(run_id)

    @router.get("/runs/{run_id}/events", response_class=StreamingResponse)
    async def run_events(run_id: str) -> StreamingResponse:
        with _run_errors():
            store.get(run_id)
        return StreamingResponse(
            _events(store, run_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/runs/{run_id}/answers")
    async def answer_run(run_id: str, body: _Answers) -> RunRecord:
        with _run_errors():
            return await pipeline.answer(run_id, body.answers)

    @router.put("/runs/{run_id}/plan", response_model=RunRecord)
    async def save_plan(run_id: str, body: Annotated[Any, Body()] = None) -> RunRecord | JSONResponse:
        try:
            plan = Plan.model_validate(body)
        except ValidationError as exc:
            return plan_errors(errors_from_pydantic(exc))
        errors = validate_plan(plan, kit_catalog())
        if errors:
            return plan_errors(errors)
        with _run_errors():
            return await pipeline.update_plan(run_id, plan)

    @router.post("/runs/{run_id}/approve")
    async def approve_run(run_id: str) -> RunRecord:
        with _run_errors():
            return await pipeline.approve(run_id)

    @router.post("/runs/{run_id}/versions/{v}/redo", response_model=dict[str, int])
    async def redo_version(run_id: str, v: int, body: _Redo) -> dict[str, int] | JSONResponse:
        plan = None
        if body.plan is not None:
            try:
                plan = VersionPlan.model_validate(body.plan)
            except ValidationError as exc:
                return plan_errors(errors_from_pydantic(exc, version=v))
            errors = validate_version(plan, v, kit_catalog())
            if errors:
                return plan_errors(errors)

        with _run_errors():
            attempt = await pipeline.redo(
                run_id, v, body.from_step, plan=plan, instruction=body.instruction, based_on=body.based_on
            )
        return {"attempt": attempt}

    @router.post("/runs/{run_id}/versions/{v}/use")
    async def use_attempt(run_id: str, v: int, body: _UseAttempt) -> RunRecord:
        with _run_errors():
            return await pipeline.use_attempt(run_id, v, body.attempt)

    @router.post("/runs/{run_id}/retry")
    async def retry_run(run_id: str) -> RunRecord:
        with _run_errors():
            return await pipeline.retry(run_id)

    @router.get("/catalog")
    def get_catalog() -> Catalog:
        return kit_catalog()

    @router.get("/models")
    def get_models() -> ModelsInfo:
        return ModelsInfo(
            steps=registry.status(), image_models=registry.image_models(), recordings=list_recordings()
        )

    return router
