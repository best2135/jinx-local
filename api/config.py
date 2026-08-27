import os
from pathlib import Path

from dotenv import load_dotenv

# Non-Docker dev runs uvicorn from the jinx-local repo root (see scripts/dev.sh),
# so this loads the same env file Next.js uses rather than a bare load_dotenv()
# picking up whatever's CWD-relative. Docker Compose injects env vars directly
# and doesn't need this file to exist.
load_dotenv(Path(__file__).resolve().parent.parent / ".env.local")

# ── Local LLM (Ollama) ────────────────────────────────────────────────────────
LOCAL_LLM_URL     = os.getenv("LOCAL_LLM_URL", "http://localhost:11434")
LOCAL_LLM_MODEL   = os.getenv("LOCAL_LLM_MODEL", "qwen3.5:9b")
LOCAL_LLM_TIMEOUT = float(os.getenv("LOCAL_LLM_TIMEOUT", "90"))
# Tool-enabled turns can involve loading a router, executing one or more tool
# rounds, then swapping back to the selected model. Keep the ordinary chat
# timeout responsive while allowing that explicitly slower path to finish.
LOCAL_TOOL_LLM_TIMEOUT = float(os.getenv("LOCAL_TOOL_LLM_TIMEOUT", "300"))

# ── Local image/video generation (ComfyUI) ────────────────────────────────────
COMFYUI_URL     = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188")
COMFYUI_CKPT    = os.getenv("COMFYUI_CKPT", "sd_xl_base_1.0.safetensors")
COMFYUI_TIMEOUT = float(os.getenv("COMFYUI_TIMEOUT", "120"))

# Filesystem path to ComfyUI's models/ folder, used to check whether a
# checkpoint is already installed and to write newly-downloaded ones (see
# api/models_download.py). In Docker this is the comfyui_models named volume,
# mounted into both the api and comfyui containers at the same path (see
# compose.yaml). In non-Docker dev, point this at wherever your local ComfyUI
# install's models/ folder actually lives (see scripts/dev.sh).
COMFYUI_MODELS_DIR = os.getenv("COMFYUI_MODELS_DIR", "/opt/ComfyUI/models")

# ── History / cooldown ────────────────────────────────────────────────────────
HISTORY_SENT_TO_MODEL = 5

# Character roleplay turns lose track of the scene fast at 5 raw turns — the
# durable-memory extractor (api/character_memory.py) intentionally filters out
# transient/current details, so short-term continuity has nowhere else to
# live. A larger window costs more context budget per turn but CrewAI's
# adapter reports a 16_384-token window (JinxOllamaLLM.get_context_window_size)
# and the rest of the turn's context is already independently bounded
# (api/character_runtime.py's compile_turn_context), so this stays well
# inside budget even at full length.
CHARACTER_HISTORY_SENT_TO_MODEL = 16


def _env_flag(name: str, default: bool = False) -> bool:
    """Read a conventional boolean environment variable."""

    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


# The experimental LangChain/LangGraph/LangFlow workflow layer stays available
# for a later decision, but normal chat must remain a direct Ollama path until
# it is explicitly enabled. Keeping this opt-in prevents an old LangFlow
# environment variable or a saved workflow from changing chat behavior by
# surprise.
CHAT_WORKFLOWS_ENABLED = _env_flag("JINX_ENABLE_CHAT_WORKFLOWS", default=False)
