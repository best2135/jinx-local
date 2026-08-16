# Architecture — jinx-local

System-level reference for how jinx-local is put together: components, request
flows, data model, and the two authentication layers. For narrative context
(why decisions were made, history, mobile companion details) see `AGENTS.md`.
For where files/weights actually live on disk, see `STORAGE_MAP.md`.

## Components

Four services, one machine, one GPU, no cloud calls:

| Service | Role | Talks to |
|---|---|---|
| **web** (Next.js 16, App Router, TS) | UI + Route Handlers that proxy to `api` | `api` only |
| **api** (FastAPI, `api/`) | Business logic, SQLite, orchestrates Ollama/ComfyUI | `ollama`, `comfyui` |
| **ollama** | Local LLM runtime (chat) | — |
| **comfyui** | Local diffusion runtime (image/video) | — |

The browser never talks to `api`, `ollama`, or `comfyui` directly — only
`web`'s own server-side Route Handlers do. In Docker Compose, `api`,
`ollama`, and `comfyui` are not published to the host/LAN at all (`comfyui`
is loopback-only for local debugging); only `web` publishes port 3000. This
is enforced by `compose.yaml`, not just convention.

```mermaid
flowchart TB
    browser["Browser<br/><sub>same origin, trusted implicitly</sub>"]
    mobile["jinx-mobile<br/><sub>Expo/RN, separate repo — thin remote controller</sub>"]

    subgraph machine["this machine — one Docker Compose bundle, loopback/internal only"]
        direction TB

        subgraph web["web — Next.js Route Handlers (src/app/api/**)"]
            direction LR
            webnote["requireDeviceOrLocal() / requireDevice()<br/>src/lib/device-auth.ts<br/>→ src/lib/api.ts adds X-Internal-Secret"]
        end

        subgraph api["api — FastAPI (api/main.py)"]
            direction LR
            llm["llm.py"]
            img["image_models.py"]
            vid["video_models.py"]
            ops["operations.py<br/>+ capabilities.py"]
            reg["model_registry.py<br/>+ models_download.py"]
            store["db.py / chat_store.py<br/>settings_store.py"]
            health["system_health.py"]
        end

        subgraph orch["orchestration layer"]
            direction LR
            jobrunner["job_runner.py<br/><sub>bounded ThreadPoolExecutor<br/>JOB_CONCURRENCY, cooperative cancel</sub>"]
            providers["providers/<br/><sub>ComfyUIProvider · OllamaProvider<br/>typed ProviderError hierarchy</sub>"]
        end

        ollama[("ollama<br/><sub>local LLM runtime</sub>")]
        comfyui[("comfyui<br/><sub>local diffusion runtime</sub>")]
        sqlite[("SQLite<br/><sub>jinx.db</sub>")]
        gpu["/one shared GPU/"]
    end

    browser -- "HTTP, same origin" --> web
    mobile -. "HTTP + X-Device-Token" .-> web
    web == "HTTP + X-Internal-Secret" ==> api

    llm --> providers
    img --> jobrunner
    vid --> jobrunner
    ops --> jobrunner
    jobrunner --> providers
    providers --> ollama
    providers --> comfyui
    store --> sqlite
    health -. "nvidia-smi, read-only" .-> gpu
    ollama --- gpu
    comfyui --- gpu

    classDef trust stroke:#b5651d,stroke-width:2px,stroke-dasharray:4 3;
    class mobile trust;
```

Solid arrows are plain request flow; the dashed mobile edge and the
`X-Internal-Secret` edge are the two token-checked trust boundaries (see
below). `ollama`/`comfyui`/`sqlite` are drawn as the local services `api`
orchestrates, sharing the one GPU on the box. Every path into ComfyUI/Ollama
goes through the **orchestration layer** — see below.

## Orchestration layer

Sits between the request-handling modules (`llm.py`, `image_models.py`,
`video_models.py`, `operations.py`) and the two local runtimes. Two pieces:

