"""makeIt v2 run model: the one contract shared by the store, pipeline, gateway and API.

frontend/src/run/types.ts mirrors these models field for field; change both together
(see docs/v2/tdd.md §3). A run is one uploaded ad turned into N versions; each version
keeps every attempt made at it, so a redo never overwrites earlier work.
"""

from typing import Literal

from pydantic import BaseModel, Field

Mode = Literal["guided", "auto"]
Quality = Literal["low", "medium", "high"]
StepStatus = Literal["pending", "running", "waiting", "done", "error", "skipped"]
RunStatus = Literal["running", "waiting_answers", "waiting_plan", "done", "error", "interrupted"]
PictureSource = Literal["illustration", "generate", "none"]
PictureKind = Literal["photo", "object", "illustration"]
RedoFrom = Literal["plan", "picture", "compose", "adjust"]
ArtifactKind = Literal["image", "text", "json"]

MAX_VERSIONS = 4
MAX_PRODUCT_UI = 2
MAX_CHARMS = 3

# What a model call is for (ModelCall.purpose, hook.Scope.purpose). Replay answers by purpose.
PURPOSES = (
    "plan.background",  # layout director: background, bloom, logo per version, closest Xero ads
    "plan.highlights",  # content director: picture, product screens, charms, copy, questions
    "copy.rewrite",  # answers to the questions → new copy
    "picture",  # one generated main picture
    "compose",  # the ad, from the kit pieces + picture + copy
    "adjust",  # an edit of a finished try's image with one typed change
    "layers",  # breaker calls (plate, cut-outs, text reading) for the editable layers
    "review",  # brand check calls
)
BLOOM_ROLES = ("behind the main picture", "mask around the photo", "accent at an edge")
STOPPED = "Stopped when the server restarted"  # error text on every step/try a restart cut off

# Step ids, in the order they run. Run-level steps live on RunRecord.steps;
# version-level steps live on each Attempt.steps.
RUN_STEPS: list[tuple[str, str]] = [
    ("plan", "Art direction"),
    ("questions", "Your answers"),
    ("plan_review", "Plan review"),
]
ATTEMPT_STEPS: list[tuple[str, str]] = [
    ("picture", "Main picture"),
    ("compose", "Compose"),
    ("publish", "Save design"),
    ("review", "Brand check"),
    ("layers", "Editable layers"),
]


class RunSettings(BaseModel):
    mode: Mode = "guided"
    versions: int = Field(3, ge=1, le=MAX_VERSIONS)
    quality: Quality = "medium"
    image_model: str | None = None  # None = the registry's default for picture + compose
    replay: str | None = None  # recording id (backend/generated/recordings/<id>): no keys, no spend


class Artifact(BaseModel):
    """A file a step read or wrote, kept under the run's folder and served under /generated/."""

    name: str  # file name inside the run's artifacts folder
    url: str  # /generated/v2runs/<run_id>/artifacts/<name>
    kind: ArtifactKind
    label: str = ""  # e.g. "competitor ad", "background", "prompt", "reply"


class ModelCall(BaseModel):
    """One model request, recorded by the gateway (docs/v2/tdd.md §4.2)."""

    id: str
    purpose: str  # e.g. plan.background, plan.highlights, copy.rewrite, picture, compose, layers, review
    step: str  # registry step that chose the model: director | copy | picture | compose | layers | layers_text | review
    provider: str  # registry provider name, or "replay"
    model: str
    params: dict = Field(default_factory=dict)  # size, quality, background, timeout …
    inputs: list[Artifact] = Field(default_factory=list)  # images sent + the prompt / messages as text
    outputs: list[Artifact] = Field(default_factory=list)  # reply JSON or images returned
    started_at: float
    secs: float | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None  # estimate from the registry's price table
    error: str | None = None
    replayed: bool = False


class StepRecord(BaseModel):
    id: str  # one of RUN_STEPS / ATTEMPT_STEPS ids
    label: str
    status: StepStatus = "pending"
    started_at: float | None = None
    secs: float | None = None
    detail: str = ""  # short numbers-and-labels summary, e.g. "3 versions · 1024x1536"
    error: str | None = None
    calls: list[ModelCall] = Field(default_factory=list)
    outputs: list[Artifact] = Field(default_factory=list)  # step-level results (plan.json, final image …)


class BloomChoice(BaseModel):
    asset_id: str  # blooms.json id, e.g. "bloom-07"
    colour: str  # one of that bloom's colours_available
    role: str = "accent at an edge"  # one of BLOOM_ROLES (the importer maps anything else to the last one)


class PictureChoice(BaseModel):
    source: PictureSource
    asset_id: str | None = None  # illustrations.json id when source == "illustration"
    prompt: str | None = None  # what to draw when source == "generate"
    kind: PictureKind = "photo"  # what to draw when source == "generate"


class AdText(BaseModel):
    headline: str = ""  # "" = the director gave none; the plan board asks for one ("Add a headline")
    body: str | None = None
    cta: str | None = None  # button label; None = no button


