import os
from pathlib import Path
from dotenv import load_dotenv

# Non-Docker dev runs uvicorn from the jinx-web repo root (see scripts/dev.sh),
# so this loads the same env file Next.js uses rather than a bare load_dotenv()
# picking up whatever's CWD-relative. Docker Compose injects env vars directly
# and doesn't need this file to exist.
load_dotenv(Path(__file__).resolve().parent.parent / ".env.local")

# ── Local LLM (Ollama) ────────────────────────────────────────────────────────
LOCAL_LLM_URL     = os.getenv("LOCAL_LLM_URL", "http://localhost:11434")
LOCAL_LLM_MODEL   = os.getenv("LOCAL_LLM_MODEL", "qwen3.5:9b")
LOCAL_LLM_TIMEOUT = float(os.getenv("LOCAL_LLM_TIMEOUT", "90"))

# ── Local image/video generation (ComfyUI) ────────────────────────────────────
COMFYUI_URL     = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188")
COMFYUI_CKPT    = os.getenv("COMFYUI_CKPT", "sd_xl_base_1.0.safetensors")
COMFYUI_TIMEOUT = float(os.getenv("COMFYUI_TIMEOUT", "120"))

# ── History / cooldown ────────────────────────────────────────────────────────
HISTORY_SENT_TO_MODEL = 5
