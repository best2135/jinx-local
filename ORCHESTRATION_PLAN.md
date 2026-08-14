# Jinx → Local AI Orchestration Layer: Architecture Plan

## Context

Jinx currently forwards requests to a local Ollama instance (chat) and a local ComfyUI instance (image/video) with two structural asymmetries baked in: video generation is job-based (SQLite `jobs` table + background thread + poll), while image generation is synchronous request/response; and the ComfyUI-calling code is independently duplicated between `image_models.py` and `video_models.py` rather than shared. There is no job cancellation, no concurrency cap on background threads, no artifact provenance (a generated image and the upscaled/animated version of it are unrelated rows), no model-capability metadata, and no GPU/VRAM awareness surfaced to the web UI (the one health endpoint that exists is mobile-only and unused by the browser).

The goal of this plan is to evolve Jinx into something that *coordinates* AI work on this machine — persistent/cancellable jobs, provenance-linked artifacts, capability-aware model selection, a thin provider boundary, and a few new cross-modal operations (upscale, image→video) — without distributed infrastructure, a generic workflow engine, or a rewrite. Everything stays inside the existing `api/` FastAPI package, SQLite, and the filesystem. This document is the full architecture + phased roadmap; each phase below is meant to become its own branch/PR later, starting with "Implement Phase 1."

All facts about the current codebase below were verified by direct file reads (not assumed) — `api/db.py`, `api/video_models.py`, `api/image_models.py`, `api/model_registry.py`, `api/system_health.py`, `api/main.py`, `api/models_download.py`, `api/llm.py`, and the frontend polling/archive/health consumption paths.

---

## 1. Current Architecture (what's reusable)

