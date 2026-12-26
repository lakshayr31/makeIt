import asyncio
import hashlib
import io
import re
import threading

import pytest
from PIL import Image
from pydantic import ValidationError

from v2 import store as store_module
from v2.ports import Conflict
from v2.schema import (
    ATTEMPT_STEPS,
    RUN_STEPS,
    STOPPED,
    AdText,
    Artifact,
    Attempt,
    ModelCall,
    PictureChoice,
    Plan,
    RunRecord,
    RunSettings,
    StepRecord,
    VersionPlan,
    VersionRecord,
)
from v2.store import RunStore, derive_status, fail_in_flight


def _image(name):
    return Artifact(name=name, url=f"/generated/{name}", kind="image")


def _record(run_id="run", created_at=1):
    return RunRecord(
        id=run_id,
        created_at=created_at,
        updated_at=created_at,
        status="done",
        settings=RunSettings(),
        source=_image("source.png"),
        steps=[StepRecord(id=step_id, label=label, status="done") for step_id, label in RUN_STEPS],
    )


def _attempt(n, status="done", **kwargs):
    return Attempt(
        n=n,
        from_step="plan" if n == 1 else "compose",
        plan=VersionPlan(logo_id="logo-01", picture=PictureChoice(source="none"), text=AdText()),
        status=status,
        steps=[
            StepRecord(id=step_id, label=label, status="done")
            for step_id, label in ATTEMPT_STEPS
        ],
        layers="ready",
        created_at=n,
        **kwargs,
    )


def _redo_record():
    record = _record()
    active = _attempt(2, "running")
    active.steps[1].status = "running"
    active.steps[1].started_at = 2
    active.steps[2].status = "pending"
    active.steps[3].status = "pending"
    active.steps[4].status = "pending"
    record.versions = [VersionRecord(index=0, current=2, attempts=[_attempt(1), active])]
    return record


@pytest.mark.parametrize(
    ("questions", "plan_review", "run_error", "plan_step", "try_step", "try_status", "current", "expected"),
    [
        ("waiting", "waiting", STOPPED, "pending", "running", "error", 2, "waiting_answers"),
        ("done", "waiting", STOPPED, "pending", "running", "error", 2, "waiting_plan"),
        ("done", "done", STOPPED, "pending", "running", "error", 2, "interrupted"),
        ("done", "done", "boom", "error", "running", "error", 2, "running"),
        ("done", "done", None, "pending", "done", "error", 2, "running"),
        ("done", "done", None, "done", "pending", "done", 2, "running"),
        ("done", "done", "boom", "done", "done", "done", 2, "error"),
        ("done", "done", None, "error", "done", "done", 2, "error"),
        ("done", "done", None, "done", "done", "error", 2, "error"),
        ("done", "done", None, "done", "done", "error", 99, "error"),
        ("done", "done", None, "done", "done", "error", 1, "done"),
        ("done", "done", None, "done", "error", "done", 2, "done"),
        ("done", "done", None, "done", "done", "done", 2, "done"),
    ],
)
def test_derive_status_table(questions, plan_review, run_error, plan_step, try_step, try_status, current, expected):
    record = _record()
    record.steps[0].status = plan_step
    record.steps[1].status = questions
    record.steps[2].status = plan_review
    record.error = run_error
    second = _attempt(2, try_status)
    second.steps[3].status = try_step
    record.versions = [VersionRecord(index=0, current=current, attempts=[_attempt(1), second])]
    before = record.model_copy(deep=True)

    assert derive_status(record) == expected
    assert record == before


