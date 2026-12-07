import asyncio
import base64
import json
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import config
import v2.api as api
from v2.catalog import kit_catalog
from v2.hook import ReplayMiss
from v2.ports import Conflict, PipelinePort, RunStorePort
from v2.schema import Artifact, ModelStep, Plan, RunRecord, RunSettings, RunSummary, VersionPlan
from v2.validate import validate_plan


class FakeRegistry:
    def status(self) -> list[ModelStep]:
        return [
            ModelStep(
                step="director",
                provider="flash",
                model="flash-model",
                ready=False,
                missing=["DEEPSEEK_FLASH_API_KEY", "DEEPSEEK_FLASH_MODEL"],
            )
        ]

    def image_models(self) -> list[str]:
        return ["image-model"]


@pytest.fixture
def record() -> RunRecord:
    return RunRecord(
        id="run-id",
        created_at=1.0,
        updated_at=2.0,
        settings=RunSettings(),
        source=Artifact(name="upload.png", kind="image", url="/generated/upload.png"),
    )


@pytest.fixture
def summary(record) -> RunSummary:
    return RunSummary(
        id=record.id,
        created_at=record.created_at,
        updated_at=record.updated_at,
        status=record.status,
        brief=record.brief,
        source_url=record.source.url,
        thumbnail=None,
        versions=record.settings.versions,
        cost_usd=None,
    )


@pytest.fixture
def store(record, summary):
    fake = Mock(spec=RunStorePort)
    fake.get.side_effect = {record.id: record}.__getitem__
    fake.list.return_value = [summary]
    fake.hidden_design_ids.return_value = set()

    async def watch(run_id):
        yield fake.get(run_id)
        yield None

    fake.watch.side_effect = watch
    return fake


@pytest.fixture
def pipeline(record):
    fake = Mock(spec=PipelinePort)
    fake.create.return_value = record
    fake.answer.return_value = record
    fake.update_plan.return_value = record
    fake.approve.return_value = record
    fake.redo.return_value = 4
    fake.use_attempt.return_value = record
    fake.retry.return_value = record
    return fake


@pytest.fixture
def client(store, pipeline):
    app = FastAPI()
    app.include_router(api.make_router(store, pipeline, FakeRegistry()))
    with TestClient(app) as client:
        yield client


@pytest.fixture
def version():
    return {
        "background_id": "background_template-01",
        "bloom": {"asset_id": "bloom-02", "colour": "pink"},
        "logo_id": "logo-01",
        "picture": {"source": "illustration", "asset_id": "illustration-03"},
        "product_ui_ids": ["product_ui-01"],
        "charm_ids": ["charm-02"],
        "text": {"headline": "Get paid faster."},
    }


def test_plan_422_has_top_level_errors(client, pipeline, record, version):
    path = f"/api/runs/{record.id}/plan"
    valid = {"versions": [version], "style_ad": "01_xero_ad"}

    response = client.put(path, json={"versions": [dict(version, logo_id="unknown")]})
    assert response.status_code == 422
    assert response.json() == {
        "errors": [{"version": 0, "field": "logo_id", "message": "Pick a logo"}]
    }

    broken = dict(version, text={"headline": 10})
    response = client.put(path, json={"versions": [version, broken]})
    assert response.status_code == 422
    assert response.json() == {
        "errors": [{"version": 1, "field": "text.headline", "message": "Add a headline"}]
    }
    pipeline.update_plan.assert_not_called()

    response = client.put(path, json=valid)
    assert response.status_code == 200
    assert response.json() == record.model_dump(mode="json")
    pipeline.update_plan.assert_awaited_once_with(record.id, Plan.model_validate(valid))


@pytest.mark.parametrize(
    ("body", "version", "field", "message"),
    [
        ([], None, "versions", "Add 1 to 4 versions"),
        ({"versions": []}, None, "versions", "Add 1 to 4 versions"),
        ({"versions": [{}]}, 0, "logo_id", "Pick a logo"),
        ({"versions": [{"charm_ids": [3]}]}, 0, "charm_ids.0", "Pick a charm"),
        ({"style_ad": 7}, None, "style_ad", "Pick a reference ad"),
    ],
)
def test_plan_pydantic_paths(client, record, body, version, field, message):
    response = client.put(f"/api/runs/{record.id}/plan", json=body)
    assert response.status_code == 422
    assert set(response.json()) == {"errors"}
    assert {"version": version, "field": field, "message": message} in response.json()["errors"]


