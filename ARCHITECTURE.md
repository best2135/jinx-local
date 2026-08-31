# Jinx architecture

This document describes the system that exists today and the accepted desktop
direction. Product vocabulary lives in `CONTEXT.md`; durable desktop decisions
live in `docs/adr/`.

## Status

- **Available today:** the self-hosted edition—Next.js, FastAPI, Ollama, and
  ComfyUI on one user-owned machine, normally through Docker Compose.
- **Accepted, not yet shipped:** the Windows desktop edition—Tauri with an
  embedded frontend and a Jinx-managed runtime. See
  `docs/adr/0001-windows-nvidia-first-desktop-release.md` through
  `docs/adr/0005-separate-desktop-and-self-hosted-delivery.md`.

Documentation and UI must not imply that the desktop installer exists before a
signed installer, onboarding, managed runtime, updater, and repair flow have
been implemented and verified.

## Product boundary

Jinx is single-user and local-first:

- Ollama performs chat inference.
- ComfyUI performs image and video inference.
- FastAPI owns application behavior, persistence, jobs, tools, and runtime
  orchestration.
- SQLite stores user state and metadata.
- No cloud model API is called. Optional search, public-page reading, MCP calls,
  and model downloads are explicit network operations.

## Current self-hosted topology

```text
browser or paired mobile device
              |
              v
Next.js web + Route Handlers
              |  X-Internal-Secret
              v
FastAPI
  |-----------|-------------|
  v           v             v
Ollama      ComfyUI        SQLite/files
```

The browser never receives `API_SHARED_SECRET` and never calls FastAPI,
Ollama, or ComfyUI directly. In Compose:

- `web` publishes `3000`.
- `api` publishes `127.0.0.1:8000` for the terminal WebSocket and local
  diagnostics, while normal browser requests still pass through Next.js.
- `comfyui` publishes `127.0.0.1:8188` for local debugging.
- `ollama` remains Docker-internal.

FastAPI and ComfyUI share the `comfyui_models` volume so the model installer
can place weights without mounting the Docker socket.

## Trust boundaries

### Next.js to FastAPI

`X-Internal-Secret` proves that a FastAPI request came through Jinx's server
layer. It is a server-to-server credential, not user authentication.

### Mobile device to Next.js

A paired phone sends a per-device `X-Device-Token`. Next.js validates it
against FastAPI's device store before proxying the request. FastAPI stores only
the token's SHA-256 hash; the raw token is returned once and kept in mobile
SecureStore. Local browser traffic remains compatible without a device token.

The mobile protocol and route-specific guards are defined in
`MOBILE_APP_SPEC.md`.

## Orchestration

`api/providers/` is the typed boundary around Ollama and ComfyUI. Request
modules do not duplicate raw provider submit/poll/fetch/error behavior.
Provider errors share one hierarchy so jobs fail consistently.

`api/job_runner.py` executes durable jobs through a bounded
`ThreadPoolExecutor`. `JOB_CONCURRENCY` defaults to one because one ComfyUI
instance and one GPU cannot usefully execute several heavy generation jobs at
once.

The `jobs` table is the durable queue. Its lifecycle is:

```text
queued -> running -> done
                  -> error
                  -> cancelled
queued/running -> interrupted on backend restart
```

Cancellation is cooperative: the API marks `cancel_requested`, running work
checks it between provider poll ticks, and ComfyUI is interrupted or dequeued
where possible. A process restart cannot resume a Python thread, so unfinished
jobs become `interrupted` rather than masquerading as provider failures.

Polling is the public progress transport for image, video, operation, and model
download jobs. Chat streaming remains SSE. ComfyUI WebSockets, when used for
fine-grained progress, stay internal to FastAPI.

## Generation and operations

- **Chat:** FastAPI reconstructs the session from SQLite, calls the session's
  installed Ollama model, persists the turn, and may attach a generated visual.
- **Image:** `POST /image` returns a job id; clients poll
  `/image/status/{id}` and fetch `/image/result/{id}`.
- **Video:** `POST /video` and `/video/chain` return job ids with matching
  status/result routes.