async def test_restart_sweeps_tries_on_done_run(tmp_path):
    store = RunStore(tmp_path)
    redo = _redo_record()
    record = _record()
    record.versions = [VersionRecord(index=0, attempts=[redo.versions[0].attempts[0]])]
    finished = await store.create(record)
    assert finished.status == "done"
    before = await store.update(record.id, lambda rec: setattr(rec, "versions", redo.versions))
    assert before.status == "running"
    # The sweep must also recover a record whose persisted top-level status is stale.
    path = tmp_path / record.id / "run.json"
    path.write_text(before.model_copy(update={"status": "done"}).model_dump_json(), encoding="utf-8")

    restarted = RunStore(tmp_path)
    restarted.load_all()
    after = restarted.get(before.id)
    first, second = after.versions[0].attempts
    assert after.status == "interrupted"
    assert after.error == STOPPED
    assert after.seq == before.seq + 1
    assert after.updated_at >= before.updated_at
    assert first == before.versions[0].attempts[0]
    assert second.status == "error"
    assert [step.status for step in second.steps] == ["done", "error", "skipped", "skipped", "skipped"]
    assert second.steps[1].error == STOPPED
    assert second.steps[1].started_at == 2
    assert second.steps[1].secs is None

    fresh = RunStore(tmp_path)
    fresh.load_all()
    assert fresh.get(before.id) == after


@pytest.mark.parametrize(("step", "expected"), [(1, "waiting_answers"), (2, "waiting_plan")])
async def test_restart_keeps_paused_run(tmp_path, step, expected):
    store = RunStore(tmp_path)
    record = _record()
    record.seq = 7
    record.steps[step].status = "waiting"
    before = await store.create(record)
    assert before.status == expected
    path = tmp_path / record.id / "run.json"
    original_bytes = path.read_bytes()

    restarted = RunStore(tmp_path)
    restarted.load_all()

    assert restarted.get(record.id) == before
    assert restarted.get(record.id).seq == 7
    assert path.read_bytes() == original_bytes


def test_crash_message_marks_run_error():
    record = _redo_record()

    fail_in_flight(record, "RuntimeError: boom")

    assert record.status == "error"
    assert record.error == "RuntimeError: boom"
    assert record.versions[0].attempts[1].steps[1].error == record.error


def test_restart_preserves_pending_run_steps():
    record = _record()
    running, *pending = record.steps
    running.status, running.secs = "running", 1.5
    for step in pending:
        step.status = "pending"

    fail_in_flight(record)

    assert record.status == "interrupted"
    assert (running.status, running.error, running.secs) == ("error", STOPPED, 1.5)
    assert [step.status for step in pending] == ["pending", "pending"]


@pytest.mark.parametrize("trailing_status", ["running", "pending"])
def test_restart_sweeps_trailing_step_on_done_try(trailing_status):
    record = _record()
    attempt = _attempt(1)
    attempt.layers = "pending"
    attempt.steps[4].status = trailing_status
    record.versions = [VersionRecord(index=0, attempts=[attempt])]

    fail_in_flight(record)

    assert record.status == "interrupted"
    assert attempt.status == "done"
    assert attempt.steps[4].status == "error"
    assert attempt.steps[4].error == STOPPED
    assert attempt.layers == "failed"
    assert attempt.steps[3].status == "done"


async def test_load_all_skips_invalid_record(tmp_path, caplog):
    store = RunStore(tmp_path)
    before = await store.create(_record())
    invalid = tmp_path / "invalid" / "run.json"
    invalid.parent.mkdir()
    invalid.write_text("{")

    restarted = RunStore(tmp_path)
    restarted.load_all()

    assert str(invalid) in caplog.text
    assert "Invalid JSON" in caplog.text
    assert [run.id for run in restarted.list()] == [before.id]


async def test_conflict_writes_nothing(tmp_path):
    store = RunStore(tmp_path)
    before = await store.create(_record())
    path = tmp_path / before.id / "run.json"
    original_bytes = path.read_bytes()
    conflict = Conflict("already running")

    def mutate(record):
        record.steps[0].status = "running"
        raise conflict

    with pytest.raises(Conflict) as caught:
        await store.update(before.id, mutate)
    assert caught.value is conflict
    assert store.get(before.id) == before
    assert store.get(before.id).seq == before.seq
    assert path.read_bytes() == original_bytes


async def test_invalid_update_writes_nothing(tmp_path):
    store = RunStore(tmp_path)
    before = await store.create(_record())
    path = tmp_path / before.id / "run.json"
    original_bytes = path.read_bytes()

    with pytest.raises(ValidationError):
        await store.update(before.id, lambda rec: setattr(rec.settings, "versions", 0))

    assert store.get(before.id) == before
    assert path.read_bytes() == original_bytes


