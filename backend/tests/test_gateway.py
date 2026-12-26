import asyncio
import base64
import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from openai import RateLimitError
from PIL import Image

import agent
import breaker
import designer
from review.run_flat import review_flat
from v2 import hook, replay
from v2.gateway import BadReply, Gateway, LiveProvider
from v2.registry import Registry
from v2.schema import Artifact, RunRecord, RunSettings


class SavedArtifacts:
    def __init__(self):
        self.saved = {}

    async def save(self, data, kind, label, name_hint=None):
        ext = {"image": "png", "text": "txt", "json": "json"}[kind]
        name = f"{label}-{len(self.saved)}.{ext}"
        self.saved[name] = data
        return Artifact(name=name, url=f"/generated/test/{name}", kind=kind, label=label)


class ScriptedProvider:
    def __init__(self):
        self.chat_json = AsyncMock(side_effect=self._chat_json)
        self.image_edit = AsyncMock(side_effect=self._image_edit)

    async def _chat_json(self, route, messages, timeout):
        await asyncio.sleep(0)
        if route.step == "layers_text":
            return {"blocks": []}, None
        if route.step == "review":
            return {}, None
        return {"ok": True}, (1000, 2000)

    async def _image_edit(self, route, images, prompt, size, background, timeout):
        return Image.new("RGBA", images[0][1].size), None


@pytest.fixture
def gateway():
    return Gateway(Registry.load(), RunSettings(), SavedArtifacts(), ScriptedProvider())


async def test_scope_survives_gather(gateway):
    background, highlights = AsyncMock(), AsyncMock()
    with hook.use(gateway):
        results = await asyncio.gather(
            hook.scoped("plan.background", "director", background, gateway.chat_json, []),
            hook.scoped("plan.highlights", "director", highlights, gateway.chat_json, []),
        )
    assert results == [{"ok": True}, {"ok": True}]
    assert hook.current() is None
    for sink, purpose in ((background, "plan.background"), (highlights, "plan.highlights")):
        sink.assert_awaited_once()
        call = sink.call_args.args[0]
        assert (call.purpose, call.step, call.provider) == (purpose, "director", "flash")
        assert (call.tokens_in, call.tokens_out) == (1000, 2000)
        assert call.cost_usd == pytest.approx(0.0045)


async def test_call_without_scope_raises(gateway):
    with hook.use(gateway):
        with pytest.raises(hook.ScopeMissing):
            await agent.complete_json("flash", [])
        with pytest.raises(hook.ScopeMissing):
            await designer.gpt_edit([], "Draw", "1024x1024")
    gateway.provider.chat_json.assert_not_awaited()
    gateway.provider.image_edit.assert_not_awaited()
    assert gateway.artifacts.saved == {}


async def test_shipped_path_when_inactive(monkeypatch):
    assert hook.active() is None
    with pytest.raises(RuntimeError, match=r"Missing DEEPSEEK_FLASH_BASE_URL in \.env"):
        await agent.complete_json("flash", [])

    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"old": true}'))])
    create = AsyncMock(return_value=response)
    client = Mock()
    client.with_options.return_value.chat.completions.create = create
    monkeypatch.setattr(agent, "LLMS", {"flash": (client, "shipped-model")})
    messages = [{"role": "user", "content": "Describe the ad."}]
    assert await agent.complete_json("flash", messages, timeout=12) == {"old": True}
    client.with_options.assert_called_once_with(timeout=12, max_retries=0)
    create.assert_awaited_once_with(model="shipped-model", messages=messages,
                                    response_format={"type": "json_object"})


async def test_route_on_kind(gateway):
    sink = AsyncMock()
    with hook.scope("layers", "layers", sink):
        assert await gateway.chat_json([]) == {"blocks": []}
    assert sink.call_args.args[0].step == "layers_text"
    with hook.scope("plan.background", "director", sink):
        with pytest.raises(hook.RouteMissing, match="director has no image model"):
            await gateway.image_edit([], "Draw", size="1024x1024")
    gateway.provider.image_edit.assert_not_awaited()
    sink.assert_awaited_once()


async def test_error_and_cancel_recorded(gateway):
    error = ValueError("bad response")
    gateway.provider.chat_json.side_effect = error
    error_sink = AsyncMock()
    with hook.scope("plan.background", "director", error_sink):
        with pytest.raises(ValueError) as caught:
            await gateway.chat_json([])
    assert caught.value is error
    error_sink.assert_awaited_once()
    assert error_sink.call_args.args[0].error == "ValueError: bad response"

    async def hang(*args):
        await asyncio.Future()

    gateway.provider.chat_json.side_effect = hang
    cancel_sink = AsyncMock()
    with hook.scope("plan.highlights", "director", cancel_sink):
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(gateway.chat_json([]), timeout=0.05)
    cancel_sink.assert_awaited_once()
    call = cancel_sink.call_args.args[0]
    assert call.error == "cancelled"
    assert call.secs >= 0