- **Operations:** `api/operations.py` dispatches the small supported set of
  derived actions, currently upscale and image-to-video.
- **Downloads:** model downloads and Ollama pulls are durable background jobs.

ComfyUI already owns the graph inside a generation. Jinx deliberately uses a
small operation dispatch table instead of building a second generic DAG engine.
Revisit that boundary only if users need saved, branching, multi-step workflows
that straight-line operation composition cannot express.

Every successful generation creates a file plus a `generations` row. Optional
`job_id`, `parent_id`, `operation`, `params_json`, and `session_id`
fields preserve provenance without a separate graph table.

## Prompt enhancement

Every image and video prompt is rewritten locally before ComfyUI receives it.
`api/prompt_enhancer.py` uses a pinned Ollama model so prompt behavior does
not drift with the conversation model. Model-specific overrides may select a
different local enhancer and system prompt. Derived operations propagate the
source image's model key when that provenance affects the correct enhancer.

There is no setting that bypasses this step.

## Models and LoRAs

`api/models/image.json` and `api/models/video.json` are the source of truth
for supported generation models: labels, workflow type, capabilities, files,
hardware/storage hints, source, and license. The registry is data-driven for
existing workflow types; introducing a new workflow family can still require a
Python graph builder.

Installed Ollama tags are discovered from Ollama rather than duplicated in the
JSON registry. `api/capabilities.py` is the single place that combines those
discovered chat models with installed registry models.

Image LoRA files live separately under ComfyUI's `models/loras` directory.
SQLite stores their logical metadata and compatibility family. Requests carry
logical LoRA ids, and provenance records the resolved ordered stack.

See `api/models/README.md` for the registry and installation contract.

## Persistence and storage

The path is configurable; the ownership rule is stable:

| Data | Owner | Self-hosted persistence |
|---|---|---|
| Chat model weights | Ollama | `ollama_data` or Ollama's configured model path |
| Image/video weights and LoRAs | ComfyUI | `comfyui_models` or `COMFYUI_MODELS_DIR` |
| ComfyUI's own outputs | ComfyUI | `comfyui_output` |
| Sessions, settings, jobs, devices, metadata | FastAPI/SQLite | `jinx_api_data/jinx.db` |
| Jinx archive media | FastAPI | `jinx_api_data/images`, `videos`, and related directories |
| Code workspaces | User-owned mount | `JINX_WORKSPACE_HOST_ROOT` -> `/workspaces` |

Documentation must not hardcode one developer machine's absolute paths.

The planned desktop edition will keep application/runtime files separate from
the user-selected Model Library location. Uninstall should preserve models and
user creations unless the user explicitly chooses full data removal.

Advanced import scans only a folder the user deliberately selects and reuses
compatible files in place instead of copying them. Removing a model is blocked
during active work and requires confirmation after showing defaults and other
references; historical chats and generated artifacts remain intact.

A Jinx backup contains user-authored SQLite state and optionally archive media.
It records a model manifest for later reinstallation or relinking but excludes
replaceable model weights and managed runtime files.

The desktop archive stores its authoritative media and portable metadata in a
user-selected Jinx Library folder. Export and download actions create copies;
they do not move the archive source. The Library remains separate from managed
runtime and model storage and is preserved by ordinary uninstall.

## Data ownership

SQLite is single-tenant. Important tables include:

- `chat_sessions` and `chat_messages`
- `characters` and `character_notes`
- `generations`
- `jobs`
- `settings`
- `devices` and `pairing_codes`
- workspace, index, and migration tables

Use `api/db.py` and its migrations as the exact schema source of truth; avoid
copying full schemas into narrative documentation.

## Code workspace boundary

The Code workspace accepts paths only under `JINX_WORKSPACE_ROOT`. Mounted
projects support browsing, hash-guarded edits, bounded indexing, read-only Git
inspection, explicit PTY sessions, configured local language services, and
reviewable assistant proposals.

Jinx does not autonomously execute suggested commands, stage or push Git
changes, or expose unrelated host paths. Chromium's native-folder fallback can
browse and edit through the File System Access API, but server-side indexing,
PTY, and language services remain unavailable until the folder is under the
configured mount.

