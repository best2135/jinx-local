#!/usr/bin/env bash
# Generic downloader for optional (not auto-installed) checkpoints: Juggernaut
# XL, Flux.1 Dev, or Wan 2.2 14B video. These aren't fetched by install.sh
# because they're large (10-30GB+) and/or license-gated — see
# api/models/README.md for exact filenames/URLs/subfolders per model, and
# check the license before downloading (Flux.1 Dev is non-commercial).
#
# Usage: ./scripts/fetch-optional-model.sh <url> <models-subfolder> <filename>
# Example:
#   ./scripts/fetch-optional-model.sh \
#     https://huggingface.co/.../flux1-dev-fp8.safetensors \
#     diffusion_models flux1-dev-fp8.safetensors
set -euo pipefail

if [ "$#" -ne 3 ]; then
  echo "Usage: $0 <url> <models-subfolder> <filename>" >&2
  echo "See api/models/README.md for the exact URL/subfolder/filename each" >&2
  echo "optional model needs — filenames must match api/models/*.json exactly." >&2
  exit 1
fi

URL="$1"
SUBFOLDER="$2"
FILENAME="$3"

case "$SUBFOLDER" in
  checkpoints|diffusion_models|text_encoders|vae) ;;
  *) echo "Unsupported models subfolder: $SUBFOLDER" >&2; exit 1 ;;
esac
case "$FILENAME" in
  ""|*/*|*..*|*[!A-Za-z0-9._-]*)
    echo "Filename must be a simple model filename: $FILENAME" >&2
    exit 1
    ;;
esac

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

echo "-- downloading into models/${SUBFOLDER}/${FILENAME} --"
docker compose exec -T comfyui sh -c '
  set -eu
  subfolder="$1"
  filename="$2"
  url="$3"
  mkdir -p -- "models/$subfolder"
  curl --fail --location --show-error -o "models/$subfolder/$filename" -- "$url"
' -- "$SUBFOLDER" "$FILENAME" "$URL"
echo "done — restart the api container to pick up any registry changes: docker compose restart api"
