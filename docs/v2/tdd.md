# makeIt v2: technical design

Status: **draft 2** (after the architecture + staff design reviews, §10) · 8 Dec 2026 · implements [prd.md](prd.md) draft 3 · branch `user/lakshay/v2` · base e04019c

**Contract version:** `backend/v2/{schema,hook,ports}.py`, `frontend/src/run/{types,api,format}.ts` and the three prop stubs as committed in wave 0. When this document and those files disagree, **the files win**; say so to the hub instead of resolving it yourself.

## 1. Shape in one paragraph

A **run** is a durable record (`schema.RunRecord`) saved as one JSON file and changed only through `RunStore.update(run_id, mutate)`. Every state check lives inside a mutate (raise `ports.Conflict` → nothing written → HTTP 409), and the store re-derives the run's **status** from its steps after every mutate. A **state-driven pipeline** (`Pipeline.advance`, one loop per run, started with `kick`) reads the record and does the next thing: plan → questions → plan review → start every try that has pending steps. Each try runs its steps in its own task. Pausing for the user and surviving a restart are the same mechanism: nothing waits in memory. Every model call made during a run, including those inside the shipped `designer`, `breaker` and `review` code, goes through one **gateway** (run level: `hook.use(gateway)`; step level: `hook.scoped(...)`), which routes on (step, call kind), records the call with its input and output files on its step, and in **replay** answers from a recorded run. Shipped call sites keep their own retries, timeouts and semaphores; only their transport line changes. The frontend's SSE stream sends the **whole record** on connect and after every change; every screen is a pure function of the latest record, and screens hold **locators** (`StepRef`, try numbers), never copies.

```
Home ─ New run dialog ──POST /api/runs──▶ api.py ─▶ Pipeline.create ─▶ kick(run) ─▶ advance loop
                                             │ validate.py (422)          │ RunStore.update(mutate) only
Run page ◀── SSE: whole record per change ── store.watch                  │ try tasks: picture → compose → publish
  Timeline · Plan board · Version cards · Inspector                       │            → review ∥ layers
                                                    hook.use(gateway) + hook.scoped(purpose, step, sink)
                                                    Gateway ─▶ LiveProvider (models.json)
                                                            └▶ ReplayProvider (recordings/<id>)
```

## 2. Wave 0 (the contract, committed before the fleet starts)

| File | What it fixes |
|---|---|
| `backend/v2/schema.py` | Every model, limits, step ids, `PURPOSES`, `BLOOM_ROLES`, `STOPPED`, the `PlanError.field` format. **Source of truth.** |
| `backend/v2/hook.py` | Two context levels: `use(gateway)` / `active()` (run) and `scope` / `scoped` / `current()` (step); `ModelGateway` protocol (with `timeout` on both calls); `NoRetry` and its subclasses `ScopeMissing`, `ReplayMiss`, `RouteMissing`; `CallSink`. |
| `backend/v2/ports.py` | `Conflict`, `ArtifactSink` (async `save`), `RunStorePort`, `PipelinePort`. Tasks code against these, not against each other's modules. |
| `backend/v2/{store,registry,gateway,replay,pipeline}.py` | **Stubs** with the final signatures. Constructors work; methods raise `NotImplementedError`. Each is owned by one task (§7), which replaces the bodies and keeps the signatures. |
| `backend/config.py` | Imports with no keys (lazy clients); `MAKEIT_ASSETS_DIR / _GENERATED_DIR / _DESIGNS_DIR / _SKIP_DOTENV`. |
| `backend/designer.py` `kit_path`, `backend/build.py` `_local` | `/assets/…` URLs resolve against `ASSETS_DIR` (same files by default; the synthetic kit in tests). |
| `backend/tests/{conftest,kit}.py` | Synthetic kit (3 of each kind, colour variants, 7 references) in a temp folder; keys removed. `test_scaffold.py` proves the shipped `compose_inputs` runs on it. |
| `frontend/src/run/types.ts` | Mirror of `schema.py`, constants included. |
| `frontend/src/run/api.ts` | Every client call + `watchRun`. `savePlan` and `redoVersion` return plan errors (422) instead of throwing. |
| `frontend/src/run/format.ts` | `fmtSecs`, `fmtCost`, `fmtAgo`, `stepSecs`, `callsCost`, `allSteps`, `runCost`, `currentAttempt`, `StepRef`, `resolveStep`, `stepTitle`. |
| `frontend/src/run/{PlanBoard,StepInspector,VersionCard}.tsx` | Prop contracts (stubs). `StepInspector({run, stepRef, onClose})`; `VersionCard` actions carry the try they start from. |

## 3. Data rules (beyond the field comments in schema.py)

- **Ids, not numbers.** The plan stores catalog ids (`bloom-07`, `logo-02`); `style_ad` is a references file stem. Grid numbers exist only inside a director call and inside the adapter to shipped code (§4.3), which maps id ↔ 1-based catalog position (catalogs only ever append, so positions are stable).
- **Run steps** are always the three `RUN_STEPS` in order. `questions` is `skipped` when there are none; `plan_review` is `skipped` in auto mode and `waiting` while the user reviews.
- **Try steps** are always the five `ATTEMPT_STEPS`. `picture`, `compose`, `publish` are the **core** steps; `review` and `layers` are **trailing** steps.
  - `picture` is `skipped` when the source is `none` or for an Adjust try (detail `not needed`), or `done` with detail `reused try K` when the try reuses an earlier picture.
  - A try's `status` becomes `done` in the same mutate that finishes `publish`. Trailing steps then run with their own status; a failed trailing step never fails the try (`layers` → `"failed"`, review → `null`).
  - When a core step fails: that step `error`, try `error`, every later step `skipped`.
- **Status is derived, never set** (`store.derive_status`, applied after every mutate). First match wins:
  1. questions `waiting` → `waiting_answers`
  2. plan_review `waiting` → `waiting_plan`
  3. `rec.error == STOPPED` → `interrupted`
  4. any step (run or try) `running` or `pending` → `running`
  5. `rec.error`, a failed run step, or a version whose **current** try failed → `error`
  6. otherwise → `done`

  Consequence: the mutate that finishes plan review (approve, or auto-skip) **creates the versions with try 1 in the same mutate**, so status never reads `done` between approve and the first try.