async def test_rate_limit_retried_by_call_site(gateway, monkeypatch):
    sink, sleep = AsyncMock(), AsyncMock()
    monkeypatch.setattr(agent.asyncio, "sleep", sleep)
    response = httpx.Response(429, request=httpx.Request("POST", "https://example.invalid/chat"))
    gateway.provider.chat_json.side_effect = [
        RateLimitError("slow down", response=response, body=None),
        ({"retried": True}, None),
    ]
    with hook.use(gateway), hook.scope("plan.background", "director", sink):
        assert await agent.complete_json("flash", []) == {"retried": True}
    sleep.assert_awaited_once_with(2)
    failure, success = [entry.args[0] for entry in sink.await_args_list]
    assert failure.error == "RateLimitError: slow down"
    assert success.error is None
    assert failure.id != success.id
    assert success.outputs[0].label == "reply"


async def test_breaker_and_review_through_gateway(gateway, tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "white").save(path)
    layers_sink, review_sink = AsyncMock(), AsyncMock()
    with hook.use(gateway):
        with hook.scope("layers", "layers", layers_sink):
            layout = await breaker.split_image(path, tmp_path / "layers", "/generated/ads/test")
        with hook.scope("review", "review", review_sink):
            design, raw, checked, _ = await review_flat(path)

    assert layout["text_blocks"] == 0
    assert [layer["id"] for layer in layout["layers"]] == ["original", "plate"]
    assert design["elements"] == raw == checked == []
    layer_calls = [entry.args[0] for entry in layers_sink.await_args_list]
    review_calls = [entry.args[0] for entry in review_sink.await_args_list]
    assert {call.step for call in layer_calls} == {"layers", "layers_text"}
    assert len(review_calls) == 2 and {call.step for call in review_calls} == {"review"}
    image_call = next(call for call in layer_calls if call.params.get("background") == "transparent")
    assert image_call.params == {"background": "transparent", "size": "64x64", "quality": "medium",
                                 "timeout": breaker.CALL_TIMEOUT, "max_retries": 0}
    assert image_call.cost_usd == 0.05
    assert [a.label for a in image_call.inputs] == ["ad", "prompt"]
    assert image_call.outputs[0].kind == "image"
    chat_call, = [call for call in layer_calls if call.step == "layers_text"]
    image, messages = chat_call.inputs
    assert (image.kind, messages.label) == ("image", "messages")
    saved_image = gateway.artifacts.saved[image.name]
    if isinstance(saved_image, bytes):
        saved_image = Image.open(BytesIO(saved_image))
    assert saved_image.size == (64, 64)
    saved_messages = gateway.artifacts.saved[messages.name]
    assert saved_messages[1]["content"][-1]["image_url"]["url"] == image.name
    sent_messages = next(entry.args[1] for entry in gateway.provider.chat_json.await_args_list
                         if entry.args[0].step == "layers_text")
    assert sent_messages[1]["content"][-1]["image_url"]["url"].startswith("data:image/png;base64,")


async def test_designer_image_edit_through_gateway(gateway):
    source = Image.new("RGB", (64, 64))
    sink = AsyncMock()
    with hook.use(gateway), hook.scope("compose", "compose", sink):
        image = await designer.gpt_edit([("ad", source)], "Draw", "1024x1024")
    assert image.mode == "RGBA"
    sink.assert_awaited_once()
    assert sink.call_args.args[0].purpose == "compose"


def test_registry_status_and_route_without_credentials(monkeypatch):
    registry = Registry.load()
    status = {step.step: step for step in registry.status()}
    assert not status["director"].ready
    assert status["director"].model == ""
    assert set(status["director"].missing) == {
        "DEEPSEEK_FLASH_API_KEY", "DEEPSEEK_FLASH_BASE_URL", "DEEPSEEK_FLASH_MODEL",
    }
    assert status["picture"].missing == ["OPENAI_API_KEY"]
    assert status["picture"].model == registry.image_models()[0]
    with pytest.raises(RuntimeError, match=r"Missing OPENAI_API_KEY \(models.json provider openai\)"):
        registry.client("openai")

    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "offline-test-model")
    assert registry.route("picture", "image", RunSettings()).model == "offline-test-model"
    settings = RunSettings(quality="high", image_model=registry.image_models()[-1])
    route = registry.route("picture", "image", settings)
    assert route.model == settings.image_model
    assert route.params == {"quality": "high", "max_retries": 2}
    assert registry.price(route, None, None) == 0.2


