<div align="center">
  <img src="docs/images/logo.svg" alt="jinx-web logo" width="112" height="112">
  <h1>jinx-web</h1>

  <p>
    <img src="https://img.shields.io/badge/Web-Next.js%2016-000000?logo=nextdotjs&logoColor=white" alt="Next.js 16">
    <img src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
    <img src="https://img.shields.io/badge/LLM-Ollama-18181B" alt="Ollama">
    <img src="https://img.shields.io/badge/Media-ComfyUI-7C3AED" alt="ComfyUI">
    <img src="https://img.shields.io/badge/DB-SQLite-003B57?logo=sqlite&logoColor=white" alt="SQLite">
    <img src="https://img.shields.io/badge/Deploy-Docker%20Compose-2496ED?logo=docker&logoColor=white" alt="Docker Compose">
  </p>

  <p>
    <a href="#run-it-locally">Run locally</a> ·
    <a href="#capabilities">Capabilities</a> ·
    <a href="#configuration">Configuration</a> ·
    <a href="#check-a-change">Checks</a> ·
    <a href="#documentation">Docs</a>
  </p>
</div>

jinx-web (`jinx-local`) is a local-first AI web application for chat, image generation, and video generation. A
Next.js 16 frontend talks to a self-contained FastAPI backend backed by a local Ollama server and a local ComfyUI
instance, with SQLite persistence and no accounts or cloud fallback.

All inference runs on your own NVIDIA GPU. Optional internet access (web search, SSRF-hardened page reading, and
Streamable HTTP MCP servers) is disabled by default and can be enabled globally or per conversation.

## Capabilities

- **Local chat and character agents:** chat with any installed Ollama model, or define single-character agents with durable local SQLite memory, custom role/backstory, preferred model, and explicit per-tool permissions (local CrewAI orchestration with telemetry and cloud providers disabled).
- **Local image and video generation:** text-to-image (SDXL base 1.0, Juggernaut XL, Flux.1 Dev) and text-to-video (Wan 2.2 14B) through ComfyUI, with a persistent generation archive.
- **Opt-in internet and MCP tools:** disabled by default; turn on in **Settings → Internet** or the chat composer's **+** menu. Supports Streamable HTTP MCP endpoints (e.g., `http://127.0.0.1:8001/mcp`) while blocking private/loopback targets in the built-in web reader.
- **Scoped code workspace:** browse and edit a single configured workspace mount (`JINX_WORKSPACE_ROOT`), run bounded incremental indexing, inspect read-only Git history, open explicit PTY tabs, and connect machine-owned local language servers (`JINX_LSP_COMMANDS`).

## Run it locally

You need a CUDA-capable NVIDIA GPU with a recent driver.

### Option 1: Docker Compose (recommended)

Requires Docker Engine with Compose and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

```bash
./scripts/install.sh
```

The installer checks GPU access, generates `API_SHARED_SECRET` in `.env.docker`, starts `web`, `api`, `ollama`, and
`comfyui`, pulls a default chat model, and downloads SDXL base 1.0 (~6.5 GB). Once finished, open
`http://localhost:3000`. Named volumes (`ollama_data`, `comfyui_models`, `jinx_api_data`) persist models, chats, and
media across restarts.

To pull optional heavier checkpoints (Juggernaut XL, Flux.1 Dev, Wan 2.2 14B), see
[`api/models/README.md`](api/models/README.md) and run `scripts/fetch-optional-model.sh`.

### Option 2: Local development without Docker

Requires Node.js 22+, Python 3.12 or 3.13, and local Ollama and ComfyUI installations.

```bash
npm install
cp .env.local.example .env.local   # fill in API_SHARED_SECRET (openssl rand -hex 32)
python3.12 -m venv api/.venv
api/.venv/bin/pip install -r api/requirements.txt
./scripts/dev.sh
```

`scripts/dev.sh` launches Ollama, ComfyUI, FastAPI, and `next dev` together in one terminal.

## Configuration

| Variable | Purpose |
|---|---|
| `API_SHARED_SECRET` | Shared frontend-to-backend request secret (`.env.local` or `.env.docker`). |
| `JINX_WORKSPACE_HOST_ROOT` / `JINX_WORKSPACE_ROOT` | Single directory mounted for the Code workspace (defaults to `./workspaces`). |
| `JINX_LSP_COMMANDS` | Machine-owned JSON map of language server commands, e.g. `{"python":["pyright-langserver","--stdio"]}`. |
| `JINX_ENABLE_CHAT_WORKFLOWS` | Set to `1` to enable the opt-in Coding/Roleplay/Education LangGraph workflow router (off by default). |
| `LANGFLOW_BASE_URL` / `LANGFLOW_FLOW_IDS` | Optional local LangFlow override when chat workflows are enabled. |

## Check a change

```bash
# Frontend typecheck, lint, and production build
npx tsc --noEmit --pretty false
npm run lint
npm run build

# Backend lint, bytecode check, and test suite
python -m ruff check api
python -m compileall -q api
python -m unittest discover -s api/tests -v
```

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): frontend, FastAPI backend, Ollama/ComfyUI orchestration, and security boundaries
- [STORAGE_MAP.md](STORAGE_MAP.md): SQLite schema, volumes, and media archive layout
- [api/models/README.md](api/models/README.md): optional image and video model checkpoints
- [CODE_WORKSPACE_ROADMAP.md](CODE_WORKSPACE_ROADMAP.md): code workspace scope, LSP, and extension points
- [ORCHESTRATION_PLAN.md](ORCHESTRATION_PLAN.md) and [design.md](design.md): workflow orchestration and UI design notes
- [AGENTS.md](AGENTS.md): repository conventions and guardrails