- **`api/job_runner.py`** — the async execution model for anything that
  doesn't fit request/response (video, upscale, image-to-video, model
  downloads). A bounded `ThreadPoolExecutor` (`JOB_CONCURRENCY` env, default
  1 — one GPU, so real parallelism would just thrash VRAM) runs the work;
  each run gets a row in the `jobs` table (`queued`/`running`/`done`/`error`)
  polled by the client. Cancellation is cooperative: a client sets
  `cancel_requested` on the job row, and the running function polls
  `db.job_cancel_requested()` between steps (e.g. between ComfyUI poll
  ticks) rather than being forcibly killed mid-thread.
- **`api/providers/`** — a typed boundary around the two external runtimes
  (`ComfyUIProvider`, `OllamaProvider`), so `image_models.py`/`video_models.py`/
  `llm.py` never call `requests`/`httpx` directly. A shared exception
  hierarchy (`ProviderError` → `ProviderUnavailableError`,
  `ProviderTimeoutError`) gives every caller one place to catch
  "ComfyUI/Ollama is down or slow" instead of re-deriving it per call site.
  `ProviderTimeoutError` also inherits the builtin `TimeoutError` so existing
  `except TimeoutError` call sites keep working unchanged.

`operations.py`'s dispatch table (`upscale_image`, `image_to_video`) is a
thin layer on top of this — it resolves the source artifact and target
model, then hands off to `image_models.start_upscale_job` /
`video_models.start_job`, which both go through `job_runner.py` like any
other job. It is deliberately a fixed dispatch table, not a generic DAG
engine — ComfyUI already owns intra-generation graphs, so there's no need
to build a second graph engine on top of it.

## Two independent auth layers

These solve different problems and neither replaces the other:

1. **`API_SHARED_SECRET`** (`X-Internal-Secret` header) — server-to-server
   only, between `web` and `api`. Proves a request to FastAPI actually came
   from this repo's Next.js server, not the open internet. Set once, same
   value in `.env.local`/`.env.docker` for both services. There is no user
   auth on top of this — `src/lib/current-user.ts` exports a single fixed
   `LOCAL_USER_ID` used everywhere a user id is needed, because this is a
   single-tenant, run-on-your-own-computer product, not a hosted service.

2. **Per-device token** (`X-Device-Token` header, `src/lib/device-auth.ts`)
   — additive, client-to-`web` only, for the jinx-mobile companion app.
   Routes a mobile client needs call `requireDeviceOrLocal()`: if the
   header is absent, the request is trusted local web traffic (unchanged
   browser behavior); if present, it's validated (30s in-memory cache)
   against FastAPI's `devices` table via `POST /devices/validate`, rejected
   with 401 if invalid/revoked. `/api/system/health` uses the stricter
   `requireDevice()` (token always required — no legacy no-token caller to
   stay compatible with). Tokens are minted by the pairing flow below;
   FastAPI only ever stores their SHA-256 hash.

## Request flows

**Chat** — `POST /api/chat` (request/response) or `POST /api/chat/stream`
(SSE, `stream_local` in `api/llm.py`) → FastAPI reconstructs history from
`chat_messages`, calls Ollama with the session's `chat_sessions.model` (or
the `LOCAL_LLM_MODEL` default), persists the new turn. If the composer's
`visuals` mode is on and an image model is installed, the model can emit a
private `<image_prompt>…</image_prompt>` directive; FastAPI strips it from
the visible reply, renders it through the same image pipeline, records the
result in `generations`, and attaches a compact reference to the assistant
message (`api/chat_visuals.py`).

**Image** — `POST /api/image` is synchronous: FastAPI resolves the chosen
model via `model_registry.py`/`image_models.py` into a ComfyUI workflow,
waits for the result, returns base64 PNG, and records it in `generations`.
(Job-based image generation with live ComfyUI progress is designed in
`MOBILE_APP_SPEC.md` but not implemented — this is a known breaking-change
follow-up.)

**Video** — job-based, since a clip takes minutes: `POST /api/video` (or
`/api/video/chain`) starts a background thread in `video_models.py` and
returns a `job_id` immediately; the client polls `GET
/api/video/status/[jobId]` until `done`/`error`, then fetches `GET
/api/video/result/[jobId]` (Range-aware, forwards 200/206/416 for
scrubbing). `GenerationProvider.tsx`, mounted in the root layout rather than
inside `/image` or `/video`'s own tree, owns this poll loop plus in-flight
image state so both survive the user navigating away mid-generation. Every
result is persisted and browsable at `/archive`.

