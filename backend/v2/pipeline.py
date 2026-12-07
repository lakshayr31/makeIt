"""The state-driven run pipeline (docs/v2/tdd.md §4.4). Satisfies ports.PipelinePort."""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

import config
import designer
from v2 import hook, shipped
from v2.plan_adapter import director_text, plan_from_directors
from v2.ports import Conflict, RunStorePort
from v2.replay import Recording, list_recordings
from v2.schema import (
    ATTEMPT_STEPS, RUN_STEPS, STOPPED, AdText, Artifact, Attempt, BloomChoice, ModelCall, PictureChoice, Plan,
    RedoFrom, Review, RunRecord, RunSettings, StepRecord, StepStatus, VersionPlan, VersionRecord,
)
from v2.store import fail_in_flight
from v2.toolkit import Toolkit, make_toolkit

_log = logging.getLogger(__name__)
_CORE = ("picture", "compose", "publish")
_TRAILING = ("review", "layers")
_IN_FLIGHT = ("pending", "running")
ADJUST = "This is a finished Xero ad. Keep everything in it exactly the same; change only this: {instruction}"


def _steps(labels: list[tuple[str, str]]) -> list[StepRecord]:
    return [StepRecord(id=step_id, label=label) for step_id, label in labels]


def _version(rec: RunRecord, index: int) -> VersionRecord:
    for version in rec.versions:
        if version.index == index:
            return version
    raise KeyError(index)


def attempt_of(rec: RunRecord, v: int, n: int) -> Attempt:
    for attempt in _version(rec, v).attempts:
        if attempt.n == n:
            return attempt
    raise KeyError(n)


def _step(rec: RunRecord, step_id: str, v: int | None = None, n: int | None = None) -> StepRecord:
    steps = attempt_of(rec, v, n).steps if v is not None and n is not None else rec.steps
    return next(step for step in steps if step.id == step_id)


def _start(step: StepRecord) -> None:
    step.status = "running"
    step.started_at = time.time()
    step.secs = None
    step.error = None
    step.detail = ""


def _finish(step: StepRecord, status: StepStatus = "done", detail: str = "", *,
            error: str | None = None, output: Artifact | None = None) -> None:
    step.status, step.detail, step.error = status, detail, error
    if step.started_at is not None:
        step.secs = round(time.time() - step.started_at, 3)
    if output is not None:
        step.outputs.append(output)


def _new_try(version: VersionRecord, plan: VersionPlan, from_step: RedoFrom = "plan", *,
             instruction: str | None = None, based_on: int | None = None) -> Attempt:
    n = max((a.n for a in version.attempts), default=0) + 1
    attempt = Attempt(n=n, from_step=from_step, instruction=instruction, based_on=based_on,
                      plan=plan.model_copy(deep=True), steps=_steps(ATTEMPT_STEPS), created_at=time.time())
    version.attempts.append(attempt)
    version.current = n
    return attempt


def _close_plan_review(rec: RunRecord, review_status: StepStatus) -> None:
    """Close the plan-review step (done when approved, skipped in auto mode) and create every version
    with its first try."""
    _finish(_step(rec, "plan_review"), review_status)
    for i, plan in enumerate(rec.plan.versions):
        version = VersionRecord(index=i)
        _new_try(version, plan)
        rec.versions.append(version)


def _resume_stopped_trailing_steps(attempt: Attempt) -> None:
    """Set a finished try's Brand check / Editable layers that a restart stopped back to pending."""
    for step in attempt.steps:
        if step.id in _TRAILING and step.error == STOPPED:
            step.status, step.error = "pending", None
            if step.id == "layers":
                attempt.layers = "pending"


def _error(err: BaseException) -> str:
    return f"{type(err).__name__}: {err}"[:500]


def _asset_path(artifact: Artifact) -> Path:
    return config.GENERATED_DIR / artifact.url.removeprefix("/generated/")


class UnreadableImage(ValueError):
    """The uploaded ad's bytes are not an image Pillow can open (the API answers 422)."""


