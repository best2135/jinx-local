# jinx-web

A local-first AI web app for chat, image generation, and video generation.
Everything runs on your own machine: a Next.js frontend talks to a
self-contained FastAPI backend, which uses a local Ollama server (chat) and
a local ComfyUI instance (image/video). Inference never leaves your machine.
Optional internet access can be enabled globally or per conversation for web
search, page reading, and user-configured MCP servers; it is off by default.
There are no accounts and no sign-in.

## Features

- Chat with a local LLM served by Ollama
- Optional single-character agents with durable local memory
- Opt-in web browsing and Streamable HTTP MCP tools, with local inference
- Text-to-image generation with a choice of checkpoints (SDXL base 1.0,
  Juggernaut XL, Flux.1 Dev)
- Text-to-video generation (Wan 2.2 14B)
- Archive of past generations, with re-download and delete
- Settings page for the assistant's name and system prompt

## Optional internet and MCP access

Internet tools are disabled by default. Turn them on globally in
**Settings → Internet**, or for one conversation from the chat composer’s
**+** menu. The selected Ollama model performs all reasoning and answer
generation locally; only search queries, requested page URLs, and MCP tool
arguments/results cross the configured network boundary.

MCP connections currently use the standard Streamable HTTP transport. Add an
endpoint such as `http://127.0.0.1:8001/mcp` in Settings and enable it. Local
MCP endpoints are allowed, while the built-in page reader blocks private and
loopback addresses to prevent web content from reaching local services.

## Character agents

Create characters in **Settings → Characters**, then choose one from the chat
composer's **+** menu before the first message. A character can define its role,
goal, backstory, response style, preferred installed Ollama model, and exactly
which internet tools it may use. The assignment locks after the conversation
starts, and branches inherit it.

Character turns use one local CrewAI agent for role and task orchestration. Jinx
still owns the Ollama connection, tool permission checks, web/MCP execution,
streaming, and SQLite persistence. CrewAI telemetry, hosted tracing, cloud model
providers, direct CrewAI tools, and CrewAI memory are disabled. Durable memories
and lore stay in Jinx's local database and can be reviewed or edited in Settings.

The previous browser-only Context data can be imported once into a character.
Importing is idempotent and leaves the original browser data untouched.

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

Prerequisites: Node.js, Python 3.12 or 3.13, and local installs of Ollama and ComfyUI
(the Docker install handles these for you instead).

```bash
git clone https://github.com/best2135/jinx-local.git
cd jinx-local
npm install
cp .env.local.example .env.local   # fill in API_SHARED_SECRET (openssl rand -hex 32)
python3.12 -m venv api/.venv  # python3.13 is also supported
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

Environment variables are set in `.env.local` (local dev) or `.env.docker`
(Docker install). The key setting is `API_SHARED_SECRET`, a value shared
between the frontend and backend so the API can trust that a request came
from the frontend and not directly from the internet. This is unrelated to
user authentication; the app is single-tenant and has no login.

### Code workspace mount

The Code workspace is deliberately scoped to one configured directory. In
Docker, set `JINX_WORKSPACE_HOST_ROOT` in `.env.docker`; Compose mounts that
host directory at `/workspaces` inside FastAPI and sets
`JINX_WORKSPACE_ROOT=/workspaces`. If it is omitted, the repository's
`./workspaces` directory is used. The browser can select folders only inside
this mount and sends workspace-relative paths, never arbitrary host paths.

For non-Docker development, set `JINX_WORKSPACE_ROOT` to the host directory
you want to expose before starting `scripts/dev.sh`.

The Code workspace also supports optional local language servers. Configure a
machine-owned command map (the browser cannot provide commands) with
`JINX_LSP_COMMANDS`, for example:

```text
{"python":["pyright-langserver","--stdio"],"typescript":["typescript-language-server","--stdio"]}
```

Diagnostics and completion are best-effort and stay disabled when no matching
server is configured. The workspace UI never starts a language server from an
AI response.

Mounted workspaces can also build a bounded incremental project index for
symbol/reference search and assistant context, inspect local Git status and
history (read-only), discover npm/Make/Python tasks, and open multiple
explicit PTY tabs. The assistant can return a plan and copyable command
suggestions, but never executes those commands or applies an edit without an
explicit review. Chromium browsers may use a native-folder fallback for
browsing and hash-guarded editing; indexing, terminals, and language services
require the configured mount. See `CODE_WORKSPACE_ROADMAP.md` for the full
boundary and future extension points.

### Local chat workflows (opt-in)

The experimental Coding, Roleplay, and Education workflow engine is disabled
in live chat by default. Normal chat goes directly to the saved system prompt
and the selected Ollama model. The workflow implementation remains in the
repository so it can be evaluated and re-enabled later with:

```text
JINX_ENABLE_CHAT_WORKFLOWS=1
```

When enabled, the selected mode is stored on the conversation, composes local
system guidance through LangChain, and routes to a matching installed Ollama
tag through a small LangGraph state graph. Existing conversations keep their
saved model.

LangFlow is an optional local visual override and is only consulted when the
workflow engine is enabled. Run LangFlow separately and set
`LANGFLOW_BASE_URL` plus `LANGFLOW_FLOW_IDS` in `.env.local`, for example:

```text
LANGFLOW_BASE_URL=http://127.0.0.1:7860
LANGFLOW_FLOW_IDS={"coding":"your-coding-flow-id","education":"your-education-flow-id"}
```

Only configured local flows are called, and failures fall back to the
in-process LangGraph workflow. No prompt is sent to a hosted service.
