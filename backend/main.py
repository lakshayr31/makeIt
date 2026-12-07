"""makeIt backend: brand assets, copilot agent, image generation."""

import base64
import json
import re
import time
import mimetypes
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent import run_edit
import brand_store
import chat
from config import ASSETS_DIR, DESIGNS_DIR, GENERATED_DIR, IMAGE_MODEL, image_client
from v2.api import make_router
from v2.pipeline import Pipeline
from v2.registry import Registry
from v2.store import RunStore

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}


class _Lazy:
    def __init__(self, make: Callable[[], object]):
        self._make = make
        self._instance = None
        self._lock = Lock()

    def __getattr__(self, name: str):
        with self._lock:
            if self._instance is None:
                self._instance = self._make()
        return getattr(self._instance, name)


run_store = _Lazy(RunStore)
run_pipeline = _Lazy(lambda: Pipeline(run_store))
model_registry = _Lazy(Registry.load)


@asynccontextmanager
async def lifespan(app: FastAPI):
    run_store.load_all()
    yield


app = FastAPI(title="makeIt", lifespan=lifespan)
app.include_router(make_router(run_store, run_pipeline, model_registry))
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)
app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
app.mount("/generated", StaticFiles(directory=GENERATED_DIR), name="generated")
app.mount("/design-thumbs", StaticFiles(directory=DESIGNS_DIR), name="design-thumbs")


def _asset_urls() -> list[str]:
    return sorted(
        "/assets/" + p.relative_to(ASSETS_DIR).as_posix()
        for p in ASSETS_DIR.rglob("*")
        if p.suffix.lower() in IMAGE_EXTS and not p.name.startswith(".")
    )


def _to_data_url(url: str) -> str:
    """The LLM can't reach localhost, so inline local images as base64."""
    if url.startswith("data:"):
        return url
    for prefix, base in (("/assets/", ASSETS_DIR), ("/generated/", GENERATED_DIR)):
        idx = url.find(prefix)
        if idx != -1:
            path = (base / url[idx + len(prefix) :]).resolve()
            if not path.is_relative_to(base.resolve()) or not path.is_file():
                raise HTTPException(404, f"Image not found: {url}")
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"
    return url


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/assets")
def list_assets():
    """Assets grouped by folder, e.g. {"brand-kit/10_Logo": [...], "references": [...]}."""
    groups: dict[str, list[str]] = {}
    for url in _asset_urls():
        parts = url.removeprefix("/assets/").split("/")
        group = "/".join(parts[:2]) if parts[0] == "brand-kit" else parts[0]
        groups.setdefault(group, []).append(url)
    return groups


ELEMENT_BUCKETS = [  # what the editor's Elements tab offers, in this order (placeable kit assets only)
    ("Backgrounds", "backgrounds.json"), ("Blooms", "blooms.json"), ("Charms", "charms.json"),
    ("Illustrations", "illustrations.json"), ("Product UI", "product_ui.json"), ("Logos", "logos.json"),
]
BRAND_PAGE_FOLDERS = ("05_Logo_Guidelines", "06_Shapes_Cropping_Blooms", "17_Meta_Asset_Safe_Zones")


@app.get("/api/elements")
def list_elements():
    """Placeable brand-kit assets by catalog bucket: [{title, items: [{id, name, url}]}]."""
    out = []
    for title, file in ELEMENT_BUCKETS:
        path = ASSETS_DIR / "brand-kit" / "catalog" / file
        if not path.exists():
            continue
        items = [{"id": e["id"], "name": e.get("name", e["id"]), "url": e["url"]} for e in json.loads(path.read_text())]
        out.append({"title": title, "items": items})
    return out


@app.get("/api/brand-pages")
def list_brand_pages():
    """Brand-book pages (guideline sheets, not placeable assets) for the editor's Brand tab."""
    out = []
    for folder in BRAND_PAGE_FOLDERS:
        pages = [u for u in _asset_urls() if f"/brand-kit/{folder}/" in u]
        if folder == "06_Shapes_Cropping_Blooms":  # 01-08 are the book pages; 09+ are individual bloom cut-outs
            pages = [u for u in pages if u.rsplit("/", 1)[1][:2] <= "08"]
        if pages:
            out.append({"title": folder.split("_", 1)[1].replace("_", " "), "pages": pages})
    return out