def _uploaded_image(data: bytes) -> Image.Image:
    try:
        with Image.open(BytesIO(data)) as image:
            return image.convert("RGBA")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as err:
        raise UnreadableImage("This file is not a readable image") from err


def _read_image(artifact: Artifact) -> Image.Image:
    with Image.open(_asset_path(artifact)) as image:
        return image.copy()


def _write_design(path: Path, record: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(record))
    temp.replace(path)


def _publish_files(design_id: str, v: int, n: int, image: Image.Image, rec: RunRecord, vp: VersionPlan) -> None:
    ads = config.GENERATED_DIR / "ads"
    ads.mkdir(parents=True, exist_ok=True)
    config.DESIGNS_DIR.mkdir(parents=True, exist_ok=True)
    image.save(ads / f"{design_id}.png")
    thumb = image.copy()
    thumb.thumbnail((480, 480))
    thumb.save(config.DESIGNS_DIR / f"{design_id}.png")
    record = shipped.design_record(design_id, f"Version {v + 1} · try {n}", image, rec.source.url,
                                   shipped.direction(vp, rec.plan, v))
    _write_design(config.DESIGNS_DIR / f"{design_id}.json", record)


def _write_design_field(design_id: str, field: str, value: dict) -> None:
    path = config.DESIGNS_DIR / f"{design_id}.json"
    record = json.loads(path.read_text())
    record[field] = value
    _write_design(path, record)


def replay_slot(rec: RunRecord, v: int, n: int, recording: Recording | None = None) -> int:
    attempt = attempt_of(rec, v, n)
    while attempt.from_step == "adjust" and attempt.based_on is not None:
        attempt = attempt_of(rec, v, attempt.based_on)
    return (recording or Recording(rec.settings.replay)).slot(v, attempt.n)


def _trailing_slot(rec: RunRecord, v: int, n: int, tk: Toolkit) -> int:
    """Which recorded version answers a try's Brand check and Editable layers (the version index when live)."""
    return replay_slot(rec, v, n, tk.recording) if tk.recording is not None else v


def changes_note(vp: VersionPlan, base_vp: VersionPlan, instruction: str | None) -> str:
    if instruction:
        return f"adjust: {instruction}"
    values = [
        ("background", vp.background_id, base_vp.background_id),
        ("bloom", vp.bloom, base_vp.bloom),
        ("logo", vp.logo_id, base_vp.logo_id),
        ("main picture", vp.picture, base_vp.picture),
        ("product screens", vp.product_ui_ids, base_vp.product_ui_ids),
        ("charms", vp.charm_ids, base_vp.charm_ids),
        ("headline", vp.text.headline, base_vp.text.headline),
        ("body", vp.text.body, base_vp.text.body),
        ("button", vp.text.cta, base_vp.text.cta),
    ]

    def display(choice: Any) -> str:
        if isinstance(choice, list):
            return ", ".join(choice) or "none"
        if isinstance(choice, PictureChoice):
            return choice.asset_id or choice.prompt or choice.source
        if isinstance(choice, BloomChoice):
            return f"{choice.asset_id}, {choice.colour}, {choice.role}"
        return str(choice) if choice else "none"

    return " · ".join(f"{label} → {display(value)}" for label, value, previous in values if value != previous)


def _try_note(rec: RunRecord, v: int, attempt: Attempt, base: Attempt | None) -> str:
    if base is not None:
        return changes_note(attempt.plan, base.plan, attempt.instruction)
    outputs = _step(rec, "plan").outputs
    if rec.settings.mode != "guided" or not outputs:
        return ""
    # The inspector keeps the original draft after the plan board edits the run's plan.
    original = Plan.model_validate_json(_asset_path(outputs[-1]).read_bytes())
    draft = original.versions[min(v, len(original.versions) - 1)]
    copy_outputs = _step(rec, "questions").outputs
    if copy_outputs:
        draft.text = AdText.model_validate_json(_asset_path(copy_outputs[-1]).read_bytes())
    return changes_note(attempt.plan, draft, attempt.instruction)


