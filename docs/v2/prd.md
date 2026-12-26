# makeIt v2: see every step, change any choice

Status: draft 3 (after product, feasibility and design reviews, see §10) · 8 Dec 2026 · owner: Lakshay · base: `main` @ e04019c (the shipped designer flow)

## 1. Problem

Today a marketer uploads a competitor ad (plus an optional brief) and gets 3 Xero ads about 60–90 s later.
That flow works, but it is a closed box with only two ways to steer it.

| # | Problem | Evidence in the shipped code |
|---|---|---|
| P1 | **You can't see why an ad looks the way it does.** The Create page shows a step list with one line of detail per step. The art directors' choices, the copy before compose, and the exact images + prompt GPT received are never shown. | `designer.plan()` returns background, bloom, logo, picture, product screens, charms, copy and a "why" for each. Only `version_summary()` (background name, picture type, bloom colour) reaches the UI. `plan.json` and `compose_N.txt` are written to `backend/generated/runs/` and never read again. |
| P2 | **You can't change a choice before images are made.** The only inputs are the upload, the brief and at most 2 questions. To get a different background, bloom colour or headline you either re-run everything or fix pixels in the editor. | `jobs._run_designer` goes plan → pictures → compose with no pause except the questions. |
| P3 | **You can't redo one thing.** One bad picture or one bad compose means a new job: all versions, all steps, all cost again. | No per-version endpoint; a job is one `asyncio` task. |
| P4 | **Runs disappear.** Jobs live in memory; a server restart loses the run, its events and its plan. Home lists designs, not runs. | `JOBS: dict[str, Job]` in `jobs.py`. |
| C1 (constraint) | **Models are fixed in code, and today none of them work.** Image quality `"medium"` is hard-coded in 3 files; chat models are tied to two DeepSeek endpoints. The hackathon keys are dead (OpenAI → 401, DeepSeek hosts no longer resolve), so the app cannot run until providers can be configured. | `config.py` raises at import without the DeepSeek keys; `designer.py:162`, `build.py:52`, `breaker.py` `_edit`. |

## 2. Who it is for

- **Primary: a Xero performance marketer or designer** making paid-social ads from a competitor reference. They know what a good ad looks like and want to steer, not to write prompts.
- **Secondary: the makeIt developer** tuning prompts and models. They need the exact inputs and outputs of each model call.

## 3. Goals and non-goals

| Goal | Done when |
|---|---|
| G1 Visibility | Every step of every run shows its inputs, outputs, model, time and estimated cost, and the reason the art director gave. |
| G2 Control before generation | In guided mode the run stops after planning; the user can change every choice; nothing is drawn until they press **Make ads**. |
| G3 Targeted redo | One version can be redone from one step (picture, compose, or plan) without touching the other versions; earlier attempts stay. |
| G4 Runs last | Runs survive a server restart and are listed on Home with their status. |
| G5 Pluggable models | Each step's model and image quality is set in config and per run; the app starts with no keys and runs end to end in **replay mode** from a recorded run. |

