"""Explicit Jinx Backup export/import.

Backups are portable, versioned ZIP archives containing authored SQLite rows,
model references, and optionally generated archive media. Model weights,
managed runtimes, credentials, devices, jobs, and arbitrary filesystem paths
are intentionally outside the format. Import is an explicit merge: existing
records are never overwritten, and an ID conflict rejects the whole archive.

The archive is fully validated before touching SQLite. A transaction plus an
immediate in-memory SQLite snapshot keeps the database and newly copied media
recoverable if any part of the import fails.
"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field

from api import db, storage

BACKUP_FORMAT = "jinx-backup"
BACKUP_VERSION = 1
LOCAL_USER_ID = "local"
MAX_BACKUP_BYTES = 250 * 1024 * 1024
MAX_STATE_BYTES = 25 * 1024 * 1024
MAX_MEDIA_BYTES = 200 * 1024 * 1024
MAX_ROWS_PER_TABLE = 50_000
MAX_TEXT_LENGTH = 2_000_000

_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "chat_sessions": (
        "id", "user_id", "title", "model", "workflow", "pinned", "internet_enabled",
        "temperature", "max_output_tokens", "character_id", "scene_summary",
        "visual_reference_json", "created_at", "updated_at",
    ),
    "chat_messages": ("id", "session_id", "role", "message", "attachment", "created_at"),
    "characters": (
        "id", "user_id", "name", "role", "goal", "backstory", "style_instructions",
        "model_override", "allow_web_search", "allow_web_fetch", "allowed_mcp_urls_json",
        "import_source", "archived_at", "avatar_updated_at", "created_at", "updated_at",
    ),
    "character_notes": (
        "id", "character_id", "type", "title", "keywords", "content", "normalized_hash",
        "source_session_id", "auto_generated", "created_at", "updated_at",
    ),
    "character_lora_defaults": ("character_id", "family", "stack_json", "updated_at"),
    "image_loras": (
        "id", "file_name", "label", "family", "trigger_words_json", "default_strength",
        "created_at", "updated_at",
    ),
    "generations": (
        "id", "user_id", "kind", "model", "prompt", "file_name", "created_at", "job_id",
        "parent_id", "operation", "params_json", "session_id",
    ),
    "workspaces": ("id", "user_id", "relative_path", "name", "created_at", "last_opened_at"),
}

_SETTING_KEYS = frozenset(
    {
        "assistant_name",
        "assistant_tagline",
        "system_prompt",
        "chat_model",
        "image_model",
        "video_model",
        "internet_enabled",
        "tool_router_model",
        "default_character_id",
    }
)
_SETTING_MODEL_KIND = {
    "chat_model": "chat",
    "image_model": "image",
    "video_model": "video",
    "tool_router_model": "chat",
}
_MODEL_KINDS = frozenset({"chat", "image", "video", "unknown"})


class BackupError(ValueError):
    """A safe, user-actionable archive validation or import failure."""


class BackupModelReference(BaseModel):
    kind: Literal["chat", "image", "video", "unknown"]
    key: str = Field(min_length=1, max_length=300)


class BackupReview(BaseModel):
    format: Literal["jinx-backup"] = BACKUP_FORMAT
    version: int
    created_at: str
    schema_version: int
    includes_media: bool
    tables: dict[str, int]
    model_references: list[BackupModelReference] = Field(default_factory=list)
    media_files: int = 0
    media_bytes: int = 0
    missing_media: int = 0
    checksums_verified: bool = True


class BackupImportResult(BaseModel):
    inserted: dict[str, int]
    media_imported: int
    media_skipped: int
    review: BackupReview
    message: str


class BackupExportOptions(BaseModel):
    include_media: bool = False


@dataclass(frozen=True)
class _MediaEntry:
    generation_id: str
    kind: Literal["image", "video"]
    file_name: str
    archive_path: str
    sha256: str
    size: int
    data: bytes


@dataclass(frozen=True)
class _ParsedBackup:
    manifest: dict
    state: dict
    media: tuple[_MediaEntry, ...]
    review: BackupReview


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_text(value: object, field: str, *, max_length: int = MAX_TEXT_LENGTH) -> str:
    if not isinstance(value, str):
        raise BackupError(f"backup field {field} must be text")
    if len(value) > max_length:
        raise BackupError(f"backup field {field} is too large")
    if "\x00" in value:
        raise BackupError(f"backup field {field} contains an invalid character")
    return value


def _safe_member(path: object, *, allow_state: bool = True) -> str:
    if not isinstance(path, str) or not path or len(path) > 512 or "\\" in path or "\x00" in path:
        raise BackupError("backup contains an invalid archive path")
    parsed = PurePosixPath(path)
    if parsed.is_absolute() or any(part in {"", ".", ".."} for part in parsed.parts):
        raise BackupError("backup contains an unsafe archive path")
    if path == "manifest.json":
        return path
    if allow_state and path == "state.json":
        return path
    if len(parsed.parts) == 3 and parsed.parts[0] == "media" and parsed.parts[1] in {"images", "videos"}:
        if parsed.name != path.rsplit("/", 1)[-1] or parsed.name in {"", ".", ".."}:
            raise BackupError("backup contains an unsafe media path")
        return path
    raise BackupError("backup contains an unsupported archive member")


def _read_archive_member(archive: zipfile.ZipFile, path: str) -> bytes:
    try:
        return archive.read(path)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise BackupError("backup contains an unreadable file") from exc


def _safe_media_path(kind: str, file_name: object) -> Path | None:
    if kind not in {"image", "video"} or not isinstance(file_name, str) or not file_name:
        return None
    parsed = PurePosixPath(file_name)
    if (
        parsed.is_absolute()
        or len(parsed.parts) != 1
        or parsed.name in {"", ".", ".."}
        or "\\" in file_name
        or "\x00" in file_name
    ):
        return None

    try:
        from api import artifacts

        candidate = artifacts.path_for(kind, parsed.name)
    except (OSError, ValueError):
        return None
    return candidate


def _sanitize_mcp_urls(value: object) -> str:
    """Preserve authored MCP origins while dropping query credentials."""

    if not isinstance(value, str):
        return "[]"
    try:
        raw = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return "[]"
    if not isinstance(raw, list):
        return "[]"
    safe: list[str] = []
    for item in raw[:20]:
        if not isinstance(item, str):
            continue
        parsed = urlsplit(item.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        # A URL may hide credentials in either the query string or user-info
        # portion of its authority. Keep only the origin/path the user chose.
        safe_netloc = parsed.netloc.rsplit("@", 1)[-1]
        safe.append(urlunsplit((parsed.scheme, safe_netloc, parsed.path, "", ""))[:500])
    return json.dumps(safe, separators=(",", ":"))


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    available = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    return [column for column in _TABLE_COLUMNS[table] if column in available]


def _export_rows(conn: sqlite3.Connection, table: str) -> list[dict]:
    columns = _table_columns(conn, table)
    if not columns:
        return []
    if "user_id" in columns:
        rows = conn.execute(
            f"SELECT {', '.join(columns)} FROM {table} WHERE user_id = ?",
            (LOCAL_USER_ID,),
        ).fetchall()
    else:
        rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall()
    result: list[dict] = []
    for row in rows:
        item = dict(row)
        if table == "characters" and "allowed_mcp_urls_json" in item:
            item["allowed_mcp_urls_json"] = _sanitize_mcp_urls(item["allowed_mcp_urls_json"])
        result.append(item)
    if len(result) > MAX_ROWS_PER_TABLE:
        raise BackupError(f"{table} has too many rows for one backup")
    return result


def _model_references(tables: dict[str, list[dict]], settings: list[dict]) -> list[BackupModelReference]:
    refs: set[tuple[str, str]] = set()
    for row in tables.get("chat_sessions", []):
        if isinstance(row.get("model"), str) and row["model"].strip():
            refs.add(("chat", row["model"].strip()))
    for row in tables.get("generations", []):
        if isinstance(row.get("model"), str) and row["model"].strip():
            kind = row.get("kind") if row.get("kind") in {"image", "video"} else "unknown"
            refs.add((kind, row["model"].strip()))
    for row in tables.get("characters", []):
        if isinstance(row.get("model_override"), str) and row["model_override"].strip():
            refs.add(("chat", row["model_override"].strip()))
    for row in settings:
        key, value = row.get("key"), row.get("value")
        if key in _SETTING_MODEL_KIND and isinstance(value, str) and value.strip():
            refs.add((_SETTING_MODEL_KIND[key], value.strip()))
    return [BackupModelReference(kind=kind, key=key) for kind, key in sorted(refs)]


def _read_database() -> tuple[dict[str, list[dict]], list[dict], int]:
    tables: dict[str, list[dict]] = {}
    try:
        with db._connect() as conn:
            schema_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            for table in _TABLE_COLUMNS:
                tables[table] = _export_rows(conn, table)
            settings = [
                dict(row)
                for row in conn.execute(
                    "SELECT key, value FROM settings WHERE key IN ({}) ORDER BY key".format(
                        ", ".join("?" for _ in _SETTING_KEYS)
                    ),
                    tuple(sorted(_SETTING_KEYS)),
                ).fetchall()
            ]
            return tables, settings, schema_version
    except (OSError, sqlite3.Error) as exc:
        raise BackupError("couldn't read the local Jinx database") from exc


def _build_media(tables: dict[str, list[dict]], include_media: bool) -> tuple[list[dict], list[_MediaEntry], int]:
    metadata: list[dict] = []
    entries: list[_MediaEntry] = []
    missing = 0
    if not include_media:
        return metadata, entries, missing
    total = 0
    seen_archive_paths: set[str] = set()
    for generation in tables.get("generations", []):
        kind = generation.get("kind")
        file_name = generation.get("file_name")
        path = _safe_media_path(kind, file_name)
        if path is None or not path.is_file():
            missing += 1
            continue
        archive_path = f"media/{'images' if kind == 'image' else 'videos'}/{path.name}"
        if archive_path in seen_archive_paths:
            raise BackupError("multiple generations refer to the same media filename")
        seen_archive_paths.add(archive_path)
        try:
            file_size = path.stat().st_size
        except OSError as exc:
            raise BackupError("couldn't read generated media") from exc
        if total + file_size > MAX_MEDIA_BYTES:
            raise BackupError("generated media exceeds the backup size limit")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise BackupError("couldn't read generated media") from exc
        total += len(data)
        if total > MAX_MEDIA_BYTES:
            raise BackupError("generated media exceeds the backup size limit")
        entry = _MediaEntry(
            generation_id=_safe_text(generation.get("id"), "generation id", max_length=300),
            kind=kind,
            file_name=path.name,
            archive_path=archive_path,
            sha256=_sha256(data),
            size=len(data),
            data=data,
        )
        entries.append(entry)
        metadata.append(
            {
                "generation_id": entry.generation_id,
                "kind": entry.kind,
                "file_name": entry.file_name,
                "path": entry.archive_path,
                "sha256": entry.sha256,
                "size": entry.size,
            }
        )
    return metadata, entries, missing


def export_backup(include_media: bool = False) -> tuple[bytes, str]:
    if not isinstance(include_media, bool):
        raise BackupError("backup media option is invalid")
    if include_media and storage.desktop_mode():
        try:
            storage.ensure_generation_storage()
        except storage.StorageError as exc:
            raise BackupError(str(exc)) from exc
    tables, settings, schema_version = _read_database()
    media_metadata, media_entries, missing_media = _build_media(tables, include_media)
    state = {
        "tables": tables,
        "settings": settings,
        "model_references": [ref.model_dump(mode="json") for ref in _model_references(tables, settings)],
        "media": media_metadata,
    }
    state_bytes = _json_bytes(state)
    if len(state_bytes) > MAX_STATE_BYTES:
        raise BackupError("authored state exceeds the backup size limit")
    files = [{"path": "state.json", "sha256": _sha256(state_bytes), "size": len(state_bytes)}]
    files.extend({"path": item.archive_path, "sha256": item.sha256, "size": item.size} for item in media_entries)
    created_at = db._now()
    manifest = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "created_at": created_at,
        "schema_version": schema_version,
        "includes_media": include_media,
        "files": files,
        "tables": {name: len(rows) for name, rows in tables.items()},
        "media_files": len(media_entries),
        "media_bytes": sum(item.size for item in media_entries),
        "missing_media": missing_media,
        "excludes": [
            "model weights",
            "managed runtime files",
            "credentials, tokens, devices, and pairing codes",
            "jobs and SQLite migration internals",
        ],
    }
    manifest_bytes = _json_bytes(manifest)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", manifest_bytes)
        bundle.writestr("state.json", state_bytes)
        for item in media_entries:
            bundle.writestr(item.archive_path, item.data)
    payload = archive.getvalue()
    if len(payload) > MAX_BACKUP_BYTES:
        raise BackupError("backup exceeds the size limit")
    stamp = created_at.replace("-", "").replace(":", "").replace("T", "-").replace("Z", "")
    return payload, f"jinx-backup-{stamp}.zip"


def _validate_manifest(manifest: object) -> dict:
    if not isinstance(manifest, dict):
        raise BackupError("backup manifest is not an object")
    if manifest.get("format") != BACKUP_FORMAT:
        raise BackupError("this file is not a Jinx backup")
    if isinstance(manifest.get("version"), bool) or manifest.get("version") != BACKUP_VERSION:
        raise BackupError("this Jinx backup format version is not supported")
    schema_version = manifest.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version < 1:
        raise BackupError("backup has no valid database schema version")
    if schema_version > _current_schema_version():
        raise BackupError("backup was created by a newer Jinx version")
    if not isinstance(manifest.get("created_at"), str) or not manifest["created_at"].strip():
        raise BackupError("backup has no creation timestamp")
    if not isinstance(manifest.get("includes_media"), bool):
        raise BackupError("backup media option is invalid")
    files = manifest.get("files")
    if not isinstance(files, list) or not files or len(files) > MAX_ROWS_PER_TABLE + 1:
        raise BackupError("backup has no checksums")
    if not isinstance(manifest.get("tables"), dict):
        raise BackupError("backup table counts are invalid")
    if (
        isinstance(manifest.get("media_files"), bool)
        or not isinstance(manifest.get("media_files"), int)
        or manifest["media_files"] < 0
    ):
        raise BackupError("backup media count is invalid")
    if (
        isinstance(manifest.get("media_bytes"), bool)
        or not isinstance(manifest.get("media_bytes"), int)
        or manifest["media_bytes"] < 0
        or manifest["media_bytes"] > MAX_MEDIA_BYTES
    ):
        raise BackupError("backup media size is invalid")
    if (
        isinstance(manifest.get("missing_media"), bool)
        or not isinstance(manifest.get("missing_media"), int)
        or manifest["missing_media"] < 0
    ):
        raise BackupError("backup missing-media count is invalid")
    return manifest


def _current_schema_version() -> int:
    try:
        from api import db as database

        return max(version for version, _ in database._MIGRATIONS)
    except (AttributeError, ValueError):
        return 1


def _validate_state(state: object) -> dict:
    if not isinstance(state, dict):
        raise BackupError("backup state is not an object")
    tables = state.get("tables")
    if not isinstance(tables, dict):
        raise BackupError("backup state has no tables")
    unknown = set(tables).difference(_TABLE_COLUMNS)
    if unknown:
        raise BackupError(f"backup contains unsupported tables: {sorted(unknown)}")
    normalized: dict[str, list[dict]] = {}
    for table in _TABLE_COLUMNS:
        rows = tables.get(table, [])
        if not isinstance(rows, list) or len(rows) > MAX_ROWS_PER_TABLE:
            raise BackupError(f"backup table {table} is invalid or too large")
        if not all(isinstance(row, dict) for row in rows):
            raise BackupError(f"backup table {table} has an invalid row")
        normalized[table] = rows
    settings = state.get("settings", [])
    if not isinstance(settings, list) or len(settings) > len(_SETTING_KEYS):
        raise BackupError("backup settings are invalid")
    normalized_settings: list[dict] = []
    seen_settings: set[str] = set()
    for row in settings:
        if not isinstance(row, dict) or not isinstance(row.get("key"), str) or row["key"] not in _SETTING_KEYS:
            raise BackupError("backup contains an unsupported setting")
        if row["key"] in seen_settings:
            raise BackupError("backup contains duplicate settings")
        seen_settings.add(row["key"])
        normalized_settings.append({"key": row["key"], "value": _safe_text(row.get("value", ""), f"setting {row['key']}")})

    def ids(table: str) -> set[str]:
        values: set[str] = set()
        if table not in {"chat_messages", "character_lora_defaults"}:
            for row in normalized[table]:
                value = row.get("id")
                if not isinstance(value, str) or not value or len(value) > 300 or value in values:
                    raise BackupError(f"backup table {table} has invalid or duplicate ids")
                values.add(value)
        return values

    session_ids = ids("chat_sessions")
    character_ids = ids("characters")
    generation_ids = ids("generations")
    workspace_ids = ids("workspaces")
    _ = (workspace_ids,)
    message_ids: set[int] = set()
    for row in normalized["chat_messages"]:
        value = row.get("id")
        if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value in message_ids:
            raise BackupError("backup table chat_messages has invalid or duplicate ids")
        message_ids.add(value)
    for row in normalized["chat_sessions"]:
        if row.get("user_id", LOCAL_USER_ID) != LOCAL_USER_ID or not isinstance(row.get("id"), str):
            raise BackupError("backup contains a session for another user")
        if row.get("character_id") is not None and row["character_id"] not in character_ids:
            raise BackupError("backup session refers to an unknown character")
    for row in normalized["chat_messages"]:
        if row.get("session_id") not in session_ids:
            raise BackupError("backup message refers to an unknown session")
        _safe_text(row.get("message", ""), "chat message")
    for row in normalized["characters"]:
        if row.get("user_id", LOCAL_USER_ID) != LOCAL_USER_ID:
            raise BackupError("backup contains a character for another user")
        if "allowed_mcp_urls_json" in row:
            row["allowed_mcp_urls_json"] = _sanitize_mcp_urls(row["allowed_mcp_urls_json"])
    for row in normalized["character_notes"]:
        if row.get("character_id") not in character_ids:
            raise BackupError("backup note refers to an unknown character")
        if row.get("source_session_id") is not None and row["source_session_id"] not in session_ids:
            raise BackupError("backup note refers to an unknown session")
    for row in normalized["character_lora_defaults"]:
        if row.get("character_id") not in character_ids:
            raise BackupError("backup LoRA defaults refer to an unknown character")
    for row in normalized["generations"]:
        if row.get("user_id", LOCAL_USER_ID) != LOCAL_USER_ID:
            raise BackupError("backup contains a generation for another user")
        if row.get("kind") not in {"image", "video"}:
            raise BackupError("backup contains an unsupported generation kind")
        if _safe_media_path(row["kind"], row.get("file_name")) is None:
            raise BackupError("backup contains an unsafe generation filename")
        if row.get("parent_id") is not None and row["parent_id"] not in generation_ids:
            raise BackupError("backup generation refers to an unknown parent")
        if row.get("session_id") is not None and row["session_id"] not in session_ids:
            raise BackupError("backup generation refers to an unknown session")
        _safe_text(row.get("model", ""), "generation model", max_length=300)
        _safe_text(row.get("prompt", ""), "generation prompt")
        # Job rows are intentionally not portable. Keep generation provenance
        # while dropping a reference to a transient job on import.
        row["job_id"] = None
    for row in normalized["workspaces"]:
        if row.get("user_id", LOCAL_USER_ID) != LOCAL_USER_ID:
            raise BackupError("backup contains a workspace for another user")
        relative = row.get("relative_path")
        if not isinstance(relative, str) or not relative or "\\" in relative:
            raise BackupError("backup contains an invalid workspace path")
        parsed = PurePosixPath(relative)
        if (
            parsed.is_absolute()
            or parsed.parts[0].endswith(":")
            or any(part in {"", ".", ".."} for part in parsed.parts)
        ):
            raise BackupError("backup contains an unsafe workspace path")
    media = state.get("media", [])
    if not isinstance(media, list) or len(media) > MAX_ROWS_PER_TABLE:
        raise BackupError("backup media manifest is invalid")
    refs = state.get("model_references", [])
    if not isinstance(refs, list) or len(refs) > MAX_ROWS_PER_TABLE:
        raise BackupError("backup model references are invalid")
    return {"tables": normalized, "settings": normalized_settings, "model_references": state.get("model_references", []), "media": media}


def _parse_backup(payload: bytes) -> _ParsedBackup:
    if not isinstance(payload, bytes) or not payload:
        raise BackupError("choose a non-empty Jinx backup")
    if len(payload) > MAX_BACKUP_BYTES:
        raise BackupError("backup exceeds the size limit")
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload), mode="r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise BackupError("backup is not a readable ZIP archive") from exc
    with archive:
        infos = archive.infolist()
        names: list[str] = []
        for info in infos:
            if info.is_dir() or info.flag_bits & 0x1:
                raise BackupError("backup contains an unsupported ZIP member")
            name = _safe_member(info.filename)
            if name in names:
                raise BackupError("backup contains duplicate archive members")
            names.append(name)
        if "manifest.json" not in names or "state.json" not in names:
            raise BackupError("backup is missing its manifest or state")
        if sum(info.file_size for info in infos) > MAX_BACKUP_BYTES:
            raise BackupError("backup expands beyond the size limit")
        try:
            manifest = _validate_manifest(json.loads(_read_archive_member(archive, "manifest.json")))
            state_bytes = _read_archive_member(archive, "state.json")
            if len(state_bytes) > MAX_STATE_BYTES:
                raise BackupError("backup state exceeds the size limit")
            state = _validate_state(json.loads(state_bytes))
        except (UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
            raise BackupError("backup metadata is not valid JSON") from exc
        manifest_tables = manifest["tables"]
        if set(manifest_tables) != set(_TABLE_COLUMNS) or any(
            isinstance(count, bool) or not isinstance(count, int) or count < 0
            for count in manifest_tables.values()
        ):
            raise BackupError("backup table counts are invalid")
        if manifest_tables != {
            name: len(rows) for name, rows in state["tables"].items()
        }:
            raise BackupError("backup table counts do not match its state")
        if len(_json_bytes(state)) > MAX_STATE_BYTES:
            raise BackupError("backup state exceeds the size limit")

        checksums = manifest["files"]
        expected: dict[str, dict] = {}
        for item in checksums:
            if not isinstance(item, dict):
                raise BackupError("backup has an invalid checksum entry")
            path = _safe_member(item.get("path"))
            if path == "manifest.json" or path in expected:
                raise BackupError("backup has an invalid checksum path")
            if not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64:
                raise BackupError("backup has an invalid checksum")
            if isinstance(item.get("size"), bool) or not isinstance(item.get("size"), int) or item["size"] < 0:
                raise BackupError("backup has an invalid file size")
            expected[path] = item
        if set(names) != {"manifest.json", *expected}:
            raise BackupError("backup contains unlisted or missing files")
        state_entry = expected.get("state.json")
        if state_entry is None:
            raise BackupError("backup state has no checksum")
        if len(state_bytes) != state_entry["size"] or _sha256(state_bytes) != state_entry["sha256"]:
            raise BackupError("backup state checksum failed")

        media_metadata = state["media"]
        metadata_by_path: dict[str, dict] = {}
        media_generation_ids: set[str] = set()
        for item in media_metadata:
            if not isinstance(item, dict):
                raise BackupError("backup has an invalid media entry")
            path = _safe_member(item.get("path"), allow_state=False)
            if path in metadata_by_path or path not in expected:
                raise BackupError("backup media manifest does not match its files")
            if item.get("kind") not in {"image", "video"} or not isinstance(item.get("generation_id"), str):
                raise BackupError("backup has an invalid media entry")
            if (
                not isinstance(item.get("file_name"), str)
                or _safe_media_path(item["kind"], item["file_name"]) is None
            ):
                raise BackupError("backup has an invalid media filename")
            if PurePosixPath(path).name != item["file_name"] or item["generation_id"] in media_generation_ids:
                raise BackupError("backup media filename does not match its archive path")
            if (
                not isinstance(item.get("sha256"), str)
                or isinstance(item.get("size"), bool)
                or not isinstance(item.get("size"), int)
                or item["size"] < 0
            ):
                raise BackupError("backup has an invalid media checksum")
            metadata_by_path[path] = item
            media_generation_ids.add(item["generation_id"])
        media_total = 0
        media_entries: list[_MediaEntry] = []
        generation_ids = {row.get("id") for row in state["tables"].get("generations", [])}
        generation_files = {
            row["id"]: row.get("file_name") for row in state["tables"].get("generations", [])
        }
        if not manifest["includes_media"] and (media_metadata or manifest["missing_media"]):
            raise BackupError("backup includes media without enabling the media option")
        for path, item in metadata_by_path.items():
            data = _read_archive_member(archive, path)
            spec = expected[path]
            if len(data) != spec["size"] or _sha256(data) != spec["sha256"]:
                raise BackupError("backup media checksum failed")
            if len(data) != item["size"] or _sha256(data) != item["sha256"]:
                raise BackupError("backup media metadata checksum failed")
            if item["generation_id"] not in generation_ids:
                raise BackupError("backup media refers to an unknown generation")
            if generation_files[item["generation_id"]] != item["file_name"]:
                raise BackupError("backup media filename does not match its generation")
            media_total += len(data)
            if media_total > MAX_MEDIA_BYTES:
                raise BackupError("backup media exceeds the size limit")
            expected_kind_dir = "images" if item["kind"] == "image" else "videos"
            if path.split("/")[1] != expected_kind_dir:
                raise BackupError("backup media kind does not match its path")
            media_entries.append(
                _MediaEntry(
                    item["generation_id"], item["kind"], item["file_name"], path,
                    item["sha256"], item["size"], data,
                )
            )
        if len(media_entries) != manifest["media_files"] or media_total != manifest["media_bytes"]:
            raise BackupError("backup media counts do not match its manifest")

        refs: list[BackupModelReference] = []
        raw_refs = state.get("model_references", [])
        if not isinstance(raw_refs, list):
            raise BackupError("backup model references are invalid")
        for raw in raw_refs:
            if not isinstance(raw, dict) or raw.get("kind") not in _MODEL_KINDS:
                raise BackupError("backup model reference is invalid")
            refs.append(BackupModelReference(kind=raw["kind"], key=_safe_text(raw.get("key"), "model reference", max_length=300)))
        review = BackupReview(
            version=manifest["version"],
            created_at=manifest["created_at"],
            schema_version=manifest["schema_version"],
            includes_media=manifest["includes_media"],
            tables={name: len(rows) for name, rows in state["tables"].items() if rows},
            model_references=refs,
            media_files=len(media_entries),
            media_bytes=media_total,
            missing_media=manifest["missing_media"],
            checksums_verified=True,
        )
        return _ParsedBackup(manifest, state, tuple(media_entries), review)


def inspect_backup(payload: bytes) -> BackupReview:
    return _parse_backup(payload).review


def _generation_order(rows: list[dict]) -> list[dict]:
    by_id = {row["id"]: row for row in rows}
    ordered: list[dict] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(generation_id: str) -> None:
        if generation_id in visited:
            return
        if generation_id in visiting:
            raise BackupError("backup generation provenance contains a cycle")
        visiting.add(generation_id)
        parent_id = by_id[generation_id].get("parent_id")
        if parent_id is not None:
            visit(parent_id)
        visiting.remove(generation_id)
        visited.add(generation_id)
        ordered.append(by_id[generation_id])

    for row in rows:
        visit(row["id"])
    return ordered


def _check_conflicts(conn: sqlite3.Connection, state: dict) -> None:
    for table in ("characters", "generations", "workspaces"):
        rows = state["tables"].get(table, [])
        if not rows:
            continue
        ids = [row["id"] for row in rows]
        placeholders = ",".join("?" for _ in ids)
        if conn.execute(f"SELECT id FROM {table} WHERE id IN ({placeholders}) LIMIT 1", ids).fetchone():
            raise BackupError(f"import stopped because {table} already contains one of these records")
    session_ids = [row["id"] for row in state["tables"].get("chat_sessions", [])]
    if session_ids:
        placeholders = ",".join("?" for _ in session_ids)
        if conn.execute(f"SELECT id FROM chat_sessions WHERE id IN ({placeholders}) LIMIT 1", session_ids).fetchone():
            raise BackupError("import stopped because a chat session already exists")
    for row in state["tables"].get("image_loras", []):
        existing = conn.execute("SELECT id FROM image_loras WHERE id = ? OR file_name = ? LIMIT 1", (row.get("id"), row.get("file_name"))).fetchone()
        if existing:
            raise BackupError("import stopped because an image LoRA already exists")
    message_ids = [row["id"] for row in state["tables"].get("chat_messages", [])]
    if message_ids:
        placeholders = ",".join("?" for _ in message_ids)
        if conn.execute(f"SELECT id FROM chat_messages WHERE id IN ({placeholders}) LIMIT 1", message_ids).fetchone():
            raise BackupError("import stopped because a chat message already exists")
    for row in state["tables"].get("character_lora_defaults", []):
        if conn.execute(
            "SELECT 1 FROM character_lora_defaults WHERE character_id = ? AND family = ? LIMIT 1",
            (row.get("character_id"), row.get("family")),
        ).fetchone():
            raise BackupError("import stopped because character LoRA defaults already exist")
    for row in state["tables"].get("workspaces", []):
        if conn.execute(
            "SELECT 1 FROM workspaces WHERE user_id = ? AND relative_path = ? LIMIT 1",
            (LOCAL_USER_ID, row.get("relative_path")),
        ).fetchone():
            raise BackupError("import stopped because a workspace path already exists")


def _insert_rows(conn: sqlite3.Connection, table: str, rows: Iterable[dict]) -> int:
    if not rows:
        return 0
    columns = _table_columns(conn, table)
    if not columns:
        raise BackupError(f"this Jinx version cannot import {table}")
    inserted = 0
    for row in rows:
        row_columns = [column for column in columns if column in row]
        if "user_id" in columns and "user_id" not in row_columns:
            row_columns.append("user_id")
        if not row_columns:
            raise BackupError(f"backup table {table} has no importable columns")
        values = []
        for column in row_columns:
            value = row.get(column)
            if column == "user_id":
                value = LOCAL_USER_ID
            if table == "generations" and column == "job_id":
                value = None
            values.append(value)
        placeholders = ",".join("?" for _ in row_columns)
        conn.execute(f"INSERT INTO {table} ({', '.join(row_columns)}) VALUES ({placeholders})", values)
        inserted += 1
    return inserted


def _copy_media(media: Iterable[_MediaEntry]) -> tuple[int, int, list[Path]]:
    imported = 0
    skipped = 0
    created: list[Path] = []
    try:
        for item in media:
            target = _safe_media_path(item.kind, item.file_name)
            if target is None:
                raise BackupError("backup media target is outside the local library")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                if not target.is_file() or _sha256(target.read_bytes()) != item.sha256:
                    raise BackupError(f"import stopped because media file {target.name} already exists")
                skipped += 1
                continue
            created.append(target)
            target.write_bytes(item.data)
            imported += 1
    except BackupError:
        for path in created:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    except (OSError, sqlite3.Error) as exc:
        for path in created:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise BackupError("couldn't write imported archive media") from exc
    return imported, skipped, created


def import_backup(payload: bytes) -> BackupImportResult:
    if storage.desktop_mode():
        try:
            storage.ensure_generation_storage()
        except storage.StorageError as exc:
            raise BackupError(str(exc)) from exc
    parsed = _parse_backup(payload)
    state = parsed.state
    snapshot: sqlite3.Connection | None = None
    created_media: list[Path] = []
    created_metadata: list[Path] = []
    media_imported = 0
    media_skipped = 0
    inserted: dict[str, int] = {}
    try:
        with db._connect() as conn:
            try:
                snapshot = sqlite3.connect(":memory:")
                conn.backup(snapshot)
                conn.execute("BEGIN IMMEDIATE")
                _check_conflicts(conn, state)
                inserted["characters"] = _insert_rows(conn, "characters", state["tables"].get("characters", []))
                inserted["chat_sessions"] = _insert_rows(conn, "chat_sessions", state["tables"].get("chat_sessions", []))
                inserted["chat_messages"] = _insert_rows(conn, "chat_messages", state["tables"].get("chat_messages", []))
                inserted["character_notes"] = _insert_rows(conn, "character_notes", state["tables"].get("character_notes", []))
                inserted["character_lora_defaults"] = _insert_rows(conn, "character_lora_defaults", state["tables"].get("character_lora_defaults", []))
                inserted["image_loras"] = _insert_rows(conn, "image_loras", state["tables"].get("image_loras", []))
                inserted["workspaces"] = _insert_rows(conn, "workspaces", state["tables"].get("workspaces", []))
                inserted["generations"] = _insert_rows(conn, "generations", _generation_order(state["tables"].get("generations", [])))
                for row in state["settings"]:
                    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (row["key"], row["value"]))
                media_imported, media_skipped, created_media = _copy_media(parsed.media)
                if storage.desktop_mode():
                    for row in _generation_order(state["tables"].get("generations", [])):
                        metadata_path = storage.artifact_metadata_path(str(row["id"]))
                        existed = metadata_path.exists()
                        storage.write_artifact_metadata(row)
                        if not existed:
                            created_metadata.append(metadata_path)
                conn.commit()
            except BackupError:
                conn.rollback()
                raise
            except storage.StorageError as exc:
                conn.rollback()
                raise BackupError(str(exc)) from exc
            except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
                conn.rollback()
                raise BackupError("import failed; no changes were applied") from exc
    except BackupError:
        for path in created_media:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        for path in created_metadata:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    finally:
        if snapshot is not None:
            snapshot.close()

    return BackupImportResult(
        inserted=inserted,
        media_imported=media_imported,
        media_skipped=media_skipped,
        review=parsed.review,
        message="Backup imported. Existing records were preserved; model weights and runtimes were not copied.",
    )