## Resource policy

GPU health and service reachability are observable today. Heavy ComfyUI work is
serialized by the bounded runner. Model hardware hints are advisory because
VRAM use depends on paging, resolution, workflow, and already-loaded models.

Resource-aware admission, measured per-model peak VRAM, multi-GPU affinity,
preemption, and automatic idle unloading are not implemented. If admission is
added, it must have a bounded wait/fallback so an inaccurate estimate cannot
deadlock the queue.

## Planned desktop topology

The first desktop beta is intentionally narrower than the current self-hosted
edition. It includes Onboarding, Chat, Image Studio, Archive, Model Library,
Settings, and Diagnostics. Video joins only after its native-binary audit
passes. Code and mobile pairing remain self-hosted features until their
filesystem, terminal, and LAN trust boundaries receive a separate desktop
adaptation.

Image and Video are modes of one Studio workspace. Video is exposed only when
both its audited runtime is present in the release and the current computer can
support it. Public desktop-beta copy describes chat and creation, not Code;
the self-hosted edition may continue to expose and document Code.

The desktop edition will:

- embed a static React frontend in Tauri rather than ship the complete Next.js
  server as another desktop process;
- reuse the same React workspace components as the self-hosted edition through
  a desktop loopback API adapter and a self-hosted Next.js adapter;
- install per user without requiring elevation;
- manage separate, pinned backend, Ollama, and ComfyUI runtime directories;
- launch those runtimes as application-owned child processes rather than
  permanent Windows services;
- reach FastAPI through an available loopback port protected by a fresh
  per-launch token;
- provision signed runtime bundles during resumable onboarding;
- recommend one compatible starter model after hardware and storage checks;
- keep model assets independently installable and movable;
- update the application/runtime against a tested compatibility manifest; and
- leave the current Next.js/Docker system as the advanced self-hosted edition.

Desktop, self-hosted web, FastAPI, public site, and shared packages remain in
one repository, but their boundaries are introduced in working slices rather
than through an up-front monorepo rewrite. Shared React workspaces depend on a
typed client interface, not directly on Next.js route conventions or Tauri
commands.

At startup, the desktop performs an authenticated handshake with FastAPI. The
response includes API version, runtime-manifest version, component health, and
supported capabilities. A mismatch disables affected workspaces and offers a
scoped repair; the client does not probe forward with best-effort requests.

Closing the desktop window exits Jinx and stops its managed processes by
default, releasing GPU memory. Active transfers are paused safely and their
durable queue resumes on the next launch. Only one application instance owns
the runtime; subsequent launches activate the existing window. A future opt-in
background mode may keep the runtime available. Signed updates may download after notification, but install
only on restart when no job is active and keep a rollback point. Stable is the
default release channel; Beta requires explicit opt-in, and an installation is
never silently moved between channels.

Before applying a database migration, the updater creates a local snapshot.
Migrations must remain readable by at least the immediately previous rollback
version; otherwise Jinx refuses that rollback instead of opening user data with
an incompatible schema.

The first desktop release requests no Windows Firewall access and exposes no
managed endpoint to the LAN. If a child process crashes, Jinx attempts one
bounded restart, preserves logs and job state, then opens Diagnostics rather
than entering a silent restart loop. NVIDIA driver installation remains an
external machine-level prerequisite that Jinx detects but does not perform.

The application shell opens immediately while the runtime starts and exposes a
bounded Starting local AI state. When startup fails after the allowed restart,
the same shell directs the user to Diagnostics with preserved logs and a scoped
repair action.

### Desktop runtime composition

The signed installer contains the Jinx application, not model weights or one
opaque copy of every inference dependency. Resumable onboarding follows the
signed runtime manifest and stages independently verifiable components:

- Microsoft Evergreen WebView2 is detected and installed through Microsoft's
  official bootstrapper when absent;
- the Jinx backend bundle uses a pinned CPython embeddable distribution and an
  audited, hash-locked set of production wheels;