class VersionPlan(BaseModel):
    """Every choice for one version, as catalog ids (never grid numbers)."""

    background_id: str | None = None  # backgrounds.json id; None = plain white
    bloom: BloomChoice | None = None
    logo_id: str  # logos.json id
    picture: PictureChoice
    product_ui_ids: list[str] = Field(default_factory=list, max_length=MAX_PRODUCT_UI)
    charm_ids: list[str] = Field(default_factory=list, max_length=MAX_CHARMS)
    text: AdText
    why: str = ""  # the layout director's reason for this version (background, bloom, logo rows)


class Plan(BaseModel):
    versions: list[VersionPlan] = Field(min_length=1, max_length=MAX_VERSIONS)
    style_ad: str | None = None  # references catalog id (file stem in assets/references/) used for the Xero look
    present: list[str] = Field(default_factory=list)  # elements the competitor ad has
    absent: list[str] = Field(default_factory=list)  # elements it does not have (never added)
    questions: list[str] = Field(default_factory=list)
    answers: list[str] | None = None  # None until answered; "" = skipped
    why: str = ""  # the content director's reason (picture, screens, charms, copy rows)
    notes: list[str] = Field(default_factory=list)  # what the importer changed, e.g. "3 product screens → 2"


class PlanError(BaseModel):
    """One problem with a plan edit, shown under the board slot it belongs to.

    `field` is the dotted path INSIDE one VersionPlan, list items by index:
    "background_id", "bloom.asset_id", "bloom.colour", "bloom.role", "logo_id", "picture.source",
    "picture.asset_id", "picture.prompt", "product_ui_ids.1", "charm_ids.0", "text.headline",
    "text.body", "text.cta". Whole-plan problems use version=None and "versions" or "style_ad".
    A pydantic error at loc ("versions", 1, "text", "headline") becomes version=1, field="text.headline".
    """

    version: int | None  # 0-based version index; None = the whole plan
    field: str
    message: str  # short, plain English, e.g. "Pick a logo"


class Review(BaseModel):
    fixed: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)


class Attempt(BaseModel):
    n: int  # 1-based within its version
    from_step: RedoFrom  # attempt 1 is always "plan"
    instruction: str | None = None  # the typed change, when from_step == "adjust"
    based_on: int | None = None  # the try an adjust/redraw started from
    plan: VersionPlan  # the choices this attempt was made with
    status: Literal["running", "done", "error"] = "running"
    steps: list[StepRecord] = Field(default_factory=list)  # ATTEMPT_STEPS, in order
    picture: Artifact | None = None
    image: Artifact | None = None  # the finished ad
    design_id: str | None = None  # d-run-<run_id>-v<index+1>-a<n>
    review: Review | None = None
    layers: Literal["pending", "ready", "failed"] = "pending"
    created_at: float


class VersionRecord(BaseModel):
    index: int  # 0-based
    attempts: list[Attempt] = Field(default_factory=list)
    current: int = 1  # the try shown and opened: set to n when try n starts, and by "Use this one"


class RunRecord(BaseModel):
    id: str
    seq: int = 0  # bumped on every saved change; the SSE stream sends a snapshot per change
    created_at: float
    updated_at: float
    status: RunStatus = "running"
    settings: RunSettings
    brief: str = ""
    source: Artifact  # the uploaded ad
    size: str | None = None  # GPT canvas, e.g. "1024x1536"; set when planning finishes
    steps: list[StepRecord] = Field(default_factory=list)  # RUN_STEPS, in order
    plan: Plan | None = None
    versions: list[VersionRecord] = Field(default_factory=list)
    error: str | None = None


class RunSummary(BaseModel):
    id: str
    created_at: float
    updated_at: float
    status: RunStatus
    brief: str
    source_url: str
    thumbnail: str | None  # current attempt image of version 1, when there is one
    versions: int
    cost_usd: float | None  # sum of every call's estimate; None when nothing was priced


class CatalogItem(BaseModel):
    id: str
    name: str
    url: str  # full-size image (served under /assets/)
    colours: dict[str, str] | None = None  # bloom / charm colour → url


class Catalog(BaseModel):
    """Kit pieces the plan can point at, by kind (GET /api/catalog)."""

    backgrounds: list[CatalogItem]
    blooms: list[CatalogItem]
    logos: list[CatalogItem]
    illustrations: list[CatalogItem]
    product_ui: list[CatalogItem]
    charms: list[CatalogItem]
    references: list[CatalogItem]  # real Xero ads for "Look like" (id = file stem)


class ModelStep(BaseModel):
    step: str
    provider: str
    model: str
    ready: bool  # the provider's key (and base URL, if any) is set
    missing: list[str] = Field(default_factory=list)  # env var names that are not set


class ModelsInfo(BaseModel):
    """GET /api/models: what each step will use, and the recordings replay can use."""

    steps: list[ModelStep]
    image_models: list[str]  # choices for RunSettings.image_model
    recordings: list[str]  # ids under backend/generated/recordings/