- **`api/db.py`** — hand-rolled SQLite, no ORM, one short-lived connection per call (deliberate — video jobs run on their own `threading.Thread`, and sqlite3 connections aren't thread-shareable). Real (if minimal) additive migration runner: `_SCHEMA` for fresh DBs + an ordered `_MIGRATIONS` tuple of `(version, fn)` pairs, tracked in `schema_migrations`, using `_add_column_if_missing()` for safe `ALTER TABLE`. **This is the reuse target for every schema change below** — no new migration tool needed.
- **`jobs` table** (`id, user_id, kind, model, status, progress, status_text, error, result_file, created_at, updated_at`) — already durable, already has progress/status_text columns (used by model-download jobs, unused by video jobs). `kind` is currently `"video"` | `"model_download"` only.
- **`generations` table** (the archive: `id, user_id, kind, model, prompt, file_name, created_at`) — flat, no provenance, no link to `jobs`.
- **`settings` key/value table** with `seed_setting_defaults` (INSERT OR IGNORE, never clobbers user edits) — reusable precedent for new typed config (e.g. idle-unload toggle).
- **Job execution today**: `video_models.start_job()` and `models_download.start_download_job()` both spawn a bare `threading.Thread(daemon=True)` per job, no cap, no cancellation. `db.init_db()` force-flips any `queued`/`running` job to `status='error'` on every backend restart — a deliberate "can't resume a thread" acknowledgment worth keeping in spirit, just re-labeled.
- **ComfyUI calling code**: duplicated almost line-for-line between `image_models.py` and `video_models.py` (POST `/prompt` → poll `/history/{id}` → GET `/view`), with different poll intervals, timeouts, and hardcoded `client_id` strings (`"jinxweb"` vs `"jinxweb-video"`).
- **Model registry**: `api/models/image.json` / `video.json`, flat metadata, no capability field; chat models are discovered live from Ollama's `/api/tags`, never stored.
- **`api/system_health.py`**: already does exactly the "observe" step (live `nvidia-smi` shellout + container reachability probes), stateless, no caching — but gated `requireDevice`-only (mobile) and confirmed unused by the web frontend.
- **Frontend polling precedent**: `GenerationProvider.tsx`, mounted at the root layout so it survives navigation, already polls video-job and model-download-job status on a plain `setInterval`, self-terminating on `done`/`error`. This is the template for every new polling UI below — no SSE/WebSocket exists on the web frontend today.
- **Chat visuals** (`<image_prompt>` directive): the one existing cross-modal precedent — synchronous, blocking, calls straight into `image_models.generate_image()`. Proves the team is comfortable with small-scale synchronous composition, not that a composition layer exists yet.

## 2. Main Architectural Gaps (ranked)

1. **No concurrency control or cancellation** — every job is an unbounded daemon thread; nothing can be cancelled anywhere in the app. This blocks everything else (a real queue is a prerequisite for GPU-aware admission, for chaining operations safely, for cancel).
2. **Image generation isn't a job** — the sync/async asymmetry with video is the most obvious concrete inconsistency, and it blocks provenance/cancellation/cross-modal composition for images specifically.
3. **No artifact provenance** — `generations` and `jobs` are unlinked tables; there's no way to represent "Image B was an upscale of Image A."
4. **No capability metadata** — nothing marks a model as text-to-image vs. image-to-video vs. upscale-capable; this blocks capability-based operation dispatch.
5. **Duplicated provider logic** — `image_models.py`/`video_models.py` reimplement the same ComfyUI polling loop with subtly different constants; this is also why a video timeout and an image timeout surface as two structurally different failure shapes today.
6. **GPU/resource state invisible to the web app** — `system_health.py` works but nothing in the browser shows it, and there's no admission control tied to it.
7. **No cross-modal operations** — no upscale, no image→video, despite `video_models.py` already containing a dormant, documented image-to-video code path (`WanImageToVideo`'s `start_image` input, currently always omitted).

## 3. Recommended Target Architecture

Keep the existing three-tier shape (Next.js → FastAPI → Ollama/ComfyUI). Insert one thin orchestration layer *inside* the existing `api/` package — no new service, no new container, no new deploy target.

```mermaid
flowchart TB
    subgraph Browser["Browser (Next.js UI)"]
        UI["Chat / Image / Video / Archive pages\n+ job status, cancel, resource widget"]
    end

    subgraph NextJS["Next.js Route Handlers (proxy, unchanged shape)"]
        Proxy["/api/* → X-Internal-Secret"]
    end

    subgraph FastAPI["api/ (FastAPI, single process)"]
        Routes["main.py routes\n/jobs, /operations, /image, /video, /archive"]
        JobRunner["job_runner.py\nbounded ThreadPoolExecutor\nper-provider concurrency"]
        Operations["operations.py\nfixed dispatch table\n(generate, upscale, image→video)"]
        Capabilities["capabilities.py\nCapability enum +\ninstalled_models_for()"]
        Providers["providers/\ncomfyui.py · ollama.py\ntyped exceptions"]
        Health["system_health.py\n(existing, cached)"]
    end

    subgraph Storage["SQLite + filesystem"]
        DB["jobs · generations (+provenance)\nsettings · schema_migrations"]
        Files["IMAGE_DIR / VIDEO_DIR"]
    end

    subgraph External["Local services (unchanged)"]
        Ollama["Ollama"]
        ComfyUI["ComfyUI"]
        GPU["GPU (nvidia-smi, read-only)"]
    end

    UI <--> Proxy <--> Routes
    Routes --> JobRunner
    Routes --> Operations
    Operations --> JobRunner
    Operations --> Capabilities
    JobRunner --> Providers
    Providers --> Ollama
    Providers --> ComfyUI
    Health --> GPU
    Routes --> Health
    JobRunner --> DB
    Operations --> DB
    Providers --> Files
```

**What each new concept solves:**

| Concept | Gap it closes |
|---|---|
| `job_runner.py` (bounded thread pool over the existing `jobs` table) | No concurrency cap, no cancellation anywhere today |
| `capabilities.py` (enum + merge of static registry + live Ollama discovery) | No capability/modality field exists anywhere; needed before an operation can pick "an installed image-to-video-capable model" |
| `operations.py` (fixed dispatch table, not a graph engine) | No cross-modal operations exist; gives upscale/image→video a home without inventing a DAG engine |
| `providers/comfyui.py`, `providers/ollama.py` (two classes) | Confirmed duplicated ComfyUI polling logic; unifies the failure-shape inconsistency between image and video timeouts |

Deliberately **not** added: no message broker, no separate worker process, no ORM, no DI container, no plugin/entry-point system, no `*Manager` god classes. The orchestration layer is four small files.

## 4. Core Domain Model

| Concept | Status | Why |
|---|---|---|
| **Job** | Extend existing `jobs` table | Already real and durable; just needs more columns, not a new table |
| **Artifact** | Extend existing `generations` table (do not rename) | Renaming touches `main.py`, `ArchiveClient.tsx`, and the mobile client for zero functional gain |
| **Model** | Not a DB table | Already correctly modeled as external source-of-truth data (JSON registry + live Ollama discovery) — don't duplicate it |
| **Capability** | Not a DB table — a string tag on registry entries + a small Python enum | At 2 providers / 6 capabilities, a normalized table is overkill |
| **Provider** | Not a DB table — exactly 2 hardcoded classes | There will only ever be Ollama and ComfyUI at this scope |
| **Operation** | Not a DB table — a dict-based dispatch registry; recorded only as a plain string on the job/artifact rows it produces | No need to look up "operation metadata by id" — operations have no settings/versioning of their own |
| **ResourceSnapshot** | Not persisted (until the explicitly-future Phase 9) | `system_health.py` already computes this fresh per call; it's a response shape, not a row |
| **Project/Workspace** | Not introduced | Explicitly a future direction per the user's own spec; nothing in this roadmap depends on it |

Net new schema surface for the entire roadmap below: **two tables extended (`jobs`, `generations`), zero tables added** (one optional future table stubbed in Phase 9, not built now).

## 5. Job Architecture

**State machine** (currently bare strings `queued|running|done|error`, no enum, scattered as literals):

```
QUEUED → PREPARING → RUNNING → COMPLETED
                    ↘ FAILED
                    ↘ CANCELLED     (user-initiated)
QUEUED/RUNNING → INTERRUPTED        (backend restart — distinct from FAILED)
```

Centralize the literal set in a new `api/job_states.py` (plain `Literal`/`StrEnum`), imported everywhere a status string appears today. `PREPARING` is optional/unused until a job has a real distinguishable prep step (e.g. cold model load) — don't force it into Phase 1. `INTERRUPTED` replaces today's overloaded `status='error', error='job interrupted by backend restart'` so a genuine failure and "we killed you via restart" are distinguishable in the UI.

**Execution model**: replace the bare `threading.Thread(daemon=True)` spawns in `video_models.py`/`models_download.py` with `api/job_runner.py` — a `concurrent.futures.ThreadPoolExecutor(max_workers=JOB_CONCURRENCY)`, env-configurable, **default 1** (single GPU; ComfyUI's own internal queue is the only thing serializing GPU work today, and nothing in FastAPI gates in front of it). This is a bounded pool over the *existing* `jobs` table acting as the durable queue — not Celery, not a broker.

**Persistence** — additive migration (v4) on `jobs`:
```sql
ALTER TABLE jobs ADD COLUMN operation TEXT;
ALTER TABLE jobs ADD COLUMN provider TEXT;
ALTER TABLE jobs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN params_json TEXT;
ALTER TABLE jobs ADD COLUMN started_at TEXT;
ALTER TABLE jobs ADD COLUMN finished_at TEXT;
```
Using the existing `_add_column_if_missing` helper, same shape as `_migration_chat_metadata`.

**Cancellation**: `db.request_job_cancel()` sets `cancel_requested=1`; new `POST /jobs/{id}/cancel`. Running-job loops (the existing `while time.monotonic() < deadline` poll in `video_models.py`) check the flag at each poll tick and call ComfyUI's `POST /interrupt` (current prompt) or `POST /queue {"delete": [...]}` (queued prompt) — neither exists in code today. This is safe/unambiguous specifically *because* `JOB_CONCURRENCY` defaults to 1 for ComfyUI-backed jobs — call this out explicitly as a hard constraint tied to that default.

**Progress**: `progress`/`status_text` columns already exist and are already used by model-download jobs — just need to be written by video (and the new image) jobs too. No new schema.

**Restart recovery — keep the "can't resume a thread" constraint, don't build checkpointing.** Change the forced-flip target from `error` to `interrupted`. Store `params_json` on the job row so a "Retry" button can simply re-`POST` the same params as a *new* job — since generation is a pure function of `(operation, model, params, seed)` with no side effects until the final write, this gets ~80% of real recoverability for near-zero complexity. **Do not auto-resubmit on restart** — that risks a crash-loop hammering ComfyUI; a one-click manual Retry is a pure win with none of auto-resume's failure modes.

**Queueing**: the `jobs` table with `status='queued'` rows already *is* the queue. `queue_position` (if ever shown) is computed at read time, not stored.

## 6. Artifact Architecture

Additive migration (v5) on `generations`:
```sql
ALTER TABLE generations ADD COLUMN job_id TEXT REFERENCES jobs(id);
ALTER TABLE generations ADD COLUMN parent_id TEXT REFERENCES generations(id);
ALTER TABLE generations ADD COLUMN operation TEXT;
ALTER TABLE generations ADD COLUMN params_json TEXT;
ALTER TABLE generations ADD COLUMN session_id TEXT REFERENCES chat_sessions(id);
```
- `parent_id` is self-referential and is the *entire* provenance mechanism the "Image A → upscale → Image B" example needs — a single nullable FK, no separate edges/provenance table. This app has no need for multi-parent (DAG) provenance, so a tree via one FK is sufficient.
- `job_id` finally correlates `jobs` and `generations`, which today are linked only incidentally by matching `file_name` strings.
- `session_id` links chat-visuals images back to the session that triggered them.
- `params_json` is the parameter snapshot (seed/steps/cfg/width/height/model), captured right next to the existing `db.record_generation(...)` call sites.

`db.record_generation()` gains optional kwargs with backward-compatible defaults — existing call sites need no changes unless they opt in. `GET /archive` gains these fields additively; `ArchiveClient.tsx` can ignore them until a "derived from" UI badge is wanted (optional polish, not required). No new table, no rename, no backfill of historical rows (they simply have NULLs).

## 7. Models / Providers

**Capability taxonomy** (six values, matching what's installed today plus the two new operations in §9):
```python
class Capability(StrEnum):
    CHAT = "chat"
    TEXT_TO_IMAGE = "text_to_image"
    IMAGE_TO_IMAGE = "image_to_image"   # covers "variation"
    UPSCALE = "upscale"
    TEXT_TO_VIDEO = "text_to_video"     # what wan22 actually is today
    IMAGE_TO_VIDEO = "image_to_video"
```

**Where capability data lives (Jinx-owned vs. discovered, per the user's explicit ask)**:
- Image/video models (Jinx-owned, static): add a `"capabilities": [...]` array to each `api/models/image.json`/`video.json` entry — no loader code change needed, `model_registry.py` is a generic JSON reader.
- Chat models (Ollama-owned, discovered live): stay discovered via `models_download.list_chat_models()`; every Ollama entry is implicitly `CHAT` — Ollama doesn't expose finer-grained per-model task capabilities Jinx uses.
- New `api/capabilities.py` — `installed_models_for(capability)` merges the static registry (filtered by capability + the existing `is_installed()` check) with synthetic `CHAT` entries from Ollama discovery. This is the one place Jinx-owned and provider-discovered metadata combine; everywhere else keeps reading its own source of truth.

**Provider boundary** — two thin classes, not a framework:
```python
# api/providers/comfyui.py
class ComfyUIProvider:
    def submit_workflow(self, graph, client_id) -> str: ...   # prompt_id
    def poll_history(self, prompt_id, timeout, poll_interval) -> dict: ...
    def fetch_output_bytes(self, filename, subfolder, type_) -> bytes: ...
    def interrupt(self) -> None: ...      # POST /interrupt
    def dequeue(self, prompt_id) -> None: ...  # POST /queue {"delete":[...]}
    def free(self, unload_models=True) -> None: ...  # POST /free (Phase 8)

# api/providers/ollama.py — thin facade over the existing api/llm.py functions
class OllamaProvider:
    def chat(self, ...): ...
    def pull(self, tag): ...
```
`_workflow()` graph builders **stay** in `image_models.py`/`video_models.py` (model/operation-specific); only the mechanical submit/poll/fetch HTTP plumbing moves into the provider. Both providers raise a small shared exception set (`ProviderUnavailableError`, `ProviderTimeoutError`, `ProviderModelNotFoundError`) caught once at the job-runner boundary — this is the concrete fix for "a video timeout becomes a job-status string, an image timeout becomes an HTTP 504."

**Explicit pushback**: this is two classes with a handful of methods, not a `Provider` ABC with a plugin registry or dynamic loading. At a fixed N=2 that constraint rules out growing, a pluggable framework solves a problem this app doesn't have.

## 8. GPU/Resource Strategy

Mapping the user's own ladder onto what exists and what depends on what:

- **Observe — done.** `system_health.py` already shells `nvidia-smi` and probes container health, per-call, no caching.
- **Expose (Phase 6).** The gap isn't observation, it's that the endpoint is mobile-only (`requireDevice`) and unused by the web app. Add a 2s in-process cache (web will poll more often than mobile does today), a **new, separate loopback-only web route** (don't weaken `requireDevice` — that gate specifically protects remote mobile auth), and a small polling widget using the exact `GenerationProvider.tsx` pattern.
- **Warn about conflicts (Phase 6, advisory only).** Add a `vram_gb` hint per model registry entry (first pass: reuse the existing `install.size_gb` field as an approximate proxy). At job submission, compare against current free VRAM and attach a non-blocking `warning` field to the response. Never blocks — VRAM estimation is inherently approximate since ComfyUI does its own paging/offload.
- **Queue incompatible jobs — cannot land before the job-queue phase.** This is meaningless without `job_runner.py` (Phase 1) to place jobs into. Once it exists, "incompatible" mechanically means per-provider concurrency limits in the runner (ComfyUI stays capped at 1; Ollama can run more since it's cheaper and doesn't fight ComfyUI for the same VRAM) — a parameter change to Phase 1's runner, not a new subsystem. Lands in Phase 8.
- **Safely unload idle models (Phase 8, opt-in, conservative, default off).** Ollama: pass `keep_alive` on chat requests (one line — Ollama already manages this itself). ComfyUI: call `POST /free {"unload_models": true}` from the job runner's idle loop after a configurable idle timeout with zero ComfyUI jobs queued/running, gated behind a Settings toggle (reusing the existing `settings` table pattern), default off, never mid-queue.
- **Resource-aware scheduling (Phase 8, narrow).** Only: don't admit a new ComfyUI job while free VRAM is tight and a same-provider job is running — still FIFO, with a max-wait fallback that admits anyway after N seconds (logged) rather than risking deadlock on a bad estimate. Not priority scheduling, no preemption (ComfyUI has no mid-generation checkpoint/resume to preempt into).
- **Measurement-informed scheduling — explicitly FUTURE (Phase 9 stub).** Sample real peak VRAM per `(model, operation)` into a `job_resource_samples` table, replacing the static `size_gb` proxy with rolling actuals. Only pursue once Phase 8's static-estimate false-positive rate is observed to actually be a problem.

No predictive/learned scheduler, no multi-GPU affinity (one GPU), no preemption, no per-tenant fairness (one user).

## 9. Cross-Modal Operations

A fixed, enumerable dispatch table (`api/operations.py`), not a graph:
```python
OPERATIONS = {
    "generate_image": OperationSpec(capability=TEXT_TO_IMAGE, provider="comfyui", input=None),
    "upscale_image":  OperationSpec(capability=UPSCALE,        provider="comfyui", input="image"),
    "image_to_video": OperationSpec(capability=IMAGE_TO_VIDEO, provider="comfyui", input="image"),
}
```
Each operation is one job submission with an optional input-artifact reference. A multi-step chain (e.g. prompt-enhance-then-generate) is just two sequential submissions from one Python function — no different in kind from chat_visuals' existing synchronous-compose precedent. The sequence is reconstructable afterward purely from the artifact provenance chain (`generations.parent_id`, §6) — deliberately no separate "workflow run" table.

Concretely:
- **`image_to_video`** is nearly free — `video_models.py`'s `_workflow()` already builds `WanImageToVideo` with an inline comment noting it "doubles as the t2v latent/conditioning prep node when start_image is omitted" — the i2v path is a dormant, already-present branch. Wiring it up is small (Phase 7).
- **`upscale_image`** is genuinely new work — no img2img/upscale code path exists anywhere today (confirmed by exhaustive grep). Needs a new graph in `image_models.py` (e.g. `LoadImage → VAEEncode → KSampler(low denoise) → VAEDecode → SaveImage`).

Input resolution: an operation's input artifact resolves via `db.get_generation(artifact_id)` → file path; if the row exists but the file is missing on disk, fail fast with a clear error before ever calling ComfyUI.

## 10. Workflow Decision: **NOT YET**

Validating the user's own assumption. **ComfyUI already owns intra-generation DAGs** — every `_workflow()` dict in `image_models.py`/`video_models.py` *is* a graph, and ComfyUI's `/prompt` API is itself a full node-graph executor with its own caching and execution semantics. A Jinx-level generic DAG engine would be a redundant second graph layer stacked on one that already exists and is purpose-built for this.

The operations in §9 are a small, fixed set (3 today) expressible as straight-line Python composition of 1-2 job submissions each — no branching, no loops, no fan-out/fan-in needed. The actual complexity (conditional sampling, multi-stage denoising) already lives one level down, inside ComfyUI's own graph.

Revisit only if, concretely: users routinely chain 3+ steps (observed, not hypothetical), or a chain needs real conditional branching straight-line composition can't express, or users want to save/replay a named custom chain (already a listed future direction, not near-term).

## 11. Persistence / API Changes

**Transport: polling stays the default.** The web frontend has zero `EventSource`/`WebSocket` usage anywhere, and `GenerationProvider.tsx` already has a proven polling pattern (4s video / 2s downloads, self-terminating). Extend `/video/status/{id}` (and the new `/image/status/{id}`) to return `progress`/`status_text` — the columns already exist, this is near-zero new code. The one existing SSE emitter (`POST /chat/stream`) is a legitimate template to reuse *later, only if* polling proves too coarse — don't build a speculative `/jobs/{id}/events` SSE endpoint now. The only WebSocket in this entire plan is FastAPI-internal (Jinx → ComfyUI's own `ws?clientId=`, already designed in `MOBILE_APP_SPEC.md`) — the browser never sees a WebSocket.

**Schema** (all additive via the existing migration runner): v4 on `jobs` (§5), v5 on `generations` (§6).

**API changes**:
- `GET /jobs/{id}`, `POST /jobs/{id}/cancel` — generalized, kind-agnostic job endpoints; existing `/video/status/{id}`, `/models/download/status/{id}` stay as thin wrappers so nothing breaks in the same change.
- `POST /image` becomes job-based (`{job_id}`, breaking change — already designed in `MOBILE_APP_SPEC.md`), plus `GET /image/status/{id}`, `GET /image/result/{id}` mirroring video's routes.
- `POST /operations/{name}` — one generic route (`{input_artifact_id?, params} → {job_id}`) dispatching through `operations.py`, instead of N near-identical routes.
- `GET /archive` gains `job_id`/`parent_id`/`operation` fields, additive.

## 12. Failure / Recovery Model

| Scenario | Target behavior |
|---|---|
| Ollama/ComfyUI unavailable | Typed `ProviderUnavailableError`/`ProviderTimeoutError` raised by the provider classes, caught once at the job-runner boundary → consistent `FAILED` + structured error (fixes today's video-vs-image failure-shape inconsistency) |
| Missing/uninstalled model | Checked via `capabilities.installed_models_for()` *before* creating a `QUEUED` row — fail fast with 400, don't burn a job slot |
| Provider failure mid-job | Unchanged (already correct: artifact is only recorded after a successful write), now routed through the shared typed-exception path |
| Insufficient VRAM | Advisory-only warning at submission (§8) — never enforcement; Jinx cannot reliably predict OOM, only warn |
| Cancellation | New `cancel_requested` flag + ComfyUI interrupt/dequeue → distinct `CANCELLED` status |
| Backend restart | Forced flip target becomes `INTERRUPTED` (not `error`); `params_json` snapshot makes a manual one-click Retry trivial without auto-resume |
| Missing/corrupted artifact file | Extend the archive route's existing missing-file 404 check to operation input-resolution: fail immediately with "source artifact missing" instead of a cryptic ComfyUI error |
| Partial completion | Already handled well by `models_download.py` (per-file progress, `dest.exists()` skip on retry) — no change needed, worth pointing new code at as the existing good pattern |

## 13. Implementation Roadmap

Ordering note: **the provider-boundary extraction (Phase 2) moves before image-job-conversion (Phase 3)**, reversing the user's illustrative sketch — the provider refactor only needs the two already-existing blocking functions to exist, and doing it first means Phase 3 writes far less throwaway code (it calls the shared provider immediately instead of duplicating video's job-wrapper-around-raw-poll-loop pattern only to delete it next phase).

Assume a stable tag exists before this work begins. Every phase = one branch → small commits → tests → full diff review → PR → merge, leaving Jinx working at each merge.

---

### Phase 1 — CORE: Bounded job concurrency + cancellation infrastructure
- **Goal / problem solved**: fix "zero concurrency cap, no cancellation anywhere."
- **Branch**: `feat/job-runner-concurrency`
- **Includes**: `api/job_runner.py` (bounded `ThreadPoolExecutor`, `JOB_CONCURRENCY` env, default 1); `api/job_states.py` (centralized status literals incl. `cancelled`/`interrupted`); migration v4 (`operation`, `provider`, `cancel_requested`, `params_json`, `started_at`, `finished_at` on `jobs`); `video_models.start_job`/`models_download.start_download_job` routed through `job_runner`; new `POST /jobs/{id}/cancel`; `video_models._run_job` checks `cancel_requested` at its existing poll points, calling a temporary direct ComfyUI interrupt (moves into the provider in Phase 2); restart-flip target changes `error` → `interrupted`.
- **Does NOT include**: image job conversion, provider boundary, artifact provenance, GPU-aware admission.
- **Existing code reused**: `_MIGRATIONS`/`_add_column_if_missing`; `jobs` table; `GenerationProvider.tsx` polling shape.
- **Files affected**: `api/db.py`, `api/video_models.py`, `api/models_download.py`, `api/main.py`, new `api/job_runner.py`, new `api/job_states.py`, `src/components/GenerationProvider.tsx`, new `src/app/api/jobs/[jobId]/cancel/route.ts`.
- **DB/API**: additive migration v4; new `POST /jobs/{id}/cancel`; existing status responses unchanged.
- **Commit sequence**: (1) job_states + migration v4, (2) job_runner + wire video/download through it, (3) cancel flag + endpoint + temp interrupt call, (4) frontend cancel button + proxy route, (5) tests.
- **Automated tests**: concurrency-cap test (N submissions, assert ≤`JOB_CONCURRENCY` run at once); cancel-flag persistence test; migration-version test.
- **Manual smoke**: start 2 video jobs back-to-back, confirm the second visibly waits; cancel a running video job, confirm ComfyUI's queue reflects it.
- **Completion criteria**: no unbounded daemon-thread spawn remains in `video_models.py`/`models_download.py`; cancel works for video + model_download.
- **Risks**: cancel arriving after the job already finished must be a no-op; ComfyUI's `/interrupt` cancels its current prompt without client-id scoping, safe only because `JOB_CONCURRENCY=1` for ComfyUI kinds — call this out in review.
- **Review focus**: the cancel race; the concurrency default; `interrupted` vs `error` actually distinguishable end-to-end.

### Phase 2 — CORE: Provider boundary (ComfyUIProvider + OllamaProvider)
- **Goal / problem solved**: kill the confirmed ComfyUI-calling duplication; establish the typed-exception boundary Phase 12's failure model depends on.
- **Branch**: `refactor/provider-boundary`
- **Includes**: `api/providers/comfyui.py` (submit/poll/fetch/interrupt/dequeue, one poll-interval/timeout/client_id policy replacing the `"jinxweb"`/`"jinxweb-video"` hardcodes), `api/providers/ollama.py` (thin facade over `api/llm.py`, no behavior change), typed exceptions (`ProviderUnavailableError`, `ProviderTimeoutError`, `ProviderModelNotFoundError`); `image_models._comfy_generate`/`video_models._comfy_generate_video` refactored onto the shared provider; Phase 1's temporary interrupt call moves into `ComfyUIProvider.interrupt()`.
- **Does NOT include**: any change to the `_workflow()` graph builders themselves; image job conversion.
- **Existing code reused**: current `_comfy_generate*` implementations seed the shared provider; `llm.py` internals untouched.
- **Files affected**: new `api/providers/__init__.py`, `comfyui.py`, `ollama.py`; `api/image_models.py`, `api/video_models.py` (delete duplicated HTTP/poll code); `api/job_runner.py` (catch typed exceptions).
- **DB/API**: none — contract-preserving internal refactor.
- **Commit sequence**: (1) ComfyUIProvider + mocked-HTTP tests, (2) migrate image_models onto it, (3) migrate video_models onto it, (4) OllamaProvider facade + typed exceptions, (5) wire exceptions into job_runner's failure path.
- **Automated tests**: provider unit tests with mocked HTTP (happy path/timeout/interrupt); full regression of Phase 1's job tests.
- **Manual smoke**: full image + video generation unaffected end-to-end; Phase 1 cancel still works through the new `interrupt()`.
- **Completion criteria**: zero direct `requests.post(f"{COMFYUI_URL}/prompt"...)` calls remain outside `providers/comfyui.py`.
- **Risks**: pure-refactor behavior-parity risk — mitigate with a same-seed/same-prompt before/after comparison, not just "returns 200."
- **Review focus**: confirm genuinely behavior-neutral; flag anything not 1:1 with the pre-refactor code.

### Phase 3 — CORE: Convert image generation to job-based
- **Goal / problem solved**: the sync-vs-async asymmetry between image and video, now cheap because Phase 2's provider already exists.
- **Branch**: `feat/image-generation-as-job`
- **Includes**: `image_models.py` gains `start_job`/`_run_job`/`get_job_status`/`get_job_result_path` mirroring `video_models.py` but calling `ComfyUIProvider` directly; `POST /image` becomes `{job_id}` (breaking change, already designed in `MOBILE_APP_SPEC.md`); new `GET /image/status/{id}`, `GET /image/result/{id}`; `chat_visuals`/`_render_chat_image` internally calls `image_models.start_job()` then polls in a tight loop inside the request handler — **still blocks the HTTP response like today** (no chat-visuals timing change in this phase), but every image now gets a real, observable/cancellable/provenance-linkable job row.
- **Does NOT include**: cross-modal operations, capability registry, GPU-aware warnings, changing chat-visuals' user-facing timing.
- **Existing code reused**: `video_models.py` as the direct template; existing video Next.js proxy routes as templates; `GenerationProvider.tsx`'s video-polling effect as the image template.
- **Files affected**: `api/image_models.py`, `api/main.py`, `api/chat_visuals.py`, `src/components/GenerationProvider.tsx`, new `src/app/api/image/status/[jobId]/route.ts` + `result/route.ts`.
- **DB/API**: no new schema beyond Phase 1; **breaking** `POST /image` response shape — frontend change ships in the same PR.
- **Commit sequence**: (1) image_models job conversion, (2) main.py route changes, (3) chat_visuals wiring through job polling, (4) frontend job_id+poll conversion, (5) new proxy routes, (6) tests.
- **Automated tests**: unit tests mirroring video's job coverage; route test asserting `POST /image` now returns `job_id` not `image_base64`.
- **Manual smoke**: generate an image end-to-end (submit→poll→result renders); trigger a chat-visuals image, confirm the reply still waits for and attaches the image as before.
- **Completion criteria**: zero synchronous ComfyUI calls remain on the image request thread; old base64-inline contract fully removed (not dual-supported).
- **Risks**: most user-visible phase so far — loading-state shape changes from spinner to queued→running→done; coordinate with mobile since `MOBILE_APP_SPEC.md` already assumes this change.
- **Review focus**: frontend loading-state regressions; chat-visuals timing still matches current product behavior.

### Phase 4 — HIGH VALUE: Artifact provenance + parameter snapshot
- **Goal / problem solved**: no seed/params, no parent/derived link, no job↔generation link — required groundwork for Phase 7.
- **Branch**: `feat/artifact-provenance`
- **Includes**: migration v5 (`job_id`, `parent_id`, `operation`, `params_json`, `session_id` on `generations`, all nullable); `db.record_generation()` gains optional backward-compatible kwargs; `image_models.py`/`video_models.py` capture seed/steps/cfg/etc into `params_json`; chat_visuals passes `session_id`.
- **Does NOT include**: new operations, provenance browsing UI, GPU/capability work.
- **Files affected**: `api/db.py`, `api/image_models.py`, `api/video_models.py`, `api/main.py`.
- **DB/API**: additive migration v5; `GET /archive` gains new fields (non-breaking).
- **Commit sequence**: (1) migration, (2) `record_generation` signature extension + call-site updates, (3) tests.
- **Automated tests**: schema-version test extension; `params_json` round-trip test.
- **Manual smoke**: generate an image, confirm `job_id`/`params_json` populated; existing archive UI unaffected.
- **Completion criteria**: every new generation row has `job_id` + `params_json`; old rows stay NULL, no backfill attempted.
- **Risks**: low, purely additive — main risk is scope creep into a provenance UI in the same PR (explicitly deferred).
- **Review focus**: no backfill migration attempted; `params_json` doesn't leak anything sensitive (it doesn't).

### Phase 5 — HIGH VALUE: Model capability tagging
- **Goal / problem solved**: no capability/modality field exists anywhere — required before Phase 7 can pick a model by capability.
- **Branch**: `feat/model-capabilities`
- **Includes**: `"capabilities": [...]` field on `image.json`/`video.json` entries; new `api/capabilities.py` (`Capability` enum + `installed_models_for()`, merging registry + live Ollama tags as synthetic `CHAT` entries); `GET /image`, `/video`, `/models/chat` responses gain a `capabilities` field.
- **Does NOT include**: building the new capabilities' actual ComfyUI graphs (Phase 7) — this phase only tags what exists today.
- **Files affected**: `api/models/image.json`, `video.json`, new `api/capabilities.py`, `api/model_registry.py` (light validation), `api/main.py`, `api/models_download.py`.
- **DB/API**: no schema change; additive response field.
- **Commit sequence**: (1) JSON field + registry validation, (2) capabilities.py + tests, (3) API response field.
- **Automated tests**: every registered entry has ≥1 known capability; `installed_models_for()` returns expected keys given a fake installed set.
- **Manual smoke**: `/image`/`/video` responses show `capabilities`; nothing else visibly changes.
- **Completion criteria**: capability data available for Phase 6/7; zero behavior change elsewhere.
- **Risks**: near-zero. **Review focus**: resist adding capabilities nothing uses yet — keep the taxonomy at 6.

### Phase 6 — HIGH VALUE: GPU/resource observability surfaced to web
- **Goal / problem solved**: `system_health.py` confirmed unused by the web frontend; deliver ladder steps 1-3.
- **Branch**: `feat/resource-awareness-web`
- **Includes**: 2s-TTL caching in `system_health.py`; a new web-reachable, loopback-only health route (not a relaxed `requireDevice`); a frontend widget polling ~5s (VRAM used/total, container status) using `GenerationProvider.tsx`'s pattern; `vram_gb` hints on model.json entries (first pass: reuse `install.size_gb`); advisory non-blocking VRAM warning attached to job-creation responses.
- **Does NOT include**: actual admission-control queueing on VRAM (Phase 8), model unloading, resource-aware scheduling.
- **Existing code reused**: `system_health.py` entirely — this is "wire it up," not "build it"; `GenerationProvider.tsx` pattern.
- **Files affected**: `api/system_health.py`, `api/main.py`, new frontend widget + route, `api/models/image.json`/`video.json`.
- **DB/API**: no schema change; new/adjusted response fields only.
- **Commit sequence**: (1) route + caching, (2) frontend widget, (3) `vram_gb` hints + advisory warning.
- **Automated tests**: caching test (two calls within TTL don't re-shell `nvidia-smi` — mock call count); warning-attachment logic test with a fake snapshot.
- **Manual smoke**: web app shows a live VRAM/container widget; simulate tight free VRAM, confirm advisory warning surfaces without blocking submission.
- **Completion criteria**: health data reachable and displayed from web; graceful degradation on GPU-less dev machines (already true today).
- **Risks**: the auth-boundary decision is the one security-relevant piece.
- **Review focus**: new-route-vs-relaxed-gate decision.

### Phase 7 — HIGH VALUE: Explicit cross-modal operations
- **Goal / problem solved**: the headline ask — Image→Upscale, Image→Video — using Phases 1-5's infrastructure.
- **Branch**: `feat/cross-modal-operations`
- **Includes**: `api/operations.py` dispatch table; `_upscale_workflow()` in `image_models.py`; enabling `video_models.py`'s dormant `start_image` branch for image-to-video; `POST /operations/{name}` resolving the input artifact via `db.get_generation()`, failing fast (400) if missing; operations record `parent_id` on the produced artifact.
- **Does NOT include**: prompt-enhance-then-generate (can follow as a smaller PR reusing this pattern), a generic DAG engine, provenance-chain browsing UI.
- **Existing code reused**: `job_runner` (Phase 1), `providers/comfyui.py` (Phase 2), `generations.parent_id`/`params_json` (Phase 4), `capabilities.py` (Phase 5).
- **Files affected**: new `api/operations.py`, `api/image_models.py` (upscale builder), `api/video_models.py` (start_image wiring), `api/main.py`, minimal `ArchiveClient.tsx` actions (Upscale/Animate buttons) + new proxy route.
- **DB/API**: none beyond Phases 1-5; new `POST /operations/{name}` route.
- **Commit sequence**: (1) operations.py + input-resolution/fail-fast, (2) upscale workflow builder + tests, (3) image-to-video wiring + tests, (4) API route, (5) minimal archive actions + proxy route, (6) end-to-end smoke doc.
- **Automated tests**: registry-resolution and fail-fast-on-missing-input tests; workflow-graph builder tests (incidentally fixes existing zero test coverage on `video_models._workflow()`).
- **Manual smoke**: generate an image, click Upscale, confirm a linked artifact in archive; click Animate, confirm a linked video artifact.
- **Completion criteria**: both operations work end-to-end through the UI; archive API shows parent linkage.
- **Risks**: upscale workflow quality/correctness is a real creative risk, not just plumbing — validate manually against ComfyUI's own UI. Image-to-video risk is lower since the node already exists.
- **Review focus**: hand-written ComfyUI node-graph dicts are easy to get subtly wrong — cross-check against a manual ComfyUI export.

### Phase 8 — OPTIONAL: Resource-aware admission + safe idle unload
- **Goal / problem solved**: ladder steps 4-5, meaningful now that Phase 1's queue and Phase 6's observability exist.
- **Branch**: `feat/resource-aware-admission`
- **Includes**: per-provider concurrency limits in `job_runner`; a hard VRAM admission check that holds a `QUEUED` job when free VRAM is tight and a same-provider job is running, with a max-wait fallback (admits anyway after N seconds, logged); explicit `keep_alive` in `llm.py`'s Ollama requests; opt-in (Settings-gated, default off) `ComfyUIProvider.free()` after configurable idle minutes.
- **Does NOT include**: predictive/learned scheduling (Phase 9), multi-GPU logic, preemption.
- **Existing code reused**: `job_runner` (Phase 1), `get_gpu_stats()` (Phase 6), `settings` table pattern.
- **Files affected**: `api/job_runner.py`, `api/llm.py`, `api/providers/comfyui.py` (`free()`), `api/settings_store.py`, minor Settings-page toggle.
- **DB/API**: new settings keys via existing seeding (no schema change).
- **Commit sequence**: (1) per-provider concurrency limits, (2) hard VRAM admission check + max-wait fallback, (3) Ollama `keep_alive`, (4) opt-in idle-unload + settings toggle + tests.
- **Automated tests**: admission-check unit tests with a fake GPU snapshot; settings default-seeding test.
- **Manual smoke**: with idle-unload enabled and a short timeout, confirm ComfyUI actually frees VRAM after idling and the next job still works after.
- **Completion criteria**: default-off idle-unload changes nothing for non-opted-in users; VRAM check demonstrably delays a second heavy job when free VRAM is tight.
- **Risks**: riskiest phase for false-positive blocking on a bad estimate — mitigate with a generous safety margin and the max-wait fallback; unload-then-reload latency must be signaled in `status_text`.
- **Review focus**: the admission check's failure mode in both directions — it must never permanently wedge the queue.

### Phase 9 — FUTURE (explicit stub, not scheduled)
Usage-informed VRAM estimation: `job_resource_samples(job_id, model, operation, peak_vram_mb, sampled_at)` populated by sampling `nvidia-smi` during job execution, feeding Phase 8's admission check with rolling actuals instead of the static `size_gb` proxy. Only pursue after Phase 8 ships and its false-positive rate is observed to be a real problem.

**Also explicitly out of scope for this roadmap**: prompt-enhance-then-generate as first-class (trivial follow-up once Phase 7 lands), projects/workspaces, reusable saved workflows, a tool-using Jinx agent, capability-based auto-routing across multiple same-capability models, benchmarking/performance history, additional providers, multi-device compute.

## 14. Jinx v1 — Serious Project Threshold

Before adding more flashy features (more operations, more models, a fancier UI), Jinx crosses from "AI frontend" to "genuinely strong engineering project" once Phases 1–5 are merged: bounded/cancellable jobs, a real provider boundary with a unified failure model, artifact provenance, and capability-tagged models. That's the point where the system has actual internal structure — durable state, typed failure modes, traceable provenance — independent of which specific generation features it exposes. Phases 6–8 (resource awareness, cross-modal ops) are what make it a *differentiated* local tool, but 1–5 are what make it *sound engineering* regardless of feature count.

## 15. Do Not Build Yet

- A generic DAG/workflow engine (§10) — ComfyUI already owns this layer.
- Any `Provider` plugin/ABC framework, dynamic loading, or entry-points registry — there are exactly two providers and that's fixed.
- A `Model`/`Capability`/`Operation`/`Project` normalized relational schema — all of these are code-level concepts or JSON fields at this scale, not tables.
- Predictive/learned VRAM scheduling, multi-GPU affinity, or preemption — no data to learn from yet, one GPU, no mid-generation checkpointing exists to preempt into.
- Auto-resubmitting jobs after a backend restart — crash-loop risk; manual Retry is strictly safer at this scope.
- SSE/WebSocket job-progress UI on the browser — polling is proven, cheap, and sufficient until demonstrated otherwise.
- Projects/workspaces, saved/reusable workflows, a tool-using agent, cross-provider model routing, benchmarking history, multi-device compute — all explicitly future per the user's own spec; none are load-bearing for anything in Phases 1–9.

## 16. Final Recommendation

1. **Three most important architecture decisions right now**: (a) a bounded job runner + cancellation over the *existing* `jobs` table, not a new queueing system; (b) a two-class ComfyUI/Ollama provider boundary that unifies failure handling, not a plugin framework; (c) provenance via one nullable `parent_id` self-reference on `generations`, not a new artifacts subsystem.
2. **First implementation phase**: Phase 1 — bounded job concurrency + cancellation infrastructure.
3. **First branch name**: `feat/job-runner-concurrency`.
4. **What should remain untouched**: the `_workflow()` ComfyUI graph builders (model-specific, not provider-generic), the frontend's polling-based UX pattern, the existing migration runner mechanism, the `settings` key/value table shape, and everything mobile-facing beyond what `MOBILE_APP_SPEC.md` already designs.
5. **What must pass before merge (every phase)**: existing test suite plus the phase's own new tests; `npx tsc --noEmit` / `npx eslint src` / `npm run build` for any touched frontend code; a full manual smoke of the affected generation path (image and/or video, end-to-end through the UI, not just curl); a clean `git diff --check`.
6. **When Jinx crosses the serious-project threshold**: after Phases 1–5 merge (see §14) — durable/cancellable jobs, a real provider boundary, provenance-linked artifacts, and capability-tagged models, independent of feature count.
7. **Biggest architectural mistake to avoid**: building GPU-aware scheduling (Phase 8) before the job queue and cancellation (Phase 1) exist — "queue incompatible jobs" is meaningless without a queue to place them in, and retrofitting admission control onto unbounded daemon threads later would be strictly more painful than sequencing it correctly now.

---

## Verification

This is an architecture/planning document — there is no code to run yet. When "Implement Phase 1" is requested:
- Run `api`'s test suite (`api/.venv/bin/pytest` or equivalent) plus the new job-runner/cancellation tests.
- Manually smoke-test through the running local stack (`./scripts/dev.sh`): submit two video jobs back-to-back and confirm the second visibly queues; cancel a running job and confirm ComfyUI's own queue reflects the interrupt; restart the API mid-job and confirm the job row shows `interrupted`, not `error`.
- Run `npx tsc --noEmit` and `npx eslint src` for the small `GenerationProvider.tsx`/cancel-route frontend changes.
- Confirm `git diff --check` is clean and the migration applies cleanly against a copy of the existing `api/data/jinx.db`.
