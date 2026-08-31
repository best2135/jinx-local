# Jinx

Jinx is a private AI workspace for chat, image and video creation, archive
management, and local coding assistance. Ollama and ComfyUI perform inference
on the user's own machine; there is no cloud inference fallback and no account.

Optional search, public-page reading, and MCP tools can cross the network only
when the user enables them. Model downloads are also network operations, while
inference and user-content processing remain local.

## Distribution status

### Available today: self-hosted edition

The current release is a Next.js frontend and FastAPI backend running with
local Ollama and ComfyUI services. Docker Compose is the supported installation
path below.

### Accepted direction: Windows desktop edition

A signed Windows 11 desktop edition is planned for NVIDIA GPUs. It will use
Tauri, manage its own pinned local runtime, guide users through compatibility
and storage checks, and install models through an in-app Model Library.

The first beta is scoped to onboarding, Chat, Image Studio, Archive, Model
Library, Settings, and Diagnostics. Video depends on its native-binary release
audit; Code and mobile pairing remain available through the self-hosted edition
until their wider trust boundaries are adapted for desktop.

First-time desktop setup will require internet access to stage the managed
runtime and starter model. Jinx will initially publish only the signed per-user
installer, not a portable or offline bundle. After setup, ordinary inference
continues to run locally.

The first Windows artifact will be a signed per-user NSIS executable. Desktop
runtime manifests and model catalogs are verified independently before they can
install artifacts or expose download actions.

Generated media will remain authoritative in a user-selected Jinx Library,
separate from replaceable runtimes and model weights. Desktop downloads use one
durable application-wide queue that safely pauses on exit and resumes later.

That installer does **not** exist yet. The accepted decisions are recorded in
`docs/adr/`; current documentation must not present them as shipped behavior.

## What works

- Local chat with per-conversation installed Ollama models
- Optional character profiles with reviewable local memory and lore
- Image generation, LoRA stacks, editing/upscaling, and chat visuals
- Text-to-video, image-to-video, Lightning variants, and joined clips
- Durable generation jobs with progress, cancellation, and restart-safe state
- Archive browsing, preview, download, derived operations, and deletion
- Opt-in internet search, public-page reading, and Streamable HTTP MCP tools
- Local Code workspaces with guarded editing, terminals, indexing, and
  read-only Git inspection
- Paired Expo mobile companion for remote control

The generation model catalog is data-driven and changes independently of this
README. See `api/models/{image,video}.json` for the exact current entries and
`api/models/README.md` for installation and licensing details.

## Requirements

The self-hosted generation stack requires:

- A recent Linux environment capable of running Docker Engine and Compose
- An NVIDIA CUDA-capable GPU and recent driver
- NVIDIA Container Toolkit so Docker can access the GPU
- Enough storage for the selected models; individual image/video installations
  range from several gigabytes to tens of gigabytes

Chat is lighter than image/video generation but still benefits strongly from
GPU acceleration.

## Install the self-hosted edition

Install:

