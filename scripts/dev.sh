#!/usr/bin/env bash
# Single entry point for local dev: starts Ollama (chat), ComfyUI (image/video
# gen), the FastAPI backend (jinx-web/api), and the Next.js frontend — one
# Ctrl+C stops all four. Run from anywhere: ./scripts/dev.sh
set -euo pipefail
set -m  # job control: each background job gets its own process group, so we
        # can kill uvicorn's --reload child (and any other grandchildren) too

WEB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UVICORN="${UVICORN:-$WEB_DIR/api/.venv/bin/uvicorn}"
COMFYUI_DIR="${COMFYUI_DIR:-$HOME/Downloads/stable/ComfyUI}"
COMFYUI_PYTHON="${COMFYUI_PYTHON:-$COMFYUI_DIR/.venv/bin/python}"

pids=()
cleanup() {
  trap - INT TERM EXIT
  for pid in "${pids[@]:-}"; do
    kill -TERM -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

prefix() {
  # tag every line from a background process so interleaved output stays readable
  local tag="$1"
  while IFS= read -r line; do
    printf '[%s] %s\n' "$tag" "$line"
  done
}

if curl -s -o /dev/null --max-time 1 http://localhost:11434/api/tags; then
  echo "[ollama] already running, reusing it"
else
  echo "[ollama] starting..."
  ollama serve > >(prefix ollama) 2>&1 &
  pids+=($!)
  for _ in $(seq 1 20); do
    curl -s -o /dev/null --max-time 1 http://localhost:11434/api/tags && break
    sleep 0.5
  done
fi

if curl -s -o /dev/null --max-time 1 http://127.0.0.1:8188 2>/dev/null; then
  echo "[comfyui] already running, reusing it"
elif [ -x "$COMFYUI_PYTHON" ]; then
  echo "[comfyui] starting (model load can take a minute or two; image/video"
  echo "[comfyui] gen will fail with a 502/504 until it's up — no cloud fallback)..."
  (cd "$COMFYUI_DIR" && "$COMFYUI_PYTHON" main.py) > >(prefix comfyui) 2>&1 &
  pids+=($!)
else
  echo "[comfyui] not found at $COMFYUI_DIR, skipping — image/video gen won't work"
fi

echo "[api] starting uvicorn..."
(cd "$WEB_DIR" && "$UVICORN" api.main:app --reload --port 8000) > >(prefix api) 2>&1 &
pids+=($!)

echo "[web] starting next dev..."
(cd "$WEB_DIR" && npm run dev) > >(prefix web) 2>&1 &
pids+=($!)

wait -n "${pids[@]}"
