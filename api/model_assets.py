"""Explicit model-asset inventory and safe filesystem operations.

The Model Library is deliberately an inventory, not a second model runtime.
Users select one folder and Jinx records what it contains; importing does not
silently copy files or search a user's home directory.  Every file in the
inventory is represented by a relative path, byte size, and SHA-256 digest so
duplicate detection, removal guards, and a later move can be deterministic.

The module owns only model-asset metadata and filesystem boundaries.  Model
weights remain in ComfyUI/Ollama-owned locations and never enter SQLite or a
desktop installer.  Generated media continues to be owned by ``api.storage``.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from api import db, image_loras, image_models, job_runner, job_states, video_models
from api.config import COMFYUI_MODELS_DIR

MAX_PATH_LENGTH = 4096
MAX_SCAN_FILES = 10_000
HASH_CHUNK_BYTES = 8 * 1024 * 1024
MOVE_JOURNAL_NAME = "model-asset-move.json"
MOVE_HISTORY_DIR_NAME = "model-asset-move-history"
MOVEFILE_REPLACE_EXISTING = 0x00000001
MOVEFILE_WRITE_THROUGH = 0x00000008
MOVE_PHASES = frozenset(
    {
        "queued",
        "copying",
        "ready_to_switch",
        "switching",
        "switched",
        "completed",
        "canceled",
        "failed",
        "rolled_back",
    }
)
MOVE_TERMINAL_PHASES = frozenset({"completed", "canceled", "failed", "rolled_back"})
_MOVE_START_LOCK = threading.Lock()

FOLDER_ASSET_KINDS = frozenset({"image", "video", "lora"})
ASSET_KINDS = FOLDER_ASSET_KINDS | {"chat"}
OLLAMA_ROOT_PATH = "ollama://local"
MODEL_FILE_SUFFIXES = frozenset(
    {
        ".bin",
        ".ckpt",
        ".gguf",
        ".onnx",
        ".pt",
        ".pth",
        ".safetensors",
    }
)


class ModelAssetError(ValueError):
    """A user-actionable model inventory or filesystem failure."""


class ModelAssetConflict(ModelAssetError):
    """An operation would discard or race with state the user still needs."""

    def __init__(self, message: str, *, references: list[dict[str, str]] | None = None):
        super().__init__(message)
        self.references = references or []


def _canonical_folder(raw: object, *, allow_missing: bool = False) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ModelAssetError("choose a model folder")
    value = raw.strip()
    if len(value) > MAX_PATH_LENGTH or "\x00" in value:
        raise ModelAssetError("the model folder path is invalid")
    candidate = Path(value)
    if not candidate.is_absolute():
        raise ModelAssetError("the model folder path must be absolute")
    normalized = value.replace("\\", "/")
    if any(part in {".", ".."} for part in PurePosixPath(normalized).parts):
        raise ModelAssetError("path traversal is not allowed")
    try:
        # Inspect the user-supplied path before resolving it.  Resolving first
        # would erase the evidence that an intermediate component was a
        # symlink and could silently move the trust boundary elsewhere.
        if _symlink_component(candidate):
            raise ModelAssetError("the model folder path cannot contain symlinks")
        canonical = candidate.resolve(strict=False)
        if canonical.exists():
            if not canonical.is_dir():
                raise ModelAssetError("the selected model path must be a folder")
        elif not allow_missing:
            raise ModelAssetError("the selected model folder does not exist")
        elif not canonical.parent.exists() or not canonical.parent.is_dir():
            raise ModelAssetError("the selected model folder parent does not exist")
        return canonical
    except ModelAssetError:
        raise
    except OSError as exc:
        raise ModelAssetError("could not inspect the selected model folder") from exc


def _symlink_component(path: Path) -> bool:
    """Return whether a resolved path contains a symlink component."""

    try:
        if path.is_symlink():
            return True
        current = Path(path.anchor) if path.anchor else Path()
        parts = path.parts[1:] if path.anchor else path.parts
        for part in parts:
            current /= part
            if current.is_symlink():
                return True
    except OSError as exc:
        raise ModelAssetError("could not inspect the model folder") from exc
    return False


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _safe_relative(value: object) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise ModelAssetError("model asset file path is missing")
    raw = value.strip().replace("\\", "/")
    if "\x00" in raw or len(raw) > MAX_PATH_LENGTH:
        raise ModelAssetError("model asset file path is invalid")
    relative = PurePosixPath(raw)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ModelAssetError("model asset file path is unsafe")
    return relative


def _hash_file(path: Path) -> tuple[str, int]:
    if path.is_symlink() or not path.is_file():
        raise ModelAssetError("model asset contains a missing or symlinked file")
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(HASH_CHUNK_BYTES):
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        raise ModelAssetError(f"could not read model file {path.name}") from exc
    return digest.hexdigest(), size


def _scan_files(root: Path) -> tuple[list[dict[str, object]], list[str]]:
    """Scan only the selected folder, ignoring unsupported files."""

    records: list[dict[str, object]] = []
    skipped: list[str] = []
    try:
        walker = os.walk(root, followlinks=False)
        for current, directories, names in walker:
            current_path = Path(current)
            safe_directories: list[str] = []
            for name in sorted(directories):
                directory = current_path / name
                if directory.is_symlink():
                    skipped.append(str(directory.relative_to(root).as_posix()))
                    continue
                safe_directories.append(name)
            directories[:] = safe_directories
            for name in sorted(names):
                path = current_path / name
                relative = path.relative_to(root).as_posix()
                if path.is_symlink():
                    skipped.append(relative)
                    continue
                if path.suffix.casefold() not in MODEL_FILE_SUFFIXES:
                    continue
                if len(records) >= MAX_SCAN_FILES:
                    raise ModelAssetError(f"model folder contains more than {MAX_SCAN_FILES} supported files")
                digest, size = _hash_file(path)
                records.append(
                    {
                        "relative_path": relative,
                        "sha256": digest,
                        "size_bytes": size,
                    }
                )
    except ModelAssetError:
        raise
    except OSError as exc:
        raise ModelAssetError("could not scan the selected model folder") from exc
    return records, skipped


def _registry(kind: str) -> Mapping[str, Mapping[str, object]]:
    if kind == "image":
        return image_models.MODEL_CHOICES
    if kind == "video":
        return video_models.MODEL_CHOICES
    return {}


def _profile_matches(
    kind: str,
    root: Path,
    records: list[dict[str, object]],
) -> list[tuple[str, Mapping[str, object], list[dict[str, object]]]]:
    """Find complete known registry profiles without guessing partial models."""

    by_relative = {str(item["relative_path"]): item for item in records}
    by_name: dict[str, list[dict[str, object]]] = {}
    for item in records:
        by_name.setdefault(Path(str(item["relative_path"])).name.casefold(), []).append(item)
    matches: list[tuple[str, Mapping[str, object], list[dict[str, object]]]] = []
    for key, profile in _registry(kind).items():
        install = profile.get("install")
        files = install.get("files") if isinstance(install, Mapping) else None
        if not isinstance(files, list) or not files:
            continue
        selected: list[dict[str, object]] = []
        seen: set[str] = set()
        complete = True
        for spec in files:
            if not isinstance(spec, Mapping):
                complete = False
                break
            filename = spec.get("filename")
            subfolder = str(spec.get("subfolder") or "").strip().replace("\\", "/").strip("/")
            if not isinstance(filename, str) or not filename.strip():
                complete = False
                break
            expected = f"{subfolder}/{filename}" if subfolder else filename
            item = by_relative.get(expected)
            if item is None:
                candidates = [
                    candidate
                    for candidate in by_name.get(filename.casefold(), [])
                    if str(candidate["relative_path"]) not in seen
                ]
                if len(candidates) != 1:
                    complete = False
                    break
                item = candidates[0]
            relative = str(item["relative_path"])
            if relative in seen:
                complete = False
                break
            seen.add(relative)
            selected.append(item)
        if complete:
            matches.append((key, profile, selected))
    # Prefer the most specific complete profile first so a shared file cannot
    # make a multi-file model look like a duplicate single-file import.
    return sorted(matches, key=lambda item: (-len(item[2]), item[0].casefold()))


def _record_hashes(records: list[dict[str, object]]) -> frozenset[str]:
    return frozenset(str(item.get("sha256") or "").casefold() for item in records)


def _existing_duplicate(records: list[dict[str, object]], user_id: str) -> dict | None:
    hashes = _record_hashes(records)
    if not hashes or "" in hashes:
        return None
    for existing in db.list_model_assets(user_id):
        existing_hashes = _record_hashes(
            [item for item in existing.get("files", []) if isinstance(item, dict)]
        )
        if existing_hashes and existing_hashes == hashes:
            return existing
    return None


def _asset_id(kind: str, key: str, root: Path, records: list[dict[str, object]]) -> str:
    material = json.dumps(
        [kind, key, str(root), sorted(_record_hashes(records))],
        separators=(",", ":"),
    ).encode("utf-8")
    return f"asset_{hashlib.sha256(material).hexdigest()[:24]}"


def _profile_asset(
    kind: str,
    key: str,
    profile: Mapping[str, object],
    root: Path,
    records: list[dict[str, object]],
) -> dict[str, object]:
    install = profile.get("install") if isinstance(profile.get("install"), Mapping) else {}
    return {
        "id": _asset_id(kind, key, root, records),
        "user_id": "local",
        "kind": kind,
        "key": key,
        "label": str(profile.get("label") or key),
        "version": None,
        "source_url": install.get("source_url"),
        "source_revision": None,
        "license_identifier": install.get("license"),
        "license_url": install.get("license_url"),
        "attribution": install.get("license_note"),
        "ownership": "managed" if _is_managed_root(root) else "connected",
        "root_path": str(root),
        "files": records,
        "content_identity": {},
        "capabilities": list(profile.get("capabilities") or []),
        "hardware": {
            key: profile[key]
            for key in ("min_vram_gb", "recommended_vram_gb", "gpu_vendor", "architectures")
            if key in profile
        },
        "metadata_status": "supported",
        "lora_family": profile.get("lora_family"),
        "base_model_key": None,
        "trigger_words": [],
        "default_strength": None,
    }


def _imported_asset(
    kind: str,
    root: Path,
    record: dict[str, object],
) -> dict[str, object]:
    relative = str(record["relative_path"])
    file_name = Path(relative).name
    digest = str(record["sha256"])
    family = image_loras._inferred_family(relative) if kind == "lora" else None
    key = f"imported:{kind}:{digest[:16]}"
    return {
        "id": _asset_id(kind, key, root, [record]),
        "user_id": "local",
        "kind": kind,
        "key": key,
        "label": re.sub(r"[_-]+", " ", Path(file_name).stem).strip()[:120] or "Imported model",
        "version": None,
        "source_url": None,
        "source_revision": None,
        "license_identifier": None,
        "license_url": None,
        "attribution": None,
        "ownership": "managed" if _is_managed_root(root) else "connected",
        "root_path": str(root),
        "files": [record],
        "content_identity": {},
        "capabilities": [],
        "hardware": {},
        "metadata_status": "imported",
        "lora_family": family,
        "base_model_key": None,
        "trigger_words": [],
        "default_strength": 1.0 if kind == "lora" else None,
    }


def _is_managed_root(root: Path) -> bool:
    try:
        managed = Path(COMFYUI_MODELS_DIR).expanduser().resolve(strict=False)
        return root == managed
    except OSError:
        return False


def _manifest_relative_path(file: Mapping[str, object]) -> PurePosixPath:
    """Normalize a catalog/registry file spec to one safe relative path."""

    relative = file.get("relative_path")
    if relative is None:
        filename = file.get("filename")
        subfolder = file.get("subfolder") or ""
        if not isinstance(filename, str) or not isinstance(subfolder, str):
            raise ModelAssetError("model asset file path is invalid")
        relative = f"{subfolder.rstrip('/\\')}/{filename}" if subfolder else filename
    return _safe_relative(relative)


def _optional_metadata_string(value: object) -> str | None:
    if value is None:
        return None
    clean = str(value).strip()
    return clean or None


def reconcile_managed_asset(
    kind: object,
    key: object,
    files: object,
    *,
    user_id: str = "local",
    root_path: object = None,
    label: object = None,
    version: object = None,
    source_url: object = None,
    source_revision: object = None,
    license_identifier: object = None,
    license_url: object = None,
    attribution: object = None,
    capabilities: object = None,
    hardware: object = None,
    metadata_status: object = "supported",
    lora_family: object = None,
    base_model_key: object = None,
    trigger_words: object = None,
    default_strength: object = None,
) -> dict:
    """Verify and upsert a completed Jinx-managed model download.

    Download workers call this only after atomically promoting every file.
    The worker may supply catalog-declared hashes and sizes, but this function
    always hashes the bytes itself before recording them.  The owner/kind/key/
    root identity is reconciled on retries so a changed manifest cannot create
    a second row or strand removal guards on an old id.
    """

    owner = str(user_id or "").strip() or "local"
    normalized_kind = str(kind or "").strip().casefold()
    if normalized_kind not in FOLDER_ASSET_KINDS:
        raise ModelAssetError("managed model downloads support image, video, and LoRA assets")
    normalized_key = str(key or "").strip()
    if not normalized_key:
        raise ModelAssetError("managed model download has no model key")
    if not isinstance(files, list) or not files:
        raise ModelAssetError("managed model download has no file manifest")
    if len(files) > MAX_SCAN_FILES:
        raise ModelAssetError(f"model download contains more than {MAX_SCAN_FILES} files")

    requested_root = COMFYUI_MODELS_DIR if root_path is None else root_path
    root = _canonical_folder(str(requested_root))
    managed_root = _canonical_folder(str(COMFYUI_MODELS_DIR), allow_missing=True)
    if root != managed_root:
        raise ModelAssetError("managed model downloads must stay in Jinx model storage")

    records: list[dict[str, object]] = []
    seen_paths: set[str] = set()
    for raw_file in files:
        if not isinstance(raw_file, Mapping):
            raise ModelAssetError("managed model download has an invalid file manifest")
        relative = _manifest_relative_path(raw_file)
        relative_string = relative.as_posix()
        if relative_string in seen_paths:
            raise ModelAssetError("managed model download contains duplicate file paths")
        seen_paths.add(relative_string)
        candidate = root.joinpath(*relative.parts)
        if _symlink_component(candidate):
            raise ModelAssetError("managed model download contains a symlinked file path")
        path = candidate.resolve(strict=False)
        if not _within(path, root):
            raise ModelAssetError("managed model download file escapes model storage")
        digest, size = _hash_file(path)

        expected_hash = raw_file.get("sha256")
        if expected_hash is not None:
            if (
                not isinstance(expected_hash, str)
                or len(expected_hash) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in expected_hash)
                or digest.casefold() != expected_hash.casefold()
            ):
                raise ModelAssetError(f"managed model download failed hash verification: {relative_string}")
        expected_size = raw_file.get("size_bytes")
        if expected_size is not None and (
            isinstance(expected_size, bool)
            or not isinstance(expected_size, int)
            or expected_size < 0
            or size != expected_size
        ):
            raise ModelAssetError(f"managed model download failed size verification: {relative_string}")
        records.append(
            {
                "relative_path": relative_string,
                "sha256": digest,
                "size_bytes": size,
            }
        )

    root_string = str(root)
    existing = db.find_model_asset_by_identity(normalized_kind, normalized_key, root_string, owner)
    clean_label = _optional_metadata_string(label) or (
        str(existing.get("label") or normalized_key) if existing else normalized_key
    )
    clean_version = (
        _optional_metadata_string(version)
        if version is not None
        else _optional_metadata_string(existing.get("version")) if existing else None
    )
    clean_source_url = (
        _optional_metadata_string(source_url)
        if source_url is not None
        else _optional_metadata_string(existing.get("source_url")) if existing else None
    )
    clean_source_revision = (
        _optional_metadata_string(source_revision)
        if source_revision is not None
        else _optional_metadata_string(existing.get("source_revision")) if existing else None
    )
    clean_license_identifier = (
        _optional_metadata_string(license_identifier)
        if license_identifier is not None
        else _optional_metadata_string(existing.get("license_identifier")) if existing else None
    )
    clean_license_url = (
        _optional_metadata_string(license_url)
        if license_url is not None
        else _optional_metadata_string(existing.get("license_url")) if existing else None
    )
    clean_attribution = (
        _optional_metadata_string(attribution)
        if attribution is not None
        else _optional_metadata_string(existing.get("attribution")) if existing else None
    )
    if capabilities is None and existing:
        clean_capabilities = [value for value in existing.get("capabilities", []) if isinstance(value, str)]
    elif capabilities is None:
        clean_capabilities = []
    elif not isinstance(capabilities, list) or any(not isinstance(value, str) for value in capabilities):
        raise ModelAssetError("managed model capabilities metadata is invalid")
    else:
        clean_capabilities = [value.strip() for value in capabilities if value.strip()]
    if hardware is None and existing:
        clean_hardware = dict(existing.get("hardware", {}))
    elif hardware is None:
        clean_hardware = {}
    elif not isinstance(hardware, Mapping):
        raise ModelAssetError("managed model hardware metadata is invalid")
    else:
        clean_hardware = dict(hardware)
    clean_status = str(metadata_status or "supported").strip().casefold()
    if clean_status not in {"supported", "imported", "unavailable", "missing"}:
        raise ModelAssetError("managed model metadata status is invalid")

    if normalized_kind == "lora":
        if trigger_words is None and existing:
            clean_triggers = [value for value in existing.get("trigger_words", []) if isinstance(value, str)]
        elif trigger_words is None:
            clean_triggers = []
        elif isinstance(trigger_words, list) and all(isinstance(value, str) for value in trigger_words):
            clean_triggers = [value.strip() for value in trigger_words if value.strip()]
        else:
            raise ModelAssetError("LoRA trigger words metadata is invalid")
        if default_strength is None and existing:
            clean_strength = existing.get("default_strength")
            if clean_strength is None:
                clean_strength = 1.0
        elif default_strength is None:
            clean_strength = 1.0
        else:
            if isinstance(default_strength, bool):
                raise ModelAssetError("LoRA default strength metadata is invalid")
            try:
                clean_strength = float(default_strength)
            except (TypeError, ValueError) as exc:
                raise ModelAssetError("LoRA default strength metadata is invalid") from exc
        if (
            clean_strength is None
            or not math.isfinite(float(clean_strength))
            or not -2.0 <= float(clean_strength) <= 2.0
        ):
            raise ModelAssetError("LoRA default strength metadata is invalid")
        clean_strength = float(clean_strength)
        clean_family = _optional_metadata_string(lora_family)
        if not clean_family and existing:
            clean_family = _optional_metadata_string(existing.get("lora_family"))
        if not clean_family:
            clean_family = image_loras._inferred_family(str(records[0]["relative_path"]))
        clean_base_model = _optional_metadata_string(base_model_key)
        if clean_base_model is None and existing:
            clean_base_model = _optional_metadata_string(existing.get("base_model_key"))
    else:
        clean_triggers = []
        clean_strength = None
        clean_family = None
        clean_base_model = None

    asset = {
        "id": _asset_id(normalized_kind, normalized_key, root, records),
        "user_id": owner,
        "kind": normalized_kind,
        "key": normalized_key,
        "label": clean_label,
        "version": clean_version,
        "source_url": clean_source_url,
        "source_revision": clean_source_revision,
        "license_identifier": clean_license_identifier,
        "license_url": clean_license_url,
        "attribution": clean_attribution,
        "ownership": "managed",
        "root_path": root_string,
        "files": records,
        "content_identity": {},
        "capabilities": clean_capabilities,
        "hardware": clean_hardware,
        "metadata_status": clean_status,
        "lora_family": clean_family,
        "base_model_key": clean_base_model,
        "trigger_words": clean_triggers,
        "default_strength": clean_strength,
    }
    reconciled = db.upsert_model_asset(asset)
    if not reconciled:
        raise ModelAssetError("managed model asset could not be recorded")

    if normalized_kind == "lora":
        lora_records = []
        for record in records:
            relative = str(record["relative_path"])
            if relative.casefold().startswith("loras/"):
                relative = relative[6:]
            lora_records.append(
                {
                    "id": image_loras._logical_id(relative),
                    "file_name": relative,
                    "label": clean_label,
                    "family": clean_family or "unconfigured",
                    "trigger_words": clean_triggers,
                    "default_strength": clean_strength,
                }
            )
        db.sync_image_lora_files(lora_records)
    return _asset_health(reconciled)


_OLLAMA_DIGEST_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _ollama_identity(value: object) -> dict[str, object]:
    """Validate the provider identity stored for an Ollama model.

    The digest is supplied by Ollama's supported API; it is not a Jinx hash of
    the provider's private blob store.  Keep only bounded, display-safe model
    metadata so a verbose ``/api/show`` response cannot become an unbounded
    SQLite payload or a user-content archive.
    """

    if not isinstance(value, Mapping):
        raise ModelAssetError("Ollama model identity is missing")
    provider = value.get("provider")
    model = value.get("model")
    digest = value.get("digest")
    size_bytes = value.get("size_bytes")
    if provider != "ollama":
        raise ModelAssetError("model identity belongs to an unsupported provider")
    if (
        not isinstance(model, str)
        or not model.strip()
        or len(model) > 512
        or any(ord(char) < 0x20 for char in model)
    ):
        raise ModelAssetError("Ollama model identity has an invalid model name")
    if not isinstance(digest, str) or _OLLAMA_DIGEST_RE.fullmatch(digest) is None:
        raise ModelAssetError("Ollama did not report an exact model digest")
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
        raise ModelAssetError("Ollama did not report an exact model size")

    modified_at = value.get("modified_at")
    if modified_at is not None and (
        not isinstance(modified_at, str)
        or len(modified_at) > 128
        or any(ord(char) < 0x20 for char in modified_at)
    ):
        raise ModelAssetError("Ollama model metadata has an invalid modified time")
    details = value.get("details", {})
    if not isinstance(details, Mapping):
        raise ModelAssetError("Ollama model details are invalid")
    safe_details: dict[str, str] = {}
    for key, detail in details.items():
        if not isinstance(key, str) or len(key) > 64 or not isinstance(detail, str | int | float | bool):
            raise ModelAssetError("Ollama model details are invalid")
        text = str(detail)
        if len(text) > 256 or any(ord(char) < 0x20 for char in text):
            raise ModelAssetError("Ollama model details are invalid")
        safe_details[key] = text
    capabilities = value.get("capabilities", [])
    if not isinstance(capabilities, list) or any(
        not isinstance(item, str) or not item.strip() or len(item) > 64 or any(ord(char) < 0x20 for char in item)
        for item in capabilities
    ):
        raise ModelAssetError("Ollama model capabilities are invalid")
    metadata_fingerprint = value.get("metadata_sha256")
    if metadata_fingerprint is not None and (
        not isinstance(metadata_fingerprint, str)
        or _OLLAMA_DIGEST_RE.fullmatch(metadata_fingerprint) is None
    ):
        raise ModelAssetError("Ollama model metadata fingerprint is invalid")
    identity = {
        "provider": "ollama",
        "model": model.strip(),
        "digest": digest.casefold(),
        "size_bytes": size_bytes,
        "modified_at": modified_at,
        "details": {key: safe_details[key] for key in sorted(safe_details)},
        "capabilities": sorted(set(item.strip() for item in capabilities)),
    }
    if metadata_fingerprint is not None:
        identity["metadata_sha256"] = metadata_fingerprint.casefold()
    return identity


def _ollama_asset_id(user_id: str, key: str) -> str:
    material = json.dumps(
        [user_id, "chat", key, OLLAMA_ROOT_PATH],
        separators=(",", ":"),
    ).encode("utf-8")
    return f"asset_{hashlib.sha256(material).hexdigest()[:24]}"


def reconcile_ollama_asset(
    key: object,
    content_identity: object,
    *,
    user_id: str = "local",
    label: object = None,
    version: object = None,
    source_url: object = None,
    source_revision: object = None,
    license_identifier: object = None,
    license_url: object = None,
    attribution: object = None,
    capabilities: object = None,
    hardware: object = None,
    metadata_status: object = "supported",
) -> dict:
    """Upsert one Ollama model as a provider-owned managed asset.

    Ollama's model files are shared content-addressed blobs.  Consequently
    this record deliberately has no filesystem manifest and cannot be moved by
    the Model Library move operation.  The exact API digest and bounded model
    metadata are retained in ``content_identity`` for later health checks and
    safe deletion guards.
    """

    owner = str(user_id or "").strip() or "local"
    normalized_key = str(key or "").strip()
    if (
        not normalized_key
        or len(normalized_key) > 512
        or any(ord(char) < 0x20 for char in normalized_key)
    ):
        raise ModelAssetError("Ollama model key is invalid")
    identity = _ollama_identity(content_identity)
    existing = db.find_model_asset_by_identity("chat", normalized_key, OLLAMA_ROOT_PATH, owner)
    clean_status = str(metadata_status or "supported").strip().casefold()
    if clean_status not in {"supported", "imported", "unavailable", "missing"}:
        raise ModelAssetError("managed model metadata status is invalid")

    def preserved(field: str, supplied: object) -> object:
        if supplied is not None:
            return supplied
        return existing.get(field) if existing else None

    if capabilities is None:
        clean_capabilities = [
            value for value in (existing.get("capabilities", []) if existing else identity["capabilities"])
            if isinstance(value, str)
        ]
    elif not isinstance(capabilities, list) or any(not isinstance(value, str) for value in capabilities):
        raise ModelAssetError("managed model capabilities metadata is invalid")
    else:
        clean_capabilities = [value.strip() for value in capabilities if value.strip()]
    if hardware is None:
        clean_hardware = dict(existing.get("hardware", {})) if existing else {}
    elif not isinstance(hardware, Mapping):
        raise ModelAssetError("managed model hardware metadata is invalid")
    else:
        clean_hardware = dict(hardware)

    asset = {
        "id": existing.get("id") if existing else _ollama_asset_id(owner, normalized_key),
        "user_id": owner,
        "kind": "chat",
        "key": normalized_key,
        "label": _optional_metadata_string(label) or (str(existing.get("label")) if existing else normalized_key),
        "version": preserved("version", version),
        "source_url": preserved("source_url", source_url),
        "source_revision": preserved("source_revision", source_revision),
        "license_identifier": preserved("license_identifier", license_identifier),
        "license_url": preserved("license_url", license_url),
        "attribution": preserved("attribution", attribution),
        "ownership": "managed",
        "root_path": OLLAMA_ROOT_PATH,
        "files": [],
        "content_identity": identity,
        "capabilities": clean_capabilities,
        "hardware": clean_hardware,
        "metadata_status": clean_status,
        "lora_family": None,
        "base_model_key": None,
        "trigger_words": [],
        "default_strength": None,
    }
    reconciled = db.upsert_model_asset(asset)
    if not reconciled:
        raise ModelAssetError("Ollama model asset could not be recorded")
    return _asset_health(reconciled)


def _asset_file_path(asset: Mapping[str, object], file: Mapping[str, object]) -> Path:
    root = _canonical_folder(asset.get("root_path"))
    relative = _safe_relative(file.get("relative_path"))
    candidate = root / Path(*relative.parts)
    if _symlink_component(candidate):
        raise ModelAssetError("model asset file path escapes its connected folder")
    path = candidate.resolve(strict=False)
    if not _within(path, root):
        raise ModelAssetError("model asset file path escapes its connected folder")
    return path


def _asset_health(asset: dict) -> dict:
    if asset.get("kind") == "chat":
        return _ollama_asset_health(asset)
    files = [item for item in asset.get("files", []) if isinstance(item, dict)]
    missing: list[str] = []
    mismatched: list[str] = []
    verified_bytes = 0
    for file in files:
        relative = str(file.get("relative_path") or "")
        try:
            path = _asset_file_path(asset, file)
            if not path.is_file() or path.is_symlink():
                missing.append(relative)
                continue
            digest, size = _hash_file(path)
            if digest.casefold() != str(file.get("sha256") or "").casefold() or size != file.get("size_bytes"):
                mismatched.append(relative)
                continue
            verified_bytes += size
        except ModelAssetError:
            missing.append(relative)
    asset["verified"] = bool(files) and not missing and not mismatched
    asset["missing_files"] = missing
    asset["mismatched_files"] = mismatched
    asset["size_bytes"] = sum(
        int(item.get("size_bytes"))
        for item in files
        if isinstance(item.get("size_bytes"), int) and item.get("size_bytes") >= 0
    )
    asset["verified_bytes"] = verified_bytes
    return asset


def _ollama_asset_health(asset: dict) -> dict:
    """Refresh a chat asset from Ollama without touching its blob store."""

    identity = asset.get("content_identity")
    asset["missing_files"] = []
    asset["mismatched_files"] = []
    try:
        expected = _ollama_identity(identity)
    except ModelAssetError:
        expected = None
    if expected is None:
        asset["verified"] = False
        asset["missing_files"] = [f"ollama:{asset.get('key') or 'model'}"]
        asset["size_bytes"] = 0
        asset["verified_bytes"] = 0
        return asset

    try:
        from api import models_download

        current = _ollama_identity(models_download.get_chat_model_metadata(str(asset.get("key") or "")))
    except Exception:
        # A missing/unreachable Ollama registry is a health failure, not proof
        # that an asset's provider identity still exists.
        asset["verified"] = False
        asset["missing_files"] = [f"ollama:{asset.get('key') or expected['model']}"]
        asset["size_bytes"] = expected["size_bytes"]
        asset["verified_bytes"] = 0
        return asset
    if current["digest"] != expected["digest"] or current["model"] != expected["model"]:
        asset["verified"] = False
        asset["mismatched_files"] = [f"ollama:{expected['model']}"]
        asset["size_bytes"] = expected["size_bytes"]
        asset["verified_bytes"] = 0
        return asset
    asset["verified"] = True
    asset["size_bytes"] = expected["size_bytes"]
    asset["verified_bytes"] = expected["size_bytes"]
    return asset


def list_assets(user_id: str = "local", kind: str | None = None) -> list[dict]:
    owner = user_id.strip() or "local"
    if kind is not None and kind not in ASSET_KINDS:
        raise ModelAssetError("unknown model asset kind")
    assets = db.list_model_assets(owner)
    if kind:
        assets = [asset for asset in assets if asset.get("kind") == kind]
    return [_asset_health(asset) for asset in assets]


def import_folder(path: object, kind: str, user_id: str = "local") -> dict:
    owner = user_id.strip() or "local"
    normalized_kind = str(kind or "").strip().casefold()
    if normalized_kind not in FOLDER_ASSET_KINDS:
        raise ModelAssetError("model asset imports support image, video, and LoRA folders")
    root = _canonical_folder(path)
    records, skipped = _scan_files(root)
    if not records:
        raise ModelAssetError("the selected folder contains no supported model files")

    assets: list[dict] = []
    duplicates: list[dict] = []
    used: set[str] = set()
    if normalized_kind in {"image", "video"}:
        for key, profile, selected in _profile_matches(normalized_kind, root, records):
            if any(str(item["relative_path"]) in used for item in selected):
                continue
            duplicate = _existing_duplicate(selected, owner)
            if duplicate:
                duplicates.append({"asset": duplicate, "reason": "matching SHA-256 file set"})
            else:
                asset = _profile_asset(normalized_kind, key, profile, root, selected)
                try:
                    created = db.create_model_asset({**asset, "user_id": owner})
                except Exception as exc:
                    if "UNIQUE" not in str(exc).upper():
                        raise
                    created = db.get_model_asset(asset["id"], owner) or asset
                created = _asset_health(created)
                assets.append(created)
            used.update(str(item["relative_path"]) for item in selected)

    for record in records:
        relative = str(record["relative_path"])
        if relative in used:
            continue
        duplicate = _existing_duplicate([record], owner)
        if duplicate:
            duplicates.append({"asset": duplicate, "reason": "matching SHA-256 file"})
            continue
        asset = _imported_asset(normalized_kind, root, record)
        try:
            created = db.create_model_asset({**asset, "user_id": owner})
        except Exception as exc:
            if "UNIQUE" not in str(exc).upper():
                raise
            created = db.get_model_asset(asset["id"], owner) or asset
        created = _asset_health(created)
        assets.append(created)
        if normalized_kind == "lora":
            # Keep the established LoRA metadata editor in sync even when a
            # folder was selected explicitly.  External files remain
            # ``installed=False`` to avoid pretending ComfyUI can load a
            # path outside its configured models directory.
            lora_relative = relative
            if lora_relative.casefold().startswith("loras/"):
                lora_relative = lora_relative[6:]
            db.sync_image_lora_files(
                [
                    {
                        "id": image_loras._logical_id(lora_relative),
                        "file_name": lora_relative,
                        "label": created["label"],
                        "family": created.get("lora_family") or "unconfigured",
                    }
                ]
            )

    return {
        "root_path": str(root),
        "kind": normalized_kind,
        "files_scanned": len(records),
        "skipped_paths": skipped,
        "assets": assets,
        "duplicates": duplicates,
    }


def removal_preview(asset_id: str, user_id: str = "local") -> dict:
    owner = user_id.strip() or "local"
    asset = db.get_model_asset(asset_id, owner)
    if asset is None:
        raise ModelAssetError("unknown model asset")
    asset = _asset_health(asset)
    references = db.model_asset_references(asset, owner)
    blocking_references = db.blocking_model_asset_references(asset, owner)
    connected = asset.get("ownership") == "connected"
    is_ollama = asset.get("kind") == "chat"
    return {
        "asset": asset,
        "references": references,
        "can_remove": not blocking_references,
        "can_delete_files": (
            asset.get("ownership") == "managed"
            and not blocking_references
            and (not is_ollama or bool(asset.get("verified")))
        ),
        "file_removal_note": (
            "Ollama owns this model's shared content-addressed storage. Jinx will use Ollama's supported delete API; it will never unlink shared blobs."
            if is_ollama
            else
            "This connected folder belongs to you; removing it from Jinx only forgets the inventory."
            if connected
            else "Only the exact verified files listed here may be removed."
        ),
    }


def remove_asset(
    asset_id: str,
    user_id: str = "local",
    *,
    confirm: bool = False,
    delete_files: bool = False,
) -> dict:
    owner = user_id.strip() or "local"
    asset = db.get_model_asset(asset_id, owner)
    if asset is None:
        raise ModelAssetError("unknown model asset")
    references = db.blocking_model_asset_references(asset, owner)
    if references:
        raise ModelAssetConflict(
            "model asset is still referenced; switch defaults and finish active work first",
            references=references,
        )
    if not confirm:
        raise ModelAssetError("explicit confirmation is required before removing a model asset")
    if delete_files and asset.get("ownership") != "managed":
        raise ModelAssetError("connected model files are not owned by Jinx and cannot be deleted")
    if asset.get("kind") == "chat":
        if delete_files:
            if not asset.get("verified"):
                raise ModelAssetConflict("Ollama model identity could not be verified; refusing to delete it")
            identity = _ollama_identity(asset.get("content_identity"))
            try:
                from api import models_download

                models_download.delete_chat_model(
                    str(identity["model"]),
                    expected_digest=str(identity["digest"]),
                )
            except ModelAssetError:
                raise
            except Exception as exc:
                raise ModelAssetError(f"could not remove the Ollama model: {exc}") from exc
        if not db.delete_model_asset(asset_id, owner):
            raise ModelAssetError("model asset was removed by another operation")
        return {"ok": True, "asset_id": asset_id, "files_deleted": bool(delete_files)}
    if delete_files:
        root = _canonical_folder(asset.get("root_path"))
        if not _is_managed_root(root):
            raise ModelAssetError("only files in Jinx-managed model storage may be deleted")
        for file in asset.get("files", []):
            if not isinstance(file, Mapping):
                continue
            path = _asset_file_path(asset, file)
            if not path.exists():
                continue
            digest, size = _hash_file(path)
            if digest.casefold() != str(file.get("sha256") or "").casefold() or size != file.get("size_bytes"):
                raise ModelAssetConflict(f"model file changed since import: {file.get('relative_path')}")
        for file in asset.get("files", []):
            if isinstance(file, Mapping):
                path = _asset_file_path(asset, file)
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    raise ModelAssetError(f"could not remove model file {path.name}") from exc
    if not db.delete_model_asset(asset_id, owner):
        raise ModelAssetError("model asset was removed by another operation")
    return {"ok": True, "asset_id": asset_id, "files_deleted": bool(delete_files)}


def _journal_path() -> Path:
    return Path(db._DB_FILE).resolve(strict=False).parent / MOVE_JOURNAL_NAME


def _history_dir() -> Path:
    return Path(db._DB_FILE).resolve(strict=False).parent / MOVE_HISTORY_DIR_NAME


def _read_journal() -> dict | None:
    path = _journal_path()
    try:
        if not path.is_file() or path.is_symlink():
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            return None
        # Version 1 briefly used the singular spelling. Normalize it in
        # memory so an old successful move cannot strand future starts.
        if value.get("phase") == "complete":
            value["phase"] = "completed"
        return value
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelAssetError("the model move journal is invalid; inspect it before retrying") from exc


def _write_journal(value: dict) -> None:
    """Durably publish a recovery journal without replacing a valid record early."""

    path = _journal_path()
    parent = path.parent
    parent_was_present = parent.exists()
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    primary_error: BaseException | None = None
    try:
        parent.mkdir(parents=True, exist_ok=True)
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_durably(temporary, path)
        if not parent_was_present:
            _fsync_directory(parent.parent)
    except OSError as exc:
        primary_error = ModelAssetError("could not write the model move journal")
        raise primary_error from exc
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as cleanup_error:
            if primary_error is None:
                raise ModelAssetError("could not clean up the model move journal temporary file") from cleanup_error


def _clear_journal() -> None:
    try:
        _journal_path().unlink(missing_ok=True)
    except OSError as exc:
        raise ModelAssetError("could not clear the model move journal") from exc


def _is_windows() -> bool:
    return os.name == "nt"


def _fsync_directory(directory: Path) -> None:
    """Persist directory entries where the host exposes directory fsync.

    Windows does not provide a portable directory handle that Python can pass
    to ``os.fsync``.  File contents are still flushed before replacement, and
    the replacement primitive remains atomic; the directory-entry flush is
    therefore an explicit no-op on Windows rather than an unsupported open
    attempt.
    """

    if _is_windows():
        return
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    if not directory_flag:
        return
    try:
        descriptor = os.open(directory, os.O_RDONLY | directory_flag)
    except OSError as exc:
        if exc.errno in {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
            return
        raise
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _replace_durably(source: Path, destination: Path) -> None:
    """Atomically replace a file and persist the replacement where possible."""

    if _is_windows():
        _replace_windows_write_through(source, destination)
        return
    os.replace(source, destination)
    _fsync_directory(destination.parent)


def _replace_windows_write_through(source: Path, destination: Path) -> None:
    """Replace a file through Win32 with write-through durability."""

    import ctypes
    from ctypes import wintypes

    move_file_ex = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
    move_file_ex.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
    move_file_ex.restype = wintypes.BOOL
    flags = MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH
    if move_file_ex(str(source), str(destination), flags):
        return
    error_code = ctypes.get_last_error()
    detail = ctypes.FormatError(error_code).strip() or "MoveFileExW failed"
    raise _windows_move_error(error_code, detail, source, destination)


def _windows_move_error(error_code: int, detail: str, source: Path, destination: Path) -> OSError:
    """Build a Windows-shaped error while retaining both path names."""

    return OSError(
        int(error_code),
        detail,
        str(source),
        int(error_code),
        str(destination),
    )


def _journal_archive_path(journal: Mapping[str, object]) -> Path:
    """Return the private history path for one validated move journal."""

    move_id = str(journal.get("move_id") or "").strip()
    if not move_id or not re.fullmatch(r"[0-9a-fA-F]{16,64}", move_id):
        raise ModelAssetError("the model move journal has an invalid move id")
    history = _history_dir()
    if history.is_symlink():
        raise ModelAssetError("the model move history path cannot be a symlink")
    return history / f"{move_id}.json"


def _archive_journal(journal: Mapping[str, object]) -> None:
    """Move a terminal journal out of the active slot atomically.

    The archive is intentionally metadata-only.  Keeping a completed record
    lets startup recover a process that stopped after this archive was written
    but before the generic jobs row reached ``done``.  The active slot is
    removed only after the archive has been durably replaced, so a failure
    cannot make an in-flight move look untracked.

    On Windows, ``MoveFileExW`` uses ``MOVEFILE_WRITE_THROUGH`` before the
    active slot is deleted.  Windows has no portable directory-entry flush in
    Python, so a crash after that deletion may leave both records; startup
    retries the same opaque move-id archive and treats terminal history and
    the active record idempotently without recopying model files.

    On POSIX, a first-use history directory is synced through its parent before
    the active slot is removed, and that parent is synced again afterward.
    """

    archive = _journal_archive_path(journal)
    history = archive.parent
    history_was_present = history.exists()
    history.mkdir(parents=True, exist_ok=True)
    temporary = archive.with_name(f".{archive.name}.{uuid.uuid4().hex}.tmp")
    journal_parent = _journal_path().parent
    primary_error: BaseException | None = None
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(dict(journal), handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_durably(temporary, archive)
        if not history_was_present:
            _fsync_directory(journal_parent)
        _clear_journal()
        _fsync_directory(journal_parent)
    except OSError as exc:
        primary_error = ModelAssetError("could not archive the model move journal")
        raise primary_error from exc
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as cleanup_error:
            if primary_error is None:
                raise ModelAssetError("could not clean up the model move journal temporary file") from cleanup_error


def _read_history(*, move_id: object = None, job_id: object = None) -> dict | None:
    """Read one move record from the private terminal history directory."""

    history = _history_dir()
    try:
        if not history.is_dir() or history.is_symlink():
            return None
        candidates = [
            path
            for path in history.iterdir()
            if path.suffix == ".json"
            and re.fullmatch(r"[0-9a-fA-F]{16,64}\.json", path.name)
            and not path.is_symlink()
        ]
    except OSError as exc:
        raise ModelAssetError("could not inspect the model move history") from exc
    # Newest first keeps retries for one job deterministic while the filename
    # remains an opaque move id rather than user-controlled input.
    try:
        candidates.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
    except OSError as exc:
        raise ModelAssetError("could not inspect the model move history") from exc
    wanted_move = str(move_id or "").strip() or None
    wanted_job = str(job_id or "").strip() or None
    for path in candidates:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(value, dict):
            continue
        if wanted_move is not None and str(value.get("move_id") or "") != wanted_move:
            continue
        if wanted_job is not None and str(value.get("job_id") or "") != wanted_job:
            continue
        if wanted_move is None and wanted_job is None:
            # The newest terminal record owns the visible move state. Do not
            # resurrect an older completed move after a later cancellation or
            # rollback has already consumed it.
            return value if value.get("phase") == "completed" else None
        return value
    return None


def _retire_terminal_journal() -> dict | None:
    """Archive an old terminal active journal and return its contents."""

    journal = _read_journal()
    # Failed moves deliberately stay active until the user reviews or rolls
    # them back; their verified plan is needed to clean only move-created
    # files. Completed/canceled/rolled-back records are safe to retire.
    if not journal or journal.get("phase") not in {"completed", "canceled", "rolled_back"}:
        return journal
    try:
        _archive_journal(journal)
    except ModelAssetError:
        # A terminal journal is safe to leave in place: callers treat the
        # phase as terminal and never block a new move on it.  The next
        # explicit status/start call can retry the archival cleanup.
        pass
    return journal


def _finalize_switched_journal(journal: dict) -> bool:
    """Finalize a journal whose SQLite pointer already names its target."""

    if str(journal.get("phase") or "") not in {"switching", "switched", "completed"}:
        return False
    asset_id = str(journal.get("asset_id") or "")
    owner = str(journal.get("user_id") or "local")
    asset = db.get_model_asset(asset_id, owner)
    if asset is None:
        return False
    target = _root_from_journal(journal, "target_root", allow_missing=True)
    files = _manifest_for(journal)
    if not _asset_at_location(asset, target, files):
        return False
    _complete_move(journal, asset, target, files)
    return True


def _manifest_for(journal: Mapping[str, object]) -> list[dict[str, object]]:
    files = journal.get("files")
    if not isinstance(files, list) or not files:
        raise ModelAssetError("model move has no verified file manifest")
    normalized: list[dict[str, object]] = []
    seen: set[str] = set()
    for raw_file in files:
        if not isinstance(raw_file, Mapping):
            raise ModelAssetError("model move contains invalid file metadata")
        relative = _safe_relative(raw_file.get("relative_path")).as_posix()
        digest = raw_file.get("sha256")
        size = raw_file.get("size_bytes")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in digest)
            or isinstance(size, bool)
            or not isinstance(size, int)
            or size < 0
        ):
            raise ModelAssetError(f"model move has invalid file metadata: {relative}")
        if relative in seen:
            raise ModelAssetError("model move contains duplicate file paths")
        seen.add(relative)
        normalized.append({"relative_path": relative, "sha256": digest.casefold(), "size_bytes": size})
    return normalized


def _root_from_journal(journal: Mapping[str, object], key: str, *, allow_missing: bool = False) -> Path:
    value = journal.get(key)
    if not isinstance(value, str):
        raise ModelAssetError(f"model move journal has no {key}")
    return _canonical_folder(value, allow_missing=allow_missing)


def _manifest_paths(root: Path, files: list[Mapping[str, object]]) -> list[tuple[Mapping[str, object], Path]]:
    paths: list[tuple[Mapping[str, object], Path]] = []
    for file in files:
        relative = _safe_relative(file.get("relative_path"))
        candidate = root / Path(*relative.parts)
        if _symlink_component(candidate):
            raise ModelAssetConflict(f"model move path became a symlink: {relative}")
        resolved = candidate.resolve(strict=False)
        if not _within(resolved, root):
            raise ModelAssetConflict(f"model move path escapes its folder: {relative}")
        paths.append((file, candidate))
    return paths


def _verify_manifest(root: Path, files: list[Mapping[str, object]]) -> int:
    """Verify every manifest byte and return the total verified size."""

    total = 0
    for file, path in _manifest_paths(root, files):
        if not path.is_file() or path.is_symlink():
            raise ModelAssetConflict(f"model file is missing: {file.get('relative_path')}")
        digest, size = _hash_file(path)
        if digest.casefold() != str(file.get("sha256") or "").casefold() or size != file.get("size_bytes"):
            raise ModelAssetConflict(f"model file failed hash verification: {file.get('relative_path')}")
        total += size
    return total


def _asset_at_location(
    asset: Mapping[str, object],
    root: Path,
    files: list[Mapping[str, object]],
) -> bool:
    try:
        asset_root = _canonical_folder(asset.get("root_path"))
    except ModelAssetError:
        return False
    if asset_root != root:
        return False
    asset_files = asset.get("files")
    if not isinstance(asset_files, list):
        return False
    expected = {
        (_safe_relative(file.get("relative_path")).as_posix(), str(file.get("sha256") or "").casefold(), file.get("size_bytes"))
        for file in files
    }
    actual = {
        (str(file.get("relative_path") or ""), str(file.get("sha256") or "").casefold(), file.get("size_bytes"))
        for file in asset_files
        if isinstance(file, Mapping)
    }
    return expected == actual


def _validate_move_roots(source: Path, target: Path) -> None:
    if source == target:
        raise ModelAssetConflict("the target model folder is already the current folder")
    # A target nested inside the source (or vice versa) would make rollback and
    # later scans ambiguous.  Keep both roots as disjoint trust boundaries.
    if _within(target, source) or _within(source, target):
        raise ModelAssetConflict("the target model folder cannot be inside the current folder")


def move_status() -> dict:
    journal = _read_journal()
    if journal and _finalize_switched_journal(journal):
        journal = _read_journal()
    journal = _retire_terminal_journal() if journal else None
    if journal is None:
        # A completed record is useful for displaying the last switch and for
        # a user-requested rollback, but it must never occupy the active slot.
        journal = _read_history()
    if not journal:
        return {
            "status": "idle",
            "move_id": None,
            "job_id": None,
            "asset_id": None,
            "source_root": None,
            "target_root": None,
            "phase": None,
            "files_done": 0,
            "files_total": 0,
        }
    phase = str(journal.get("phase") or "interrupted")
    completed_files = journal.get("completed_files")
    if not isinstance(completed_files, list):
        # Journals written by the first version tracked only files created by
        # this move. Keep those journals resumable while newer journals also
        # count already-matching files that were reused at the destination.
        completed_files = journal.get("created_files") or []
    return {
        "status": phase,
        "move_id": journal.get("move_id"),
        "job_id": journal.get("job_id"),
        "asset_id": journal.get("asset_id"),
        "source_root": journal.get("source_root"),
        "target_root": journal.get("target_root"),
        "phase": journal.get("phase"),
        "files_done": len(completed_files),
        "files_total": len(journal.get("files") or []),
    }


def _remove_created_files(journal: Mapping[str, object]) -> list[str]:
    target = _root_from_journal(journal, "target_root", allow_missing=True)
    created = journal.get("created_files")
    if not isinstance(created, list):
        return []
    files = _manifest_for(journal)
    expected_by_path = {str(file["relative_path"]): file for file in files}
    skipped: list[str] = []
    for value in created:
        try:
            relative = _safe_relative(value)
            candidate = target / Path(*relative.parts)
            # Never resolve before the symlink check.  Resolving a link inside
            # the target could otherwise turn cleanup into an unlink of an
            # unrelated file that this move did not create.
            if _symlink_component(candidate) or not candidate.is_file():
                if candidate.exists() or candidate.is_symlink():
                    skipped.append(relative.as_posix())
                continue
            expected = expected_by_path.get(relative.as_posix())
            if expected is None:
                skipped.append(relative.as_posix())
                continue
            digest, size = _hash_file(candidate)
            if digest.casefold() != str(expected.get("sha256") or "").casefold() or size != expected.get("size_bytes"):
                # A user or another process changed the destination.  Leave
                # it untouched; cleanup is deliberately best effort.
                skipped.append(relative.as_posix())
                continue
            candidate.unlink(missing_ok=True)
        except (ModelAssetError, OSError):
            # A failed cleanup must not broaden the target or follow a link;
            # leave the file for a later explicit repair instead.
            skipped.append(str(value))
    return skipped


def _copy_one(source: Path, destination: Path, expected_hash: str, expected_size: int) -> bool:
    if _symlink_component(destination):
        raise ModelAssetError(f"target path is unsafe: {destination.name}")
    if destination.exists():
        if destination.is_symlink() or not destination.is_file():
            raise ModelAssetConflict(f"target path is not a regular file: {destination.name}")
        digest, size = _hash_file(destination)
        if digest.casefold() == expected_hash.casefold() and size == expected_size:
            return False
        raise ModelAssetConflict(f"target already contains different bytes: {destination.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.part")
    try:
        with source.open("rb") as src, temporary.open("wb") as dst:
            while chunk := src.read(HASH_CHUNK_BYTES):
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        digest, size = _hash_file(temporary)
        if digest.casefold() != expected_hash.casefold() or size != expected_size:
            raise ModelAssetConflict(f"model file changed while moving: {source.name}")
        os.replace(temporary, destination)
        return True
    finally:
        temporary.unlink(missing_ok=True)


def _move_result(journal: Mapping[str, object], files: list[Mapping[str, object]]) -> dict[str, object]:
    return {
        "progress": 1.0,
        "bytes_done": sum(int(item.get("size_bytes") or 0) for item in files),
        "status_text": "Model folder moved; original files retained for rollback",
    }


def _mark_move_failed(journal: Mapping[str, object], error: BaseException) -> None:
    """Record a recoverable failure without touching source or target bytes."""

    if str(journal.get("phase") or "") in {"completed", "canceled", "rolled_back"}:
        return
    failed = dict(journal)
    failed["phase"] = "failed"
    failed["error"] = str(error)[:1000] or "model move failed"
    failed["failed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        _write_journal(failed)
    except (ModelAssetError, OSError):
        # The original journal (if still present) is safer than replacing it
        # with an incomplete record. The job row still carries the error.
        pass


def _cancel_move_work(journal: Mapping[str, object]) -> None:
    """Clean only verified files created by this move and archive its state."""

    canceled = dict(journal)
    skipped = _remove_created_files(canceled)
    canceled["phase"] = "canceled"
    canceled["canceled_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if skipped:
        canceled["cleanup_pending"] = skipped
    try:
        _archive_journal(canceled)
    except ModelAssetError:
        # A canceled move is terminal for the job even if metadata cleanup is
        # temporarily unavailable. Keeping a terminal active record cannot
        # block a later start and preserves the paths for manual repair.
        try:
            _write_journal(canceled)
        except ModelAssetError:
            pass


def _complete_move(
    journal: dict,
    asset: Mapping[str, object],
    target_root: Path,
    files: list[dict[str, object]],
) -> dict[str, object]:
    """Finalize a switched move only after re-verifying both identities."""

    _verify_manifest(target_root, files)
    if not _asset_at_location(asset, target_root, files):
        raise ModelAssetConflict("model move switched state does not match the recorded target")
    journal["phase"] = "completed"
    journal["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        _archive_journal(journal)
    except ModelAssetError:
        # The completed phase is itself a safe recovery marker. Do not turn a
        # successful DB switch into a reported transfer failure solely because
        # the private history directory is temporarily unavailable.
        try:
            _write_journal(journal)
        except ModelAssetError:
            pass
    return _move_result(journal, files)


def _run_move(job_id: str, journal: dict) -> dict[str, object]:
    asset_id = str(journal.get("asset_id") or "")
    owner = str(journal.get("user_id") or "local")
    asset = db.get_model_asset(asset_id, owner)
    if asset is None:
        raise ModelAssetError("model asset no longer exists")
    phase = str(journal.get("phase") or "")
    # Once SQLite points at the target, source bytes are no longer needed to
    # finalize the move. Allow a user cleanup or an unavailable old mount to
    # remove the source root in that narrow recovery path.
    source_root = _root_from_journal(
        journal,
        "source_root",
        allow_missing=phase in {"switching", "switched", "completed"},
    )
    target_root = _root_from_journal(journal, "target_root", allow_missing=True)
    _validate_move_roots(source_root, target_root)
    files = _manifest_for(journal)

    # If the process stopped after switching SQLite but before writing or
    # archiving the terminal journal, target+asset identity is authoritative.
    # Finish that state without requiring the source to remain available.
    if phase in {"switching", "switched", "completed"} and _asset_at_location(asset, target_root, files):
        if phase == "switching":
            # The DB pointer proves the switch completed even if this phase
            # marker was the last durable write before a process stop.
            journal["phase"] = "switched"
            _write_journal(journal)
        return _complete_move(journal, asset, target_root, files)
    if phase in {"switched", "completed"}:
        raise ModelAssetConflict("model move journal and asset location disagree")

    if not _asset_at_location(asset, source_root, files):
        raise ModelAssetConflict("model asset changed while its move was staged")
    target_root.mkdir(parents=True, exist_ok=True)
    if _symlink_component(target_root):
        raise ModelAssetError("model move target path is unsafe")
    created = journal.setdefault("created_files", [])
    if not isinstance(created, list):
        created = []
        journal["created_files"] = created
    # Never trust a completed-path list on its own after a restart. Rebuild it
    # from target bytes so progress cannot skip a changed file.
    completed: list[str] = []
    for file in files:
        relative = str(file["relative_path"])
        candidate = target_root / Path(*PurePosixPath(relative).parts)
        try:
            if not _symlink_component(candidate) and candidate.is_file():
                digest, size = _hash_file(candidate)
                if digest.casefold() == str(file["sha256"]).casefold() and size == file["size_bytes"]:
                    completed.append(relative)
        except ModelAssetError:
            continue
    journal["completed_files"] = completed
    journal["phase"] = "copying"
    _write_journal(journal)
    for file in files:
        if db.job_cancel_requested(job_id):
            _cancel_move_work(journal)
            raise job_states.JobCancelledError("model move cancelled by user")
        if db.job_pause_requested(job_id):
            _write_journal(journal)
            raise job_states.JobPausedError("model move paused by user")
        relative = _safe_relative(file["relative_path"])
        source_candidate = source_root / Path(*relative.parts)
        if _symlink_component(source_candidate):
            raise ModelAssetError("model move source path is unsafe")
        source = source_candidate.resolve(strict=False)
        if not _within(source, source_root):
            raise ModelAssetError("model move source path is unsafe")
        if not source.is_file():
            raise ModelAssetConflict(f"model file is missing: {relative}")
        digest, size = _hash_file(source)
        expected_hash = str(file["sha256"])
        expected_size = file["size_bytes"]
        if digest.casefold() != expected_hash.casefold() or size != expected_size:
            raise ModelAssetConflict(f"model file changed since import: {relative}")
        destination_candidate = target_root / Path(*relative.parts)
        if _symlink_component(destination_candidate):
            raise ModelAssetError("model move target path is unsafe")
        destination = destination_candidate
        was_created = _copy_one(source, destination, expected_hash, int(expected_size))
        if was_created and relative.as_posix() not in created:
            created.append(relative.as_posix())
        if relative.as_posix() not in completed:
            completed.append(relative.as_posix())
        journal["files_done"] = len(completed)
        _write_journal(journal)
        completed_paths = set(completed)
        db.update_job(
            job_id,
            progress=len(completed) / len(files),
            bytes_done=sum(
                int(item.get("size_bytes") or 0)
                for item in files
                if str(item.get("relative_path") or "") in completed_paths
            ),
        )

    _verify_manifest(target_root, files)
    journal["phase"] = "ready_to_switch"
    _write_journal(journal)
    if db.job_cancel_requested(job_id):
        _cancel_move_work(journal)
        raise job_states.JobCancelledError("model move cancelled by user")

    # The source remains intact until the user explicitly removes the old
    # connected/managed inventory. This is what makes rollback safe even after
    # a successful DB switch.
    latest = db.get_model_asset(asset_id, owner)
    if latest is None or not _asset_at_location(latest, source_root, files):
        raise ModelAssetConflict("model asset changed before the move switched")
    journal["phase"] = "switching"
    _write_journal(journal)
    target_ownership = "managed" if _is_managed_root(target_root) else "connected"
    updated = db.update_model_asset_location(
        asset_id,
        str(target_root),
        [dict(file) for file in files],
        owner,
        ownership=target_ownership,
    )
    if updated is None:
        raise ModelAssetError("model asset disappeared before the move completed")
    journal["phase"] = "switched"
    _write_journal(journal)
    return _complete_move(journal, updated, target_root, files)


def _move_job_work(job_id: str) -> dict[str, object]:
    journal = _read_journal()
    if not journal or journal.get("job_id") != job_id:
        history = _read_history(job_id=job_id)
        if history and history.get("phase") == "completed":
            return {"progress": 1.0, "status_text": "Completed"}
        if db.job_cancel_requested(job_id):
            raise job_states.JobCancelledError("model move cancelled by user")
        raise ModelAssetError("model move journal is missing")
    try:
        return _run_move(job_id, journal)
    except (job_states.JobCancelledError, job_states.JobPausedError):
        raise
    except Exception as exc:
        _mark_move_failed(journal, exc)
        raise


def start_move(asset_id: str, target_root: object, user_id: str = "local") -> str:
    owner = user_id.strip() or "local"
    asset = db.get_model_asset(asset_id, owner)
    if asset is None:
        raise ModelAssetError("unknown model asset")
    if asset.get("kind") == "chat":
        raise ModelAssetError("Ollama chat assets use provider-owned storage and cannot be moved here")
    references = db.blocking_model_asset_references(asset, owner)
    if references:
        raise ModelAssetConflict("model asset is in use; finish active work before moving it", references=references)
    with _MOVE_START_LOCK:
        current = _read_journal()
        if current and _finalize_switched_journal(current):
            current = _read_journal()
        current = _retire_terminal_journal() if current else None
        if current and current.get("phase") not in {"rolled_back", "canceled", "completed"}:
            if current.get("user_id") != owner:
                raise ModelAssetConflict("another local owner has a model move staged")
            raise ModelAssetConflict("another model move is already staged")
        target = _canonical_folder(target_root, allow_missing=True)
        source = _canonical_folder(asset.get("root_path"))
        _validate_move_roots(source, target)
        files = _manifest_for({"files": asset.get("files")})
        # Validate every source before creating a job, so a queued move cannot
        # fail merely because the selected asset was already stale.
        for file in files:
            path = _asset_file_path(asset, file)
            if not path.is_file():
                raise ModelAssetConflict(f"model file is missing: {file.get('relative_path')}")
            digest, size = _hash_file(path)
            if digest.casefold() != str(file.get("sha256") or "").casefold() or size != file.get("size_bytes"):
                raise ModelAssetConflict(f"model file changed since import: {file.get('relative_path')}")
        total = sum(int(item.get("size_bytes") or 0) for item in files)
        job_id = db.create_job(
            owner,
            "model_asset_move",
            f"asset:{asset_id}",
            display_name=f"Move {asset.get('label') or 'model asset'}",
            source_label="Model Library",
            resumable=True,
            bytes_total=total,
        )
        journal = {
            "version": 2,
            "move_id": uuid.uuid4().hex,
            "job_id": job_id,
            "asset_id": asset_id,
            "user_id": owner,
            "source_root": str(source),
            "target_root": str(target),
            "phase": "queued",
            "files": files,
            "created_files": [],
            "completed_files": [],
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _write_journal(journal)

    job_runner.run_job(job_id, lambda: _move_job_work(job_id), label="model asset move")
    return job_id


def resume_move_job(job: dict):
    job_id = str(job.get("id") or "")
    journal = _read_journal()
    if not journal or journal.get("job_id") != job_id:
        history = _read_history(job_id=job_id)
        if history and history.get("phase") == "canceled":
            # Cancellation cleanup leaves the source authoritative. Restoring
            # the archived plan makes an explicit retry idempotent while still
            # requiring the normal hash checks before every copy.
            restored = dict(history)
            restored["phase"] = "copying"
            _write_journal(restored)
            journal = restored
        elif history and history.get("phase") == "completed":
            return job_runner.run_job(job_id, lambda: {"progress": 1.0, "status_text": "Completed"}, label="model asset move")
        else:
            return None
    if journal.get("job_id") != job_id:
        return None
    return job_runner.run_job(job_id, lambda: _move_job_work(job_id), label="model asset move")


def cancel_move(job_id: str, user_id: str = "local") -> bool:
    owner = user_id.strip() or "local"
    status = db.request_job_cancel(job_id, owner)
    if status in {job_states.QUEUED, job_states.PAUSED}:
        journal = _read_journal()
        if journal and journal.get("job_id") == job_id and journal.get("user_id") == owner:
            _cancel_move_work(journal)
        if status == job_states.QUEUED:
            # A queued cancellation can have no worker left to observe the
            # flag (for example during shutdown). Finish the durable row here
            # so it cannot remain queued forever with an archived journal.
            db.mark_job_finished(job_id, job_states.CANCELLED)
    return status in job_states.ACTIVE_STATUSES or status == job_states.PAUSED


def rollback_move(user_id: str = "local") -> dict:
    owner = user_id.strip() or "local"
    journal = _read_journal()
    if journal is None:
        journal = _read_history()
    if not journal:
        return {"status": "idle", "move_id": None}
    if journal.get("user_id") != owner:
        raise ModelAssetError("model move belongs to another local owner")
    job_id = str(journal.get("job_id") or "")
    job = db.get_job(job_id, owner) if job_id else None
    if job and job.get("status") in job_states.ACTIVE_STATUSES:
        raise ModelAssetConflict("wait for the active model move to pause or finish before rolling it back")
    phase = str(journal.get("phase") or "")
    files = _manifest_for(journal)
    asset_id = str(journal.get("asset_id") or "")
    asset = db.get_model_asset(asset_id, owner) if asset_id else None
    source_root = _root_from_journal(journal, "source_root")
    target_root = _root_from_journal(journal, "target_root", allow_missing=True)
    # The DB pointer is the authority in the narrow crash window where the
    # journal still says ``switching`` but the location update already
    # committed. Treat that as switched so rollback never deletes the only
    # active copy while leaving SQLite pointed at it.
    switched = asset is not None and _asset_at_location(asset, target_root, files)
    if phase in {"switched", "completed"} or switched:
        if asset is None:
            raise ModelAssetError("model asset disappeared before rollback")
        if not switched:
            raise ModelAssetConflict("model asset is no longer at the moved target")
        # Reverify both sides before changing the pointer. If either side was
        # edited, leave the journal and all bytes untouched for inspection.
        _verify_manifest(source_root, files)
        _verify_manifest(target_root, files)
        skipped = _remove_created_files(journal)
        if skipped:
            raise ModelAssetConflict("moved target files changed; refusing rollback cleanup")
        if db.update_model_asset_location(
            asset_id,
            str(source_root),
            files,
            owner,
            ownership="managed" if _is_managed_root(source_root) else "connected",
        ) is None:
            raise ModelAssetError("model asset disappeared before rollback completed")
    elif phase in {"queued", "copying", "ready_to_switch", "interrupted", "paused", "failed", "canceled"}:
        skipped = _remove_created_files(journal)
        if skipped:
            raise ModelAssetConflict("staged target files changed; refusing rollback cleanup")
    else:
        raise ModelAssetConflict("model move cannot be rolled back in its current state")
    rolled_back = dict(journal)
    rolled_back["phase"] = "rolled_back"
    rolled_back["rolled_back_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        _archive_journal(rolled_back)
    except ModelAssetError:
        _write_journal(rolled_back)
    return {"status": "rolled_back", "move_id": journal.get("move_id")}


__all__ = [
    "ASSET_KINDS",
    "FOLDER_ASSET_KINDS",
    "ModelAssetConflict",
    "ModelAssetError",
    "cancel_move",
    "import_folder",
    "list_assets",
    "move_status",
    "reconcile_managed_asset",
    "reconcile_ollama_asset",
    "remove_asset",
    "removal_preview",
    "resume_move_job",
    "rollback_move",
    "start_move",
]