- Ollama comes from its pinned official standalone Windows archive; and
- ComfyUI is downloaded into its own runtime directory, launched as a separate
  process, and retains its GPL license, exact source reference, and notices.

The desktop launches FastAPI with an explicit Jinx data root under the app data
directory. SQLite, relocation journals, avatars, and default workspaces live
there rather than inside a versioned backend runtime, so repair, update, and
rollback replace executable bytes without replacing or mutating authored state.

The initial desktop distribution is a signed per-user installer, not a portable
ZIP. First-time runtime and starter-model setup requires internet access;
ordinary inference remains local afterward. An offline bundle is a separate
future distribution target that requires its own artifact and license audit.

Jinx-owned backend bundles and signed manifests are initially published through
GitHub Releases. Other artifacts use pinned official upstream sources. A Jinx
mirror may be used only after the exact artifact's redistribution terms and hash
have passed the release audit.

The first installer is a signed per-user NSIS executable. MSI is not a beta
target. Windows code signing authenticates the installer and application; an
independent public key embedded in Tauri verifies each runtime manifest before
any artifact is installed, and the manifest verifies every artifact hash.

The desktop runtime ships only the tested PyTorch and necessary NVIDIA runtime
components whose redistribution terms have been verified. It never installs
the NVIDIA driver or a complete CUDA Toolkit. Development-only packages such
as Ruff are excluded from production runtime bundles.

Every candidate release must generate and pass review of its release compliance
bundle. Missing licenses, source obligations, artifact hashes, or native-binary
provenance fail the release rather than becoming a runtime warning. In
particular, the exact PyAV/FFmpeg binary and build configuration used by the
video runtime must be audited. If that audit is incomplete, Video is marked
unavailable in that desktop release while Chat and Image may still ship.

Jinx-owned code is distributed under Apache-2.0. That license does not replace
or weaken the licenses of separately staged runtimes, dependencies, or model
weights.

The desktop migrates existing state only through explicit user-selected flows:
Import Jinx Backup for authored state and media, or connect a selected model
folder for reuse in place. It does not silently inspect Docker volumes,
databases, home directories, or unrelated filesystem locations.

Desktop secrets such as Hugging Face tokens and MCP credentials live in Windows
Credential Manager through the Tauri layer. SQLite holds only non-secret
configuration and opaque credential references. The first beta sends no
automatic telemetry or crash reports. Diagnostics may create a reviewable
support bundle that excludes credentials and user content by default; saving or
sharing it is an explicit user action.

The curated Model Library may refresh from a separately signed catalog without
an application update. Unsigned or invalid catalogs cannot create download
actions. Installed assets remain pinned by source, version, and hash; a material
source or license change requires the user to review the new terms before an
update.

Mobile pairing is deliberately not a blocker for the first stable desktop
release. A future desktop LAN gateway must preserve the device-token boundary
rather than exposing the managed backend directly.

The public landing page is a separate static build and deployment. It may share
design tokens and privacy-safe product components, but its marketing routes,
fonts, analytics, and acquisition navigation are not included in the desktop
binary.

## Desktop implementation order

1. Extract a typed client boundary and reusable workspace components while
   replacing the current Settings and model-card layouts.
2. Add the static desktop entry, Tauri shell, authenticated handshake, and one
   managed FastAPI process as a thin vertical slice.
3. Implement durable onboarding, runtime manifests, storage selection, starter
   model installation, repair, and first-chat success.
4. Add Studio, Archive, Model Library, Diagnostics, backup/import, update, and
   lifecycle behavior against the same client boundary.
5. Build and sign the NSIS beta, complete its compliance/runtime audit, and use
   verified desktop screens to finish the separate public landing site.

This order proves process ownership and packaging before broad UI migration,
while avoiding a throwaway desktop-specific interface.

## Documentation map

- `README.md` — current installation and user-facing overview
- `design.md` — UI and interaction contract
- `MOBILE_APP_SPEC.md` — mobile boundary and protocol
- `api/models/README.md` — model and LoRA registry contract
- `CONTEXT.md` — canonical product language
- `docs/adr/` — durable decisions and their reasons