def test_plan_checks_catalog_and_limits(version):
    vp = VersionPlan.model_validate(version)
    broken = vp.model_copy(
        update={
            "background_id": "unknown",
            "bloom": vp.bloom.model_copy(update={"colour": "purple", "role": "fill"}),
            "picture": vp.picture.model_copy(update={"asset_id": None}),
            "product_ui_ids": ["product_ui-01", "product_ui-02", "unknown"],
            "charm_ids": ["charm-01", "charm-02", "charm-03", "unknown"],
        }
    )
    generated = vp.model_copy(
        update={
            "background_id": None,
            "bloom": vp.bloom.model_copy(update={"asset_id": "unknown"}),
            "picture": vp.picture.model_copy(update={"source": "generate", "prompt": "  "}),
        }
    )
    plan = Plan.model_construct(versions=[broken, generated, vp, vp, vp], style_ad="unknown")
    errors = validate_plan(plan, kit_catalog())
    assert {(error.version, error.field) for error in errors} == {
        (None, "versions"),
        (None, "style_ad"),
        (0, "background_id"),
        (0, "bloom.colour"),
        (0, "bloom.role"),
        (0, "picture.asset_id"),
        (0, "product_ui_ids"),
        (0, "product_ui_ids.2"),
        (0, "charm_ids"),
        (0, "charm_ids.3"),
        (1, "bloom.asset_id"),
        (1, "picture.prompt"),
    }


def test_redo_422_has_top_level_errors_with_version_index(client, pipeline, record, version):
    path = f"/api/runs/{record.id}/versions/2/redo"
    for headline in ("   ", 12):
        response = client.post(path, json={"from": "plan", "plan": dict(version, text={"headline": headline})})
        assert response.status_code == 422
        assert response.json() == {
            "errors": [{"version": 2, "field": "text.headline", "message": "Add a headline"}]
        }
    response = client.post(path, json={"from": "plan", "plan": []})
    assert response.status_code == 422
    assert response.json() == {
        "errors": [{"version": 2, "field": "versions", "message": "Check this version"}]
    }
    pipeline.redo.assert_not_called()

    response = client.post(
        path, json={"from": "plan", "plan": version, "instruction": "Make it brighter", "based_on": 3}
    )
    assert response.status_code == 200
    assert response.json() == {"attempt": 4}
    pipeline.redo.assert_awaited_once_with(
        record.id, 2, "plan", plan=VersionPlan.model_validate(version), instruction="Make it brighter", based_on=3
    )
    response = client.post(path, json={"from": "compose"})
    assert response.status_code == 200
    assert response.json() == {"attempt": 4}
    assert pipeline.redo.await_args.args == (record.id, 2, "compose")
    assert pipeline.redo.await_args.kwargs == {"plan": None, "instruction": None, "based_on": None}


def test_conflict_is_409(client, pipeline, record):
    pipeline.approve.side_effect = Conflict("This plan is already approved")
    response = client.post(f"/api/runs/{record.id}/approve")
    assert response.status_code == 409
    assert response.json() == {"detail": "This plan is already approved"}

    pipeline.use_attempt.side_effect = KeyError(2)
    response = client.post(f"/api/runs/{record.id}/versions/2/use", json={"attempt": 1})
    assert response.status_code == 404
    assert "detail" in response.json()
    assert client.get("/api/runs/unknown").status_code == 404


def test_run_reads_and_actions(client, pipeline, record, summary):
    path = f"/api/runs/{record.id}"
    expected = record.model_dump(mode="json")
    assert client.get("/api/runs").json() == [summary.model_dump(mode="json")]
    assert client.get(path).json() == expected

    assert client.post(f"{path}/answers", json={"answers": ["Small businesses", ""]}).json() == expected
    pipeline.answer.assert_awaited_once_with(record.id, ["Small businesses", ""])
    assert client.post(f"{path}/approve").json() == expected
    pipeline.approve.assert_awaited_once_with(record.id)
    assert client.post(f"{path}/versions/0/use", json={"attempt": 3}).json() == expected
    pipeline.use_attempt.assert_awaited_once_with(record.id, 0, 3)
    assert client.post(f"{path}/retry").json() == expected
    pipeline.retry.assert_awaited_once_with(record.id)


