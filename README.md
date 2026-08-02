# jinx-web

A local-first AI web app: chat, image generation, and video generation, all
running entirely on your own computer. No cloud APIs, no accounts, no
sign-in — Next.js frontend + a self-contained FastAPI backend that only ever
talks to a local Ollama server (chat) and a local ComfyUI instance
(image/video). Nothing you type or generate leaves your machine.

**Requirements:** an NVIDIA GPU (CUDA-capable) with a recent driver — image
and video generation run locally with no cloud fallback, so there's no
degraded "it still kind of works" mode without one. Chat is lighter but
still benefits from a GPU for Ollama.

## Install (Docker, recommended)

Prerequisites: [Docker Engine + the Compose plugin](https://docs.docker.com/engine/install/),
and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
so containers can see your GPU.

```bash
./scripts/install.sh
```

This checks GPU access, generates a random shared secret into `.env.docker`
if one doesn't exist yet, brings up all four containers (`web`, `api`,
`ollama`, `comfyui`), pulls a default chat model, and downloads one
freely-licensed default image checkpoint (SDXL base 1.0, ~6.5GB). Takes a
while the first time — building the ComfyUI image and downloading models is
the slow part, not `docker compose up` itself.

Once it's done: open <http://localhost:3000>. Chat and the "base" image
model work immediately.

The named `ollama_data`, `comfyui_models`, and `jinx_api_data` volumes
persist pulled models, chat sessions, and generated media across restarts.
`docker compose down` keeps that data; `docker compose down --volumes`
permanently deletes it.

### Optional heavier models

Two more image models (Juggernaut XL, Flux.1 Dev) and video generation
(Wan 2.2 14B) are wired up in the app but aren't auto-downloaded — they're
large (10–30GB+) and, in Flux's case, non-commercially licensed. See
`api/models/README.md` for where to get each one and
`scripts/fetch-optional-model.sh` to pull one into the running stack.

## Run without Docker (active development)

```bash
npm install
cp .env.local.example .env.local   # fill in API_SHARED_SECRET (openssl rand -hex 32)
python3 -m venv api/.venv
api/.venv/bin/pip install -r api/requirements.txt
./scripts/dev.sh
```

`scripts/dev.sh` starts Ollama, ComfyUI, the FastAPI backend, and
`next dev` together in one terminal (tagged `[web]` / `[api]` / `[ollama]` /
`[comfyui]`, each skipped if already running) — one Ctrl+C stops all four.
You'll need Ollama and ComfyUI installed locally for this path (the Docker
install handles that for you instead). ComfyUI can take a minute or two to
load models on a cold start; image/video gen will fail with a 502/504 until
it's up — there's no cloud fallback to fall back to.