@app.get("/api/layer-tests")
def list_layer_tests():
    """Layer splits saved as assets/layers/*.json, for opening in the editor."""
    return sorted(f"/assets/layers/{p.name}" for p in (ASSETS_DIR / "layers").glob("*.json"))


class EditRequest(BaseModel):
    request: str
    canvas: dict
    model: str = "flash"
    reference_url: str | None = None


@app.post("/api/agent/edit")
async def agent_edit(body: EditRequest):
    if body.model not in ("flash", "pro"):
        raise HTTPException(400, "model must be flash or pro")
    brand_assets = [u for u in _asset_urls() if u.startswith("/assets/brand-kit/")]
    image = _to_data_url(body.reference_url) if body.reference_url else None
    model = "flash" if image else body.model  # only Flash reads images
    return await run_edit(body.request, body.canvas, brand_assets, model, image)


class TurnRequest(BaseModel):
    request: str
    screenshot: str  # PNG data URL of the canvas, area box drawn on it
    canvas: dict
    context: dict | None = None
    inspiration: str | None = None
    selection_image: str | None = None  # close-up of the selected element / area
    history: list[dict] = []


@app.post("/api/agent/turn")
async def agent_turn(body: TurnRequest):
    return await chat.turn(body.model_dump())


class GenerateRequest(BaseModel):
    prompt: str
    box: list[float]
    transparent: bool = False
    n: int = 3


@app.post("/api/agent/generate")
async def agent_generate(body: GenerateRequest):
    return {"options": await chat.generate(body.prompt, body.box, body.transparent, max(1, min(body.n, 4)))}


class CheckRequest(BaseModel):
    request: str = ""
    screenshot: str  # canvas PNG after the change
    canvas: dict
    changed_ids: list[str] = []
    vision: bool = True  # False: measured code checks only (fast re-check after fixes)


@app.post("/api/agent/check")
async def agent_check(body: CheckRequest):
    from brand_check import check

    return await check(body.model_dump())


class ImageRequest(BaseModel):
    prompt: str
    transparent: bool = False
    size: str = "1024x1024"
    quality: str = "medium"


@app.post("/api/image")
async def generate_image(body: ImageRequest):
    """GPT Image Flare → PNG saved under /generated, returns its URL."""
    result = await image_client.images.generate(
        model=IMAGE_MODEL,
        prompt=body.prompt,
        size=body.size,
        quality=body.quality,
        background="transparent" if body.transparent else "opaque",
        output_format="png",
    )
    data = result.data[0]
    if not data.b64_json:
        raise HTTPException(502, "Image model returned no image")
    name = f"{uuid.uuid4().hex}.png"
    (GENERATED_DIR / name).write_bytes(base64.b64decode(data.b64_json))
    return {"url": f"/generated/{name}"}


# ---- designs: one JSON + one PNG thumbnail per design under backend/designs/ ----

DESIGN_ID = re.compile(r"^[a-z0-9-]{4,64}$")


def _design_path(design_id: str):
    if not DESIGN_ID.match(design_id):
        raise HTTPException(400, "Bad design id")
    return DESIGNS_DIR / f"{design_id}.json"


# --- Brand guidelines: the rules makeIt follows, and the brand kit by kind ---------


class BrandRule(BaseModel):
    id: str | None = None
    level: str = "SHOULD"
    text: str = ""


class BrandTopicSave(BaseModel):
    rules: list[BrandRule]
    detail: str | None = None


class BrandRuleAdd(BaseModel):
    topic: str
    level: str = "SHOULD"
    text: str
    why: str | None = None


@app.get("/api/brand/guide")
def brand_guide():
    return brand_store.guide()


@app.put("/api/brand/guide/{topic}")
def save_brand_topic(topic: str, body: BrandTopicSave):
    try:
        return brand_store.save_topic(topic, [r.model_dump() for r in body.rules], body.detail)
    except KeyError:
        raise HTTPException(404, f"Unknown topic {topic!r}")


@app.post("/api/brand/rules")
def add_brand_rule(body: BrandRuleAdd):
    try:
        rule = brand_store.add_rule(body.topic, body.level, body.text, body.why)
    except KeyError:
        raise HTTPException(404, f"Unknown topic {body.topic!r}")
    except ValueError:
        raise HTTPException(400, "Rule text is empty")
    return {"topic": body.topic, "rule": rule}


@app.get("/api/brand/library")
def brand_library():
    return brand_store.library()


