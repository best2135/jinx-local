#!/usr/bin/env bash
# Single entry point for local dev: starts Ollama (chat), ComfyUI (image/video
# gen), the FastAPI backend (jinx-local/api), and the Next.js frontend — one
# Ctrl+C stops all four. Run from anywhere: ./scripts/dev.sh
set -euo pipefail
set -m  # job control: each background job gets its own process group, so we
        # can kill uvicorn's --reload child (and any other grandchildren) too

WEB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UVICORN="${UVICORN:-$WEB_DIR/api/.venv/bin/uvicorn}"
API_PYTHON="${API_PYTHON:-$(dirname "$UVICORN")/python}"
COMFYUI_DIR="${COMFYUI_DIR:-$HOME/Downloads/stable/ComfyUI}"
COMFYUI_PYTHON="${COMFYUI_PYTHON:-$COMFYUI_DIR/.venv/bin/python}"

if [ ! -x "$UVICORN" ] || [ ! -x "$API_PYTHON" ]; then
  echo "[api] missing api/.venv — create it with Python 3.12 or 3.13 and install api/requirements-self-hosted.txt plus api/requirements-dev.txt"
  exit 1
fi
if ! "$API_PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] in {(3, 12), (3, 13)} else 1)'; then
  api_version="$($API_PYTHON -c 'import platform; print(platform.python_version())')"
  echo "[api] Python $api_version is unsupported; CrewAI requires a Python 3.12 or 3.13 virtual environment"
  echo "[api] recreate api/.venv with python3.12 -m venv api/.venv (or python3.13)"
  exit 1
fi

pids=()
declare -A pid_names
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
  pid_names[$!]="ollama"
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
  pid_names[$!]="comfyui"
else
  echo "[comfyui] not found at $COMFYUI_DIR, skipping — image/video gen won't work"
fi

echo "[api] starting uvicorn..."
(cd "$WEB_DIR" && "$UVICORN" api.main:app --reload --port 8000) > >(prefix api) 2>&1 &
pids+=($!)
pid_names[$!]="api"

echo "[web] starting next dev..."
(cd "$WEB_DIR" && npm run dev) > >(prefix web) 2>&1 &
pids+=($!)
pid_names[$!]="web"

# Keep running until every process has exited, not just the first one — a
# single service crashing (ComfyUI OOMing on a big model, etc.) used to take
# the whole stack down: `wait -n` returns on the FIRST job to exit, and with
# `set -e` that non-zero exit immediately aborted this script, which fired
# the EXIT trap and SIGTERM'd everything else still healthy. Ctrl+C (SIGINT)
# is still the only thing that should stop everything at once.
remaining=("${pids[@]}")
while [ "${#remaining[@]}" -gt 0 ]; do
  wait -n "${remaining[@]}" || true
  next_remaining=()
  died=()
  for pid in "${remaining[@]}"; do
    if kill -0 "$pid" 2>/dev/null; then
      next_remaining+=("$pid")
    else
      died+=("${pid_names[$pid]:-pid $pid}")
    fi
  done
  for name in "${died[@]:-}"; do
    [ -n "$name" ] && echo "[dev] $name exited — ${#next_remaining[@]} service(s) still running (Ctrl+C to stop everything)"
  done
  remaining=("${next_remaining[@]}")
done
echo "[dev] all services have exited"