async def test_cancelled_update_commits_before_next_update(tmp_path, monkeypatch):
    store = RunStore(tmp_path)
    record = await store.create(_record())
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    atomic_write = store_module._atomic_write

    def block_first_write(path, data):
        if RunRecord.model_validate_json(data).seq == 1 and not release.is_set():
            loop.call_soon_threadsafe(started.set)
            assert release.wait(2)
        atomic_write(path, data)

    monkeypatch.setattr(store_module, "_atomic_write", block_first_write)
    first = asyncio.create_task(store.update(record.id, lambda rec: setattr(rec, "brief", "first")))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        first.cancel()
        await asyncio.sleep(0)
        second = asyncio.create_task(store.update(record.id, lambda rec: setattr(rec, "brief", rec.brief + " second")))
        await asyncio.sleep(0)
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await first
    saved = await asyncio.wait_for(second, timeout=1)
    assert (saved.seq, saved.brief) == (2, "first second")
    assert store.get(record.id) == saved
    assert RunRecord.model_validate_json((tmp_path / record.id / "run.json").read_bytes()) == saved


async def test_create_and_get_return_independent_snapshots(tmp_path):
    store = RunStore(tmp_path)
    original = _record()
    original.status = "error"
    created = await store.create(original)
    fetched = store.get(original.id)
    assert fetched == created
    assert fetched.status == "done"
    assert original.status == "error"

    original.steps[0].detail = "input"
    created.steps[0].detail = "create output"
    fetched.steps[0].detail = "get output"

    assert store.get(original.id).steps[0].detail == ""
    with pytest.raises(ValueError):
        await store.create(original)


async def test_unknown_run_raises_key_error(tmp_path):
    store = RunStore(tmp_path)
    with pytest.raises(KeyError, match="missing"):
        store.get("missing")
    with pytest.raises(KeyError, match="missing"):
        await store.update("missing", lambda rec: None)
    with pytest.raises(KeyError, match="missing"):
        store.watch("missing")


async def test_watch_does_not_block_update(tmp_path):
    store = RunStore(tmp_path)
    record = await store.create(_record())
    watcher = store.watch(record.id)
    try:
        assert await anext(watcher) == record

        async def update_twenty_times():
            for _ in range(20):
                await store.update(record.id, lambda rec: setattr(rec, "brief", str(rec.seq + 1)))

        await asyncio.wait_for(update_twenty_times(), timeout=1)
        latest = await asyncio.wait_for(anext(watcher), timeout=1)
        assert latest == store.get(record.id)
        assert latest.seq == 20
        assert latest.brief == "20"
    finally:
        await watcher.aclose()


async def test_watch_wakes_then_yields_keepalive_when_quiet(tmp_path, monkeypatch):
    store = RunStore(tmp_path)
    record = await store.create(_record())
    watcher = store.watch(record.id)
    try:
        assert await anext(watcher) == record
        waiting = asyncio.create_task(anext(watcher))
        await asyncio.sleep(0)
        saved = await store.update(record.id, lambda rec: setattr(rec, "brief", "next"))
        assert await asyncio.wait_for(waiting, timeout=1) == saved
        monkeypatch.setattr(store_module, "KEEPALIVE_SECS", 0.01)
        assert await asyncio.wait_for(anext(watcher), timeout=1) is None
    finally:
        await watcher.aclose()


async def test_list(tmp_path):
    store = RunStore(tmp_path)
    planned = _record("planned", created_at=2)
    planned.plan = Plan(versions=[_attempt(1).plan, _attempt(2).plan])
    finished = _record("finished", created_at=3)
    old = _attempt(1, image=_image("old.png"))
    current = _attempt(2, image=_image("new.png"))
    finished.versions = [VersionRecord(index=0, current=2, attempts=[old, current])]
    for step, cost in [(finished.steps[0], 0.125), (old.steps[0], 0.25), (current.steps[0], 0.5),
                       (current.steps[1], None), (planned.steps[0], 0.0)]:
        step.calls.append(ModelCall(
            id=step.id, purpose="test", step=step.id, provider="fake", model="fake",
            started_at=0, cost_usd=cost,
        ))
    await store.create(finished)
    await store.create(_record("unplanned"))
    await store.create(planned)

    summaries = store.list()

    assert [summary.id for summary in summaries] == ["finished", "planned", "unplanned"]
    assert [summary.versions for summary in summaries] == [1, 2, 3]
    assert [summary.cost_usd for summary in summaries] == [0.875, 0.0, None]
    assert [summary.thumbnail for summary in summaries] == [current.image.url, None, None]
    assert summaries[0].source_url == finished.source.url
    await store.update(finished.id, lambda rec: setattr(rec.versions[0], "current", 1))
    assert store.list()[0].thumbnail == old.image.url