**Model install** — `POST /api/models/download` starts a background job in
`api/models_download.py` (multi-GB Hugging Face checkpoint download or an
`ollama pull`); `GET /api/models/download/status/[jobId]` polls it. The same
module also discovers already-installed Ollama tags for the chat-model
picker (`GET /api/models/chat`, `/api/models/chat-status`).

**Pairing** (jinx-mobile) — Settings → "Paired Devices" → `POST
/api/pairing/start` mints a 6-char, 5-minute code (`devices`/`pairing_codes`
tables), rendered as a QR code encoding `{host, code}` (`host` read from the
live request so it's correct on a LAN IP or Tailscale hostname). The phone
calls `POST /api/pairing/complete` directly and receives a one-time 32-byte
token — the only time it's ever visible in full — stored in Expo
`SecureStore` and sent as `X-Device-Token` thereafter. Revocation is in the
same Settings section (`DELETE /api/devices/[id]`).

## Data model (SQLite, owned by `api/db.py`)

| Table | Holds |
|---|---|
| `chat_sessions` | one row per conversation, including its pinned `model` |
| `chat_messages` | turns within a session, including visual attachment refs |
| `generations` | every image/video result (model, prompt, file ref, kind) — backs `/archive` |
| `settings` | assistant name, system prompt, HF token, default chat model |
| `devices` | paired mobile devices (hashed token, name, created/last-seen) |
| `pairing_codes` | short-lived pairing codes issued by `/pairing/start` |
| `jobs` | background job state for video generation and model downloads |
| `schema_migrations` | applied-migration bookkeeping |

One SQLite file for the whole app — no per-user partitioning, consistent
with the single-tenant model.

## Model registry

Which checkpoints exist is data, not code: `api/models/image.json` and
`api/models/video.json` (loaded by `api/model_registry.py`), each resolved
into an actual ComfyUI workflow by `api/image_models.py` /
`api/video_models.py`. Adding or swapping a model is a JSON edit plus
dropping the checkpoint into ComfyUI's models folder — see
`api/models/README.md`. Chat models aren't in this registry; they're
whatever's pulled into Ollama, discovered live by `models_download.py`.

## Deploy topology

Self-hosted only — `compose.yaml` bundles all four services for one
machine/one GPU/one user; there's no cloud-backend split. `web` is the only
published port. `api` and `comfyui` share a Docker volume
(`comfyui_models`) so the installer can write checkpoints straight into
ComfyUI's models folder without any Docker socket access. Outbound network
access is limited to the one-time fetch of model weights themselves
(Hugging Face, Ollama's registry) — no cloud LLM/image API is called at
request time anywhere in the code.

## Frontend structure

- `src/app/api/**` — Route Handlers, one per FastAPI endpoint; each applies
  the device-auth gate then calls into `src/lib/api.ts`.
- `src/app/{chat,image,video,archive,settings}/**` — page routes.
- `src/lib/api.ts` — the only place `API_SHARED_SECRET` is used; server-only.
- `src/lib/device-auth.ts` — the `X-Device-Token` gate described above.
- `src/lib/current-user.ts` — fixed `LOCAL_USER_ID`, no login system.
- `src/lib/chat-storage.ts`, `route-errors.ts` — client-side session cache,
  shared Route Handler error shaping.
- `GenerationProvider.tsx` (root layout) — cross-navigation image/video
  generation + poll-loop state.

## Where to look next

- `AGENTS.md` — narrative history, mobile companion app details, design
  system rules, local dev/run commands, version-control workflow.
- `STORAGE_MAP.md` — concrete on-disk paths for weights/DB/output per
  service, for this machine's dev setup vs. the Docker path.
- `MOBILE_APP_SPEC.md` — full mobile protocol/UX spec, including the
  not-yet-implemented job-based image generation design.
- `api/models/README.md` — how to add or swap an image/video model.
