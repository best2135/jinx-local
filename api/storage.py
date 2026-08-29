"""Jinx Library storage and explicit archive relocation.

The desktop edition keeps generated media in a user-selected Jinx Library,
separate from the managed runtime and model folders.  This module is the only
place that resolves that location.  A path is accepted only when it was
explicitly supplied by the desktop shell (or persisted after that selection);
there is no home-directory, Docker-volume, or filesystem discovery here.

Relocation is copy/verify/switch/cleanup.  The old files remain untouched until
the staged Library has been verified and the SQLite pointer has switched.  A
small journal makes an interrupted copy resumable and leaves the old source
available for an explicit rollback before cleanup.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from api import job_states

DESKTOP_RUNTIME_ENV = "JINX_DESKTOP_RUNTIME"
LIBRARY_PATH_ENV = "JINX_LIBRARY_PATH"
LIBRARY_SETTING_KEY = "desktop.library_root"
LIBRARY_FORMAT = "jinx-library"
LIBRARY_VERSION = 1
ARTIFACT_FORMAT = "jinx-artifact"
ARTIFACT_VERSION = 1
MAX_PATH_LENGTH = 4096
MAX_MARKER_BYTES = 64 * 1024
COPY_CHUNK_BYTES = 8 * 1024 * 1024
SPACE_RESERVE_BYTES = 0

MediaKind = Literal["image", "video"]

DEFAULT_DATA_ROOT = Path(__file__).resolve().parent / "data"
DEFAULT_MEDIA_DIRS: dict[MediaKind, Path] = {
    "image": DEFAULT_DATA_ROOT / "images",
    "video": DEFAULT_DATA_ROOT / "videos",
}
MEDIA_RELATIVE_DIRS: dict[MediaKind, Path] = {
    "image": Path("archive") / "images",
    "video": Path("archive") / "videos",
}
METADATA_RELATIVE_DIR = Path("metadata") / "generations"
JOURNAL_PATH = DEFAULT_DATA_ROOT / "library-move.json"


class StorageError(ValueError):
    """A safe, user-actionable storage or relocation failure."""


class StorageNotConfigured(StorageError):
    """The desktop has not selected a Jinx Library yet."""


class StorageConflict(StorageError):
    """A relocation cannot safely proceed in the current state."""


@dataclass(frozen=True)
class LibraryValidation:
    valid: bool
    path: str | None
    status: str
    detail: str
    exists: bool = False
    marker_valid: bool = False
    writable: bool = False

    def as_dict(self) -> dict:
        return {
            "valid": self.valid,
            "path": self.path,
            "status": self.status,
            "detail": self.detail,
            "exists": self.exists,
            "marker_valid": self.marker_valid,
            "writable": self.writable,
        }


@dataclass(frozen=True)
class LibraryLayout:
    root: Path
    image_dir: Path
    video_dir: Path
    metadata_dir: Path
    marker: Path


@dataclass(frozen=True)
class _PlannedFile:
    source: Path | None
    relative: str
    sha256: str
    size: int
    data: bytes | None = None


_active_root: Path | None = None


def _desktop_mode() -> bool:
    return os.getenv(DESKTOP_RUNTIME_ENV, "").strip().casefold() in {"1", "true", "yes", "on"}


def desktop_mode() -> bool:
    """Public mode check used by artifact writers and API routes."""

    return _desktop_mode()


def _raw_library_path() -> str | None:
    value = os.getenv(LIBRARY_PATH_ENV, "").strip()
    if value:
        return value
    # The desktop shell normally supplies the path on every launch.  The
    # setting is only a continuity fallback after an earlier explicit choice;
    # it is never used to discover a path.
    try:
        from api import db

        return db.get_settings([LIBRARY_SETTING_KEY]).get(LIBRARY_SETTING_KEY) or None
    except Exception:
        return None


def _has_traversal(raw: str) -> bool:
    # ``Path.resolve`` would make this safe in many cases, but rejecting an
    # explicit traversal segment keeps the user-selected contract auditable.
    normalized = raw.replace("\\", "/")
    return any(part in {".", ".."} for part in PurePosixPath(normalized).parts)


def _existing_symlink_component(path: Path) -> Path | None:
    current = Path(path.anchor) if path.anchor else Path()
    for part in path.parts[1:] if path.anchor else path.parts:
        current = current / part
        try:
            if current.is_symlink():
                return current
        except OSError as exc:
            raise StorageError("could not inspect the selected Jinx Library path") from exc
    return None


def _canonical_requested_path(raw: object) -> tuple[Path | None, str | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, "choose a Jinx Library folder"
    value = raw.strip()
    if len(value) > MAX_PATH_LENGTH or "\x00" in value:
        return None, "the Jinx Library path is invalid"
    candidate = Path(value)
    if not candidate.is_absolute():
        return None, "the Jinx Library path must be absolute"
    if _has_traversal(value):
        return None, "path traversal is not allowed"
    try:
        symlink = _existing_symlink_component(candidate)
        if symlink is not None:
            return None, "the Jinx Library path cannot contain symlinks"
        return candidate.resolve(strict=False), None
    except OSError:
        return None, "could not resolve the selected Jinx Library path"


def _read_marker(root: Path) -> tuple[bool, str | None]:
    marker = root / "library.json"
    try:
        if not marker.exists():
            return False, None
        if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > MAX_MARKER_BYTES:
            return False, "the Jinx Library marker is unsafe"
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False, "the Jinx Library marker is invalid"
    if not isinstance(payload, dict) or payload.get("format") != LIBRARY_FORMAT or payload.get("version") != LIBRARY_VERSION:
        return False, "the selected folder is not a supported Jinx Library"
    return True, None


def _directory_is_empty(path: Path) -> bool:
    try:
        return not any(path.iterdir())
    except FileNotFoundError:
        return True
    except OSError as exc:
        raise StorageError("could not inspect the selected Jinx Library folder") from exc


def validate_library_path(raw: object, *, allow_new: bool = True) -> LibraryValidation:
    """Validate one explicitly selected Library path without creating it."""

    path, error = _canonical_requested_path(raw)
    if path is None:
        return LibraryValidation(False, None, "invalid", error or "invalid Library path")

    try:
        exists = path.exists()
        if exists and path.is_symlink():
            return LibraryValidation(False, str(path), "symlink", "the Jinx Library path cannot be a symlink")
        if exists and not path.is_dir():
            return LibraryValidation(False, str(path), "not-directory", "the Jinx Library path must be a folder")
        if not exists:
            parent = path.parent
            if not parent.exists() or not parent.is_dir():
                return LibraryValidation(False, str(path), "missing-parent", "the selected Library parent folder does not exist")
            if not allow_new:
                return LibraryValidation(False, str(path), "missing", "the selected Jinx Library does not exist")
            if not os.access(parent, os.W_OK):
                return LibraryValidation(False, str(path), "not-writable", "the selected Library parent is not writable")
            return LibraryValidation(True, str(path), "new", "a new Jinx Library can be created here", writable=True)

        marker_valid, marker_error = _read_marker(path)
        if marker_error:
            if marker_error == "the Jinx Library marker is invalid" and _directory_is_empty(path):
                marker_valid = False
            else:
                return LibraryValidation(False, str(path), "invalid-layout", marker_error, exists=True)
        writable = os.access(path, os.W_OK)
        if not writable:
            return LibraryValidation(False, str(path), "not-writable", "the selected Jinx Library is not writable", exists=True, marker_valid=marker_valid)
        if marker_valid:
            for relative in (
                Path("archive"),
                MEDIA_RELATIVE_DIRS["image"],
                MEDIA_RELATIVE_DIRS["video"],
                Path("metadata"),
                METADATA_RELATIVE_DIR,
            ):
                directory = path / relative
                if directory.is_symlink():
                    return LibraryValidation(False, str(path), "invalid-layout", "the Jinx Library layout cannot contain symlinks", exists=True, marker_valid=True, writable=True)
                if directory.exists() and not directory.is_dir():
                    return LibraryValidation(False, str(path), "invalid-layout", "the Jinx Library layout contains a file where a folder is required", exists=True, marker_valid=True, writable=True)
            return LibraryValidation(True, str(path), "ready", "this Jinx Library is ready", exists=True, marker_valid=True, writable=True)
        if not _directory_is_empty(path):
            return LibraryValidation(False, str(path), "not-empty", "choose an empty folder or an existing Jinx Library", exists=True, writable=True)
        return LibraryValidation(True, str(path), "empty", "this empty folder can become a Jinx Library", exists=True, writable=True)
    except StorageError:
        raise
    except OSError:
        return LibraryValidation(False, str(path), "unavailable", "could not inspect the selected Jinx Library", exists=path.exists())


def _layout(root: Path) -> LibraryLayout:
    return LibraryLayout(
        root=root,
        image_dir=root / MEDIA_RELATIVE_DIRS["image"],
        video_dir=root / MEDIA_RELATIVE_DIRS["video"],
        metadata_dir=root / METADATA_RELATIVE_DIR,
        marker=root / "library.json",
    )


def initial_media_dir(kind: MediaKind) -> Path:
    """Return the import-time directory used by generation modules.

    A missing desktop selection gets an inert application-data fallback until
    onboarding supplies a path; generation entry points call
    ``ensure_generation_storage`` before writing and therefore fail closed.
    """

    if kind not in MEDIA_RELATIVE_DIRS:
        raise StorageError(f"unknown media kind: {kind}")
    if _desktop_mode():
        raw = os.getenv(LIBRARY_PATH_ENV, "").strip()
        if raw:
            path, error = _canonical_requested_path(raw)
            if path is not None and error is None:
                return _layout(path).image_dir if kind == "image" else _layout(path).video_dir
        return DEFAULT_DATA_ROOT / "desktop-unconfigured" / kind
    return DEFAULT_MEDIA_DIRS[kind]


def active_library_root() -> Path | None:
    if not _desktop_mode():
        return None
    if _active_root is not None:
        return _active_root
    raw = _raw_library_path()
    if not raw:
        return None
    path, error = _canonical_requested_path(raw)
    if path is None or error:
        return None
    return path


def active_layout() -> LibraryLayout | None:
    root = active_library_root()
    return _layout(root) if root else None


def _set_media_module_dirs(root: Path) -> None:
    """Update compatibility aliases held by the existing generation modules."""

    try:
        from api import image_models, video_models

        layout = _layout(root)
        image_models.IMAGE_DIR = layout.image_dir
        video_models.VIDEO_DIR = layout.video_dir
    except ImportError:
        # During import of image_models/video_models their aliases are not
        # available yet; startup calls ``initialize`` again after imports.
        pass


def apply_library_root(root: Path, *, persist: bool = False) -> Path:
    validation = validate_library_path(str(root))
    if not validation.valid or validation.path is None:
        raise StorageError(validation.detail)
    canonical = Path(validation.path)
    global _active_root
    _active_root = canonical
    _set_media_module_dirs(canonical)
    if persist:
        from api import db

        db.set_settings({LIBRARY_SETTING_KEY: str(canonical)})
    return canonical


def initialize() -> LibraryValidation | None:
    """Apply an already selected desktop path; never copies data."""

    if not _desktop_mode():
        return None
    raw = _raw_library_path()
    if not raw:
        return LibraryValidation(False, None, "unconfigured", "choose a Jinx Library to store generated media")
    validation = validate_library_path(raw)
    if validation.valid and validation.path:
        apply_library_root(Path(validation.path))
    return validation


def ensure_generation_storage() -> LibraryLayout | None:
    """Fail closed for desktop generation until a safe Library is selected."""

    if not _desktop_mode():
        return None
    root = active_library_root()
    if root is None:
        raise StorageNotConfigured("choose a Jinx Library before creating generated media")
    validation = validate_library_path(str(root))
    if not validation.valid:
        raise StorageError(validation.detail)
    layout = _layout(root)
    layout.image_dir.mkdir(parents=True, exist_ok=True)
    layout.video_dir.mkdir(parents=True, exist_ok=True)
    layout.metadata_dir.mkdir(parents=True, exist_ok=True)
    _write_marker(layout)
    _set_media_module_dirs(root)
    return layout


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_marker(layout: LibraryLayout, *, move_id: str | None = None) -> None:
    existing, error = _read_marker(layout.root)
    if error:
        raise StorageError(error)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    payload = {
        "format": LIBRARY_FORMAT,
        "version": LIBRARY_VERSION,
        "created_at": now,
        "updated_at": now,
        "layout": {"archive": "archive", "metadata": "metadata"},
    }
    if move_id:
        payload["created_by_move"] = move_id
    if existing:
        try:
            prior = json.loads(layout.marker.read_text(encoding="utf-8"))
            if isinstance(prior, dict):
                payload["created_at"] = prior.get("created_at", now)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    _write_atomic(layout.marker, json.dumps(payload, indent=2, sort_keys=True).encode("utf-8"))


def _safe_file_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StorageError("artifact filename is invalid")
    name = value.strip()
    if len(name) > 255 or name in {".", ".."} or "/" in name or "\\" in name or "\x00" in name:
        raise StorageError("artifact filename must be one safe path segment")
    return name


def _safe_generation_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StorageError("generation id is invalid")
    generation_id = value.strip()
    if len(generation_id) > 300 or "/" in generation_id or "\\" in generation_id or "\x00" in generation_id or generation_id in {".", ".."}:
        raise StorageError("generation id must be one safe path segment")
    return generation_id


def media_path(kind: str, file_name: object, *, root: Path | None = None) -> Path:
    if kind not in MEDIA_RELATIVE_DIRS:
        raise StorageError("unknown artifact kind")
    name = _safe_file_name(file_name)
    if root is None:
        layout = active_layout()
        if layout is not None:
            base = layout.image_dir if kind == "image" else layout.video_dir
        else:
            # Preserve the existing test/dev override aliases in self-hosted
            # mode while keeping desktop resolution owned by this module.
            try:
                from api import image_models, video_models

                base = image_models.IMAGE_DIR if kind == "image" else video_models.VIDEO_DIR
            except ImportError:
                base = DEFAULT_MEDIA_DIRS[kind]
    else:
        layout = _layout(root)
        base = layout.image_dir if kind == "image" else layout.video_dir
    if _existing_symlink_component(base) is not None:
        raise StorageError("artifact media folder contains a symlink")
    if base.exists() and not base.is_dir():
        raise StorageError("artifact media folder is not a directory")
    candidate = (base / name).resolve(strict=False)
    if candidate.parent != base.resolve(strict=False):
        raise StorageError("artifact path escapes its media folder")
    return candidate


def artifact_metadata_path(generation_id: str, *, root: Path | None = None) -> Path:
    generation_id = _safe_generation_id(generation_id)
    if root is None:
        layout = active_layout()
        if layout is None:
            raise StorageNotConfigured("choose a Jinx Library before writing artifact metadata")
    else:
        layout = _layout(root)
    if _existing_symlink_component(layout.metadata_dir) is not None:
        raise StorageError("artifact metadata folder contains a symlink")
    if layout.metadata_dir.exists() and not layout.metadata_dir.is_dir():
        raise StorageError("artifact metadata folder is not a directory")
    return layout.metadata_dir / f"{generation_id}.json"


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(COPY_CHUNK_BYTES):
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        raise StorageError(f"could not read generated artifact {path.name}") from exc
    return digest.hexdigest(), size


def write_artifact_metadata(generation: dict, *, root: Path | None = None) -> None:
    """Write a portable provenance sidecar for one desktop archive row."""

    if not _desktop_mode():
        return
    layout = _layout(root or active_library_root()) if (root or active_library_root()) else None
    if layout is None:
        raise StorageNotConfigured("choose a Jinx Library before writing artifact metadata")
    # ``record_generation`` can be called by more than the normal generation
    # entry points (for example, backup import and older integrations). Keep
    # that seam fail-closed too; do not follow a layout directory that was
    # replaced with a symlink between startup and this write.
    validation = validate_library_path(str(layout.root))
    if not validation.valid:
        raise StorageError(validation.detail)
    layout.root.mkdir(parents=True, exist_ok=True)
    layout.metadata_dir.mkdir(parents=True, exist_ok=True)
    _write_marker(layout)
    kind = generation.get("kind")
    file_name = _safe_file_name(generation.get("file_name"))
    generation_id = _safe_generation_id(generation.get("id"))
    path = media_path(kind, file_name, root=layout.root)
    artifact: dict[str, object] = {
        "kind": kind,
        "file_name": file_name,
        "path": str(path.relative_to(layout.root)).replace(os.sep, "/"),
        "sha256": None,
        "size": None,
    }
    if path.is_file():
        artifact["sha256"], artifact["size"] = _sha256_file(path)
    params = generation.get("params_json")
    try:
        parameters = json.loads(params) if isinstance(params, str) else None
    except json.JSONDecodeError:
        parameters = None
    payload = {
        "format": ARTIFACT_FORMAT,
        "version": ARTIFACT_VERSION,
        "generation": {
            key: generation.get(key)
            for key in ("id", "kind", "model", "prompt", "created_at", "job_id", "parent_id", "operation", "session_id")
        },
        "parameters": parameters,
        "artifact": artifact,
    }
    _write_atomic(artifact_metadata_path(generation_id, root=layout.root), json.dumps(payload, indent=2, sort_keys=True).encode("utf-8"))


def _journal_read() -> dict | None:
    try:
        if not JOURNAL_PATH.is_file():
            return None
        if JOURNAL_PATH.stat().st_size > 32 * 1024 * 1024:
            raise StorageConflict("the Library move journal is too large")
        payload = json.loads(JOURNAL_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StorageConflict("the Library move journal is invalid") from exc
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise StorageConflict("the Library move journal version is unsupported")
    if payload.get("phase") not in {"staging", "ready_to_switch", "switched_pending_cleanup", "switched", "completed", "rolled_back"}:
        raise StorageConflict("the Library move journal phase is invalid")
    target_raw = payload.get("target_root")
    stage_raw = payload.get("stage_root")
    source_raw = payload.get("source_root")
    if not all(isinstance(value, str) and Path(value).is_absolute() for value in (target_raw, stage_raw, source_raw)):
        raise StorageConflict("the Library move journal paths are invalid")
    target = Path(target_raw).resolve(strict=False)
    stage = Path(stage_raw).resolve(strict=False)
    source = Path(source_raw).resolve(strict=False)
    if stage.parent != target.parent or not stage.name.startswith(f".{target.name}.jinx-move-"):
        raise StorageConflict("the Library move journal staging path is unsafe")
    if not source.is_absolute():
        raise StorageConflict("the Library move journal source path is unsafe")
    for root in (target, stage, source):
        if _existing_symlink_component(root) is not None:
            raise StorageConflict("the Library move journal follows a symlink")
    files = payload.get("files")
    if not isinstance(files, list):
        raise StorageConflict("the Library move journal file list is invalid")
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("relative"), str):
            raise StorageConflict("the Library move journal file entry is invalid")
        relative = PurePosixPath(entry["relative"])
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
            raise StorageConflict("the Library move journal contains a traversal path")
        digest = entry.get("sha256")
        size = entry.get("size")
        data = entry.get("data")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdefABCDEF" for character in digest)
            or isinstance(size, bool)
            or not isinstance(size, int)
            or size < 0
            or data is not None
            and not isinstance(data, str)
        ):
            raise StorageConflict("the Library move journal checksum entry is invalid")
        source_path = entry.get("source")
        if source_path is not None:
            if data is not None:
                raise StorageConflict("the Library move journal file source is invalid")
            if (
                not isinstance(source_path, str)
                or not Path(source_path).is_absolute()
                or _existing_symlink_component(Path(source_path)) is not None
                or not _under(source, Path(source_path))
            ):
                raise StorageConflict("the Library move journal source file is unsafe")
        elif data is None:
            raise StorageConflict("the Library move journal has no file source")
    return payload


def _journal_write(payload: dict) -> None:
    _write_atomic(JOURNAL_PATH, json.dumps(payload, indent=2, sort_keys=True).encode("utf-8"))


def _source_media_dirs() -> dict[MediaKind, Path]:
    # Read the compatibility aliases so focused tests and legacy callers that
    # replace IMAGE_DIR/VIDEO_DIR continue to exercise the same storage seam.
    from api import image_models, video_models

    return {"image": Path(image_models.IMAGE_DIR), "video": Path(video_models.VIDEO_DIR)}


def _source_root() -> Path:
    directories = _source_media_dirs()
    try:
        return Path(os.path.commonpath([str(path.resolve(strict=False)) for path in directories.values()]))
    except (OSError, ValueError):
        return DEFAULT_DATA_ROOT


def _under(root: Path, candidate: Path) -> bool:
    try:
        candidate.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except ValueError:
        return False


def _generation_rows() -> list[dict]:
    try:
        from api import db

        return db.list_generation_files("local")
    except Exception as exc:
        raise StorageError("could not read archive provenance") from exc


def _metadata_bytes(generation: dict, source_path: Path | None, sha256: str | None, size: int | None) -> tuple[str, bytes]:
    kind = generation.get("kind")
    file_name = _safe_file_name(generation.get("file_name"))
    generation_id = _safe_generation_id(generation.get("id"))
    params = generation.get("params_json")
    try:
        parameters = json.loads(params) if isinstance(params, str) else None
    except json.JSONDecodeError:
        parameters = None
    relative = str(MEDIA_RELATIVE_DIRS[kind] / file_name).replace(os.sep, "/")
    payload = {
        "format": ARTIFACT_FORMAT,
        "version": ARTIFACT_VERSION,
        "generation": {
            key: generation.get(key)
            for key in ("id", "kind", "model", "prompt", "created_at", "job_id", "parent_id", "operation", "session_id")
        },
        "parameters": parameters,
        "artifact": {"kind": kind, "file_name": file_name, "path": relative, "sha256": sha256, "size": size},
    }
    data = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    return str(METADATA_RELATIVE_DIR / f"{generation_id}.json").replace(os.sep, "/"), data


def _build_plan(target_root: Path) -> tuple[list[_PlannedFile], int, int]:
    sources = _source_media_dirs()
    rows = _generation_rows()
    files: list[_PlannedFile] = []
    seen: set[str] = set()
    metadata_total = 0
    media_total = 0
    for generation in rows:
        kind = generation.get("kind")
        if kind not in MEDIA_RELATIVE_DIRS:
            raise StorageError("archive contains an unsupported artifact kind")
        file_name = _safe_file_name(generation.get("file_name"))
        if _existing_symlink_component(sources[kind]) is not None:
            raise StorageError("archive media folder contains a symlink")
        source_root = sources[kind].resolve(strict=False)
        source = source_root / file_name
        # Check the directory entry itself rather than ``exists()`` first:
        # ``Path.exists()`` is false for a broken symlink, but a broken link
        # is still an unsafe archive source and must never be copied through.
        if source.is_symlink():
            raise StorageError("archive contains a symlinked artifact")
        source_path: Path | None = source if source.is_file() else None
        sha256: str | None = None
        size: int | None = None
        if source_path:
            if not _under(source_root, source_path):
                raise StorageError("artifact path escapes its media folder")
            sha256, size = _sha256_file(source_path)
            relative = str(MEDIA_RELATIVE_DIRS[kind] / file_name).replace(os.sep, "/")
            if relative not in seen:
                files.append(_PlannedFile(source_path, relative, sha256, size))
                seen.add(relative)
                media_total += size
        metadata_relative, metadata_data = _metadata_bytes(generation, source_path, sha256, size)
        files.append(_PlannedFile(None, metadata_relative, hashlib.sha256(metadata_data).hexdigest(), len(metadata_data), metadata_data))
        metadata_total += len(metadata_data)

        # Image edits keep their explicitly recorded input in ``inputs``.  It
        # is a known, provenance-referenced file—not a broad directory scan.
        if kind == "image":
            try:
                params = json.loads(generation.get("params_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                params = {}
            input_name = params.get("source_file") if isinstance(params, dict) else None
            if isinstance(input_name, str) and input_name.startswith("inputs/"):
                input_component = input_name.removeprefix("inputs/")
                _safe_file_name(input_component)
                input_source = source_root / "inputs" / input_component
                if _existing_symlink_component(input_source) is not None:
                    raise StorageError("archive input contains a symlink")
                if input_source.is_file():
                    if not _under(source_root, input_source):
                        raise StorageError("archive input escapes its media folder")
                    input_hash, input_size = _sha256_file(input_source)
                    input_relative = f"archive/images/inputs/{input_component}"
                    if input_relative not in seen:
                        files.append(_PlannedFile(input_source, input_relative, input_hash, input_size))
                        seen.add(input_relative)
                        media_total += input_size
    return files, media_total, metadata_total


def _disk_free(path: Path) -> int:
    try:
        return int(shutil.disk_usage(path).free)
    except OSError as exc:
        raise StorageError("could not check free space for the selected Jinx Library") from exc


def _ensure_target_parent(target: Path) -> None:
    parent = target.parent
    if not parent.exists() or not parent.is_dir():
        raise StorageError("the selected Jinx Library parent folder does not exist")
    if _existing_symlink_component(parent) is not None:
        raise StorageError("the Jinx Library parent cannot contain symlinks")


def _copy_verified(item: _PlannedFile, destination: Path) -> None:
    if _existing_symlink_component(destination.parent) is not None:
        raise StorageConflict("the staged Library contains a symlinked folder")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and destination.is_symlink():
        raise StorageConflict("the staged Library contains a symlink")
    if destination.is_file():
        digest, size = _sha256_file(destination)
        if digest == item.sha256 and size == item.size:
            return
        raise StorageConflict(f"staged Library file conflicts: {item.relative}")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}.", suffix=".part", delete=False) as handle:
            temporary = Path(handle.name)
            if item.data is not None:
                handle.write(item.data)
            else:
                assert item.source is not None
                if _existing_symlink_component(item.source) is not None:
                    raise StorageConflict(f"source artifact is symlinked: {item.relative}")
                with item.source.open("rb") as source:
                    shutil.copyfileobj(source, handle, COPY_CHUNK_BYTES)
            handle.flush()
            os.fsync(handle.fileno())
        digest, size = _sha256_file(temporary)
        if digest != item.sha256 or size != item.size:
            raise StorageError(f"checksum verification failed for {item.relative}")
        os.replace(temporary, destination)
    except OSError as exc:
        raise StorageError(f"could not stage {item.relative}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _check_cancel(job_id: str | None) -> None:
    if job_id:
        from api import db

        if db.job_cancel_requested(job_id):
            raise job_states.JobCancelledError("Library move cancelled")


def _remove_planned_sources(plan: list[dict], source_root: Path) -> None:
    for entry in plan:
        source = entry.get("source")
        if not isinstance(source, str):
            continue
        source_path = Path(source)
        if _existing_symlink_component(source_path) is not None:
            # Never remove a link that appeared in place of the copied source.
            raise StorageConflict("source artifact changed to a symlink during cleanup")
        if not _under(source_root, source_path):
            raise StorageConflict("move journal source escaped its archive root")
        if not source_path.exists():
            continue
        if not source_path.is_file():
            raise StorageConflict("source artifact changed during cleanup")
        expected_hash = entry.get("sha256")
        expected_size = entry.get("size")
        if not isinstance(expected_hash, str) or not isinstance(expected_size, int):
            raise StorageConflict("move journal source checksum is invalid")
        actual_hash, actual_size = _sha256_file(source_path)
        if actual_hash != expected_hash or actual_size != expected_size:
            raise StorageConflict("source artifact changed during cleanup")
        source_path.unlink()


def _apply_pointer(target: Path) -> None:
    from api import db

    db.set_settings({LIBRARY_SETTING_KEY: str(target)})
    apply_library_root(target)


def move_library(target_root: str, *, job_id: str | None = None) -> dict:
    """Copy the known archive artifacts into a new Library and switch safely.

    Calling this again after an interrupted job resumes the journal when the
    target matches.  It never searches for additional source files.
    """

    if not _desktop_mode():
        raise StorageError("Jinx Library moves require desktop mode")
    target, error = _canonical_requested_path(target_root)
    if target is None:
        raise StorageError(error or "invalid Jinx Library path")
    journal = _journal_read()
    if journal and journal.get("phase") not in {"completed", "rolled_back"}:
        if Path(str(journal.get("target_root", ""))).resolve(strict=False) != target:
            raise StorageConflict("another Jinx Library move is already in progress")
        move_id = str(journal["move_id"])
        stage = Path(str(journal["stage_root"]))
        plan_entries = list(journal.get("files", []))
        source_root = Path(str(journal["source_root"])).resolve(strict=False)
    else:
        _ensure_target_parent(target)
        source_root = _source_root().resolve(strict=False)
        source_dirs = _source_media_dirs()
        source_scopes = list(source_dirs.values())
        current_root = active_library_root()
        # A target inside the current Library (even outside archive/images or
        # archive/videos) would make the next launch ambiguous and can turn a
        # future move into a recursive layout.  Before first configuration,
        # keep the inert application-data fallback out of user-selected roots
        # for the same reason.
        source_scopes.append(current_root if current_root is not None else DEFAULT_DATA_ROOT)
        if any(_under(scope, target) or _under(target, scope) for scope in source_scopes):
            raise StorageError("the selected Jinx Library cannot be the current storage root")

        validation = validate_library_path(str(target))
        if not validation.valid:
            raise StorageError(validation.detail)
        if validation.status == "ready":
            raise StorageConflict("destination is an existing Jinx Library; choose an empty destination")

        move_id = uuid.uuid4().hex
        stage = Path(tempfile.mkdtemp(prefix=f".{target.name}.jinx-move-{move_id[:8]}.", dir=target.parent))
        try:
            plan, media_total, metadata_total = _build_plan(target)
            free = _disk_free(target.parent)
            required = media_total + metadata_total + 4096 + SPACE_RESERVE_BYTES
            if free < required:
                raise StorageError(f"Jinx Library needs {required} bytes but only {free} bytes are free")
            plan_entries = [
                {
                    "source": str(item.source) if item.source else None,
                    "relative": item.relative,
                    "sha256": item.sha256,
                    "size": item.size,
                    "data": item.data.decode("utf-8") if item.data is not None else None,
                }
                for item in plan
            ]
            journal = {
                "version": 1,
                "move_id": move_id,
                "source_root": str(source_root),
                "target_root": str(target),
                "stage_root": str(stage),
                "phase": "staging",
                "files": plan_entries,
            }
            _journal_write(journal)
        except Exception:
            # No durable journal exists until the last line above succeeds;
            # leave no untracked staging directory for validation/space
            # failures or a preflight filesystem error.
            shutil.rmtree(stage, ignore_errors=True)
            raise

    # A parent may have been replaced while the process was down. Recheck it
    # on resume and immediately before the final rename; the journal is not
    # permission to follow a newly introduced symlink.
    _ensure_target_parent(target)

    phase = journal.get("phase")
    # A process can stop after the staged directory is atomically renamed but
    # before the SQLite pointer or journal phase is updated.  Treat the final
    # directory as authoritative only when the journal proves it belongs to
    # this move; never guess from arbitrary folders.
    if phase == "ready_to_switch" and not stage.exists() and target.exists():
        journal["phase"] = "switched_pending_cleanup"
        _journal_write(journal)
        phase = journal["phase"]
    if phase in {"switched_pending_cleanup", "switched"}:
        _apply_pointer(target)
        journal["phase"] = "switched"
        _journal_write(journal)
        _check_cancel(job_id)
        _remove_planned_sources(plan_entries, source_root)
        journal["phase"] = "completed"
        journal["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _journal_write(journal)
        return {
            "status": "completed",
            "move_id": move_id,
            "root": str(target),
            "files": len(plan_entries),
        }

    completed = 0
    for entry in plan_entries:
        _check_cancel(job_id)
        data = entry.get("data")
        item = _PlannedFile(
            Path(entry["source"]) if isinstance(entry.get("source"), str) else None,
            str(entry["relative"]),
            str(entry["sha256"]),
            int(entry["size"]),
            data.encode("utf-8") if isinstance(data, str) else None,
        )
        if item.source is not None:
            if _existing_symlink_component(item.source) is not None:
                raise StorageConflict(f"source artifact became a symlink: {item.relative}")
            if not item.source.is_file():
                raise StorageConflict(f"source artifact disappeared: {item.relative}")
        _copy_verified(item, stage / item.relative)
        completed += 1
        if job_id:
            from api import db

            db.update_job(job_id, progress=completed / max(len(plan_entries), 1), status_text=f"moving Library files ({completed}/{len(plan_entries)})")

    _check_cancel(job_id)
    stage_layout = _layout(stage)
    stage_layout.image_dir.mkdir(parents=True, exist_ok=True)
    stage_layout.video_dir.mkdir(parents=True, exist_ok=True)
    stage_layout.metadata_dir.mkdir(parents=True, exist_ok=True)
    _write_marker(stage_layout, move_id=move_id)
    journal["phase"] = "ready_to_switch"
    _journal_write(journal)

    if target.is_symlink():
        raise StorageConflict("destination changed to a symlink while the Library was being staged")
    if target.exists():
        if not _directory_is_empty(target):
            raise StorageConflict("destination changed while the Library was being staged")
        target.rmdir()
    os.replace(stage, target)
    journal["phase"] = "switched_pending_cleanup"
    _journal_write(journal)
    _apply_pointer(target)
    journal["phase"] = "switched"
    _journal_write(journal)

    _check_cancel(job_id)
    _remove_planned_sources(plan_entries, source_root)
    journal["phase"] = "completed"
    journal["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _journal_write(journal)
    return {
        "status": "completed",
        "move_id": move_id,
        "root": str(target),
        "files": len(plan_entries),
    }


def rollback_library_move() -> dict:
    journal = _journal_read()
    if not journal or journal.get("phase") in {"completed", "rolled_back"}:
        raise StorageConflict("there is no interrupted Jinx Library move to roll back")
    phase = journal.get("phase")
    if phase in {"switched", "switched_pending_cleanup"}:
        raise StorageConflict("the Library has switched; resume cleanup instead of rolling back")
    stage = Path(str(journal.get("stage_root", "")))
    if stage.exists():
        shutil.rmtree(stage)
    elif phase == "ready_to_switch":
        # A crash can happen after ``os.replace(stage, target)`` but before
        # the journal advances to ``switched_pending_cleanup``.  In that
        # narrow window the final directory is still pre-switch data and may
        # be discarded only when its marker proves this move created it.
        target = Path(str(journal.get("target_root", "")))
        move_id = journal.get("move_id")
        try:
            marker = json.loads((target / "library.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            marker = None
        if (
            target.is_dir()
            and not target.is_symlink()
            and isinstance(marker, dict)
            and marker.get("format") == LIBRARY_FORMAT
            and marker.get("version") == LIBRARY_VERSION
            and marker.get("created_by_move") == move_id
        ):
            expected_files = {"library.json"}
            expected_files.update(
                entry["relative"]
                for entry in journal.get("files", [])
                if isinstance(entry, dict) and isinstance(entry.get("relative"), str)
            )
            actual_files: set[str] = set()
            for candidate in target.rglob("*"):
                if candidate.is_symlink():
                    raise StorageConflict("the staged Library changed; refusing rollback")
                if candidate.is_file():
                    actual_files.add(candidate.relative_to(target).as_posix())
            if actual_files != expected_files:
                raise StorageConflict("the staged Library changed; refusing rollback")
            for entry in journal.get("files", []):
                relative = entry["relative"]
                candidate = target / Path(relative)
                if not candidate.is_file():
                    raise StorageConflict("the staged Library changed; refusing rollback")
                digest, size = _sha256_file(candidate)
                if digest != entry.get("sha256") or size != entry.get("size"):
                    raise StorageConflict("the staged Library changed; refusing rollback")
            shutil.rmtree(target)
    journal["phase"] = "rolled_back"
    _journal_write(journal)
    return {"status": "rolled_back", "move_id": journal.get("move_id")}


def move_status() -> dict:
    if not _desktop_mode():
        return {"status": "idle", "move_id": None, "target_root": None, "phase": None}
    journal = _journal_read()
    if not journal or journal.get("phase") in {"completed", "rolled_back"}:
        return {"status": "idle", "move_id": None, "target_root": None, "phase": None}
    return {
        "status": "interrupted" if journal.get("phase") == "staging" else "resumable",
        "move_id": journal.get("move_id"),
        "target_root": journal.get("target_root"),
        "phase": journal.get("phase"),
    }


def _known_file_stats(root: Path, relative: Path) -> tuple[int, int]:
    directory = root / relative
    count = 0
    total = 0
    if not directory.is_dir() or directory.is_symlink():
        return 0, 0
    for path in directory.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            count += 1
            total += path.stat().st_size
        except OSError:
            continue
    return count, total


def status() -> dict:
    """Return typed storage/layout/space information for onboarding/Settings."""

    if not _desktop_mode():
        image_count, image_bytes = _known_file_stats(DEFAULT_DATA_ROOT, Path("images"))
        video_count, video_bytes = _known_file_stats(DEFAULT_DATA_ROOT, Path("videos"))
        return {
            "mode": "self-hosted",
            "configured": True,
            "root": None,
            "layout": "self-hosted",
            "image_count": image_count,
            "video_count": video_count,
            "media_bytes": image_bytes + video_bytes,
            "free_bytes": None,
            "required_bytes": 0,
            "move": move_status(),
        }
    root = active_library_root()
    if root is None:
        return {
            "mode": "desktop",
            "configured": False,
            "root": None,
            "layout": "unconfigured",
            "image_count": 0,
            "video_count": 0,
            "media_bytes": 0,
            "free_bytes": None,
            "required_bytes": 0,
            "move": move_status(),
        }
    validation = validate_library_path(str(root))
    image_count, image_bytes = _known_file_stats(root, MEDIA_RELATIVE_DIRS["image"])
    video_count, video_bytes = _known_file_stats(root, MEDIA_RELATIVE_DIRS["video"])
    free = None
    try:
        free = _disk_free(root if root.exists() else root.parent)
    except StorageError:
        pass
    return {
        "mode": "desktop",
        "configured": validation.valid,
        "root": str(root),
        "layout": validation.status if validation.valid else "invalid",
        "validation": validation.as_dict(),
        "image_count": image_count,
        "video_count": video_count,
        "media_bytes": image_bytes + video_bytes,
        "free_bytes": free,
        "required_bytes": 0,
        "move": move_status(),
    }
