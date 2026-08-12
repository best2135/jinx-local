# jinx-web

A local-first AI web app for chat, image generation, and video generation.
Everything runs on your own machine: a Next.js frontend talks to a
self-contained FastAPI backend, which only ever calls a local Ollama server
(chat) and a local ComfyUI instance (image/video). There are no cloud APIs,
no accounts, and no sign-in. Nothing you type or generate leaves your
machine.

## Features

- Chat with a local LLM served by Ollama
- Text-to-image generation with a choice of checkpoints (SDXL base 1.0,
  Juggernaut XL, Flux.1 Dev)
- Text-to-video generation (Wan 2.2 14B)
- Archive of past generations, with re-download and delete
- Settings page for the assistant's name and system prompt

## Tech stack

- Frontend: Next.js 16 (App Router), TypeScript, Tailwind CSS v4
- Backend: FastAPI (Python)
- Local inference: Ollama (chat), ComfyUI (image/video)
- Storage: SQLite
- Deployment: Docker Compose

## Requirements

- An NVIDIA GPU (CUDA-capable) with a recent driver. Image and video
  generation run locally with no cloud fallback, so there is no degraded
  "it still kind of works" mode without one. Chat is lighter but still
  benefits from a GPU for Ollama.

## Installation

### Option 1: Docker (recommended)

Prerequisites:

- [Docker Engine and the Compose plugin](https://docs.docker.com/engine/install/)
- [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html),
  so containers can see your GPU

Clone the repo and run the install script:

```bash
git clone https://github.com/best2135/jinx-local.git
cd jinx-local
./scripts/install.sh
```

The script:

1. Checks GPU access.
2. Generates a random shared secret into `.env.docker` if one doesn't
   already exist.
3. Brings up all four containers (`web`, `api`, `ollama`, `comfyui`).
4. Pulls a default chat model.
5. Downloads one freely-licensed default image checkpoint (SDXL base 1.0,
   about 6.5GB).

The first run takes a while: building the ComfyUI image and downloading
models is the slow part, not `docker compose up` itself.

Once it finishes, open <http://localhost:3000>. Chat and the "base" image
model work immediately.

The named `ollama_data`, `comfyui_models`, and `jinx_api_data` volumes
persist pulled models, chat sessions, and generated media across restarts.
`docker compose down` keeps that data. `docker compose down --volumes`
permanently deletes it.

### Option 2: Local development (without Docker)

Prerequisites: Node.js, Python 3, and local installs of Ollama and ComfyUI
(the Docker install handles these for you instead).

```bash
git clone https://github.com/best2135/jinx-local.git
cd jinx-local
npm install
cp .env.local.example .env.local   # fill in API_SHARED_SECRET (openssl rand -hex 32)
python3 -m venv api/.venv
api/.venv/bin/pip install -r api/requirements.txt
./scripts/dev.sh
```

`scripts/dev.sh` starts Ollama, ComfyUI, the FastAPI backend, and
`next dev` together in one terminal (tagged `[web]`, `[api]`, `[ollama]`,
`[comfyui]`, skipping any that are already running). One Ctrl+C stops all
four.

ComfyUI can take a minute or two to load models on a cold start. Image and
video generation will fail with a 502/504 until it's up; there is no cloud
fallback.

## Optional: heavier models

Two more image models (Juggernaut XL, Flux.1 Dev) and video generation
(Wan 2.2 14B) are wired up in the app but not auto-downloaded, since they
are large (10 to 30GB+) and, in Flux's case, non-commercially licensed. See
`api/models/README.md` for where to get each model, and
`scripts/fetch-optional-model.sh` to pull one into a running stack.

## Configuration

Pull-request checks, signed GHCR release images, and the protected Fedora GPU
deployment are documented in [docs/ci-cd.md](docs/ci-cd.md). Releases are
tagged from reviewed commits; the deployment workflow keeps Ollama/ComfyUI
models and the SQLite archive on the host, backs up persistent data, and
checks health before recording a new version.

Environment variables are set in `.env.local` (local dev) or `.env.docker`
(Docker install). The key setting is `API_SHARED_SECRET`, a value shared
between the frontend and backend so the API can trust that a request came
from the frontend and not directly from the internet. This is unrelated to
user authentication; the app is single-tenant and has no login.