**Non-goals (v2):** new layer splitting (SAM, matting); claims of better ad quality; native SDKs for new vendors (OpenAI-compatible endpoints only); resizing or other shapes (v2 always matches the ad's shape); recording which ads were kept; accounts or sharing; removing the old `/api/jobs` flow, the layers pipeline, the editor, chat or brand pages.

## 4. The v2 flow

1. **Home → Create from an ad.** Upload or paste the ad, optional brief, and settings: **Check choices before drawing** (default) or **Draw straight away**; 1–4 versions (default 3); detail: draft (cheaper), standard (default), best; image model (default from config).
2. **Run page opens.** Left: the ad and a timeline of steps. Right: the current stage.
3. **Planning.** The two art directors run. If they have questions, they show inline and the run waits in both modes (an offer can't be guessed); answering rewrites the copy.
4. **Plan review (guided only).** A board with one column per version and one row per choice. **Every row belongs to one version; version N owns picture N.** Rows: Background, Bloom (shape, colour, role, or none), Logo, Main picture (a kit illustration, a generated picture with its prompt, or none), Product screens (0–2), Charms (0–3), Headline, Body, Button. Above the columns: **Look like** (the real Xero ad used for the look) and read-only chips **In the ad / Not in the ad** (the director's lists). Filling a slot the ad lacks (e.g. a Button when the ad has none) adds it for that version: the slot wins over the list. Each image choice shows the kit thumbnail and a **Change** button that opens a picker of that kind. Text is edited in place. The director's reason shows on hover. **Add version** copies the last column; each column can be removed (minimum 1). The primary button reads **Make 3 ads** (the count follows the columns).
5. **Making.** Pictures, then compose for each version in parallel. Each version card fills in as it lands.
6. **Results.** Each version card shows the ad, brand-check counts, whether it is editable, and its tries. Actions: **Open in editor** (words and pieces are editable once layers are ready), **Adjust** (type one change, e.g. "headline: Doing your own books?"; the ad is redrawn from this try keeping everything else), **New picture** (generated pictures only), **Redraw ad**, **Change choices** (opens that version's column, then redraws). Each of these makes a new try; earlier tries stay, and edits made in the editor belong to their try and are never overwritten. **Use this one** picks the try the version opens with.
7. **Inspector.** Clicking any step (run-level or a version's) opens a drawer: inputs (images as thumbnails, prompt text, JSON), output (JSON or images), model, time, tokens, estimated cost, error.

## 5. Requirements

| ID | Requirement | Acceptance (provable offline in replay mode) |
|---|---|---|
| R1 | A run is stored on disk (record + artifacts) and reloads after a restart. | Start a replay run, restart the backend, `GET /api/runs/{id}` returns the same steps, plan and versions; the stream sends the record on connect. |
| R1b | On start-up anything a restart cut off (a run step, or a try being made, even on a finished run) becomes **Stopped** ("Stopped when the server restarted") with **Resume**; a run paused at questions or plan review stays paused and continues on answer/approve. | Restart during compose → Stopped; Resume makes a new try for each stopped version and completes the run. Restart during a redraw on a finished run → Stopped, Resume frees the version. Restart at plan review → approve still works. |
| R2 | Every model call is recorded on its step: purpose, provider, model, params, input files, output files, duration, tokens (when reported), estimated cost, error. Replayed whole-step results (layers, brand check) say "recorded result". | The trace of a replay run has one call per director, picture and compose, each with its input images and prompt text. |
| R3 | The plan is stored as catalog **ids** in a typed schema shared by UI and pipeline. Counts above the limits are clamped and the trace says so. | `plan_adapter` turns `recordings/360787a60d/plan.json` into the schema; every id exists; `e2d3f40e9b`'s 3 product screens become 2 with a note. |
| R4 | **Check choices before drawing** pauses at plan review; plan edits validate and **Make ads** continues. **Draw straight away** pauses only for the director's questions. | Edit version 2's background, approve; compose 2's trace shows the new background image as an input, and the replayed image is stamped with the change. |
| R4b | Filling a slot the ad lacks overrides the director's "not in the ad" list for that version. | Replay `ddd8e9d1ee`, set Button "Book a demo" on version 1: compose 1's prompt contains the button line and its "not in the ad" list no longer has "button". |
| R5 | Director questions pause the run until answered; answers rewrite the copy (as today). | Replay `ddd8e9d1ee` pauses at questions; answering continues. |
| R6 | Per-version redo — **Redraw ad** (same picture), **New picture** (generated pictures only), **Change choices** (re-runs the picture only if the Main picture row changed) — adds a try, runs only that version's later steps and leaves other versions untouched. | Redraw version 1: it has try 2; versions 2–3 unchanged; try 1 still opens. |
| R6b | **Adjust**: an image edit of one try's finished ad with one typed change: "keep everything; change only: <instruction>". The other choices are kept as they were. | The Adjust call's trace has the try image as its input and the instruction in its prompt. |
| R7 | Each try is published as a normal design named "Version N · try K", so the editor opens it unchanged. Home's design list shows only the try picked with **Use this one**. | `GET /api/designs/{id}` for try 2 returns an image design the editor loads; Home lists one design per version. |
| R8 | Model registry: per step (`director`, `copy`, `picture`, `compose`, `layers`, `layers_text`, `review`) a provider + model + params from a committed config; providers are OpenAI-compatible base URL + key env name. The app imports with no keys; a missing key fails the call that needs it with a clear message. Per run: detail (image quality) and image model. | `uvicorn main:app` starts with an empty environment; `GET /api/models` lists steps and which are ready. |
| R9 | Replay: a **recording** (`backend/generated/recordings/<id>/`: upload, plan, optional copy, pictures, finals, per-version design record with layout + review, layer files) answers director, copy, picture and compose calls and replays layers + brand check as whole-step results. Every replayed ad carries a visible stamp: `Replay · V<n> · try <k>` and the changed choices. Fixtures: `360787a60d` (full path), `ddd8e9d1ee` (questions, no layers), `e2d3f40e9b` (product screens, no picture). | Full replay run completes with no keys; every step done, or skipped where the recording has no result ("not recorded"); 3 versions published and stamped. |
| R10 | Run page: timeline, inspector, plan board, version cards with tries, all driven by the run record stream. | Visual check in the browser on the three recordings. |
| R11 | Home lists **Recent ad sets** (thumbnail, status, time, versions, est. cost) above designs; clicking reopens the run. | Visual check. |
| R12 | The old flow keeps working: `/api/jobs`, `#/create/<id>`, the editor, chat and brand pages are untouched in behaviour. | Contract-blind regression review of the full diff; old routes still mounted; old modules import. |

## 6. UX brief

Plain labels, no internal names (no "highlights director", no "breaker"). Numbers and short labels on screen; reasons and breakdowns on hover (fast, no flicker); warnings stay visible.

| Screen | Purpose | Entry | Primary action | Secondary | Empty | Error | Success |
|---|---|---|---|---|---|---|---|
| New run dialog | Start from an ad with the right settings | Home → **Create from an ad** | **Start** | Check choices / Draw straight away, versions, detail, image model, brief | No image yet: Start disabled, "Add an ad" | Upload rejected: inline message | Run page opens |
| Run page: timeline | Know where the run is and what each step did | After Start; Home → a run | Click a step → inspector | — | "Starting…" | Failed step red with its error; **Retry run** | All steps ticked, total time + est. cost |
| Plan board | Check and change every choice before drawing | Run pauses at plan review | **Make N ads** | Change a slot, edit text, add/remove version | — (only shown with a plan) | Invalid edit: the slot shows why, Make disabled | Making starts |
| Asset picker | Pick another kit piece of the same kind | **Change** on a slot | Click a thumbnail | Bloom colour chips; search by name | "No pieces of this kind in the kit" | Catalog failed to load: retry | Slot updates |
| Version card | Judge and improve one version | Results stage | **Open in editor** | Adjust, New picture, Redraw ad, Change choices, Use this one (tries) | Placeholder while making | "Couldn't make this version" + its error + Redraw ad | Image, brand-check counts, Editable: ready |
| Step inspector | See exactly what went in and out | Click a step | Read; copy prompt | Switch between calls of a step | "Not started" | The error text and the call that failed | — |
| Home: recent ad sets | Get back to a run | Home | Click a run | — | Section hidden | — | — |

Interaction cost: **Check choices** is Start → Make ads (2 clicks; 3 when the director asks). **Draw straight away** is 1 (2 when it asks).

| On screen | Not |
|---|---|
| Check choices before drawing / Draw straight away | Guided / Automatic |
| Redraw ad · New picture · Adjust · Change choices | Recompose · Redo picture |
| Tries (1 of 2) · Use this one | Attempts · Use this |
| Editable: ready / not yet | Layer status |
| Detail: draft (cheaper) / standard / best | Quality low/medium/high |
| Recent ad sets | Recent runs |
| Details for developers (tokens, JSON) | — on the main view |

## 7. Success measures

- In replay: every acceptance row in §5 passes.
- In use (once keys exist; not instrumented in v2): runs that end with at least one try picked with **Use this one** and opened in the editor, without starting a new run (target 80%); est. spend and minutes per picked ad (shown per run); runs lost on restart = 0.

## 8. Risks and decisions taken

| Risk / question | Decision |
|---|---|
| Cost numbers are estimates (static price table). | Label them "est."; tokens shown as reported by the API. |
| Checking choices adds a click. | Default **Check choices before drawing** (control is the point); setting remembered in the browser. |
| Copy shared or per version? | Per version, prefilled the same. |
| Real models can't be exercised (dead keys). | Replay mode from a recorded run is the acceptance environment; live calls are reported as not exercised. |
| Recorded runs contain brand material. | They stay git-ignored; tests use a tiny synthetic kit. |

## 9. Build order and cut line

1. Key-free start, run store, gateway trace, replay. 2. Timeline + inspector (**G1 ships here**). 3. Plan board + approve (G2). 4. Tries: redraw, new picture, change choices, adjust (G3). 5. Home recent ad sets. If time runs out, ship after 3.
All five are built in parallel by the fleet against fixed contracts; the order decides what is cut, not what starts first.

## 10. Review log (draft 1 → 2)

| Finding (product review) | Verdict | Change |
|---|---|---|
| Replay proves wiring, not visible effect | Accept | Stamp on replayed ads (R9); §8 says replay proves wiring only |
| Hidden "not in the ad" list silently overrides edits | Accept | R4b; chips on the board |
| "Customise the final product" not answered after the ad exists | Accept | Adjust (R6b); editor route named; editor edits never overwritten |
| Recording format/fixtures undefined; old plan maps to new catalog | Accept | R9 rewritten; fixtures named; `01bbf49fd0` (made before the kit changed) replaced by `360787a60d` |
| Automatic both never pauses and pauses for questions | Accept | R4, interaction cost fixed |
| Picture/screens/charms/copy shared, not per version | Accept | Every row per version; version N owns picture N; clamping noted (R3) |
| Restart semantics undefined | Accept | R1b |
| No build order; per-run model choice beyond the ask | Partly | Build order added (§9). Image model choice kept: the owner's last ask was to use the best models |
| Shape setting contradicts compose and non-goals | Accept | Shape removed |
| Every try a design clutters Home; layers per try cost | Partly | Tries named, only the picked try listed (R7). Layers per try kept (needed to edit a try); defer until a live redo costs > 3× its compose |
| Marketer-unfriendly labels | Accept | Label table in §6 |
| Success measures undirected | Accept | §7 defines "picked"; measuring it is a non-goal for v2 |

## 10b. Review log (draft 2 → 3, from the TDD design reviews)

| Finding | Verdict | Change |
|---|---|---|
| A restart during a redraw on a finished run leaves the version stuck | Accept | R1b covers tries on finished runs; Resume makes a new try |
| Adjust prepended to compose shifts every "Image N" in the compose prompt | Accept | R6b: Adjust is a plain image edit of the finished try |
| Two recordings lack layers or a brand check | Accept | R9: those steps show "not recorded" (skipped) |
| UX table still used banned labels | Accept | §6 rows use the label table |