- [Docker Engine and Compose](https://docs.docker.com/engine/install/)
- [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)

Then:

```bash
git clone https://github.com/best2135/jinx-local.git
cd jinx-local
./scripts/install.sh
```

The script verifies GPU access, creates `.env.docker` with a shared internal
secret, starts the four services, pulls the default chat model, and installs
the starter SDXL checkpoint. Open <http://localhost:3000> when it completes.

Named volumes preserve state across ordinary restarts:

- `ollama_data` — chat weights
- `comfyui_models` — image/video weights and LoRAs
- `comfyui_output` — ComfyUI output
- `jinx_api_data` — SQLite and Jinx archive media

`docker compose down` preserves them. Adding `--volumes` permanently
removes them.

## Development without Docker

Prerequisites: Node.js, Python 3.12 or 3.13, Ollama, and ComfyUI.

```bash
npm install
cp .env.local.example .env.local
python3.12 -m venv api/.venv
api/.venv/bin/pip install -r api/requirements-self-hosted.txt
api/.venv/bin/pip install -r api/requirements-dev.txt
./scripts/dev.sh
```

`api/requirements.txt` is the minimal desktop production/runtime input.
`api/requirements-optional.txt` contains exact-pinned optional integrations,
and `api/requirements-self-hosted.txt` aggregates both for the full local
Docker/development edition. The separate `api/requirements-dev.txt` input is
hash-locked and contains lint/test tooling only; it is never installed in the
Docker API image or staged backend bundle.
The dependency boundary can be checked without installing Python packages:

```bash
python3 scripts/check_python_requirements.py --json
```

Set `API_SHARED_SECRET` in `.env.local`. Point `LOCAL_LLM_URL`,
`COMFYUI_URL`, and `COMFYUI_MODELS_DIR` at the local services when their
defaults do not match the machine.

`scripts/dev.sh` starts or reuses Ollama, ComfyUI, FastAPI, and Next.js in
one terminal. One Ctrl+C stops the processes it started.

## Models and LoRAs

The current UI lists registry models, install state, size, license, progress,
and errors under Settings. The accepted desktop design moves this operational
surface into a dedicated Model Library.

Registry-backed downloads are resumable. Gated Hugging Face models require the
user to accept the upstream license and provide a token. Models whose host
prevents programmatic installation remain explicit browser/manual downloads;
Jinx does not bypass provider authentication or redistribute weights.

The desktop Model Library will distinguish four acquisition states:
Downloadable, Terms required, Import only, and Unavailable. It will not bundle
weights in the signed installer, and an entry without verified source and
license metadata remains unavailable.

Image LoRAs are discovered from ComfyUI's `models/loras` directory. Jinx
stores logical metadata and compatibility families in SQLite, not duplicate
weight files.

See `api/models/README.md` for the exact contract.

## Configuration and trust

`API_SHARED_SECRET` is a server-to-server credential between Next.js and
FastAPI. It is unrelated to user login; Jinx is single-tenant. Never embed it
in a distributed client.

Paired mobile devices use a separate per-device token. Optional internet tools
are disabled by default. CrewAI tracing, cloud providers, tools, knowledge, and
memory remain disabled; Jinx owns local model calls, tool permissions, and
persistence.

## Code workspace safety

The Code workspace is restricted to `JINX_WORKSPACE_ROOT`. In Docker,
`JINX_WORKSPACE_HOST_ROOT` is mounted at `/workspaces`; when unset, the
repository's `workspaces/` directory is used.

Mounted workspaces support:

- lazy browsing and hash-guarded edits;
- bounded, opt-in project indexing;
- read-only Git status, diff, and history;
- explicit PTY tabs;
- owner-configured local language services through `JINX_LSP_COMMANDS`; and
- assistant plans, reviewed diffs, and copyable command suggestions.

Jinx does not autonomously execute suggested commands, stage commits, push
changes, or expose paths outside the configured root. A Chromium native-folder
fallback can browse and edit locally, but indexing, terminals, and language
services require the configured server mount.

See `workspaces/README.md` for the mount contract.

## Optional chat workflows

The experimental Coding, Roleplay, and Education workflow router is disabled by
default. Enable it only for evaluation:

```text
JINX_ENABLE_CHAT_WORKFLOWS=1
```

Optional LangFlow integration is consulted only when that workflow router is
enabled and configured against a local endpoint. Normal chat uses the saved
system prompt and selected Ollama model directly.

## Documentation

- `ARCHITECTURE.md` — system boundaries, jobs, auth, persistence, desktop direction
- `design.md` — UI and interaction contract
- `MOBILE_APP_SPEC.md` — mobile architecture and protocol
- `api/models/README.md` — models, downloads, capabilities, and LoRAs
- `CONTEXT.md` — canonical product language
- `docs/adr/` — accepted durable decisions

## License and third-party software

Jinx-owned code is licensed under Apache-2.0. Ollama, ComfyUI, WebView2,
CPython, PyTorch, NVIDIA components, FFmpeg/PyAV, Python and JavaScript
dependencies, and model weights retain their own licenses and distribution
terms. A desktop release must include a release-specific SBOM, third-party
notices, artifact hashes, and any required source or source references.