def test_registry_requires_a_chat_route_for_layers(tmp_path):
    cfg = Registry.load().config
    cfg["steps"]["layers_text"]["kind"] = "image"
    path = tmp_path / "models.json"
    path.write_text(json.dumps(cfg))
    with pytest.raises(ValueError, match="layers_text"):
        Registry.load(path)


async def test_live_provider_chat_validates_json_and_reports_usage(monkeypatch):
    registry = Registry.load()
    route = registry.route("director", "chat", RunSettings())
    route.params["timeout"] = 17
    client = Mock()
    monkeypatch.setattr(registry, "client", Mock(return_value=client))
    message = SimpleNamespace(content='{"ok": true}')
    response = SimpleNamespace(choices=[SimpleNamespace(message=message)],
                               usage=SimpleNamespace(prompt_tokens=18, completion_tokens=3))
    create = AsyncMock(return_value=response)
    client.with_options.return_value.chat.completions.create = create
    transport = LiveProvider(registry)
    assert await transport.chat_json(route, [], None) == ({"ok": True}, (18, 3))
    client.with_options.assert_called_once_with(timeout=17, max_retries=0)
    create.assert_awaited_once_with(model=route.model, messages=[], response_format={"type": "json_object"})

    for content in ("[]", "not json", None):
        message.content = content
        with pytest.raises(BadReply, match="JSON object"):
            await transport.chat_json(route, [], 12)
        client.with_options.assert_called_with(timeout=12, max_retries=0)
    assert create.await_count == 4


async def test_live_provider_image_sends_transparency_and_decodes_png(monkeypatch):
    registry = Registry.load()
    settings = RunSettings(quality="low")
    route = registry.route("layers", "image", settings)
    image = Image.new("RGBA", (20, 20))
    buf = BytesIO()
    image.save(buf, "PNG")
    data = buf.getvalue()
    response = SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(data))],
                               usage=SimpleNamespace(input_tokens=14, output_tokens=10))
    edit = AsyncMock(return_value=response)
    client = Mock()
    client.with_options.return_value.images.edit = edit
    monkeypatch.setattr(registry, "client", Mock(return_value=client))
    transport = LiveProvider(registry)
    result, usage = await transport.image_edit(route, [("ad", image)], "Cut out the logo", "20x20", "transparent", 60)
    assert result.tobytes() == image.tobytes()
    assert usage == (14, 10)
    client.with_options.assert_called_once_with(timeout=60, max_retries=0)
    edit.assert_awaited_once_with(model=route.model, image=[("ad.png", data, "image/png")],
                                  prompt="Cut out the logo", size="20x20", quality="low",
                                  background="transparent", output_format="png")


async def test_replay_calls_record_provider_and_live_estimate(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "GENERATED_DIR", tmp_path)
    recording = replay.Recording("sample")
    recording.path.mkdir(parents=True)
    source = Image.new("RGB", (320, 80), "white")
    source.save(recording.path / "final_1.png")
    settings = RunSettings(replay=recording.id, quality="low", image_model="offline-test-model")
    gateway = Gateway(Registry.load(), settings, SavedArtifacts(), replay.ReplayProvider(recording, delay=0))
    sink = AsyncMock()
    with hook.scope("compose", "compose", sink, version=0, attempt=1):
        await gateway.image_edit([("ad", source)], "Draw", size="320x80")
    sink.assert_awaited_once()
    call = sink.call_args.args[0]
    assert (call.provider, call.replayed, call.model) == ("replay", True, settings.image_model)
    assert call.cost_usd == 0.02
    assert call.tokens_in is None and call.tokens_out is None


@pytest.mark.parametrize(("step", "retries"), [("picture", 2), ("compose", 2), ("layers", 0)])
async def test_live_image_retries_follow_models_json(monkeypatch, step, retries):
    registry = Registry.load()
    route = registry.route(step, "image", RunSettings())
    buf = BytesIO()
    Image.new("RGB", (20, 20)).save(buf, "PNG")
    response = SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(buf.getvalue()))], usage=None)
    client = Mock()
    client.with_options.return_value.images.edit = AsyncMock(return_value=response)
    monkeypatch.setattr(registry, "client", Mock(return_value=client))
    await LiveProvider(registry).image_edit(route, [("ad", Image.new("RGB", (20, 20)))], "Draw", "20x20", None, None)
    assert client.with_options.call_args.kwargs["max_retries"] == retries


def test_toolkits_share_one_registry():
    from v2.toolkit import make_toolkit

    run = RunRecord(id="run", created_at=1, updated_at=1, settings=RunSettings(),
                    source=Artifact(name="upload.png", url="/generated/upload.png", kind="image"))
    store = SimpleNamespace(artifacts=lambda run_id: SavedArtifacts())
    assert make_toolkit(run, store).gateway.registry is make_toolkit(run, store).gateway.registry
    assert Registry.load() is not Registry.load()
