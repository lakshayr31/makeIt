import json

import pytest
from PIL import Image

from v2 import hook, replay
from v2.registry import Registry
from v2.schema import Review, RunSettings


@pytest.fixture
def recording(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "GENERATED_DIR", tmp_path / "generated")
    rec = replay.Recording("ddd8e9d1ee")
    rec.path.mkdir(parents=True)
    (rec.path / "plan.json").write_text(json.dumps({"background": {"versions": []}, "highlights": {}, "notes": []}))
    Image.new("RGB", (320, 80), "red").save(rec.path / "upload.png")
    for n, colour in enumerate(("white", "blue", "green"), 1):
        Image.new("RGB", (320, 80), colour).save(rec.path / f"final_{n}.png")
    return rec


def test_slot_rule(recording):
    assert recording.count() == 3
    assert [recording.slot(v, 1) for v in range(4)] == [0, 1, 2, 0]
    assert [recording.slot(1, n) for n in range(1, 5)] == [1, 2, 0, 1]
    assert replay.list_recordings() == [recording.id]
    data, ext = recording.upload()
    assert ext == "png"
    assert data.startswith(b"\x89PNG")


def test_slot_without_finals_raises_replay_miss(recording):
    empty = replay.Recording("empty")
    empty.path.mkdir()
    with pytest.raises(hook.ReplayMiss, match="empty"):
        empty.slot(0, 1)
    assert replay.list_recordings() == [recording.id]


@pytest.mark.parametrize("purpose", ["compose", "adjust"])
async def test_stamp_changes_pixels(recording, purpose):
    provider = replay.ReplayProvider(recording, delay=0)
    route = Registry.load().route("compose", "image", RunSettings())
    source = Image.new("RGB", (320, 80), "blue")
    with hook.scope(purpose, "compose", None, version=0, attempt=2, note="headline → " + "A" * 200):
        stamped, usage = await provider.image_edit(route, [("ad", source)], "", "320x80", None, None)
    assert usage is None
    assert stamped.size == source.size
    assert stamped.getpixel((0, 0)) == source.getpixel((0, 0))
    assert stamped.getpixel((0, 79)) != source.getpixel((0, 79))
    assert source.tobytes() == Image.open(recording.path / "final_2.png").tobytes()


def test_replay_layers_rewrites_srcs(recording):
    layers = recording.path / "layers_1"
    layers.mkdir()
    layer = layers / "plate.png"
    Image.new("RGB", (16, 16)).save(layer)
    (recording.path / "design_1.json").write_text(json.dumps({
        "id": "old",
        "layout": {"layers": [
            {"props": {"src": "/generated/ads/d-ad-job-360787a60d-0/plate.png"}},
            {"props": {"src": "/assets/other.png"}},
            {"props": {"text": "The original headline"}},
        ]},
        "review": {"issues": ["Check the logo"]},
    }))
    layout = replay.replay_layers(recording, 0, "new-id")
    assert layout["layers"] == [
        {"props": {"src": "/generated/ads/new-id/plate.png"}},
        {"props": {"src": "/assets/other.png"}},
        {"props": {"text": "The original headline"}},
    ]
    assert (replay.GENERATED_DIR / "ads" / "new-id" / layer.name).read_bytes() == layer.read_bytes()
    assert replay.replay_review(recording, 0) == Review(issues=["Check the logo"])


def test_replay_layers_missing_for_ddd8e9d1ee_slot_one(recording):
    (recording.path / "design_2.json").write_text('{"layout": null, "review": null}')
    assert replay.replay_layers(recording, 1, "new-id") is None
    assert replay.replay_review(recording, 1) is None
    assert not (replay.GENERATED_DIR / "ads" / "new-id").exists()


async def test_replay_chat_uses_purpose_and_optional_copy(recording):
    provider = replay.ReplayProvider(recording, delay=0)
    registry = Registry.load()
    route = registry.route("director", "chat", RunSettings())
    with hook.scope("plan.background", "director", None):
        assert await provider.chat_json(route, [], None) == ({"versions": []}, None)
    with hook.scope("plan.highlights", "director", None):
        assert await provider.chat_json(route, [], None) == ({}, None)
    route = registry.route("copy", "chat", RunSettings())
    with hook.scope("copy.rewrite", "copy", None):
        assert await provider.chat_json(route, [], None) == ({}, None)
        (recording.path / "copy.json").write_text('{"answers": ["Yes"], "text": {"headline": "New"}}')
        assert await provider.chat_json(route, [], None) == ({"headline": "New"}, None)
    with hook.scope("review", "review", None):
        with pytest.raises(hook.ReplayMiss, match="review"):
            await provider.chat_json(route, [], None)