class NewElement(BaseModel):
    kind: str  # background_template | bloom | charm | illustration | product_ui | logo
    name: str
    image: str  # data URL


@app.post("/api/brand/library")
def add_brand_element(body: NewElement):
    try:
        return brand_store.add_element(body.kind, body.name, body.image)
    except KeyError:
        raise HTTPException(400, f"Unknown kind {body.kind!r}")


class DesignSave(BaseModel):
    name: str
    state: dict
    thumbnail: str | None = None  # PNG data URL
    pages: list[dict] | None = None  # [{state, thumbnail}], page 1 first



@app.get("/api/designs")
def list_designs():
    """Newest first; without the heavy canvas state."""
    hidden_ids = run_store.hidden_design_ids()
    designs = []
    for path in DESIGNS_DIR.glob("*.json"):
        d = json.loads(path.read_text())
        if d["id"] in hidden_ids:
            continue
        designs.append({k: d[k] for k in ("id", "name", "updated_at", "width", "height")} | {"thumbnail": f"/design-thumbs/{d['id']}.png?v={int(d['updated_at'])}"})
    return sorted(designs, key=lambda d: d["updated_at"], reverse=True)


@app.get("/api/designs/{design_id}")
def get_design(design_id: str):
    path = _design_path(design_id)
    if not path.exists():
        raise HTTPException(404, "Design not found")
    return json.loads(path.read_text())


@app.put("/api/designs/{design_id}")
def save_design(design_id: str, body: DesignSave):
    path = _design_path(design_id)
    previous = json.loads(path.read_text()) if path.exists() else {}
    record = {
        "id": design_id,
        "inspiration": previous.get("inspiration"),  # the ad a generated design came from
        "review": previous.get("review"),  # brand check results, filled in by the create job
        "image": previous.get("image"),  # designer flow: the finished picture
        "layout": previous.get("layout"),  # breaker: its layers (used while the state is untouched)
        "direction": previous.get("direction"),
        "name": body.name.strip() or "Untitled design",
        "updated_at": time.time(),
        "width": body.state.get("w"),
        "height": body.state.get("h"),
        "state": body.state,
        "pages": body.pages if body.pages is not None else previous.get("pages"),
    }
    path.write_text(json.dumps(record))
    if body.thumbnail and body.thumbnail.startswith("data:image/png;base64,"):
        (DESIGNS_DIR / f"{design_id}.png").write_bytes(base64.b64decode(body.thumbnail.split(",", 1)[1]))
    return {"ok": True, "updated_at": record["updated_at"]}


@app.delete("/api/designs/{design_id}")
def delete_design(design_id: str):
    _design_path(design_id).unlink(missing_ok=True)
    (DESIGNS_DIR / f"{design_id}.png").unlink(missing_ok=True)
    return {"ok": True}


# ---- create-from-ad jobs (see jobs.py) ----


class JobRequest(BaseModel):
    image: str  # data URL of the inspiration ad
    prompt: str = ""  # optional instructions typed with the image
    n: int = 3
    format: str = "4:5"


NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "a single": 1, "single": 1}
VERSIONS_ASKED = re.compile(r"\b(\d|one|two|three|four|a single|single)\s+(?:\w+\s+)?(?:versions?|variants?|options?|designs?|ads?)\b")


def _versions_asked(prompt: str, default: int) -> int:
    """'make 2 versions' / 'just one option' → that number (1-4); otherwise the default (3)."""
    m = VERSIONS_ASKED.search(prompt.lower())
    if not m:
        return default
    word = m.group(1)
    return NUMBER_WORDS.get(word) or int(word)


@app.post("/api/jobs")
async def create_job(body: JobRequest):
    from jobs import start_job

    if not body.image.startswith("data:image/"):
        raise HTTPException(400, "image must be a data URL")
    n = _versions_asked(body.prompt, body.n)
    return {"id": start_job(body.image, max(1, min(n, 4)), body.format, body.prompt.strip()), "n": max(1, min(n, 4))}


class JobAnswers(BaseModel):
    answers: list[str]


@app.post("/api/jobs/{job_id}/answers")
async def job_answers(job_id: str, body: JobAnswers):
    from jobs import JOBS, answer_job

    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found (the backend may have restarted)")
    if not answer_job(job, body.answers):
        raise HTTPException(409, "This job is not waiting for answers")
    return {"ok": True}


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    from jobs import JOBS, stream

    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found (the backend may have restarted)")
    return StreamingResponse(stream(job), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