class Pipeline:
    def __init__(self, store: RunStorePort, toolkit_factory: Callable[..., Any] | None = None) -> None:
        self.store = store
        self.toolkit_factory = toolkit_factory or make_toolkit
        self._loops: dict[str, asyncio.Task] = {}
        self._dirty: set[str] = set()
        # (run_id, version, try) for a whole try; (run_id, version, try, "trailing") for a resumed
        # Brand check / Editable layers on a finished try.
        self._tries: dict[tuple[str, int, int] | tuple[str, int, int, str], asyncio.Task] = {}
        self._grids_lock = asyncio.Lock()

    def _spawn(self, run_id: str, work: Callable[..., Awaitable[None]], *args: Any) -> asyncio.Task:
        async def run() -> None:
            try:
                tk = self.toolkit_factory(self.store.get(run_id), self.store)
                with hook.use(tk.gateway):
                    await work(run_id, *args, tk)
            except Exception as err:
                _log.exception("Background task failed for ad set %s", run_id)
                await self.store.update(run_id, lambda r: fail_in_flight(r, _error(err)))

        return asyncio.create_task(run())

    def kick(self, run_id: str) -> None:
        """Make sure one advance loop runs for this run (never two)."""
        if run_id in self._loops:
            self._dirty.add(run_id)
            return
        task = self._spawn(run_id, self.advance)
        self._loops[run_id] = task
        task.add_done_callback(lambda done: self._loop_finished(run_id, done))

    def _loop_finished(self, run_id: str, task: asyncio.Task) -> None:
        self._loops.pop(run_id)
        # A request can arrive after advance returns but before this callback runs.
        if run_id in self._dirty:
            self._dirty.discard(run_id)
            if not task.cancelled():
                self.kick(run_id)

    async def advance(self, run_id: str, tk: Toolkit) -> None:
        while True:
            self._dirty.discard(run_id)
            rec = self.store.get(run_id)
            if rec.status in ("interrupted", "error"):
                return
            if _step(rec, "plan").status == "pending":
                await self._plan(run_id, tk)
                continue
            questions = _step(rec, "questions")
            answers_received = rec.plan is not None and rec.plan.answers is not None
            if answers_received and questions.status not in ("done", "skipped"):
                await self._rewrite_copy(run_id)
                continue
            if questions.status == "waiting":
                return
            if _step(rec, "plan_review").status == "pending":
                if rec.settings.mode == "guided":
                    await self.store.update(run_id, lambda r: _finish(_step(r, "plan_review"), "waiting"))
                    return
                await self.store.update(run_id, lambda r: _close_plan_review(r, "skipped"))
                continue
            self._start_pending_tries(run_id, rec)
            if run_id not in self._dirty:
                return

    def _start_pending_tries(self, run_id: str, rec: RunRecord) -> None:
        """Start one task per try with pending core steps, and one per finished try whose Brand check
        or Editable layers Resume set back to pending. A key already in _tries is never started twice."""
        for version in rec.versions:
            for attempt in version.attempts:
                v, n = version.index, attempt.n
                pending = {step.id for step in attempt.steps if step.status == "pending"}
                if pending & set(_CORE):
                    self._start_try_task((run_id, v, n), self._run_try, v, n)
                elif attempt.status == "done" and pending & set(_TRAILING):
                    self._start_try_task((run_id, v, n, "trailing"), self._resume_trailing, v, n)

    def _start_try_task(self, key: tuple, work: Callable[..., Awaitable[None]], v: int, n: int) -> None:
        if key in self._tries:
            return
        task = self._spawn(key[0], work, v, n)
        self._tries[key] = task
        task.add_done_callback(lambda _: self._tries.pop(key))

    async def create(self, image: bytes | None, ext: str, brief: str, settings: RunSettings) -> RunRecord:
        if settings.replay is not None:
            if settings.replay not in await asyncio.to_thread(list_recordings):
                raise hook.ReplayMiss(f"Unknown recording: {settings.replay}")
            image, _ = await asyncio.to_thread(Recording(settings.replay).upload)
        if image is None:
            raise ValueError("Add an ad")
        run_id = uuid4().hex[:10]
        upload = await asyncio.to_thread(_uploaded_image, image)
        source = await self.store.artifacts(run_id).save(upload, "image", "competitor ad")
        now = time.time()
        saved = await self.store.create(RunRecord(id=run_id, created_at=now, updated_at=now,
                                                 settings=settings, brief=brief, source=source, steps=_steps(RUN_STEPS)))
        self.kick(run_id)
        return saved

    def _sink(self, run_id: str, step_id: str, v: int | None = None, n: int | None = None) -> hook.CallSink:
        async def save(call: ModelCall) -> None:
            await self.store.update(run_id, lambda r: _step(r, step_id, v, n).calls.append(call))

        return save

    async def _fail_run_step(self, run_id: str, step_id: str, err: BaseException) -> None:
        def mutate(rec: RunRecord) -> None:
            _finish(_step(rec, step_id), "error", error=_error(err))
            # Pending downstream stages would make the store derive "running" after a failure.
            for step in rec.steps:
                if step.status == "pending":
                    _finish(step, "skipped")

        await self.store.update(run_id, mutate)

    async def _plan(self, run_id: str, tk: Toolkit) -> None:
        rec = await self.store.update(run_id, lambda r: _start(_step(r, "plan")))
        try:
            async with self._grids_lock:
                grids = await asyncio.to_thread(designer.grids)
            ref = await asyncio.to_thread(designer.flat, _asset_path(rec.source))
            version_count = rec.settings.versions
            sink = self._sink(run_id, "plan")
            # Let both director calls finish recording before the step can fail and be retried.
            bg, hi = await asyncio.gather(
                hook.scoped("plan.background", "director", sink, designer.background_director, ref, grids,
                            version_count),
                hook.scoped("plan.highlights", "director", sink, designer.highlights_director,
                            ref, grids, [rec.brief] if rec.brief.strip() else []),
                return_exceptions=True,
            )
            for result in (bg, hi):
                if isinstance(result, BaseException):
                    raise result
            plan = plan_from_directors(bg, hi, version_count)
            size = designer.canvas_size(ref)
            output = await self.store.artifacts(run_id).save(plan.model_dump(), "json", "plan", "plan")
        except Exception as err:
            await self._fail_run_step(run_id, "plan", err)
            return

        def mutate(r: RunRecord) -> None:
            r.plan, r.size = plan, size
            _finish(_step(r, "plan"), detail=f"{version_count} versions · {size}", output=output)
            questions = len(plan.questions)
            _finish(_step(r, "questions"), "waiting" if questions else "skipped",
                    f"{questions} questions" if questions else "")
            _step(r, "plan_review").status = "pending"

        await self.store.update(run_id, mutate)

    async def answer(self, run_id: str, answers: list[str]) -> RunRecord:
        def mutate(rec: RunRecord) -> None:
            questions = _step(rec, "questions")
            if questions.status != "waiting":
                raise Conflict("This ad set is not waiting for answers")
            rec.plan.answers = list(answers)
            questions.status = "pending"

        saved = await self.store.update(run_id, mutate)
        self.kick(run_id)
        return saved

    async def _rewrite_copy(self, run_id: str) -> None:
        rec = await self.store.update(run_id, lambda r: _start(_step(r, "questions")))
        plan = rec.plan
        answers = plan.answers
        revised, output = None, None
        try:
            if any(answer.strip() for answer in answers):
                ref = await asyncio.to_thread(designer.flat, _asset_path(rec.source))
                _, hi, text = shipped.to_shipped(plan.versions[0], plan)
                hi.update(text=text, questions=plan.questions)
                text = await hook.scoped("copy.rewrite", "copy", self._sink(run_id, "questions"),
                                         designer.rewrite_copy, ref, hi, answers)
                revised = director_text(text, plan.absent)
                output = await self.store.artifacts(run_id).save(revised.model_dump(), "json", "copy", "copy")
        except Exception as err:
            await self._fail_run_step(run_id, "questions", err)
            return

        def mutate(r: RunRecord) -> None:
            if revised is not None:
                for vp in r.plan.versions:
                    vp.text = revised.model_copy()
            _finish(_step(r, "questions"), detail="copy rewritten" if revised is not None else "no answers",
                    output=output)
            _step(r, "plan_review").status = "pending"

        await self.store.update(run_id, mutate)

    async def update_plan(self, run_id: str, plan: Plan) -> RunRecord:
        def mutate(rec: RunRecord) -> None:
            if rec.status != "waiting_plan":
                raise Conflict("This ad set is not waiting for plan review")
            rec.plan = plan.model_copy(deep=True)

        return await self.store.update(run_id, mutate)

    async def approve(self, run_id: str) -> RunRecord:
        def mutate(rec: RunRecord) -> None:
            if _step(rec, "plan_review").status != "waiting":
                raise Conflict("This ad set is not waiting for approval")
            _close_plan_review(rec, "done")

        saved = await self.store.update(run_id, mutate)
        self.kick(run_id)
        return saved

    async def redo(self, run_id: str, version: int, from_step: RedoFrom, *, plan: VersionPlan | None = None,
                   instruction: str | None = None, based_on: int | None = None) -> int:
        def mutate(rec: RunRecord) -> None:
            target = _version(rec, version)
            if any(step.id in _CORE and step.status in _IN_FLIGHT for a in target.attempts for step in a.steps):
                raise Conflict("This version is being made")
            base = attempt_of(rec, version, target.current if based_on is None else based_on)
            if from_step == "picture" and base.plan.picture.source != "generate":
                raise Conflict("New picture is only available for a generated picture")
            if from_step == "adjust" and (base.image is None or not (instruction or "").strip()):
                raise Conflict("Adjust needs a finished ad and an instruction")
            # A stopped run never advances; clear the stop so this try runs. Other versions keep their
            # stopped tries, and a version whose current try failed still leaves the run in "error" (Retry).
            if rec.error == STOPPED:
                rec.error = None
            _new_try(target, plan or base.plan, from_step, instruction=instruction, based_on=base.n)

        saved = await self.store.update(run_id, mutate)
        self.kick(run_id)
        return _version(saved, version).current

    async def use_attempt(self, run_id: str, version: int, attempt: int) -> RunRecord:
        def mutate(rec: RunRecord) -> None:
            if attempt_of(rec, version, attempt).status != "done":
                raise Conflict("Pick a finished try")
            _version(rec, version).current = attempt

        return await self.store.update(run_id, mutate)

    async def retry(self, run_id: str) -> RunRecord:
        def mutate(rec: RunRecord) -> None:
            if rec.status not in ("error", "interrupted"):
                raise Conflict("This ad set is not waiting for a retry")
            rec.error = None
            for step in rec.steps:
                if step.status == "error":
                    step.status, step.error = "pending", None
            for version in rec.versions:
                current = attempt_of(rec, version.index, version.current)
                if current.status == "error":
                    redo_from = "compose" if current.picture else current.from_step
                    _new_try(version, current.plan, redo_from, instruction=current.instruction, based_on=current.n)
                elif current.status == "done":
                    _resume_stopped_trailing_steps(current)

        saved = await self.store.update(run_id, mutate)
        self.kick(run_id)
        return saved

    async def _picture(self, rec: RunRecord, v: int, attempt: Attempt, base: Attempt | None, note: str) -> None:
        run_id, n = rec.id, attempt.n
        picture, status, detail = None, "done", ""
        # An Adjust try keeps no picture of its own; look through it to the try it adjusted.
        while base is not None and base.picture is None and base.from_step == "adjust" and base.based_on is not None:
            base = attempt_of(rec, v, base.based_on)
        # Redraw keeps the picture; Change choices keeps it when the picture choice is unchanged.
        reuses_base_picture = base is not None and base.picture is not None and (
            attempt.from_step == "compose"
            or (attempt.from_step == "plan" and base.plan.picture == attempt.plan.picture)
        )
        if attempt.from_step == "adjust" or attempt.plan.picture.source == "none":
            status, detail = "skipped", "not needed"
        elif reuses_base_picture:
            picture, detail = base.picture, f"reused try {base.n}"
        else:
            ref = await asyncio.to_thread(designer.flat, _asset_path(rec.source))
            style = await asyncio.to_thread(shipped.style_ad_image, rec.plan.style_ad)
            im = await hook.scoped("picture", "picture", self._sink(run_id, "picture", v, n),
                                   shipped.picture_request, ref, style, attempt.plan, version=v, attempt=n, note=note)
            picture = await self.store.artifacts(run_id).save(im, "image", "main picture")
            detail = f"{im.width}x{im.height}"

        def mutate(r: RunRecord) -> None:
            attempt_of(r, v, n).picture = picture
            _finish(_step(r, "picture", v, n), status, detail, output=picture)

        await self.store.update(run_id, mutate)

    async def _compose(self, rec: RunRecord, v: int, attempt: Attempt, base: Attempt | None,
                       note: str) -> tuple[Image.Image, Artifact]:
        run_id, n = rec.id, attempt.n
        if attempt.from_step == "adjust":
            # A resumed Adjust points to the stopped try, which never published an image.
            while base is not None and base.image is None and base.based_on is not None:
                base = attempt_of(rec, v, base.based_on)
            if base is None or base.image is None:
                raise ValueError("Adjust needs a finished ad")
            purpose = "adjust"
            images = [("ad", await asyncio.to_thread(_read_image, base.image))]
            prompt = ADJUST.format(instruction=attempt.instruction)
        else:
            purpose = "compose"
            ref = await asyncio.to_thread(designer.flat, _asset_path(rec.source))
            style = await asyncio.to_thread(shipped.style_ad_image, rec.plan.style_ad)
            picture = await asyncio.to_thread(_read_image, attempt.picture) if attempt.picture else None
            images, prompt = await asyncio.to_thread(shipped.compose_request, ref, style, attempt.plan, rec.plan, picture)
        im = await hook.scoped(purpose, "compose", self._sink(run_id, "compose", v, n),
                               designer.gpt_edit, images, prompt, rec.size, version=v, attempt=n, note=note)
        image = await asyncio.to_thread(im.convert, "RGB")
        output = await self.store.artifacts(run_id).save(image, "image", "finished ad")
        await self.store.update(run_id, lambda r: _finish(_step(r, "compose", v, n),
                                                          detail=f"{image.width}x{image.height}", output=output))
        return image, output

    async def _publish(self, rec: RunRecord, v: int, attempt: Attempt, image: Image.Image, output: Artifact) -> str:
        n = attempt.n
        design_id = f"d-run-{rec.id}-v{v + 1}-a{n}"
        await asyncio.to_thread(_publish_files, design_id, v, n, image, rec, attempt.plan)

        def mutate(r: RunRecord) -> None:
            saved = attempt_of(r, v, n)
            saved.image, saved.design_id, saved.status = output, design_id, "done"
            _finish(_step(r, "publish", v, n), detail=f"Version {v + 1} · try {n}", output=output)
            # Include both jobs in the restart sweep even if it happens just after publish.
            for step_id in ("review", "layers"):
                _start(_step(r, step_id, v, n))

        await self.store.update(rec.id, mutate)
        return design_id

    async def _fail_try(self, run_id: str, v: int, n: int, step_id: str, err: Exception) -> None:
        def mutate(rec: RunRecord) -> None:
            attempt = attempt_of(rec, v, n)
            attempt.status = "error"
            _finish(_step(rec, step_id, v, n), "error", error=_error(err))
            for step in attempt.steps:
                if step.status == "pending":
                    _finish(step, "skipped")
            attempt.layers = "failed"

        await self.store.update(run_id, mutate)

    async def _run_try(self, run_id: str, v: int, n: int, tk: Toolkit) -> None:
        step_id = "picture"
        try:
            rec = await self.store.update(run_id, lambda r: _start(_step(r, "picture", v, n)))
            attempt = attempt_of(rec, v, n)
            base = attempt_of(rec, v, attempt.based_on) if attempt.based_on is not None else None
            note = await asyncio.to_thread(_try_note, rec, v, attempt, base)
            await self._picture(rec, v, attempt, base, note)
            step_id = "compose"
            rec = await self.store.update(run_id, lambda r: _start(_step(r, "compose", v, n)))
            attempt = attempt_of(rec, v, n)
            image, output = await self._compose(rec, v, attempt, base, note)
            step_id = "publish"
            rec = await self.store.update(run_id, lambda r: _start(_step(r, "publish", v, n)))
            design_id = await self._publish(rec, v, attempt, image, output)
        except Exception as err:
            await self._fail_try(run_id, v, n, step_id, err)
            return

        slot = _trailing_slot(rec, v, n, tk)
        lock = asyncio.Lock()
        await asyncio.gather(
            self._trailing_step(rec, v, attempt, tk, design_id, slot, note, lock, "review"),
            self._trailing_step(rec, v, attempt, tk, design_id, slot, note, lock, "layers"),
        )

    async def _resume_trailing(self, run_id: str, v: int, n: int, tk: Toolkit) -> None:
        """Run again the Brand check / Editable layers that Resume set back to pending on a finished try."""
        rec = self.store.get(run_id)
        step_ids = [step.id for step in attempt_of(rec, v, n).steps if step.id in _TRAILING and step.status == "pending"]
        if not step_ids:
            return

        def start(r: RunRecord) -> None:
            for step_id in step_ids:
                _start(_step(r, step_id, v, n))

        rec = await self.store.update(run_id, start)
        attempt = attempt_of(rec, v, n)
        base = attempt_of(rec, v, attempt.based_on) if attempt.based_on is not None else None
        note = await asyncio.to_thread(_try_note, rec, v, attempt, base)
        slot = _trailing_slot(rec, v, n, tk)
        lock = asyncio.Lock()
        await asyncio.gather(*(
            self._trailing_step(rec, v, attempt, tk, attempt.design_id, slot, note, lock, step_id)
            for step_id in step_ids
        ))

    async def _trailing_step(self, rec: RunRecord, v: int, attempt: Attempt, tk: Toolkit, design_id: str,
                             slot: int, note: str, lock: asyncio.Lock, step_id: str) -> None:
        run_id, n = rec.id, attempt.n
        result, output, error = None, None, None
        detail = "not recorded"
        try:
            with hook.scope(step_id, step_id, self._sink(run_id, step_id, v, n), version=v, attempt=n, note=note):
                result = await (tk.review(design_id, slot) if step_id == "review"
                                else tk.split(design_id, attempt.plan, slot))
            if result is not None:
                field = "review" if step_id == "review" else "layout"
                payload = result.model_dump() if isinstance(result, Review) else result
                output = await self.store.artifacts(run_id).save(payload, "json", field, field)
                async with lock:
                    await asyncio.to_thread(_write_design_field, design_id, field, payload)
                if tk.recording is not None:
                    detail = "recorded result"
                elif isinstance(result, Review):
                    detail = f"{len(result.issues)} issues · {len(result.suggestions)} suggestions"
                else:
                    detail = f"{len(result.get('layers', []))} layers"
        except Exception as err:
            error = _error(err)
            detail = ""

        def mutate(r: RunRecord) -> None:
            saved = attempt_of(r, v, n)
            if step_id == "layers":
                saved.layers = "ready" if result is not None and error is None else "failed"
            elif error is None:
                saved.review = result
            status = "error" if error is not None else "skipped" if result is None else "done"
            _finish(_step(r, step_id, v, n), status, detail, error=error, output=output)

        await self.store.update(run_id, mutate)