def test_designs_list_200_with_v2_design(monkeypatch, store):
    import main

    run_id = uuid4().hex[:10]
    records, files = [], []
    try:
        for attempt in (1, 2):
            design_id = f"d-run-{run_id}-v1-a{attempt}"
            design = {
                "id": design_id,
                "name": f"Version 1 · try {attempt}",
                "updated_at": 100.0 + attempt,
                "width": 80,
                "height": 100,
                "state": None,
                "layout": None,
                "image": f"/generated/ads/{design_id}.png",
                "inspiration": "/generated/upload.png",
                "review": None,
                "direction": "Blue with a bloom",
            }
            path = config.DESIGNS_DIR / f"{design_id}.json"
            thumbnail = path.with_suffix(".png")
            files.extend((path, thumbnail))
            path.write_text(json.dumps(design))
            Image.new("RGB", (80, 100), "white").save(thumbnail)
            records.append(design)

        hidden, listed = records
        store.hidden_design_ids.return_value = {hidden["id"]}
        monkeypatch.setattr(main, "run_store", store)
        with TestClient(main.app) as client:
            store.load_all.assert_called_once_with()
            response = client.get("/api/designs")
            assert response.status_code == 200
            designs = {item["id"]: item for item in response.json()}
            assert hidden["id"] not in designs
            assert designs[listed["id"]] == {
                **{key: listed[key] for key in ("id", "name", "updated_at", "width", "height")},
                "thumbnail": f"/design-thumbs/{listed['id']}.png?v=102",
            }
            assert client.get(f"/api/designs/{listed['id']}").json() == listed
            assert client.get(f"/api/designs/{hidden['id']}").json() == hidden
    finally:
        for path in files:
            path.unlink(missing_ok=True)


