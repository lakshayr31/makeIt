import asyncio
import json
import shutil
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageChops

import config
from tests.fakes import ScriptedProvider, wait_for_run
from v2 import hook, replay
from v2.gateway import Gateway
from v2.pipeline import Pipeline, attempt_of
from v2.ports import Conflict
from v2.registry import Registry
from v2.schema import STOPPED, PictureChoice, Review, RunSettings
from v2.store import RunStore
from v2.toolkit import Toolkit


def step(record, step_id):
    return next(s for s in record.steps if s.id == step_id)


def artifact_path(artifact):
    return config.GENERATED_DIR / artifact.url.removeprefix("/generated/")


def input_file(call, label):
    return artifact_path(next(a for a in call.inputs if a.label == label))


async def wait_event(event):
    await asyncio.wait_for(event.wait(), 10)


async def cancel_pipeline(pipe):
    pipe._dirty.clear()
    tasks = [*pipe._loops.values(), *pipe._tries.values()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert not pipe._loops and not pipe._tries


class Runs:
    def __init__(self, store: RunStore):
        self.store = store
        self.script = ScriptedProvider({
            "plan.background": {"versions": [{"background": 1, "logo": 2}], "closest_xero_ads": ["2"]},
            "plan.highlights": {
                "present": ["headline", "picture"], "absent": ["button"],
                "main_picture": {"source": "generate_photo", "prompts": ["Someone working.", "A second scene."]},
                "text": {"headline": "Less admin.", "cta": "Ignore this button"},
            },
            "copy.rewrite": {"headline": "Try Xero free for 30 days.", "cta": "Try today"},
            "picture": Image.new("RGB", (40, 40), "#DB4527"),
            "compose": lambda s: Image.new("RGB", (600, 400), (s.attempt * 30, 40, s.version * 30)),
            "adjust": Image.new("RGB", (600, 400), "#123456"),
            "review": {"issues": ["Give the logo more space"]},
            "layers": {"layers": [{"id": "plate"}]},
        })
        self.split_gate = None
        self.pipelines = []
        self.pipe = self.new_pipeline()

    def new_pipeline(self):
        def toolkit(run, store):
            async def split(design_id, vp, slot):
                if self.split_gate is not None:
                    await self.split_gate(hook.current())
                return await hook.active().chat_json([{"role": "user", "content": "Read the text."}])

            async def review(design_id, slot):
                reply = await hook.active().chat_json([{"role": "user", "content": "Check the ad."}])
                return Review.model_validate(reply)

            gateway = Gateway(Registry.load(), run.settings, store.artifacts(run.id), self.script)
            return Toolkit(gateway, split, review)

        pipe = Pipeline(self.store, toolkit)
        self.pipelines.append(pipe)
        return pipe

    async def create(self, mode="guided", versions=2, brief=""):
        with BytesIO() as buf:
            Image.new("RGB", (45, 65), "white").save(buf, "PNG")
            return await self.pipe.create(buf.getvalue(), "png", brief, RunSettings(mode=mode, versions=versions))

    async def wait(self, run_id, state):
        predicate = state if callable(state) else lambda rec: rec.status == state
        return await wait_for_run(self.store, run_id, predicate)


@pytest.fixture
def run_store(tmp_path, monkeypatch):
    generated = tmp_path / "generated"
    monkeypatch.setattr(config, "GENERATED_DIR", generated)
    monkeypatch.setattr(config, "DESIGNS_DIR", tmp_path / "designs")
    monkeypatch.setattr(replay, "GENERATED_DIR", generated)
    return RunStore(generated / "v2runs")


@pytest.fixture
async def runs(run_store):
    fixture = Runs(run_store)
    try:
        yield fixture
    finally:
        for pipe in fixture.pipelines:
            await cancel_pipeline(pipe)


async def test_guided_run_pauses_then_makes(runs):
    run = await runs.create()
    waiting = await runs.wait(run.id, "waiting_plan")
    assert step(waiting, "questions").status == "skipped"
    assert step(waiting, "plan_review").status == "waiting"
    assert waiting.versions == []
    assert not waiting.plan.answers
    approved = await runs.pipe.approve(run.id)
    assert approved.status == "running"
    assert [v.current for v in approved.versions] == [1, 1]
    done = await runs.wait(run.id, "done")
    for version in done.versions:
        a = attempt_of(done, version.index, 1)
        design_id = f"d-run-{run.id}-v{version.index + 1}-a1"
        assert a.status == "done" and a.layers == "ready"
        assert a.design_id == design_id
        assert a.review.issues == ["Give the logo more space"]
        assert [s.status for s in a.steps] == ["done"] * 5
        record = json.loads((config.DESIGNS_DIR / f"{design_id}.json").read_text())
        assert set(record) == {"id", "name", "updated_at", "width", "height", "state", "layout",
                               "image", "inspiration", "review", "direction"}
        assert record["name"] == f"Version {version.index + 1} · try 1"
        assert record["inspiration"] == run.source.url
        assert record["layout"]["layers"] == [{"id": "plate"}]
        assert record["review"] == a.review.model_dump()
        assert record["state"] is None and (record["width"], record["height"]) == (600, 400)
        with Image.open(config.DESIGNS_DIR / f"{design_id}.png") as thumbnail:
            assert thumbnail.size == (480, 320)
        assert artifact_path(a.image).is_file()
        assert (config.GENERATED_DIR / "ads" / f"{design_id}.png").is_file()


async def test_empty_brief_sends_no_notes(runs):
    run = await runs.create(brief=" \t ")
    waiting = await runs.wait(run.id, "waiting_plan")
    highlights = next(c for c in step(waiting, "plan").calls if c.purpose == "plan.highlights")
    messages = input_file(highlights, "messages").read_text()
    assert "The Xero marketer has told us" not in messages
    assert "Look at every grid" in messages


async def test_questions_then_retry_after_failed_rewrite_still_rewrites(runs):
    runs.script.answers["plan.highlights"]["questions"] = ["Which offer should we use?"]
    runs.script.answers["copy.rewrite"] = RuntimeError("Could not rewrite")
    run = await runs.create(mode="auto")
    waiting = await runs.wait(run.id, "waiting_answers")
    assert waiting.plan.questions == ["Which offer should we use?"]
    assert waiting.versions == []
    await runs.pipe.answer(run.id, ["A free 30-day trial"])
    failed = await runs.wait(run.id, "error")
    assert failed.plan.answers == ["A free 30-day trial"]
    assert step(failed, "questions").calls[0].error == "RuntimeError: Could not rewrite"
    runs.script.answers["copy.rewrite"] = {"headline": "Try Xero free for 30 days.", "cta": "Try now"}
    await runs.pipe.retry(run.id)
    done = await runs.wait(run.id, "done")
    calls = step(done, "questions").calls
    assert [c.purpose for c in calls] == ["copy.rewrite", "copy.rewrite"]
    assert calls[0].error and calls[1].error is None
    assert "A free 30-day trial" in input_file(calls[1], "messages").read_text()
    assert step(done, "plan_review").status == "skipped"
    assert [a.plan.text.headline for v in done.versions for a in v.attempts] == ["Try Xero free for 30 days."] * 2
    assert all(a.plan.text.cta is None for v in done.versions for a in v.attempts)


async def test_two_concurrent_approves_one_conflict_one_make(runs):
    run = await runs.create()
    await runs.wait(run.id, "waiting_plan")
    results = await asyncio.gather(runs.pipe.approve(run.id), runs.pipe.approve(run.id), return_exceptions=True)
    assert sum(isinstance(result, Conflict) for result in results) == 1
    assert sum(getattr(result, "status", None) == "running" for result in results) == 1
    done = await runs.wait(run.id, "done")
    for version in done.versions:
        assert [a.n for a in version.attempts] == [1]
        assert len(step(attempt_of(done, version.index, 1), "compose").calls) == 1


async def test_status_never_done_between_approve_and_first_try(runs, monkeypatch):
    snapshots = []
    update = runs.store.update

    async def capture(*args, **kwargs):
        saved = await update(*args, **kwargs)
        snapshots.append(saved)
        return saved

    monkeypatch.setattr(runs.store, "update", capture)
    run = await runs.create()
    await runs.wait(run.id, "waiting_plan")
    approved = await runs.pipe.approve(run.id)
    done = await runs.wait(run.id, "done")
    window = [r for r in snapshots if r.id == run.id and approved.seq <= r.seq < done.seq]
    assert [r.seq for r in window] == list(range(approved.seq, done.seq))
    assert all(r.status == "running" and len(r.versions) == 2 for r in window)
    assert all(step(attempt_of(window[0], v, 1), "picture").status == "pending" for v in range(2))


async def test_plan_edit_changes_compose_inputs(runs, data_root):
    path = data_root / "assets/brand-kit/_originals/24_Background_Templates/02_template.png"
    original = path.read_bytes()
    colour = (212, 19, 86)
    compose = runs.script.answers["compose"]
    notes = {}

    def record_note(scope):
        notes[scope.version] = scope.note
        return compose(scope)

    runs.script.answers["compose"] = record_note
    Image.new("RGB", (64, 64), colour).save(path)
    try:
        run = await runs.create()
        waiting = await runs.wait(run.id, "waiting_plan")
        waiting.plan.versions[1].background_id = "background_template-02"
        await runs.pipe.update_plan(run.id, waiting.plan)
        await runs.pipe.approve(run.id)
        done = await runs.wait(run.id, "done")
        for v, expected in enumerate(((238, 238, 238), colour)):
            call = step(attempt_of(done, v, 1), "compose").calls[0]
            with Image.open(input_file(call, "background")) as image:
                assert image.getpixel((0, 0)) == expected
        assert notes == {0: "", 1: "background → background_template-02"}
    finally:
        path.write_bytes(original)


async def test_typed_button_overrides_absent(runs):
    run = await runs.create()
    waiting = await runs.wait(run.id, "waiting_plan")
    waiting.plan.versions[0].text.cta = "Book a demo"
    await runs.pipe.update_plan(run.id, waiting.plan)
    await runs.pipe.approve(run.id)
    done = await runs.wait(run.id, "done")
    prompts = [input_file(step(attempt_of(done, v, 1), "compose").calls[0], "prompt").read_text() for v in range(2)]
    assert 'button (navy pill, white label): "Book a demo"' in prompts[0]
    assert "It does NOT contain: button" not in prompts[0]
    assert "It does NOT contain: button" in prompts[1]
    assert "Book a demo" not in prompts[1]
    assert done.plan.absent == ["button"]


async def test_redo_touches_only_that_version(runs):
    run = await runs.create(mode="auto", versions=3)
    old = await runs.wait(run.id, "done")
    assert await runs.pipe.redo(run.id, 0, "compose") == 2
    done = await runs.wait(run.id, "done")
    original, redraw = done.versions[0].attempts
    assert done.versions[1:] == old.versions[1:]
    assert original == old.versions[0].attempts[0]
    assert redraw.picture == original.picture
    assert step(redraw, "picture").detail == "reused try 1"
    assert not step(redraw, "picture").calls
    assert redraw.design_id != original.design_id
    assert runs.store.hidden_design_ids() == {original.design_id}
    picked = await runs.pipe.use_attempt(run.id, 0, 1)
    assert picked.versions[0].current == 1
    assert picked.versions[0].attempts == done.versions[0].attempts
    assert runs.store.hidden_design_ids() == {redraw.design_id}


async def test_redo_while_trailing_steps_run(runs):
    split_entered, release_split = asyncio.Event(), asyncio.Event()

    async def hold(scope):
        if scope.version == 0 and scope.attempt == 1:
            split_entered.set()
            await release_split.wait()

    runs.split_gate = hold
    run = await runs.create(mode="auto", versions=1)
    await wait_event(split_entered)
    first = await runs.wait(run.id, lambda r: step(attempt_of(r, 0, 1), "review").status == "done")
    assert attempt_of(first, 0, 1).status == "done"
    assert step(attempt_of(first, 0, 1), "layers").status == "running"
    assert await runs.pipe.redo(run.id, 0, "compose") == 2
    second = await runs.wait(run.id, lambda r: r.versions[0].current == 2 and
                             all(s.status in ("done", "skipped") for s in attempt_of(r, 0, 2).steps))
    assert second.status == "running"
    assert not step(attempt_of(second, 0, 1), "layers").calls
    release_split.set()
    done = await runs.wait(run.id, "done")
    a1, a2 = done.versions[0].attempts
    first_call = step(a1, "layers").calls[0]
    second_call = step(a2, "layers").calls[0]
    assert first_call.id != second_call.id
    assert a1.layers == a2.layers == "ready"
    assert a2 == attempt_of(second, 0, 2)


async def test_adjust_sends_try_image_and_instruction(runs):
    run = await runs.create(mode="auto", versions=1)
    first = await runs.wait(run.id, "done")
    a1 = attempt_of(first, 0, 1)
    await runs.pipe.redo(run.id, 0, "compose")
    second = await runs.wait(run.id, "done")
    a2 = attempt_of(second, 0, 2)
    assert a1.image.name != a2.image.name
    await runs.pipe.redo(run.id, 0, "adjust", instruction="Make the button pink", based_on=1)
    done = await runs.wait(run.id, "done")
    adjust = attempt_of(done, 0, 3)
    assert adjust.plan == a1.plan
    assert adjust.based_on == 1
    assert step(adjust, "picture").status == "skipped"
    call, = step(adjust, "compose").calls
    assert call.purpose == "adjust"
    assert [a.label for a in call.inputs] == ["ad", "prompt"]
    assert input_file(call, "ad").read_bytes() == artifact_path(a1.image).read_bytes()
    assert input_file(call, "prompt").read_text().endswith("change only this: Make the button pink")


async def test_restart_mid_redo_on_done_run_then_resume(runs):
    run = await runs.create(mode="auto")
    old = await runs.wait(run.id, "done")
    entered, hold = asyncio.Event(), asyncio.Event()
    original = runs.script.answers["compose"]

    async def blocked(scope):
        entered.set()
        await hold.wait()

    runs.script.answers["compose"] = blocked
    assert await runs.pipe.redo(run.id, 0, "compose") == 2
    await wait_event(entered)
    active = runs.store.get(run.id)
    assert active.status == "running"
    with pytest.raises(Conflict):
        await runs.pipe.redo(run.id, 0, "compose")
    await cancel_pipeline(runs.pipe)
    runs.store = RunStore(runs.store.root)
    runs.store.load_all()
    runs.pipe = runs.new_pipeline()
    stopped = runs.store.get(run.id)
    a2 = attempt_of(stopped, 0, 2)
    assert stopped.status == "interrupted"
    assert a2.status == "error"
    assert step(a2, "compose").error == STOPPED
    assert step(a2, "compose").calls[0].error == "cancelled"
    assert stopped.versions[1] == old.versions[1]
    runs.script.answers["compose"] = original
    await runs.pipe.retry(run.id)
    done = await runs.wait(run.id, "done")
    resumed = attempt_of(done, 0, 3)
    assert resumed.based_on == 2 and resumed.status == "done"
    assert resumed.picture == a2.picture
    assert attempt_of(done, 0, 2) == a2
    assert done.versions[1] == old.versions[1]


async def test_every_call_recorded_on_its_step(runs):
    runs.script.answers["plan.highlights"]["questions"] = ["What should the offer be?"]
    run = await runs.create(mode="auto")
    await runs.wait(run.id, "waiting_answers")
    await runs.pipe.answer(run.id, ["A trial"])
    done = await runs.wait(run.id, "done")
    assert {c.purpose for c in step(done, "plan").calls} == {"plan.background", "plan.highlights"}
    assert [c.purpose for c in step(done, "questions").calls] == ["copy.rewrite"]
    assert not step(done, "plan_review").calls
    all_steps = done.steps.copy()
    for v in done.versions:
        attempt, = v.attempts
        assert [[c.purpose for c in s.calls] for s in attempt.steps] == [
            ["picture"], ["compose"], [], ["review"], ["layers"],
        ]
        all_steps.extend(attempt.steps)
    calls = [c for s in all_steps for c in s.calls]
    assert len({c.id for c in calls}) == len(calls) == 11
    for call in calls:
        assert call.error is None and call.secs >= 0
        assert call.inputs and call.outputs
        assert all(artifact_path(artifact).is_file() for artifact in [*call.inputs, *call.outputs])


async def test_change_choices_only_remakes_a_changed_picture(runs):
    run = await runs.create(mode="auto", versions=1)
    old = await runs.wait(run.id, "done")
    edited = attempt_of(old, 0, 1).plan.model_copy(deep=True)
    edited.text.headline = "A new headline."
    await runs.pipe.redo(run.id, 0, "plan", plan=edited)
    done = await runs.wait(run.id, "done")
    assert step(attempt_of(done, 0, 2), "picture").detail == "reused try 1"
    edited.picture = PictureChoice(source="generate", kind="object", prompt="A notebook on a desk.")
    await runs.pipe.redo(run.id, 0, "plan", plan=edited)
    updated = await runs.wait(run.id, "done")
    call, = step(attempt_of(updated, 0, 3), "picture").calls
    assert "A notebook on a desk." in input_file(call, "prompt").read_text()
    assert updated.plan == old.plan


async def test_failed_plan_can_retry(runs):
    original = runs.script.answers["plan.background"]
    runs.script.answers["plan.background"] = RuntimeError("No layout this time")
    run = await runs.create(versions=1)
    failed = await runs.wait(run.id, "error")
    assert step(failed, "plan").error == "RuntimeError: No layout this time"
    assert {c.purpose for c in step(failed, "plan").calls} == {"plan.background", "plan.highlights"}
    runs.script.answers["plan.background"] = original
    await runs.pipe.retry(run.id)
    waiting = await runs.wait(run.id, "waiting_plan")
    assert step(waiting, "plan").error is None
    assert len(step(waiting, "plan").calls) == 4


@pytest.mark.parametrize(("recording_id", "has_picture"), [("360787a60d", True), ("e2d3f40e9b", False)])
async def test_replay_recording_end_to_end(run_store, monkeypatch, recording_id, has_picture):
    source = Path(__file__).resolve().parents[1] / "generated" / "recordings" / recording_id
    if not source.is_dir():
        pytest.skip(f"Local recording {recording_id} is absent from backend/generated/recordings")
    shutil.copytree(source, config.GENERATED_DIR / "recordings" / recording_id)
    monkeypatch.setenv("MAKEIT_REPLAY_DELAY", "0")
    pipe = Pipeline(run_store)
    try:
        run = await pipe.create(None, "png", "", RunSettings(replay=recording_id, versions=3))
        waiting = await wait_for_run(run_store, run.id, lambda r: r.status in ("waiting_plan", "error"))
        assert waiting.status == "waiting_plan", step(waiting, "plan").error
        await pipe.approve(run.id)
        done = await wait_for_run(run_store, run.id, lambda r: r.status in ("done", "error"))
    finally:
        await cancel_pipeline(pipe)

    assert done.status == "done"
    plan_calls = step(done, "plan").calls
    assert {c.purpose for c in plan_calls} == {"plan.background", "plan.highlights"}
    assert all(c.replayed and c.error is None for c in plan_calls)
    assert len(done.versions) == 3
    for version in done.versions:
        number = version.index + 1
        attempt, = version.attempts
        design_id = attempt.design_id
        assert design_id == f"d-run-{run.id}-v{number}-a1"
        assert attempt.status == "done"
        assert step(attempt, "publish").status == "done"
        picture = step(attempt, "picture")
        if has_picture:
            call, = picture.calls
            assert picture.status == "done"
            assert call.purpose == "picture" and call.replayed and call.error is None
        else:
            assert picture.status == "skipped" and picture.detail == "not needed"
            assert not picture.calls
            assert attempt.picture is None

        assert step(attempt, "compose").status == "done"
        compose, = step(attempt, "compose").calls
        assert compose.purpose == "compose" and compose.replayed and compose.error is None
        saved_design = json.loads((config.DESIGNS_DIR / f"{design_id}.json").read_text())
        assert saved_design["name"] == f"Version {number} · try 1"
        recorded = json.loads((source / f"design_{number}.json").read_text())
        for step_id, found in (
            ("review", recorded.get("review") is not None),
            ("layers", recorded.get("layout") is not None and (source / f"layers_{number}").is_dir()),
        ):
            trailing = step(attempt, step_id)
            assert (trailing.status, trailing.detail) == (("done", "recorded result") if found
                                                          else ("skipped", "not recorded"))

        published = config.GENERATED_DIR / "ads" / f"{design_id}.png"
        with (Image.open(artifact_path(compose.outputs[0])) as output,
              Image.open(source / f"final_{number}.png") as original,
              Image.open(published) as design):
            assert output.size == original.size == design.size
            assert ImageChops.difference(output.convert("RGB"), original.convert("RGB")).getbbox()
            assert not ImageChops.difference(output.convert("RGB"), design.convert("RGB")).getbbox()


async def restart(runs):
    """Simulate a server restart: stop every task, reload the store from disk, start a new pipeline."""
    await cancel_pipeline(runs.pipe)
    runs.store = RunStore(runs.store.root)
    runs.store.load_all()
    runs.pipe = runs.new_pipeline()
    return runs.store


async def test_redo_on_stopped_run_starts_the_new_try(runs):
    entered = asyncio.Event()
    original = runs.script.answers["compose"]

    async def blocked(scope):
        entered.set()
        await asyncio.Event().wait()

    runs.script.answers["compose"] = blocked
    run = await runs.create(mode="auto")
    await wait_event(entered)
    stopped = (await restart(runs)).get(run.id)
    assert stopped.status == "interrupted"
    assert [attempt_of(stopped, v, 1).status for v in range(2)] == ["error", "error"]
    runs.script.answers["compose"] = original
    assert await runs.pipe.redo(run.id, 0, "compose") == 2
    settled = await runs.wait(run.id, lambda r: r.status not in ("running", "interrupted"))
    redraw = attempt_of(settled, 0, 2)
    assert redraw.status == "done"
    assert [s.status for s in redraw.steps] == ["done"] * 5
    assert settled.error is None
    # Version 2 keeps its stopped try, so the run offers Retry for it.
    assert settled.status == "error"
    assert settled.versions[1] == stopped.versions[1]


async def test_redraw_of_an_adjusted_try_reuses_its_picture(runs):
    run = await runs.create(mode="auto", versions=1)
    first = await runs.wait(run.id, "done")
    await runs.pipe.redo(run.id, 0, "adjust", instruction="Make the button pink")
    adjusted = await runs.wait(run.id, lambda r: r.status == "done" and r.versions[0].current == 2)
    assert attempt_of(adjusted, 0, 2).picture is None
    assert await runs.pipe.redo(run.id, 0, "compose", based_on=2) == 3
    done = await runs.wait(run.id, lambda r: r.status == "done" and r.versions[0].current == 3)
    redraw = attempt_of(done, 0, 3)
    assert step(redraw, "picture").detail == "reused try 1"
    assert redraw.picture == attempt_of(first, 0, 1).picture
    picture_calls = [c for a in done.versions[0].attempts for s in a.steps for c in s.calls if c.purpose == "picture"]
    assert len(picture_calls) == 1


async def test_resume_reruns_stopped_layers_on_a_finished_try(runs):
    split_entered = asyncio.Event()

    async def hold(scope):
        split_entered.set()
        await asyncio.Event().wait()

    runs.split_gate = hold
    run = await runs.create(mode="auto", versions=1)
    await wait_event(split_entered)
    await runs.wait(run.id, lambda r: step(attempt_of(r, 0, 1), "review").status == "done")
    stopped = (await restart(runs)).get(run.id)
    a1 = attempt_of(stopped, 0, 1)
    assert stopped.status == "interrupted"
    assert a1.status == "done" and a1.layers == "failed"
    assert step(a1, "layers").error == STOPPED

    # Resume runs layers again; a second restart while it runs stops it again.
    split_entered.clear()
    await runs.pipe.retry(run.id)
    await wait_event(split_entered)
    again = (await restart(runs)).get(run.id)
    assert again.status == "interrupted"
    assert attempt_of(again, 0, 1).layers == "failed"
    assert step(attempt_of(again, 0, 1), "layers").error == STOPPED

    runs.split_gate = None
    await runs.pipe.retry(run.id)
    done = await runs.wait(run.id, "done")
    resumed = attempt_of(done, 0, 1)
    assert [a.n for a in done.versions[0].attempts] == [1]
    assert resumed.layers == "ready"
    assert (step(resumed, "layers").status, step(resumed, "layers").error) == ("done", None)
    assert [c.error for c in step(resumed, "layers").calls] == [None]
    assert len(step(resumed, "compose").calls) == 1
    assert step(resumed, "review") == step(a1, "review")
    record = json.loads((config.DESIGNS_DIR / f"{resumed.design_id}.json").read_text())
    assert record["layout"]["layers"] == [{"id": "plate"}]