async def test_hidden_design_ids(tmp_path):
    store = RunStore(tmp_path)
    record = _record()
    record.versions = [
        VersionRecord(index=0, current=1, attempts=[
            _attempt(1, design_id="v1-a1"), _attempt(2, design_id="v1-a2"),
        ]),
        VersionRecord(index=1, current=3, attempts=[
            _attempt(2, design_id="v2-a2"), _attempt(1, design_id="v2-a1"), _attempt(3, "error"),
        ]),
        VersionRecord(index=2, attempts=[_attempt(1)]),
    ]
    await store.create(record)

    assert store.hidden_design_ids() == {"v1-a2", "v2-a1"}


async def test_artifact_dedupe(tmp_path):
    store = RunStore(tmp_path)
    sink = store.artifacts("before-create")
    image = Image.new("RGB", (3, 2), "red")
    png = io.BytesIO()
    image.save(png, format="PNG")
    expected_bytes = png.getvalue()
    expected_name = f"img-{hashlib.sha1(expected_bytes).hexdigest()[:12]}.png"
    first = await sink.save(image, "image", "input")
    folder = tmp_path / "before-create" / "artifacts"
    path = folder / expected_name
    mtime_ns = path.stat().st_mtime_ns
    second = await sink.save(expected_bytes, "image", "output")

    assert first == Artifact(
        name=expected_name, url=f"/generated/v2runs/before-create/artifacts/{expected_name}",
        label="input", kind="image",
    )
    assert second.url == first.url
    assert second.label == "output"
    assert list(folder.iterdir()) == [path]
    assert path.stat().st_mtime_ns == mtime_ns
    assert path.read_bytes() == expected_bytes


async def test_artifacts_encode_uploads_text_and_json(tmp_path):
    sink = RunStore(tmp_path).artifacts("run")
    folder = tmp_path / "run" / "artifacts"
    jpeg = io.BytesIO()
    image = Image.new("CMYK", (3, 2))
    image.save(jpeg, format="JPEG")

    saved = await sink.save(jpeg.getvalue(), "image", "upload")
    with Image.open(folder / saved.name) as png:
        assert (png.format, png.mode, png.size) == ("PNG", "RGBA", (3, 2))
    assert (await sink.save(image, "image", "CMYK")).name.endswith(".png")
    alpha = await sink.save(Image.new("La", (3, 2)), "image", "Premultiplied alpha")
    with Image.open(folder / alpha.name) as png:
        assert png.mode == "RGBA"

    prompt = await sink.save("Café", "text", "Prompt", "../ My Prompt !")
    assert re.fullmatch(r"my-prompt-[a-f0-9]{8}\.txt", prompt.name)
    assert (folder / prompt.name).read_text(encoding="utf-8") == "Café"
    reply = await sink.save({"text": ["Café"]}, "json", "???")
    assert re.fullmatch(r"json-[a-f0-9]{8}\.json", reply.name)
    assert (folder / reply.name).read_text(encoding="utf-8") == '{\n  "text": [\n    "Café"\n  ]\n}'

    for kind, data in [("text", b"bytes"), ("json", "text"), ("image", 1)]:
        with pytest.raises(TypeError):
            await sink.save(data, kind, "bad input")


def test_hidden_design_ids_while_a_run_is_added(tmp_path):
    store = RunStore(tmp_path)

    class AddsARun:
        """Stands in for the event loop adding a run while a worker thread lists designs."""

        @property
        def versions(self):
            store._runs["added"] = _record("added")
            return []

    store._runs["adds"] = AddsARun()
    store._runs["done"] = _record("done")
    assert store.hidden_design_ids() == set()