async def test_events_stream_sends_record_on_connect(client, store, record):
    event = f"data: {record.model_dump_json()}\n\n"
    response = client.get(f"/api/runs/{record.id}/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.text == "retry: 1000\n\n" + event + ": keep-alive\n\n"

    assert client.get("/api/runs/unknown/events").status_code == 404
    store.watch.assert_called_once_with(record.id)
    events = api._events(store, record.id)
    assert await anext(events) == "retry: 1000\n\n"
    assert await anext(events) == event
    assert await anext(events) == ": keep-alive\n\n"
    with pytest.raises(StopAsyncIteration):
        await anext(events)


async def test_events_stream_ends_after_its_time_limit(record):
    """A quiet run's stream still ends, so a server shutdown never waits on an open run page."""
    closed = []

    async def quiet_watch():
        try:
            yield record
            await asyncio.Event().wait()  # no change ever comes
        finally:
            closed.append(True)

    class QuietStore:
        def watch(self, run_id):
            return quiet_watch()

    events = [e async for e in api._events(QuietStore(), record.id, max_secs=0.05)]
    assert events == ["retry: 1000\n\n", f"data: {record.model_dump_json()}\n\n"]
    assert closed == [True]


def test_models_lists_steps_without_keys(client, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_FLASH_BASE_URL", "https://test-sentinel.invalid")
    monkeypatch.setattr(api, "list_recordings", lambda: ["360787a60d"])
    response = client.get("/api/models")
    assert response.status_code == 200
    assert response.json() == {
        "steps": [
            {
                "step": "director",
                "provider": "flash",
                "model": "flash-model",
                "ready": False,
                "missing": ["DEEPSEEK_FLASH_API_KEY", "DEEPSEEK_FLASH_MODEL"],
            }
        ],
        "image_models": ["image-model"],
        "recordings": ["360787a60d"],
    }
    assert "test-sentinel.invalid" not in response.text


def test_catalog_has_colours_and_references(client):
    response = client.get("/api/catalog")
    assert response.status_code == 200
    data = response.json()
    for kind in ("blooms", "charms"):
        colours = data[kind][0]["colours"]
        assert set(colours) == {"blue", "navy", "green", "pink"}
        assert all(url.startswith("/assets/") for url in colours.values())
    assert data["backgrounds"][0]["colours"] is None
    assert len(data["references"]) == 7
    assert data["references"][0] == {
        "id": "01_xero_ad",
        "name": "Xero ad 1",
        "url": "/assets/references/01_xero_ad.png",
        "colours": None,
    }


def test_catalog_reads_new_kit_items_on_each_request(client, monkeypatch):
    import designer

    load = designer.load
    first = client.get("/api/catalog").json()["logos"]

    def load_with_new_logo(filename):
        items = load(filename)
        if filename == "logos.json":
            return [*items, {"id": "logo-new", "url": "/assets/brand-kit/new.png"}]
        return items

    monkeypatch.setattr(designer, "load", load_with_new_logo)
    assert client.get("/api/catalog").json()["logos"] == [
        *first,
        {"id": "logo-new", "name": "logo-new", "url": "/assets/brand-kit/new.png", "colours": None},
    ]


def test_create_replay_run_without_image(client, pipeline, record):
    path = "/api/runs"
    replay = {"image": None, "brief": "", "settings": {"replay": "360787a60d"}}
    response = client.post(path, json=replay)
    assert response.status_code == 201
    assert response.json() == {"id": record.id}
    pipeline.create.assert_awaited_once_with(None, "png", "", RunSettings(replay="360787a60d"))

    assert client.post(path, json={"image": None, "settings": {}}).status_code == 400
    pipeline.create.assert_awaited_once()
    pipeline.create.side_effect = ReplayMiss("Recording not found")
    response = client.post(path, json=replay)
    assert response.status_code == 400
    assert response.json() == {"detail": "Recording not found"}
    pipeline.create.side_effect = None

    with BytesIO() as buffer:
        Image.new("RGB", (2, 2), "white").save(buffer, format="PNG")
        png = buffer.getvalue()
    image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    response = client.post(path, json={"image": image, "brief": "Use blue", "settings": {}})
    assert response.status_code == 201
    assert pipeline.create.await_args.args == (png, "png", "Use blue", RunSettings())

    oversize = "data:image/png;base64," + "A" * (4 * ((20 * 1024 * 1024 + 2) // 3 + 1))
    assert client.post(path, json={"image": oversize, "settings": {}}).status_code == 413
    assert pipeline.create.await_count == 3


@pytest.mark.parametrize("image", ["no data URL", "data:text/plain;base64,YQ==", "data:image/png;base64,@@"])
def test_create_rejects_bad_image_data_url(client, pipeline, image):
    assert client.post("/api/runs", json={"image": image, "settings": {}}).status_code == 400
    pipeline.create.assert_not_called()


@pytest.mark.parametrize(("image_type", "ext"), [("jpeg", "jpg"), ("webp", "webp")])
def test_create_uses_shipped_image_extensions(client, pipeline, image_type, ext):
    response = client.post("/api/runs", json={"image": f"data:image/{image_type};base64,YQ==", "settings": {}})
    assert response.status_code == 201
    pipeline.create.assert_awaited_once_with(b"a", ext, "", RunSettings())


def test_create_size_limit_counts_decoded_bytes(client, pipeline, monkeypatch):
    monkeypatch.setattr(api, "_MAX_IMAGE_BYTES", 5)
    for size, status in ((5, 201), (6, 413)):
        image = "data:image/png;base64," + base64.b64encode(b"a" * size).decode("ascii")
        assert client.post("/api/runs", json={"image": image, "settings": {}}).status_code == status
    pipeline.create.assert_awaited_once_with(b"aaaaa", "png", "", RunSettings())


def test_create_rejects_unreadable_image_with_422(tmp_path):
    from v2.pipeline import Pipeline
    from v2.store import RunStore

    store = RunStore(tmp_path / "v2runs")
    app = FastAPI()
    app.include_router(api.make_router(store, Pipeline(store), FakeRegistry()))
    image = "data:image/png;base64," + base64.b64encode(b"not an image").decode("ascii")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/api/runs", json={"image": image, "settings": {}})
    assert response.status_code == 422
    assert response.json() == {"detail": "This file is not a readable image"}
    assert store.list() == []
