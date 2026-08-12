#!/usr/bin/env bash
# Deploy a tagged Jinx release to the Fedora GPU host running a self-hosted
# GitHub Actions runner. The runner must already be logged into GHCR (the
# workflow does this with its read-only GITHUB_TOKEN) and the host must keep
# its .env.docker outside the ephemeral Actions checkout.
set -Eeuo pipefail

VERSION="${1:-}"
if [[ ! "${VERSION}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "usage: $0 vMAJOR.MINOR.PATCH" >&2
  exit 2
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_DIR="${JINX_DEPLOY_DIR:-${HOME}/jinx-local}"
ENV_FILE="${JINX_ENV_FILE:-${DEPLOY_DIR}/.env.docker}"
BACKUP_DIR="${JINX_BACKUP_DIR:-${DEPLOY_DIR}/backups}"
REGISTRY="${JINX_IMAGE_REGISTRY:-ghcr.io/best2135/jinx-local}"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-jinx-local}"
export JINX_ENV_FILE="${ENV_FILE}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "Missing deployment environment file: ${ENV_FILE}" >&2
  echo "Create it from .env.docker.example and keep it outside the checkout." >&2
  exit 1
fi

if ! grep -Eq '^API_SHARED_SECRET=[^[:space:]]{32,}$' "${ENV_FILE}" || \
   grep -Eq '^API_SHARED_SECRET=replace-with-' "${ENV_FILE}"; then
  echo "${ENV_FILE} does not contain a real API_SHARED_SECRET." >&2
  exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required on the Fedora deployment runner." >&2
  exit 1
fi
if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required for the post-deploy web health check." >&2
  exit 1
fi

mkdir -p "${DEPLOY_DIR}" "${BACKUP_DIR}"
LAST_VERSION_FILE="${DEPLOY_DIR}/.jinx-last-version"

# Compose reads env_file entries from the base file before applying the
# release overlay. Link the protected host file into the ephemeral checkout
# for that parse, without copying its contents into the runner workspace.
COMPOSE_ENV_LINK="${REPO_DIR}/.env.docker"
CREATED_ENV_LINK=0
cleanup_env_link() {
  if [[ "${CREATED_ENV_LINK}" == "1" ]]; then
    rm -f -- "${COMPOSE_ENV_LINK}"
  fi
}
trap cleanup_env_link EXIT
if [[ "${ENV_FILE}" != "${COMPOSE_ENV_LINK}" ]]; then
  if [[ -e "${COMPOSE_ENV_LINK}" || -L "${COMPOSE_ENV_LINK}" ]]; then
    echo "Refusing to overwrite an existing ${COMPOSE_ENV_LINK}." >&2
    exit 1
  fi
  ln -s "${ENV_FILE}" "${COMPOSE_ENV_LINK}"
  CREATED_ENV_LINK=1
fi

PREVIOUS_VERSION=""
if [[ -f "${LAST_VERSION_FILE}" ]]; then
  PREVIOUS_VERSION="$(head -n 1 "${LAST_VERSION_FILE}" | tr -d '[:space:]')"
  if [[ ! "${PREVIOUS_VERSION}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    PREVIOUS_VERSION=""
  fi
fi

COMPOSE_ARGS=(
  --env-file "${ENV_FILE}"
  -f "${REPO_DIR}/compose.yaml"
  -f "${REPO_DIR}/compose.release.yaml"
)

compose() {
  docker compose "${COMPOSE_ARGS[@]}" "$@"
}

set_images() {
  local version="$1"
  export JINX_WEB_IMAGE="${REGISTRY}/web:${version}"
  export JINX_API_IMAGE="${REGISTRY}/api:${version}"
  export JINX_COMFYUI_IMAGE="${REGISTRY}/comfyui:${version}"
}

backup_data() {
  local volume="${COMPOSE_PROJECT_NAME}_jinx_api_data"
  local archive="jinx-api-data-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"

  if ! docker volume inspect "${volume}" >/dev/null 2>&1; then
    echo "No existing ${volume} volume; skipping first-deploy backup."
    return
  fi

  echo "Backing up ${volume} to ${BACKUP_DIR}/${archive}..."
  docker run --rm --pull=missing \
    -v "${volume}:/source:ro" \
    -v "${BACKUP_DIR}:/backup" \
    alpine:3.20 sh -c 'tar -czf "/backup/$1" -C /source .' -- "${archive}"
}

rollout() {
  local version="$1"
  set_images "${version}"

  echo "Pulling Jinx ${version} images..."
  compose pull web api comfyui || return 1

  echo "Starting the ${version} stack and waiting for healthchecks..."
  compose up -d --no-build --wait || return 1
  compose ps || return 1

  curl --fail --silent --show-error --max-time 15 http://127.0.0.1:3000/ >/dev/null || return 1
  compose exec -T api python -c \
    'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=5)' || return 1
}

set_images "${VERSION}"
compose config --quiet
backup_data

if rollout "${VERSION}"; then
  printf '%s\n' "${VERSION}" >"${LAST_VERSION_FILE}"
  echo "Jinx ${VERSION} is healthy."
  exit 0
fi

echo "Jinx ${VERSION} failed its health checks." >&2
if [[ -n "${PREVIOUS_VERSION}" ]]; then
  echo "Attempting rollback to ${PREVIOUS_VERSION}..." >&2
  if rollout "${PREVIOUS_VERSION}"; then
    printf '%s\n' "${PREVIOUS_VERSION}" >"${LAST_VERSION_FILE}"
    echo "Rollback to ${PREVIOUS_VERSION} succeeded." >&2
  else
    echo "Rollback to ${PREVIOUS_VERSION} also failed; inspect the host before retrying." >&2
  fi
else
  echo "No previous release recorded; leaving the failed deployment for inspection." >&2
fi
exit 1
