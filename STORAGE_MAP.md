# Where everything lives — jinx-local

Reference doc mapping every directory involved in chat (text), image, and
video generation, and how the pieces connect. Generated for this specific
machine's setup (non-Docker `scripts/dev.sh` dev mode, not the Docker
Compose path — see "Docker path" note at the bottom for how paths differ
there).

## The three services and their homes

| Service | Lives at | Talks over |
|---|---|---|
| **jinx-local** (this repo — Next.js + FastAPI) | `/home/drew/Downloads/jinx-local` | — |
| **Ollama** (chat/text model runtime) | system service (`systemctl status ollama`), runs as the `ollama` user | `http://localhost:11434` |
| **ComfyUI** (image/video model runtime) | `~/Downloads/stable/ComfyUI` (this machine's personal checkout — **not** part of the jinx-local repo, not shipped to other installs) | `http://127.0.0.1:8188` |

jinx-local never touches Ollama's or ComfyUI's weight files directly for
inference — it always talks to them over HTTP as if they were remote
servers, even though everything's on one machine. See `AGENTS.md`'s
architecture diagram for the full request-flow picture.

## Text (chat / Ollama)

- **Model weights**: managed entirely by Ollama itself, not jinx-local.
  Installed via `ollama pull <tag>`, stored under the `ollama` system
  user's own data dir (`OLLAMA_MODELS` env var if set; defaults to
  `~/.ollama/models` per-user, or a systemd-service-specific path when run
  as a service, as it is here). jinx-local's `api/models_download.py` can
  trigger a pull via Settings' chat-model picker, but never reads/writes
  those files directly — it just asks Ollama's API to do it.
- **Which model is default**: `LOCAL_LLM_MODEL` in `api/config.py` (env
  var, currently seeded from `.env.local`) — this seeds Settings'
  `chat_model` and is the fallback for legacy sessions.
- **Per-chat model selection, sessions, messages**: stored in jinx-local's
  own SQLite DB — see "The app's own database" below. Ollama itself is
  stateless per-request; jinx-local reconstructs conversation history from
  its own DB on every turn.
- **System prompt / assistant name**: `api/settings_store.py`, backed by
  the same SQLite DB, with a static default template at
  `api/web_system_prompt.txt`.

## Image (ComfyUI)

- **Model weight files** — all under `~/Downloads/stable/ComfyUI/models/`
  (pointed at via `COMFYUI_MODELS_DIR` in `.env.local`), split by loader
  type:

  | Subfolder | Holds | Used by |
  |---|---|---|
  | `checkpoints/` | single-file SDXL checkpoints (`sd_xl_base_1.0.safetensors`, `juggernautXL_ragnarok.safetensors`) | `base`, `juggernaut` |
  | `diffusion_models/` | split unet weights (`flux1-dev-fp8.safetensors`) | `flux` |
  | `text_encoders/` | CLIP/T5 encoders (`clip_l.safetensors`, `t5xxl_fp8_e4m3fn.safetensors`) | `flux` |
  | `vae/` | VAE files (`ae.safetensors`) | `flux` |
  | `loras/` | LoRA files (`aidmaNSFWunlock-FLUX-V0.2.safetensors`) | `flux`, applied via a `LoraLoader` node |

- **Which model/file maps to which key**: `api/models/image.json` — this
  is the registry jinx-local reads to know filenames, labels, and license
  info per model (`base`/`juggernaut`/`flux`). Editing this file (then
  restarting uvicorn) is how you swap checkpoints or add new models — see
  `api/models/README.md`.
- **The actual generation recipe (ComfyUI node graph)**: hardcoded in
  Python, not a saved workflow file — `api/image_models.py`'s
  `_workflow()` function (lines ~25-70). This is what gets POSTed to
  ComfyUI's `/prompt` endpoint.
- **Where generated images end up**:
  - ComfyUI writes its own copy to `~/Downloads/stable/ComfyUI/output/`
    (its default behavior, outside jinx-local's control).
  - jinx-local fetches that PNG back over HTTP and re-saves its own copy
    at `api/data/images/` (`IMAGE_DIR` in `api/image_models.py:18`) —
    this is the copy the app actually serves from.
  - Every generation is also recorded in the app's SQLite DB (see below)
    so it shows up in `/archive`.

## Video (ComfyUI, job-based)

- **Model weight files**: same `~/Downloads/stable/ComfyUI/models/`
  tree as image, under `diffusion_models/`, `text_encoders/`, `vae/`
  (Wan 2.2's high-noise/low-noise unets, `umt5` text encoder, Wan VAE) —
  registry in `api/models/video.json`.
- **Generation recipe**: `api/video_models.py`, same pattern as image —
  hand-built ComfyUI node graph, job-based (background thread, polled via
  `/video/status/{job_id}`) instead of request/response, since a clip
  takes minutes.
- **Where generated clips end up**: jinx-local's own copy at
  `api/data/videos/` (`VIDEO_DIR` in `api/video_models.py:41`), plus a
  DB record for `/archive`, same as images.

## The app's own database

Single SQLite file: **`api/data/jinx.db`** (`_DB_FILE` in `api/db.py:21`).
Holds everything that isn't a model weight or a media file:

- `chat_sessions` / `messages` — conversation history, per-session model pin
- `generations` — archive records for every image/video (pointing at the
  files in `api/data/images/` / `api/data/videos/`)
- `devices` / `pairing_codes` — paired mobile-app credentials (see
  `AGENTS.md`'s "Mobile companion app" section)
- Settings (assistant name, system prompt, HF token, default chat model)

## Quick mental model

```
Ollama (own system service)          ComfyUI (~/Downloads/stable/ComfyUI)
  └─ owns its own model weights        ├─ models/checkpoints, diffusion_models,
     (not in this repo)                │  text_encoders, vae, loras/  ← weight files
                                        └─ output/  ← ComfyUI's own copy of results
        ▲ HTTP                                ▲ HTTP
        │ localhost:11434                     │ 127.0.0.1:8188
        └──────────────┬───────────────────────┘
                        │
              jinx-local (this repo)
                api/models/image.json, video.json  ← "which file is which model"
                api/image_models.py, video_models.py ← "how to generate" (node graphs)
                api/data/images/, api/data/videos/  ← jinx's own saved copies
                api/data/jinx.db                    ← sessions, settings, archive index
```

## Docker path (not what's running here, but worth knowing)

If someone runs `./scripts/install.sh` instead of the manual/`dev.sh` path
above, none of the host paths apply — `compose.yaml` builds ComfyUI from
source inside its own container (`docker/comfyui.Dockerfile`) and mounts a
named Docker volume (`comfyui_models`) at `/opt/ComfyUI/models` inside
*both* the `comfyui` and `api` containers, so `COMFYUI_MODELS_DIR` resolves
to that in-container path instead of a host directory, and `COMFYUI_URL`
points at the Docker-internal hostname `http://comfyui:8188` instead of
`127.0.0.1`.
