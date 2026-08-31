"""Verified desktop Model Catalog integration.

The self-hosted model registry is intentionally kept in ``models_download``.
This module is the stricter desktop adapter: it reads one operator-configured
signed envelope, derives every acquisition action from the verified payload,
and persists only opaque acceptance records in the existing settings table.
There is no catalog discovery or network refresh here. A refresh is an
explicit re-read of the configured local cache; model downloads are the only
network operation and are started by an explicit user action.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

from api import db, job_runner, job_states, model_assets, models_download, settings_store
from api.config import COMFYUI_MODELS_DIR

try:
    from scripts.model_catalog import (
        CatalogError,
        VerifiedCatalog,
        material_acceptance_fingerprint,
        verify_catalog_envelope,
    )
except ModuleNotFoundError as exc:  # pragma: no cover - packaging failure is fail-closed at startup
    raise RuntimeError("the signed model catalog verifier is not installed") from exc


CATALOG_PATH_ENV = "JINX_MODEL_CATALOG_PATH"
CATALOG_PUBLIC_KEY_ENV = "JINX_MODEL_CATALOG_PUBLIC_KEY"
CATALOG_KEY_ID_ENV = "JINX_MODEL_CATALOG_KEY_ID"
CATALOG_CLIENT_VERSION_ENV = "JINX_API_VERSION"
CATALOG_ALLOW_DEVELOPMENT_ENV = "JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT"
CATALOG_MAX_AGE_DAYS_ENV = "JINX_MODEL_CATALOG_MAX_AGE_DAYS"
DEFAULT_CLIENT_VERSION = "0.1.0"
DEFAULT_MAX_AGE_DAYS = 365
MAX_CATALOG_BYTES = 16 * 1024 * 1024
DOWNLOAD_CHUNK_SIZE = 8 * 1024 * 1024
MAX_DOWNLOAD_REDIRECTS = 4
ACCEPTANCE_SETTING_PREFIX = "model_catalog.acceptance."

CATALOG_STATUSES = ("verified", "unavailable", "invalid", "stale")
ENTRY_STATUSES = ("downloadable", "terms-required", "import-only", "unavailable")
ENTRY_ACTIONS = ("download", "review-terms", "import-manually", "unavailable")


class ModelCatalogError(RuntimeError):
    """A safe, user-facing catalog or acquisition error."""


class ModelCatalogUnavailable(ModelCatalogError):
    """The catalog is not configured or cannot be verified."""


class ModelCatalogInvalid(ModelCatalogUnavailable):
    """The configured catalog failed schema, digest, or signature checks."""


class ModelCatalogStale(ModelCatalogUnavailable):
    """The catalog is signed but is outside this client compatibility window."""


class ModelCatalogAuthorizationError(ModelCatalogError):
    """The user has not completed the required acquisition gate."""


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _configured_path(name: str) -> Path | None:
    value = os.getenv(name, "").strip()
    return Path(value).expanduser() if value else None


def _client_version() -> str:
    return os.getenv(CATALOG_CLIENT_VERSION_ENV, DEFAULT_CLIENT_VERSION).strip() or DEFAULT_CLIENT_VERSION


def _max_age_days() -> int:
    raw = os.getenv(CATALOG_MAX_AGE_DAYS_ENV, str(DEFAULT_MAX_AGE_DAYS)).strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_AGE_DAYS
    return max(0, value)


def _read_json(path: Path) -> object:
    try:
        if not path.is_file():
            raise ModelCatalogUnavailable("signed model catalog cache is unavailable")
        if path.stat().st_size > MAX_CATALOG_BYTES:
            raise ModelCatalogUnavailable("signed model catalog cache is too large")
        return json.loads(path.read_text(encoding="utf-8"))
    except ModelCatalogError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelCatalogUnavailable("signed model catalog cache is invalid") from exc


def _check_freshness(payload: Mapping[str, object]) -> None:
    issued_at = payload.get("issued_at")
    if not isinstance(issued_at, str):
        raise ModelCatalogUnavailable("signed model catalog has no issue time")
    try:
        issued = dt.datetime.strptime(issued_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    except ValueError as exc:
        raise ModelCatalogStale("signed model catalog issue time is invalid") from exc
    max_age = _max_age_days()
    now = dt.datetime.now(dt.UTC)
    if max_age and now - issued > dt.timedelta(days=max_age):
        raise ModelCatalogStale("signed model catalog is stale")


def load_verified_catalog() -> VerifiedCatalog:
    """Read and verify the one explicitly configured local catalog cache."""

    catalog_path = _configured_path(CATALOG_PATH_ENV)
    public_key = _configured_path(CATALOG_PUBLIC_KEY_ENV)
    key_id = os.getenv(CATALOG_KEY_ID_ENV, "").strip()
    if catalog_path is None or public_key is None or not key_id:
        raise ModelCatalogUnavailable("signed model catalog is not configured")
    if not public_key.is_file():
        raise ModelCatalogUnavailable("signed model catalog trust key is unavailable")

    envelope = _read_json(catalog_path)
    try:
        verified = verify_catalog_envelope(
            envelope,
            public_key,
            expected_key_id=key_id,
            client_version=_client_version(),
            allow_development=_env_flag(CATALOG_ALLOW_DEVELOPMENT_ENV),
        )
    except CatalogError as exc:
        message = str(exc)
        if message.startswith("desktop client is older than"):
            raise ModelCatalogStale(message) from exc
        raise ModelCatalogInvalid(f"signed model catalog verification failed: {message}") from exc
    _check_freshness(verified.payload)
    return verified


def _acceptance_setting_key(key: str) -> str:
    if not key or len(key) > 64 or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789._:-" for char in key):
        raise ModelCatalogError("invalid catalog entry key")
    return f"{ACCEPTANCE_SETTING_PREFIX}{key}"


def _read_acceptance(key: str) -> dict[str, str] | None:
    raw = db.get_settings([_acceptance_setting_key(key)]).get(_acceptance_setting_key(key))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict):
        return None
    if not all(isinstance(value.get(field), str) and value[field] for field in ("fingerprint", "accepted_at")):
        return None
    return {"fingerprint": value["fingerprint"], "accepted_at": value["accepted_at"]}


def _acceptance_state(entry: Mapping[str, object]) -> tuple[str, dict[str, str] | None, bool]:
    fingerprint = material_acceptance_fingerprint(entry)
    record = _read_acceptance(entry["key"])
    accepted = bool(record and record.get("fingerprint") == fingerprint)
    return fingerprint, record, accepted


def _entry_decision(verified: VerifiedCatalog, entry: Mapping[str, object]) -> dict[str, object]:
    report = next(item for item in verified.report.entries if item.key == entry["key"])
    fingerprint, record, accepted = _acceptance_state(entry)
    status = report.status
    reasons = list(report.blocked_reasons)
    acquisition = entry["acquisition"]
    update = entry["update"]

    if status == "terms-required" and accepted:
        status = "downloadable"
    elif (
        status == "downloadable"
        and record is not None
        and not accepted
        and update["material_change_requires_acceptance"]
    ):
        # A source/license fingerprint changed while the stable key remained
        # the same. Do not silently promote the new terms to a download.
        status = "terms-required"

    action = {
        "downloadable": "download",
        "terms-required": "review-terms",
        "import-only": "import-manually",
        "unavailable": "unavailable",
    }[status]
    return {
        "key": entry["key"],
        "kind": entry["kind"],
        "label": entry["label"],
        "version": entry["version"],
        "capabilities": entry["capabilities"],
        "source": entry["source"],
        "files": entry["files"],
        "provider_identity": entry.get("provider_identity"),
        "license": entry["license"],
        "rights": entry["rights"],
        "attribution": entry["attribution"],
        "acquisition": acquisition,
        "hardware": entry["hardware"],
        "storage": entry["storage"],
        "update": update,
        "provenance": entry["provenance"],
        "status": status,
        "action": action,
        "downloadable": action == "download",
        "blocked_reasons": reasons,
        "acceptance": {
            "required": bool(acquisition["requires_user_acceptance"] or status == "terms-required"),
            "accepted": accepted,
            "accepted_at": record["accepted_at"] if accepted and record else None,
            "fingerprint": fingerprint,
        },
        "installed": _entry_installed(entry),
    }


def _file_path(root: Path, subfolder: object, filename: object) -> Path:
    if (
        not isinstance(subfolder, str)
        or not isinstance(filename, str)
        or not filename.strip()
        or "\x00" in subfolder
        or "\x00" in filename
    ):
        raise ModelCatalogError("catalog file path is invalid")
    normalized_subfolder = subfolder.replace("\\", "/")
    normalized_filename = filename.replace("\\", "/")
    if normalized_subfolder.startswith("/") or normalized_filename.startswith("/"):
        raise ModelCatalogError("catalog file path is unsafe")
    raw_relative = (
        f"{normalized_subfolder.rstrip('/')}/{normalized_filename}"
        if normalized_subfolder
        else normalized_filename
    )
    try:
        relative = model_assets._safe_relative(raw_relative)
        if model_assets._symlink_component(root):
            raise ModelCatalogError("catalog model directory contains a symlink")
        canonical_root = root.resolve(strict=False)
        raw_candidate = canonical_root.joinpath(*relative.parts)
        if model_assets._symlink_component(raw_candidate):
            raise ModelCatalogError("catalog file path contains a symlink")
        candidate = raw_candidate.resolve(strict=False)
        if not model_assets._within(candidate, canonical_root):
            raise ModelCatalogError("catalog file path escapes the model directory")
        return candidate
    except model_assets.ModelAssetError as exc:
        raise ModelCatalogError(f"catalog file path is invalid: {exc}") from exc
    except (OSError, ValueError) as exc:
        raise ModelCatalogError("catalog file path is invalid") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(DOWNLOAD_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_matches(path: Path, file_spec: Mapping[str, object]) -> bool:
    size = file_spec.get("size_bytes")
    expected_hash = file_spec.get("sha256")
    if not path.is_file() or not isinstance(size, int) or not isinstance(expected_hash, str):
        return False
    try:
        return path.stat().st_size == size and _sha256(path) == expected_hash
    except OSError:
        return False


def _entry_installed(entry: Mapping[str, object]) -> bool:
    if entry["kind"] == "chat":
        try:
            return models_download.is_chat_model_installed(entry["key"])
        except models_download.OllamaUnavailableError:
            return False
    files = entry["files"]
    if not isinstance(files, list) or not files:
        return False
    try:
        root = model_assets._canonical_folder(str(COMFYUI_MODELS_DIR), allow_missing=True)
    except model_assets.ModelAssetError as exc:
        raise ModelCatalogError(f"managed model storage is unavailable: {exc}") from exc
    try:
        return all(_file_matches(_file_path(root, spec["subfolder"], spec["filename"]), spec) for spec in files)
    except (KeyError, ModelCatalogError, OSError, TypeError):
        return False


def get_catalog_snapshot() -> dict[str, object]:
    """Return a privacy-safe catalog status and effective policy report."""

    try:
        verified = load_verified_catalog()
    except ModelCatalogStale as exc:
        return {
            "status": "stale",
            "catalog_id": None,
            "catalog_version": None,
            "verified_at": None,
            "entries": [],
            "error": str(exc),
        }
    except ModelCatalogInvalid as exc:
        return {
            "status": "invalid",
            "catalog_id": None,
            "catalog_version": None,
            "verified_at": None,
            "entries": [],
            "error": str(exc),
        }
    except ModelCatalogUnavailable as exc:
        message = str(exc)
        return {
            "status": "unavailable",
            "catalog_id": None,
            "catalog_version": None,
            "verified_at": None,
            "entries": [],
            "error": message,
        }

    entries = [_entry_decision(verified, entry) for entry in verified.payload["entries"]]
    return {
        "status": "verified",
        "catalog_id": verified.payload["catalog_id"],
        "catalog_version": verified.payload["catalog_version"],
        "verified_at": _utc_now(),
        "entries": entries,
        "error": None,
    }


def refresh_catalog() -> dict[str, object]:
    """Explicitly re-read the configured local cache; never fetch a URL."""

    return get_catalog_snapshot()


def accept_entry(key: str) -> dict[str, object]:
    """Persist explicit user acceptance for the current source/license terms."""

    verified = load_verified_catalog()
    entry = next((item for item in verified.payload["entries"] if item["key"] == key.strip()), None)
    if entry is None:
        raise ModelCatalogError("unknown catalog entry")
    decision = _entry_decision(verified, entry)
    if decision["status"] not in {"downloadable", "terms-required"}:
        raise ModelCatalogAuthorizationError("this catalog entry cannot be accepted for download")
    fingerprint = material_acceptance_fingerprint(entry)
    accepted_at = _utc_now()
    db.set_settings(
        {
            _acceptance_setting_key(key.strip()): json.dumps(
                {"fingerprint": fingerprint, "accepted_at": accepted_at},
                separators=(",", ":"),
            )
        }
    )
    return {"key": key.strip(), "accepted": True, "accepted_at": accepted_at, "fingerprint": fingerprint}


def _catalog_entry_for_download(key: str) -> tuple[VerifiedCatalog, Mapping[str, object]]:
    verified = load_verified_catalog()
    entry = next((item for item in verified.payload["entries"] if item["key"] == key.strip()), None)
    if entry is None:
        raise ModelCatalogError("unknown catalog entry")
    decision = _entry_decision(verified, entry)
    if decision["status"] != "downloadable":
        if decision["status"] == "terms-required":
            raise ModelCatalogAuthorizationError("review and accept the current model terms first")
        if decision["status"] == "import-only":
            raise ModelCatalogAuthorizationError("this model must be imported manually from its upstream source")
        raise ModelCatalogAuthorizationError("this model is unavailable for download")
    if entry["kind"] not in {"image", "video", "lora", "chat"}:
        raise ModelCatalogAuthorizationError("this model kind cannot be downloaded")
    return verified, entry


def _token_for_entry(entry: Mapping[str, object]) -> str | None:
    acquisition = entry["acquisition"]
    if acquisition["mode"] != "gated-user-authorized":
        return None
    source = entry["source"]
    provider = source["provider"] if isinstance(source, Mapping) else None
    if provider != "huggingface":
        raise ModelCatalogAuthorizationError("this gated source has no configured local credential adapter")
    # Self-hosted keeps its legacy SQLite credential. Desktop FastAPI may only
    # receive a per-process native injection; absent that injection, this is
    # intentionally empty and the download remains blocked.
    token = settings_store.get_download_hf_token()
    if not token:
        raise ModelCatalogAuthorizationError("add a Hugging Face token in Settings before downloading")
    return token


def _download_file(
    url: str,
    destination: Path,
    file_spec: Mapping[str, object],
    token: str | None,
    on_progress: Callable[[float, int], None],
    should_cancel: Callable[[], bool],
    should_pause: Callable[[], bool] = lambda: False,
) -> None:
    expected_size = file_spec["size_bytes"]
    expected_hash = file_spec["sha256"]
    if not isinstance(expected_size, int) or not isinstance(expected_hash, str):
        raise ModelCatalogError("catalog file metadata is incomplete")
    try:
        if model_assets._symlink_component(destination):
            raise ModelCatalogError("download destination path is unsafe")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if model_assets._symlink_component(destination):
            raise ModelCatalogError("download destination path is unsafe")
    except model_assets.ModelAssetError as exc:
        raise ModelCatalogError("download destination path could not be inspected") from exc
    if _file_matches(destination, file_spec) and not destination.is_symlink():
        on_progress(1.0, int(expected_size))
        return

    part = destination.with_name(destination.name + ".part")
    try:
        if model_assets._symlink_component(part):
            raise ModelCatalogError("download temporary path is unsafe")
    except model_assets.ModelAssetError as exc:
        raise ModelCatalogError("download temporary path could not be inspected") from exc
    if _file_matches(part, file_spec):
        part.replace(destination)
        on_progress(1.0, int(expected_size))
        return
    resume_from = part.stat().st_size if part.is_file() else 0
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if resume_from:
        headers["Range"] = f"bytes={resume_from}-"
    try:
        response = _get_download_response(url, headers)
        with response:
            response.raise_for_status()
            if resume_from and response.status_code != 206:
                resume_from = 0
            downloaded = resume_from
            mode = "ab" if resume_from else "wb"
            with part.open(mode) as handle:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
                    if should_cancel():
                        raise job_states.JobCancelledError("cancelled by user")
                    if should_pause():
                        raise job_states.JobPausedError("paused by user")
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > expected_size:
                        raise ModelCatalogError("download exceeded the catalog file size")
                    handle.write(chunk)
                    on_progress(downloaded / expected_size if expected_size else 1.0, downloaded)
        if should_cancel():
            raise job_states.JobCancelledError("cancelled by user")
        if should_pause():
            raise job_states.JobPausedError("paused by user")
        if not _file_matches(part, file_spec):
            try:
                part.unlink()
            except OSError:
                pass
            raise ModelCatalogError("download failed catalog hash or size verification")
        part.replace(destination)
    except requests.RequestException as exc:
        raise ModelCatalogError("model download failed at the declared source") from exc
    except OSError as exc:
        raise ModelCatalogError("model download filesystem operation failed") from exc


def _get_download_response(url: str, headers: Mapping[str, str]):
    """Follow only HTTPS redirects and never forward a token cross-host."""

    current = url
    original_host = urlparse(url).hostname
    request_headers = dict(headers)
    for _ in range(MAX_DOWNLOAD_REDIRECTS + 1):
        response = requests.get(
            current,
            headers=request_headers,
            stream=True,
            timeout=30,
            allow_redirects=False,
        )
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        location = response.headers.get("Location") if hasattr(response, "headers") else None
        close = getattr(response, "close", None)
        if callable(close):
            close()
        if not isinstance(location, str) or not location.strip():
            raise ModelCatalogError("model source returned an invalid redirect")
        redirected = urljoin(current, location)
        parsed = urlparse(redirected)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.port is not None
            or parsed.username
            or parsed.password
            or parsed.fragment
            or not parsed.path
        ):
            raise ModelCatalogError("model source redirect is not HTTPS")
        if parsed.hostname != original_host:
            request_headers.pop("Authorization", None)
        current = redirected
    raise ModelCatalogError("model source returned too many redirects")


def _run_catalog_download(
    job_id: str,
    entry: Mapping[str, object],
    user_id: str = "local",
) -> dict[str, object] | None:
    # Re-read and re-authorize at worker execution time. A catalog refresh or
    # source/license update while this job waited in the bounded queue cannot
    # turn an old authorization into a new download.
    _, current = _catalog_entry_for_download(entry["key"])
    if current["kind"] == "chat":
        return models_download.run_catalog_chat_pull(job_id, current, user_id)

    token = _token_for_entry(current)
    files = current["files"]
    if not isinstance(files, list) or not files:
        raise ModelCatalogError("this catalog entry has no downloadable files")
    owner = str(user_id or "").strip() or "local"
    try:
        root = model_assets._canonical_folder(str(COMFYUI_MODELS_DIR), allow_missing=True)
    except model_assets.ModelAssetError as exc:
        raise ModelCatalogError(f"managed model storage is unavailable: {exc}") from exc
    total_files = len(files)
    sizes = [file_spec.get("size_bytes") for file_spec in files if isinstance(file_spec, Mapping)]
    total_bytes = sum(size for size in sizes if isinstance(size, int) and size >= 0)
    exact_total = total_bytes if len(sizes) == len(files) and all(isinstance(size, int) and size >= 0 for size in sizes) else None
    db.update_job(job_id, bytes_total=exact_total)
    started_at = time.monotonic()
    bytes_before = 0
    for index, file_spec in enumerate(files):
        if db.job_cancel_requested(job_id):
            raise job_states.JobCancelledError("cancelled by user")
        if db.job_pause_requested(job_id):
            raise job_states.JobPausedError("paused by user")
        try:
            destination = _file_path(root, file_spec["subfolder"], file_spec["filename"])
            url = file_spec["url"]
        except (KeyError, ModelCatalogError, TypeError) as exc:
            raise ModelCatalogError("catalog file destination is invalid") from exc
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ModelCatalogError("catalog file source is not HTTPS")

        def on_progress(fraction: float, downloaded: int, index: int = index, bytes_before: int = bytes_before) -> None:
            bytes_done = bytes_before + downloaded
            elapsed = max(time.monotonic() - started_at, 0.001)
            speed = bytes_done / elapsed if bytes_done else None
            eta = ((exact_total - bytes_done) / speed) if exact_total is not None and speed else None
            db.update_job(
                job_id,
                progress=(index + fraction) / total_files,
                bytes_done=bytes_done,
                bytes_total=exact_total,
                speed_bps=speed,
                eta_seconds=max(0.0, eta) if eta is not None else None,
            )

        _download_file(
            url,
            destination,
            file_spec,
            token,
            on_progress,
            lambda: db.job_cancel_requested(job_id),
            lambda: db.job_pause_requested(job_id),
        )
        if destination.is_file():
            bytes_before += destination.stat().st_size
    source = current.get("source") if isinstance(current.get("source"), Mapping) else {}
    license_info = current.get("license") if isinstance(current.get("license"), Mapping) else {}
    try:
        model_assets.reconcile_managed_asset(
            current["kind"],
            current["key"],
            files,
            user_id=owner,
            root_path=str(root),
            label=current.get("label"),
            version=current.get("version"),
            source_url=source.get("url"),
            source_revision=source.get("revision"),
            license_identifier=license_info.get("identifier"),
            license_url=license_info.get("url"),
            attribution=current.get("attribution"),
            capabilities=current.get("capabilities"),
            hardware=current.get("hardware"),
            metadata_status="supported",
            lora_family=current.get("lora_family"),
            base_model_key=current.get("base_model_key"),
            trigger_words=current.get("trigger_words"),
            default_strength=current.get("default_strength"),
        )
    except model_assets.ModelAssetError as exc:
        raise ModelCatalogError(f"download completed but could not be recorded: {exc}") from exc
    return {"progress": 1.0}


def start_catalog_download(key: str, user_id: str = "local") -> str:
    verified, entry = _catalog_entry_for_download(key)
    if entry["kind"] == "chat":
        existing = models_download.active_chat_download_job(str(entry["key"]), user_id)
        if existing is not None:
            return str(existing["id"])
    # Credential checks happen before creating a durable job so the UI gets a
    # useful authorization error instead of a fake queued state.
    _token_for_entry(entry)
    files = entry.get("files")
    sizes = [item.get("size_bytes") for item in files if isinstance(item, Mapping)] if isinstance(files, list) else []
    total_bytes = sum(size for size in sizes if isinstance(size, int) and size >= 0)
    metadata = {
        "display_name": entry.get("label") or key.strip(),
        "source_label": (entry.get("source") or {}).get("url") if isinstance(entry.get("source"), Mapping) else "Signed model catalog",
        "license_label": (entry.get("license") or {}).get("identifier") if isinstance(entry.get("license"), Mapping) else None,
        "bytes_total": total_bytes if isinstance(files, list) and files and len(sizes) == len(files) and all(isinstance(size, int) and size >= 0 for size in sizes) else None,
    }
    owner = str(user_id or "").strip() or "local"
    job_id = db.create_job(
        owner,
        "model_catalog_download",
        f"catalog:{key.strip()}",
        resumable=True,
        **metadata,
    )
    job_runner.run_job(
        job_id,
        lambda: _run_catalog_download(job_id, entry, owner),
        label=f"catalog download ({key.strip()})",
    )
    _ = verified
    return job_id


def get_download_status(job_id: str, user_id: str = "local") -> dict | None:
    return db.get_job(job_id, str(user_id or "").strip() or "local")


def cancel_download(job_id: str, user_id: str = "local") -> bool | None:
    status = db.request_job_cancel(job_id, str(user_id or "").strip() or "local")
    if status is None:
        return None
    return status in job_states.ACTIVE_STATUSES or status == job_states.PAUSED


def resume_catalog_download_job(job: dict):
    """Submit an existing signed-catalog download after pause/restart/retry."""
    raw_model = str(job.get("model") or "")
    prefix, separator, key = raw_model.partition(":")
    if prefix != "catalog" or not separator or not key:
        return None
    owner = str(job.get("user_id") or "").strip() or "local"
    return job_runner.run_job(
        str(job["id"]),
        lambda: _run_catalog_download(str(job["id"]), {"key": key}, owner),
        label=f"catalog download ({key})",
    )