- **Restart** (`store.fail_in_flight`, run by `load_all` on every run whatever its status, and by the crash handler with the crash message):
  - Compute the status first.
  - Every `running` step becomes `error(message)`.
  - Every `running` try becomes `error`, and its `pending` steps become `skipped`.
  - On a `done` try, a trailing step that was `running` becomes `error` and `layers` becomes `"failed"`.
  - If the status was `running` before the sweep, set `rec.error = message`.
  - Runs paused at questions or plan review are untouched (R1b).
- **Tries:**
  - `n = max(n) + 1`.
  - `version.current = n` **as the try is created**, so the card and the timeline show it being made. **Use this one** moves `current` to any `done` try.
  - Every later mutate finds the try by `n` (`attempt_of(rec, v, n)`), never by `[-1]` or by `current`.
  - A new try is refused (Conflict) while any try of that version has a core step `pending` or `running`. Trailing steps of an earlier try may still be running; they write only to their own try.
- **The plan has one owner at a time.** `run.plan` is the draft: editable (`PUT /plan`) only while `waiting_plan`, frozen at approve. After making, a version's choices are its current try's `plan` (the board's "Change choices" column and the collapsed summary both read `currentAttempt(v).plan`).
- **Design ids:** `d-run-<run_id>-v<index+1>-a<n>`. The finished PNG is `GENERATED_DIR/ads/<design_id>.png`, the 480 px thumbnail `DESIGNS_DIR/<design_id>.png`, and the record `DESIGNS_DIR/<design_id>.json` in the **full** shipped shape: `{id, name: "Version N · try K", updated_at, width, height, state: null, layout: null, image, inspiration, review: null, direction}`. width/height come from the finished image (not from `run.size`). Layers write `layout` unconditionally (as `jobs._split_all` does). Home hides every try's design except each version's listed one (`RunStore.hidden_design_ids`).
- **Artifacts** live in `GENERATED_DIR/v2runs/<run_id>/artifacts/` (served by the existing `/generated` mount). Images are named by content hash (`img-<sha1[:12]>.png`); text/json are `<hint>-<uuid8>.txt|json`. `save` encodes in a worker thread.
- **Plan errors** use `PlanError.field` paths inside one VersionPlan (see schema.py), the same for `PUT /plan` and redo.

## 4. Backend design (LLD)

### 4.1 Gateway, registry, replay, hook lines (task `gateway`)

**Why it exists:** without one seam, tracing and replay would need edits in every prompt-building function, and per-step model choice would stay hard-coded in four files.

`backend/models.json` (committed, no secrets). The default is today's behaviour:

```json
{
  "providers": {
    "openai": {"base_url": null, "key_env": "OPENAI_API_KEY"},
    "flash":  {"base_url_env": "DEEPSEEK_FLASH_BASE_URL", "key_env": "DEEPSEEK_FLASH_API_KEY"},
    "pro":    {"base_url_env": "DEEPSEEK_PRO_BASE_URL",   "key_env": "DEEPSEEK_PRO_API_KEY"}
  },
  "steps": {
    "director":    {"kind": "chat",  "provider": "flash",  "model_env": "DEEPSEEK_FLASH_MODEL"},
    "copy":        {"kind": "chat",  "provider": "pro",    "model_env": "DEEPSEEK_PRO_MODEL"},
    "picture":     {"kind": "image", "provider": "openai", "model_env": "OPENAI_IMAGE_MODEL", "model": "gpt-image-2.5-flare"},
    "compose":     {"kind": "image", "provider": "openai", "model_env": "OPENAI_IMAGE_MODEL", "model": "gpt-image-2.5-flare"},
    "layers":      {"kind": "image", "provider": "openai", "model_env": "OPENAI_IMAGE_MODEL", "model": "gpt-image-2.5-flare"},
    "layers_text": {"kind": "chat",  "provider": "flash",  "model_env": "DEEPSEEK_FLASH_MODEL"},
    "review":      {"kind": "chat",  "provider": "flash",  "model_env": "DEEPSEEK_FLASH_MODEL"}
  },
  "image_models": ["gpt-image-2.5-flare", "gpt-image-2.6-sunburst", "gpt-image-2.6-flare"],
  "prices": {
    "chat_per_mtok": {"default": {"in": 0.5, "out": 2.0}},
    "image_per_call": {"default": {"low": 0.02, "medium": 0.05, "high": 0.2}}
  }
}
```

**Registry and gateway (`registry.py`, `gateway.py`)**

| Function | What | Pseudocode |
|---|---|---|
| `Registry.load(path)` | Parse models.json | Keep providers, steps, image_models and prices. Never read keys here. Every `kind: image` step that makes chat calls (`layers`) must have a `<step>_text` chat entry, or raise `ValueError`. |
| `Registry.route(step, kind, settings)` | Which model answers this call | `cfg = steps[step]`. IF `cfg.kind != kind`: `cfg = steps.get(f"{step}_text")` when `kind == "chat"`, else None. IF None → `hook.RouteMissing(f"{step} has no {kind} model")`. `model = env[model_env] or cfg.model`. IF image: `params.quality = settings.quality`, and IF `settings.image_model`: `model = settings.image_model`. RETURN `Route(step=the key used, kind, provider, model, params)`. |
| `Registry.client(provider)` | Cached AsyncOpenAI | IF a needed env var is unset → `RuntimeError("Missing <NAME> (models.json provider <p>)")`. Never fails at import. |
| `Registry.status()` / `image_models()` | For `GET /api/models` | Per step: `ready` = every needed env var is set; `missing` = the unset names. |
| `Registry.price(route, tin, tout)` | Estimated USD | Chat: tokens × per-Mtok (None if no tokens). Image: per call by quality. Replay calls are priced as the live call would have been. |
| `Gateway.chat_json(messages, *, timeout, model_hint)` | One call, one attempt, always recorded | `s = hook.current()`; IF None → `raise hook.ScopeMissing`. `route = registry.route(s.step, "chat", settings)`. Inputs: each data-URL image decoded and saved; then the messages, with images replaced by artifact names, saved as json "messages". Build the `ModelCall`. `t0`; TRY `reply, usage = await provider.chat_json(route, messages, timeout)`; outputs = json "reply"; tokens; cost. EXCEPT BaseException e: `call.error = "cancelled"` if CancelledError, else `f"{type}: {e}"[:500]`; re-raise **unchanged** (call sites' `except RateLimitError` must still match). FINALLY: secs; `replayed = provider is replay`; `await s.sink(call)`. |
| `Gateway.image_edit(images, prompt, *, size, background, timeout)` | Same pattern | Inputs: each image (label = its name) + text "prompt". `params = {size, quality, background, timeout}`. Output: an image artifact. |
| `LiveProvider.chat_json(route, messages, timeout)` | The real call, once | `client.with_options(timeout=timeout or route.params.timeout, max_retries=0)`; `response_format=json_object`. Parse the content; IF it is not a JSON object → `raise BadReply` (a ValueError: the call site retries it like today's bad JSON). usage = `resp.usage`. |
| `LiveProvider.image_edit(...)` | The real call; the SDK retries up to `params.max_retries` (models.json: 2 for picture/compose, which had no loop of their own in v1; 0 for layers, whose call site loops) | `images.edit(model, image=files, prompt, size, quality)`, plus `background="transparent", output_format="png"` when transparent. Decode b64 → PIL. |

**Hook edits in shipped code.** Only the transport line changes; each site's retry, timeout and semaphore stay as they are:

| File · function | Change |
|---|---|
| `backend/agent.py` `complete_json` | `gw = hook.active()`. Only when `gw is None` read `LLMS[model]` (it raises without keys). Inside the existing loop: `if gw: return await gw.chat_json(messages, timeout=timeout, model_hint=model)`. Add `except hook.NoRetry: raise` before the retry `except`. |
| `backend/designer.py` `gpt_edit` | First lines: `if (gw := hook.active()): return await gw.image_edit(images, prompt, size=size)`. |
| `backend/breaker.py` `_edit` | Inside the existing 2-try loop: `if gw: return await gw.image_edit([("ad", ad)], prompt, size=size, background="transparent" if transparent else None, timeout=CALL_TIMEOUT)`. Add `except hook.NoRetry: raise` before `except Exception`. |
| `review/stages.py` `ask` | Build `content` as today. Inside `async with _sem` and the 4-try loop: `if gw: return await gw.chat_json([...system, user...], timeout=20, model_hint="flash")`; `except hook.NoRetry: raise` first. Import `hook` with `try: from v2 import hook except ImportError: hook = None`, so review still runs standalone. |

**Replay (`replay.py`).** A recording is `GENERATED_DIR/recordings/<id>/` containing:
- `upload.<ext>`
- `plan.json`, and optionally `copy.json`
- `picture_N.png`, `compose_N.txt`, `final_N.png`
- `design_N.json`, which holds `layout` and `review`, either possibly null
- `layers_N/`

N is 1-based. **One slot rule** serves every artifact of a try: `slot(v, n) = (v + n − 1) % count()`, so try 2 visibly differs.

| Function | Pseudocode |
|---|---|
| `list_recordings()` | Folders that have `plan.json`, an `upload.*` and `final_1.png`, sorted. |
| `Recording` | Read-only accessors. A missing file or an empty set → `hook.ReplayMiss` with a plain message, never a modulo by 0. |
| `ReplayProvider.chat_json` | sleep `delay` (env `MAKEIT_REPLAY_DELAY`, default 0.8). `plan.background` → `plan["background"]`. `plan.highlights` → `plan["highlights"]`. `copy.rewrite` → `copy["text"]` (the `{headline, body, cta}` reply `designer.rewrite_copy` reads) when recorded, else `{}` (it then keeps the draft). Anything else → `ReplayMiss(purpose)`. usage None. |
| `ReplayProvider.image_edit` | sleep. Purpose `picture` → `picture_<slot+1>.png`. `compose` → `final_<slot+1>.png`. `adjust` → a copy of input image 1. Every compose/adjust image gets the **stamp**: a band at the bottom reading `Replay · V<v+1> · try <n>` plus `scope.note` (truncated to fit). Anything else → `ReplayMiss`. |
| `replay_layers(rec, slot, design_id)` | IF `layers_<slot+1>/` is missing or the layout is null → None. Copy the files to `GENERATED_DIR/ads/<design_id>/`, take the layout, rewrite every `props.src` prefix `/generated/ads/<old>/` → `/generated/ads/<design_id>/`, RETURN it. |
| `replay_review(rec, slot)` | `design_<slot+1>.json["review"]` as `Review`, or None. |

**Tests (acceptance, task `gateway`):**
- `test_gateway.py::test_scope_survives_gather`: two `hook.scoped` calls in one `gather` record two calls with their own purposes.
- `::test_call_without_scope_raises`: gateway active, no scope → `ScopeMissing`, and nothing is sent to the provider.
- `::test_shipped_path_when_inactive`: with no gateway, `agent.complete_json` reaches the shipped client. A fake LLMS proves it, and so does the "Missing … in .env" error.
- `::test_route_on_kind`: a chat call in the `layers` scope routes to `layers_text`; an image call in `director` → `RouteMissing`.
- `::test_error_and_cancel_recorded`: a provider error and a `wait_for` cancellation each leave one ModelCall with `error` set.
- `::test_rate_limit_retried_by_call_site`: a provider that raises `RateLimitError` once makes `complete_json` record 2 calls and return the reply.
- `::test_breaker_and_review_through_gateway`: a **scripted provider** drives the REAL `breaker.split_image` and `review.run_flat.review_flat` offline. It answers each image call with a blank transparent PNG, `read_text` with `{"blocks": []}`, and every other chat call with an empty JSON object the caller accepts. Assert ≥ 1 image call and ≥ 1 chat call recorded, with routes `layers` / `layers_text` / `review`. If review_flat cannot run offline at all, the test asserts the reason and the task reports it.
- `test_replay.py`: the slot rule. ReplayMiss on an empty set. The stamp changes the pixels. `replay_layers` rewrites srcs and returns None for `ddd8e9d1ee` slot 1. These tests run on a tiny recording the test writes into the temp GENERATED_DIR.

### 4.2 Run store (task `store`)

| Function | Pseudocode |
|---|---|
| `RunStore(root=GENERATED_DIR/"v2runs")` | mkdir; `_runs: dict[id, RunRecord]`; per-run `asyncio.Lock`; per-run `asyncio.Event` swapped on each change. |
| `load_all()` | For every `<root>/<id>/run.json`: parse (skip unreadable files with a log line); `fail_in_flight(rec)`; re-derive; save if changed; keep. |
| `create(rec)` | IF the id exists → ValueError. Derive status; write atomically (tmp + `os.replace`); remember. |
| `get(id)` | Deep copy; KeyError when unknown. |
| `list()` | Newest `created_at` first. thumbnail = image url of version 0's current try. cost = the same sum as `format.runCost` (shared fixture test). |
| `update(id, mutate)` | Under the lock: copy; `mutate(copy)` (a `Conflict` propagates and nothing is written); `status = derive_status`; seq+1; updated_at; validate; write atomically **in a worker thread**; store; set and replace the run's Event. RETURN a copy. |
| `watch(id)` | Yield the current record. LOOP: wait on the run's current Event (timeout 15 s → yield None). On a change, yield the latest record if its seq advanced. **Never** hold the lock while yielding. |
| `artifacts(id)` | `ArtifactSink`: `save` runs encode + hash + write in `asyncio.to_thread`; dedupes images by hash. |
| `hidden_design_ids()` | For every run and version: listed try = current if it has a design_id, else the latest try with one. Hide every other try's design_id. |
| `derive_status(rec)`, `fail_in_flight(rec, message)` | §3. Pure, unit-tested on hand-built records. |

**Tests (acceptance):**
- `test_store.py::test_derive_status_table`: one case per rule in §3.
- `::test_restart_sweeps_tries_on_done_run`: a done run with try 2 running → after `load_all`, try 2 is `error(STOPPED)` and the run is `interrupted`.
- `::test_restart_keeps_paused_run`.
- `::test_conflict_writes_nothing`: a mutate that raises Conflict leaves seq and the file unchanged.
- `::test_watch_does_not_block_update`: an un-consumed watcher; 20 updates complete.
- `::test_hidden_design_ids`.
- `::test_artifact_dedupe`.

### 4.3 Adapter to shipped code, plan import, golden check (task `pipeline`)

**Why one adapter:** compose, breaker and the design direction all need a VersionPlan in the shipped dict shapes. Mirroring `compose_inputs` would fork a 45-line prompt builder, so we translate once and call the shipped functions unchanged.

| Function (`v2/shipped.py`) | Pseudocode |
|---|---|
| `position(file, id)` | 1-based index of id in `designer.load(file)`, or None. |
| `effective_absent(vp, absent)` | Drop entries containing "button" or "cta" when `vp.text.cta` is set. Drop entries containing "body" when `vp.text.body` is set. (R4b: a filled slot beats the list.) |
| `to_shipped(vp, plan)` | → `(version_dict, hi_dict, text_dict)`. version = `{background: position(...) or None, bloom: {use, number, colour, role} or {use: False}, logo: position(...)}`. hi = `{product_ui: [positions], charms: [positions], present: plan.present, absent: effective_absent(...), main_picture: {source}}`. text = `vp.text.model_dump()`. |
| `compose_request(ref, style_ad, vp, plan, picture)` | `designer.compose_inputs(ref, style_ad, *to_shipped(vp, plan)[:2], picture, text)`, unchanged. |
| `picture_request(ref, style_ad, vp)` | Generate: `designer.make_pictures(ref, {"main_picture": {"source": {photo: "generate_photo", object: "generate_object", illustration: "generate_illustration"}[kind], "prompts": [prompt]}}, style_ad)[0]`. Illustration: `designer.thumb(url of asset_id)`. None: None. |
| `breaker_plan(vp)` | `{"highlights": {"main_picture": {"source": vp.picture.source}, "product_ui": vp.product_ui_ids, "charms": vp.charm_ids, "text": {"cta": vp.text.cta}}}`. A screen-only version cuts a "screen" layer, not a "picture" one. |
| `design_record(design_id, name, im, inspiration, direction)` | The full shipped shape (§3). |
| `direction(vp, plan, v)` | `designer.version_summary(*to_shipped(vp, plan)[:2], v)`. |
| `style_ad_image(style_ad_id)` | `designer.flat(ASSETS_DIR/"references"/f"{id}.png")`; when None → `designer.style_ad_for({"background": {}})`. |

| Function (`v2/plan_adapter.py`) | Pseudocode |
|---|---|
| `plan_from_directors(background, highlights, n)` | Builds a `Plan` of ids from the directors' replies. Same choices as the shipped designer, step by step: |
| — versions | `given = background.versions or [{"background": 5, "logo": 2}]`, cycled to n. |
| — `ids(file, nums)` | `[e["id"] for e in (designer.pick(file, x) for x in nums or []) if e]` (strings and ints both work; misses dropped). |
| — background, logo | background id, or None (plain white). logo id, or `logos[1]` with a note. |
| — bloom | When `use`: the bloom id. colour kept if in `colours_available`, else blue with a note. role kept if in `BLOOM_ROLES`, else `"accent at an edge"`. |
| — picture | Version i: `illustration` with pics → `pics[i % len]`. `generate_*` with prompts → `prompts[i % len]`, kind from the source. Anything else, or an empty list → `none`. |
| — product_ui, charms | Clamped to 2 / 3, with a note ("3 product screens → 2"). |
| — text | headline None → `""` with a note. cta dropped when absent mentions button/cta (the shipped rule, applied once at import). |
| — style_ad | The stem of the first *valid* `closest_xero_ads` number (as `style_ad_for`), else the 7th reference. |
| — why, notes | `why` = the highlights' why; each version's `why` = its background version's why. present / absent / questions are copied. |

**Golden check: `v2/golden.py` (script, real kit)**
- For each recording, take every version: `compose_request(...)`'s prompt must equal `compose_N.txt` byte for byte, and its image names must match.
- Run it with `cd backend && uv run python -m v2.golden`. It prints `N/N prompts identical` and exits non-zero on any difference.
- It runs in the pipeline worktree, which has the real kit and recordings copied in, and again by the hub after merge.

### 4.4 Pipeline (task `pipeline`)

| Function | Pseudocode |
|---|---|
| `Toolkit` (`toolkit.py`) | dataclass: `gateway`; `split(design_id, vp, slot) -> layout \| None`; `review(design_id, slot) -> Review \| None`; `recording` (None when live). Grids are always `await asyncio.to_thread(designer.grids)` (the directors index them, also in replay; they build on the synthetic kit too). |
| `make_toolkit(run, store)` | `sink = store.artifacts(run.id)`. **Replay:** `Gateway(registry, settings, sink, ReplayProvider(rec))`; split = `replay_layers(rec, slot, id)`; review = `replay_review(rec, slot)`. **Live:** split = `wait_for(breaker.split(id, breaker_plan(vp)), 120)`; review = `wait_for(review_flat(path), 90)` → escalate → `Review` (the logic of `jobs._review_images`; errors propagate onto the step instead of being swallowed). |
| `replay_slot(rec, v, n)` | Follow `based_on` while the try is an Adjust; RETURN `recording.slot(v, that n)`. |
| `Pipeline(store, toolkit_factory=make_toolkit)` | `_loops: dict[run_id, Task]`, `_dirty: set`, `_tries: dict[(run_id, v, n), Task]`. |
| `_spawn(run_id, coro_fn, *args)` | The task body is `tk = factory(store.get(run_id), store); with hook.use(tk.gateway): await coro_fn(run_id, *args, tk)`. It keeps a reference. A crash → `store.update(run_id, lambda r: fail_in_flight(r, f"{type}: {err}"))`. **Every** background task goes through `_spawn`, so every one has the gateway. |
| `kick(run_id)` | IF a loop task is alive → add to `_dirty`; ELSE `_spawn(advance)`. |
| `advance(run_id, tk)` | LOOP, steps 1–6 below. |
| 1. | Discard `run_id` from `_dirty`; `rec = get`. |
| 2. | IF plan step `pending` → `await _plan`; continue. |
| 3. | IF questions ∉ {done, skipped} AND `plan.answers is not None` → `await _rewrite_copy`; continue. (A retry after a failed rewrite therefore still rewrites.) |
| 4. | IF questions `waiting` → break (paused for answers). |
| 5. | IF plan_review `pending`: guided → mutate it to `waiting`, then break; auto → mutate `skipped` + create versions; continue. |
| 6. | FOR each try with a core step `pending` and no live task in `_tries` → `_spawn(_run_try, v, n)`. IF `run_id` was re-added to `_dirty` meanwhile → continue; ELSE break. |
| `create(image, ext, brief, settings)` | id = uuid hex[:10]. Replay: image = `Recording.upload()` (400 if the recording is unknown). Save the source artifact. Record with `RUN_STEPS` pending; `store.create`; `kick`; RETURN record. |
| `_plan(run_id, tk)` | Mark the step running. `g = await asyncio.to_thread(designer.grids)`; `ref`. `bg, hi = await gather(hook.scoped("plan.background", "director", sink, designer.background_director, ref, g, n), hook.scoped("plan.highlights", "director", sink, designer.highlights_director, ref, g, [brief] if brief.strip() else []))`. `plan = plan_from_directors`; `size = designer.canvas_size(ref)`. Save a `plan.json` artifact on the step; detail `"N versions · <size>"`. In ONE mutate: step done; `rec.plan`; `rec.size`; questions → `waiting` if `plan.questions`, else `skipped`. |
| `answer(run_id, answers)` | mutate: IF questions ≠ waiting → Conflict; `plan.answers = answers`; questions → `pending` (the rewrite is next). kick. |
| `_rewrite_copy(run_id, tk)` | Mark the step running. IF any answer is non-blank: `text = await hook.scoped("copy.rewrite", "copy", sink, designer.rewrite_copy, ref, hi_dict, answers)` → set every version's text (headline / body / cta from the reply; cta kept as None when absent mentions button). Step done (detail `"copy rewritten"` or `"no answers"`). |
| `update_plan(run_id, plan)` | mutate: IF status ≠ waiting_plan → Conflict; `rec.plan = plan`. |
| `approve(run_id)` | mutate: IF plan_review ≠ waiting → Conflict; plan_review done; create a `VersionRecord` per plan version with try 1 (`from_step="plan"`, all steps pending). kick. |
| `_run_try(run_id, v, n, tk)` | Each step runs inside `hook.scope(purpose, step, sink=append the call to this step, version=v, attempt=n, note=changes_note)`: picture → compose (or adjust) → publish. Publish's mutate also sets the try `done`. Then `gather(_review_step, _layers_step)`. A core-step exception → step error, try error, later steps skipped (§3). Other versions are never touched. |
| — picture | Adjust → skipped. Reuse (`from_step` compose; or plan with an unchanged `picture` vs the base try) → `reused try K`, picture artifact copied from the base. Otherwise `shipped.picture_request` under purpose `picture`. |
| — compose | `images, prompt = shipped.compose_request(...)`; `image = await designer.gpt_edit(images, prompt, rec.size)` (routed by the hook). **Adjust:** `designer.gpt_edit([("ad", base try image)], ADJUST.format(instruction=...), rec.size)` under purpose `adjust`. `ADJUST = "This is a finished Xero ad. Keep everything in it exactly the same; change only this: {instruction}"`. |
| — publish | Write `ads/<id>.png`, the thumbnail and `shipped.design_record(...)`. try.image / design_id; try done. |
| — review / layers | `tk.review(id, slot)` → `try.review` + the design record's review. `tk.split(id, vp, slot)` → `try.layers` ready, plus the design record's layout. A None layout in replay → step `skipped`, detail `not recorded`, layers `"failed"`. |
| `changes_note(vp, base_vp, instruction)` | Short text listing the changed slots (`"background → background_template-09 · button → Book a demo"`), or `adjust: <instruction>`. Replay prints it in the stamp. |
| `redo(run_id, v, from, plan, instruction, based_on)` | mutate: version exists (else KeyError → 404); no core step of v pending/running (else Conflict). `base = attempt_of(v, based_on or current)`. `picture` needs `base.plan.picture.source == "generate"` (else Conflict). `adjust` needs `base.image` and a non-blank instruction (else Conflict). New try: `n = max+1`; `plan = plan or base.plan`; `from_step`; `instruction`; `based_on = base.n`; steps pending; `current = n`. kick. RETURN n. |
| `use_attempt(run_id, v, n)` | mutate: the try exists and is `done` (else Conflict); `current = n`. |
| `retry(run_id)` | mutate: IF status ∉ {error, interrupted} → Conflict. Clear `rec.error`; failed run steps → pending. For each version whose current try failed: a new try with `from_step = failed.from_step` (`compose` when the failed try has a picture), the same plan and instruction, `based_on = failed.n`, `current = n`. kick. |

**Tests (acceptance)** run on a fake toolkit whose gateway is a real `Gateway` with a scripted provider:
- `test_pipeline.py::test_guided_run_pauses_then_makes`
- `::test_empty_brief_sends_no_notes`
- `::test_questions_then_retry_after_failed_rewrite_still_rewrites`
- `::test_two_concurrent_approves_one_conflict_one_make`
- `::test_status_never_done_between_approve_and_first_try`
- `::test_plan_edit_changes_compose_inputs`: the compose call's inputs include the new background image.
- `::test_typed_button_overrides_absent` (R4b)
- `::test_redo_touches_only_that_version`
- `::test_redo_while_trailing_steps_run`: try 1's late layers land on try 1.
- `::test_adjust_sends_try_image_and_instruction`
- `::test_restart_mid_redo_on_done_run_then_resume`
- `::test_every_call_recorded_on_its_step`

`test_plan_adapter.py` covers:
- string and int grid numbers
- empty lists
- clamping notes
- the style-ad rule
- headline None

### 4.5 API, catalog, validation (task `api`)

| Function | Pseudocode |
|---|---|
| `kit_catalog()` (`v2/catalog.py`) | `schema.Catalog` from `designer.load(<kind>.json)`. Each item: id, name, url. Blooms and charms get `colours` = their `variants`. references = `sorted(ASSETS_DIR/"references"/*.png)` as `{id: stem, name: "Xero ad N", url: "/assets/references/<file>"}`. |
| `validate_version(vp, index, catalog)` (`v2/validate.py`) | Checks (field paths as in schema): every id exists; bloom colour is in that bloom's colours; role is in `BLOOM_ROLES`; ≤ 2 screens and ≤ 3 charms; headline non-blank ("Add a headline"); generate needs a prompt; illustration needs an asset. |
| `validate_plan(plan, catalog)` | 1–4 versions; `style_ad` exists; then `validate_version` for each. |
| `errors_from_pydantic(exc, version=None)` | loc → `PlanError` by the schema rule. |
| `plan_errors(errors)` | `JSONResponse(422, {"errors": [...]})`: a top-level `errors` key (not FastAPI's `detail`). Used by `PUT /plan` and redo. |
| `make_router(store, pipeline, registry)` | The routes in §5. A `Conflict` becomes 409 `{detail}`; `KeyError` → 404. |
| `main.py` | Include the router with lazily built singletons (constructed at startup, not import). Startup calls `store.load_all()`. `list_designs` skips `store.hidden_design_ids()`. |

**Tests (acceptance):**
- `test_api.py::test_plan_422_has_top_level_errors`
- `::test_redo_422_has_top_level_errors_with_version_index`
- `::test_conflict_is_409`
- `::test_designs_list_200_with_v2_design` (the full record; a hidden try is not listed)
- `::test_events_stream_sends_record_on_connect`
- `::test_models_lists_steps_without_keys`
- `::test_catalog_has_colours_and_references`
- `::test_create_replay_run_without_image`

## 5. API

| Method + path | Body | Reply | Errors |
|---|---|---|---|
| `POST /api/runs` | `{image: data URL \| null, brief, settings}` | `{id}` 201 | 400 no image and no replay, or unknown recording; 413 image > 20 MB |
| `GET /api/runs` | — | `RunSummary[]` | — |
| `GET /api/runs/{id}` | — | `RunRecord` | 404 |
| `GET /api/runs/{id}/events` | — | `text/event-stream`: `data: <RunRecord JSON>` on connect and on each change; `: keep-alive` every 15 s | 404 |
| `POST /api/runs/{id}/answers` | `{answers: string[]}` | `RunRecord` | 409 |
| `PUT /api/runs/{id}/plan` | `Plan` (validated by hand) | `RunRecord` | 422 `{errors}`; 409 |
| `POST /api/runs/{id}/approve` | — | `RunRecord` | 409 |
| `POST /api/runs/{id}/versions/{v}/redo` | `{from: plan\|picture\|compose\|adjust, plan: VersionPlan\|null, instruction: string\|null, based_on: int\|null}` (`from` via `Field(alias="from")`) | `{attempt}` | 404; 409; 422 `{errors}` (version index = v) |
| `POST /api/runs/{id}/versions/{v}/use` | `{attempt}` | `RunRecord` | 404 / 409 |
| `POST /api/runs/{id}/retry` | — | `RunRecord` | 409 |
| `GET /api/catalog` | — | `Catalog` | — |
| `GET /api/models` | — | `ModelsInfo` | — |

The old routes (`/api/jobs*`, `/api/designs*`, `/api/agent/*`, brand) are untouched, except that `GET /api/designs` hides non-listed v2 tries.

## 6. Frontend design

The route is `#/run/<id>` → `RunPage`. Run screens import only from `./types`, `./api`, `./format` and the prop contracts. Each component imports its own CSS file. `app.css` is never edited; its variables and classes may be used. Icons come from lucide-react only. Labels follow PRD §6 exactly.

### 6.1 Run page: `RunPage.tsx`, `Timeline.tsx`, `useRun.ts`, `run.css`, the `App.tsx` route (task `fe-run`)

- **`useRun(id)`:** `watchRun` → the latest `RunRecord`. If the stream is lost, `getRun` once. A `now` ticker every 500 ms, only while some step is running.
- **Header:** makeIt logo → Home. Title "Ad set · `fmtAgo`". Total time. Est. cost (`runCost`). A **Replay** chip when `settings.replay` is set.
- **Left column (320 px):** the source ad, then the `Timeline`.
- **Main area, by status:**
  - `waiting_answers`: the questions form. One input per question, **Continue**; blank = skip.
  - `waiting_plan`: the `PlanBoard`. The draft is held here; submit → `savePlan`, then `approveRun`. Errors are passed down.
  - Otherwise: the read-only plan summary (each version's current try plan, collapsed), then a grid of `VersionCard`.
  - `error` / `interrupted`: a banner with the error text and **Resume** (`retryRun`).
- **Timeline:** the run steps, then a group "Version N · try K" per version with its current try's steps. Each row shows a status icon, the label, live secs, cost, and the detail on hover. Click → `setInspector(StepRef)`; the inspector receives `{run, stepRef}`.
- **Change choices** from a card: `PlanBoard` with `focusVersion`. The draft is a Plan whose version v is that try's plan. Submit → `redoVersion(id, v, 'plan', {plan, basedOn})`; returned errors are shown on the board.
- **Test:** `runView.ts` + `runView.test.ts`, a pure function from record to view-model (stage, banner, timeline groups).

### 6.2 Plan board: `PlanBoard.tsx`, `AssetPicker.tsx`, `plan.css`, `planEdit.ts` (+test) (task `fe-plan`)

- **Above the columns:** **Look like** (the style-ad thumbnail with **Change**, picker kind `references`), and the read-only chips **In the ad** / **Not in the ad**.
- **Columns:** one per version, or only `focusVersion`.
- **Rows:** Background, Bloom, Logo, Main picture, Product screens, Charms, Headline, Body, Button.
  - Image rows show the thumbnail and **Change**; **Remove** where none is allowed.
  - Bloom: colour chips plus a role select (`BLOOM_ROLES`).
  - Charms: no colour choice.
  - Main picture: a source select (Kit illustration / Generate / None). Generate adds a prompt and a kind select.
- **Column header:** "Version N", the reason on hover, **Remove version** (only when more than 1).
- **Footer:**
  - **Add version** copies the last column; hidden at 4.
  - The primary button reads **Make N ads**, or **Redraw version N** with `focusVersion`.
  - The primary button is disabled while submitting or while any shown slot has an error.
  - Each error shows under the slot whose `field` matches.
- **Pure helpers in `planEdit.ts`:** setSlot, addVersion, removeVersion, errorsFor(field, version), and a client-side pre-check that mirrors the 422 rules.

### 6.3 Step inspector: `StepInspector.tsx`, `inspector.css` (task `fe-results`)

- **Layout:** a right-side drawer, 480 px. It re-resolves `stepRef` on every snapshot.
- **Header:** `stepTitle`, status, secs, cost. When there are several calls, a list of them (purpose · model · secs).
- **Per call:**
  - **Model:** provider · model, params shown as chips, and a "replayed" chip.
  - **Inputs:** image thumbnails with labels, each opening the full size. Text and JSON are fetched into a `<pre>` with **Copy**.
  - **Output**, tokens, and the error in red.
- **Below the calls:** step outputs.
- **Empty state:** "Not started". Esc closes.

### 6.4 Version card: `VersionCard.tsx`, `versions.css`, `cardView.ts` (+test) (task `fe-results`)

- **Content:**
  - The current try's image, at the aspect of its own design (width/height from the image).
  - Title "Version N".
  - **Tries (k of m)**: a strip of thumbnails with the current one outlined. A done non-current try shows **Use this one**; an Adjust try shows its instruction on hover.
  - Brand-check counts: issues red only when > 0.
  - **Editable: ready / not yet**.
  - Step chips; a click calls `onOpenStep(StepRef)`.
- **Actions** (each passes the shown try as `basedOn`):
  - **Open in editor** (`#/design/<design_id>`)
  - **Adjust** (an inline text field)
  - **New picture** (generated pictures only)
  - **Redraw ad**
  - **Change choices**
- **While a core step runs:** a spinner, and actions disabled.
- **Error:** "Couldn't make this version" with its error, and **Redraw ad**.

### 6.5 Home: `HomePage.tsx`, `NewRunDialog.tsx`, `RecentRuns.tsx`, `home-runs.css`, `settings.ts` (+test), `useImageInput.ts` (task `fe-home`)

- **Buttons:** the header and hero buttons read **Create from an ad** and open `NewRunDialog`. `UploadDialog` stays in the code, untouched.
- **`NewRunDialog`:**
  - Image input through `useImageInput` (paste, drag, choose, Esc).
  - Brief.
  - **Check choices before drawing / Draw straight away**.
  - Versions 1–4.
  - **Detail**: draft (cheaper) / standard / best → quality low / medium / high.
  - Image model ("Default" + `getModels().image_models`).
  - **Replay a recording** (when there are recordings; then the image is optional).
- **Settings** persist in `localStorage` (`makeit:run-settings`). **Start** → `createRun` → `#/run/<id>`.
- **`RecentRuns`:** "Recent ad sets", above "Your designs", hidden when empty. Each card shows a thumbnail (or the source ad), a status chip, `fmtAgo`, the version count and est. cost.

## 7. Fleet tasks (wave 1, all launched together)

No two tasks own the same file. The contract files from §2 are read-only for every task, except the stub a task owns. A needed contract change is a `question` to the hub. Backend acceptance always ends with the whole suite: `cd backend && uv run pytest`. Frontend: `cd frontend && npm test && npm run build`.

| # | Slug | Owns (only these) | Acceptance (exit 0) |
|---|---|---|---|
| 1 | `gateway` | `backend/v2/{gateway,registry,replay}.py`, `backend/models.json`, hook lines in `backend/agent.py` (`complete_json`), `backend/designer.py` (`gpt_edit`), `backend/breaker.py` (`_edit`), `review/stages.py` (`ask`), `backend/tests/{test_gateway,test_replay}.py` | the named tests in §4.1, then the suite |
| 2 | `store` | `backend/v2/store.py`, `backend/tests/test_store.py` | the named tests in §4.2, then the suite |
| 3 | `pipeline` | `backend/v2/{pipeline,toolkit,plan_adapter,shipped,golden}.py`, `backend/tests/{test_pipeline,test_plan_adapter}.py`, `backend/tests/fakes.py` | the named tests in §4.3–4.4, the suite, and `uv run python -m v2.golden` (all prompts identical) |
| 4 | `api` | `backend/v2/{api,catalog,validate}.py`, `backend/main.py` (router include, startup, `list_designs` filter only), `backend/tests/test_api.py` | the named tests in §4.5, then the suite |
| 5 | `fe-run` | `frontend/src/App.tsx`, `frontend/src/run/{RunPage.tsx,Timeline.tsx,useRun.ts,run.css,runView.ts,runView.test.ts}` | npm test + build |
| 6 | `fe-plan` | `frontend/src/run/{PlanBoard.tsx,AssetPicker.tsx,plan.css,planEdit.ts,planEdit.test.ts}` | npm test + build |
| 7 | `fe-results` | `frontend/src/run/{StepInspector.tsx,VersionCard.tsx,inspector.css,versions.css,cardView.ts,cardView.test.ts}` | npm test + build |
| 8 | `fe-home` | `frontend/src/HomePage.tsx`, `frontend/src/run/{NewRunDialog.tsx,RecentRuns.tsx,home-runs.css,settings.ts,settings.test.ts,useImageInput.ts}` | npm test + build |

**Consumers before producers.** Tests use fakes that satisfy `ports.py` and the stub signatures. The pipeline tests need a working gateway, so `tests/fakes.py` (owned by `pipeline`) holds a minimal recording gateway (`ScriptedGateway`: routes nothing, records a `ModelCall` per call to `hook.current().sink`, answers from a dict by purpose). After merge, the hub re-runs the pipeline tests with the real `Gateway` as well.

## 8. Test strategy

- **Unit (each task):** the named tests above. They are offline, use the synthetic kit and no keys.
- **Golden (pipeline + hub):** compose prompts through the adapter match the recorded `compose_N.txt` byte for byte, on the real kit.
- **Integration (hub, after merge), in the browser with no keys:**
  - Replay `360787a60d` with checks first.
  - Edit version 2's background, then Make.
  - Redraw ad on version 1, then Adjust version 3.
  - Restart the backend during a redraw, then Resume.
  - Reload the page.
  - Then `ddd8e9d1ee` (questions; set a Button on version 1 → R4b) and `e2d3f40e9b` (screens, no picture).
- **Regression:** old modules import; `/api/jobs` still mounted; `test_shipped_path_when_inactive`; a contract-blind reviewer reads the full diff.
- **Not covered:** live model calls (the keys are dead). The scripted-provider test is the only offline evidence for the live layers and review path; reported as such.

## 9. Risks

| Risk | Mitigation |
|---|---|
| A call escapes the gateway → no trace, or a live call in replay | `ScopeMissing` when a run is active with no scope; keys are removed in tests, so a live call fails loudly; `_spawn` is the only way to start a task. |
| Whole-record snapshots grow | The record holds names/urls only; files hold the bytes. A typical record is 100–150 KB with about 110 updates per live run. Revisit if a record passes 1 MB or a run passes 300 updates. |
| `main.save_design` (sync, read-then-write) races a layers write on the same design | Known limitation, unchanged from today; only the try being edited is affected. |
| Encoding images on the loop stalls SSE | `ArtifactSink.save` runs in a worker thread. Urgent if one compose's artifact save blocks the loop > 200 ms. |
| Adjust can't change the plan fields it edits | The try keeps its base plan; the instruction shows on the try. Known limitation. |

## 10. Review log (draft 1 → 2)

Two reviewers read draft 1: the Technical Architect (TA, 10 findings, 14 questions) and the Staff Engineer (SE, 15 issues). Duplicates are merged below.

| # | Finding (raised by) | Verdict | Change |
|---|---|---|---|
| 1 | TDD lags the contract: shape, adjust, button rule, Home listing, restart, fixture id (TA1) | Accept | This draft; contract-version line; stale names swept |
| 2 | No importable backend contract; kit paths not offline (TA2, SE10) | Accept | `ports.py` + stubs; `kit_path` / `_local` follow `ASSETS_DIR`; 7 synthetic references |
| 3 | Scope lost across tasks and gather; gateway only in `_plan` (TA3, SE1) | Accept | Two-level hook; `ScopeMissing`; `_spawn` sets the gateway in every task body; `scoped()` for gather |
| 4 | Routing by step sends `read_text` to the image model (TA4, SE2) | Accept | `route(step, kind)` + `layers_text`; scripted-provider test drives the real breaker and review |
| 5 | Hook above the retry loops drops each site's policy (TA5, SE7) | Accept. This **reverses** the feasibility review's "gateway owns retries". The evidence: `stages.ask`'s `Semaphore(12)`, the breaker's 60 s cut and `jobs`' 120 s / 90 s bounds would all be lost. Its concern (retrying a replay miss) is solved by `NoRetry`. | Transport-line hooks; one ModelCall per attempt; cancelled calls recorded |
| 6 | Shared vocabularies (TA6, SE14) | Accept | `PURPOSES`, `BLOOM_ROLES`, `STOPPED`, the `PlanError.field` rule in schema; charms have no colour choice; `current` rule written down |
| 7 | Inspector and redo hold objects, not locators (TA7) | Accept | `StepRef` + `resolveStep`; actions carry `basedOn` |
| 8 | Double advance / unchecked state moves (TA8, SE12) | Accept | Checks inside mutate → `Conflict`; `kick` single-flight; concurrent-approve test |
| 9 | Attempts not state-driven; restart misses them (TA9, SE5) | Partly | Accept: derived status, sweep every run, advance starts pending tries, Resume = new tries. Reject: resuming a try mid-way, because each try's steps are short and a new try from the same base is simpler and honest. |
| 10 | Mirroring `compose_inputs` forks the prompt (TA10) | Accept | `shipped.py` adapter calls the shipped functions; golden check |
| 11 | Replay picks the image by try but layers/review by version; modulo 0; fixture missing (SE3) | Accept | One slot rule; `ReplayMiss`; fixtures fixed; "not recorded" → skipped |
| 12 | Redo invisible; done-ness undefined; previous vs base (SE4) | Accept | `current = n` at creation; try done at publish; trailing steps separate; find tries by n; base = `based_on` or current |
| 13 | Retry after a failed rewrite skips it (SE6) | Accept | `advance` rule 3 |
| 14 | Publish writes too few fields (SE8) | Accept | `design_record` in full shape; API test on `GET /api/designs` |
| 15 | `plan_from_directors` diverges from shipped picks (SE9) | Accept | §4.3 rules mirror `pick` / `style_ad_for` / the empty-brief note rule |
| 16 | Breaker gets a v2 plan it can't read (SE11) | Accept | `breaker_plan(vp)` per try |
| 17 | Facts stored twice (SE13) | Accept | `run.plan` frozen at approve; trailing results written in the step's own mutate; cost sum shared; replay calls priced |
| 18 | 422 shapes (SE14) | Accept | `JSONResponse` with top-level `errors`; `redoVersion` returns errors |
| 19 | Store/SSE can stall the loop (SE15) | Accept | Event swap, no lock while yielding; async sink; encoding in a thread |
| R1–R8 | Reuse: adapter (accept); brand-check wrapper (defer, until `jobs._review_images` changes); design-record builder (accept, `shipped.design_record`); one catalog reader (accept, `catalog.py`); `fmtAgo` (accept); `useImageInput` (accept for the new dialog; converging `UploadDialog` deferred until it is next edited); one OpenAI factory (defer, until a third provider site appears); step list vs CreatePage (defer, until `#/create` is retired) | — | — |

**Answers to the TA's 14 questions:**
1. The contract files win; this draft is regenerated from them.
2. ports + stubs, and kit paths follow `ASSETS_DIR`.
3. hook.py, with `ScopeMissing`, tested.
4. `route(step, kind)`, with a scripted-provider test.
5. The call site owns policy. The 60 s cut, the semaphore and the bounds stay where they are, and each attempt is its own ModelCall.
6. `test_breaker_and_review_through_gateway`.
7. The schema.PlanError docstring.
8. `current` = n at creation, so the card shows the try being made. A failed try shows its error; Use this one goes back.
9. `kick` + Conflict, tested.
10. "Stopped" + Resume makes a new try.
11. The current try's plan; PUT only in `waiting_plan`.
12. PRD R1 already says "sends the record on connect"; snapshots kept, with the revisit limit in §9.
13. The adapter; R4b lives in `effective_absent`.
14. R7: the store's `hidden_design_ids` + the api's `list_designs` filter. R9 stamp: `ReplayProvider.image_edit`.
