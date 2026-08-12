#!/usr/bin/env bash
# One-command installer: brings up web + api + ollama + comfyui via Docker
# Compose, generates a shared secret if needed, and pulls the default chat
# model + one small freely-licensed image checkpoint. Run from the repo root:
#   ./scripts/install.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

# Keep named volumes stable when the repository is checked out into a
# different directory (for example, the ephemeral workspace of a deployment
# runner). Operators can override this before invoking the script.
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-jinx-local}"

DEFAULT_CHAT_MODEL="qwen3.5:9b"
SDXL_CKPT="sd_xl_base_1.0.safetensors"
SDXL_URL="https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/${SDXL_CKPT}"

echo "== jinx-web installer =="

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker isn't installed. Install Docker Engine + the Compose plugin first:" >&2
  echo "  https://docs.docker.com/engine/install/" >&2
  exit 1
fi

if [ ! -f .env.docker.example ]; then
  echo "Missing .env.docker.example. Run this installer from a complete Jinx checkout." >&2
  exit 1
fi

echo "-- checking GPU access from Docker (image/video gen need this, no cloud fallback exists) --"
if ! docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi >/dev/null 2>&1; then
  echo "Docker can't see an NVIDIA GPU. This app runs chat/image/video generation" >&2
  echo "entirely locally — there's no cloud fallback — so a CUDA-capable GPU," >&2
  echo "the NVIDIA driver, and the NVIDIA Container Toolkit are all required:" >&2
  echo "  https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html" >&2
  exit 1
fi
echo "GPU OK."

if [ ! -f .env.docker ]; then
  echo "-- generating .env.docker with a random API_SHARED_SECRET --"
  SECRET="$(openssl rand -hex 32)"
  sed "s/^API_SHARED_SECRET=.*/API_SHARED_SECRET=${SECRET}/" .env.docker.example > .env.docker
else
  echo "-- .env.docker already exists, reusing it --"
fi

echo "-- starting containers (this pulls/builds images on first run — can take a while) --"
docker compose up -d --wait

echo "-- pulling default chat model (${DEFAULT_CHAT_MODEL}) --"
docker compose exec -T ollama ollama pull "$DEFAULT_CHAT_MODEL"

echo "-- fetching default image checkpoint (${SDXL_CKPT}, ~6.5GB, skipped if already present) --"
docker compose exec -T comfyui sh -c '
  set -eu
  filename="$1"
  url="$2"
  mkdir -p -- models/checkpoints
  if [ -f "models/checkpoints/$filename" ]; then
    echo "already present, skipping download"
  else
    curl --fail --location --show-error -o "models/checkpoints/$filename" -- "$url"
  fi
' -- "$SDXL_CKPT" "$SDXL_URL"

cat <<'EOF'

== ready ==
Open http://localhost:3000

That's chat + the "base" image model working out of the box. Two more image
models (Juggernaut XL, Flux.1 Dev) and video gen (Wan 2.2 14B) are wired up
but need their own (large, and in Flux's case non-commercially-licensed)
checkpoints fetched separately — see scripts/fetch-optional-model.sh and
api/models/README.md.
EOF
