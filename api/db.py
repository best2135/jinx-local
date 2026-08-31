"""SQLite persistence for chats, generations, devices, and background jobs.

Single-file DB under the configured Jinx data root. Self-hosted deployments
default to api/data/jinx.db; the desktop shell supplies a durable root outside
the replaceable runtime. This matches the app's single-instance scope (see
chat_store.py's docstring on why a flat JSON store was fine before this).
No ORM: every other blocking-I/O module in this package (chat_store.py,
image_models.py, video_models.py) is plain stdlib + asyncio.to_thread, so this
follows the same shape. Each function opens and closes its own short-lived
connection rather than sharing one across threads — video jobs run on their
own threading.Thread, and sqlite3 connections aren't safe to share across
threads without extra care, so a fresh connection per call sidesteps that
entirely at negligible cost for this write volume.
"""
import json
import math
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from api import data_paths, job_states

_DB_FILE = data_paths.root() / "jinx.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT 'New chat',
  model TEXT,
  workflow TEXT NOT NULL DEFAULT 'general',
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES chat_sessions(id),
  role TEXT NOT NULL,
  message TEXT NOT NULL,
  attachment TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS generations (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt TEXT NOT NULL,
  file_name TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS pairing_codes (
  code TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  model TEXT,
  display_name TEXT,
  source_label TEXT,
  license_label TEXT,
  resumable INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  progress REAL,
  bytes_done INTEGER NOT NULL DEFAULT 0,
  bytes_total INTEGER,
  speed_bps REAL,
  eta_seconds REAL,
  status_text TEXT,
  error TEXT,
  result_file TEXT,
  pause_requested INTEGER NOT NULL DEFAULT 0,
  retry_of TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  relative_path TEXT NOT NULL,
  name TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_opened_at TEXT NOT NULL,
  UNIQUE(user_id, relative_path)
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON chat_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_messages_session ON chat_messages(session_id);
CREATE INDEX IF NOT EXISTS idx_generations_user ON generations(user_id);
CREATE INDEX IF NOT EXISTS idx_devices_token_hash ON devices(token_hash);
CREATE INDEX IF NOT EXISTS idx_jobs_user_created ON jobs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_workspaces_user_opened ON workspaces(user_id, last_opened_at DESC);
CREATE TABLE IF NOT EXISTS workspace_index_meta (
  workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'idle',
  scanned_files INTEGER NOT NULL DEFAULT 0,
  indexed_files INTEGER NOT NULL DEFAULT 0,
  symbol_count INTEGER NOT NULL DEFAULT 0,
  started_at TEXT,
  completed_at TEXT,
  error TEXT
);
CREATE TABLE IF NOT EXISTS workspace_index_files (
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  language TEXT NOT NULL,
  size INTEGER NOT NULL,
  symbols_json TEXT NOT NULL DEFAULT '[]',
  indexed_at TEXT NOT NULL,
  PRIMARY KEY (workspace_id, path)
);
CREATE INDEX IF NOT EXISTS idx_workspace_index_files_workspace
  ON workspace_index_files(workspace_id, path);
"""


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    _DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_DB_FILE, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _migration_base(_: sqlite3.Connection) -> None:
    """The original schema is created by ``_SCHEMA`` for fresh databases."""


def _migration_chat_metadata(conn: sqlite3.Connection) -> None:
    # These columns were added after the first released database shape.
    _add_column_if_missing(conn, "chat_sessions", "model", "TEXT")
    _add_column_if_missing(conn, "chat_sessions", "pinned", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "chat_messages", "attachment", "TEXT")


def _migration_jobs(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY,
          user_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          model TEXT,
          status TEXT NOT NULL,
          progress REAL,
          status_text TEXT,
          error TEXT,
          result_file TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_user_created ON jobs(user_id, created_at DESC)")


def _migration_job_control(conn: sqlite3.Connection) -> None:
    # See ARCHITECTURE.md, "Orchestration" — bounded concurrency + cancellation.
    # `operation`/`provider` are unused until a later phase's dispatch table
    # populates them; they're added now so that phase is a pure code change,
    # not another migration.
    _add_column_if_missing(conn, "jobs", "operation", "TEXT")
    _add_column_if_missing(conn, "jobs", "provider", "TEXT")
    _add_column_if_missing(conn, "jobs", "cancel_requested", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "jobs", "params_json", "TEXT")
    _add_column_if_missing(conn, "jobs", "started_at", "TEXT")
    _add_column_if_missing(conn, "jobs", "finished_at", "TEXT")


def _migration_generation_provenance(conn: sqlite3.Connection) -> None:
    # See ARCHITECTURE.md, "Generation and operations" — provenance + parameter
    # snapshot. `parent_id` is self-referential and is the entire
    # provenance mechanism a later phase's "Image A -> upscale -> Image B"
    # needs — a single nullable FK, no separate edges table. No backfill:
    # every row that existed before this migration keeps NULLs here.
    _add_column_if_missing(conn, "generations", "job_id", "TEXT REFERENCES jobs(id)")
    _add_column_if_missing(conn, "generations", "parent_id", "TEXT REFERENCES generations(id)")
    _add_column_if_missing(conn, "generations", "operation", "TEXT")
    _add_column_if_missing(conn, "generations", "params_json", "TEXT")
    _add_column_if_missing(conn, "generations", "session_id", "TEXT REFERENCES chat_sessions(id)")


def _migration_chat_workflows(conn: sqlite3.Connection) -> None:
    _add_column_if_missing(conn, "chat_sessions", "workflow", "TEXT NOT NULL DEFAULT 'general'")
    conn.execute("UPDATE chat_sessions SET workflow = 'general' WHERE workflow IS NULL OR trim(workflow) = ''")


def _migration_workspaces(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workspaces (
          id TEXT PRIMARY KEY,
          user_id TEXT NOT NULL,
          relative_path TEXT NOT NULL,
          name TEXT NOT NULL,
          created_at TEXT NOT NULL,
          last_opened_at TEXT NOT NULL,
          UNIQUE(user_id, relative_path)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workspaces_user_opened "
        "ON workspaces(user_id, last_opened_at DESC)"
    )


def _migration_workspace_index(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workspace_index_meta (
          workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
          status TEXT NOT NULL DEFAULT 'idle',
          scanned_files INTEGER NOT NULL DEFAULT 0,
          indexed_files INTEGER NOT NULL DEFAULT 0,
          symbol_count INTEGER NOT NULL DEFAULT 0,
          started_at TEXT,
          completed_at TEXT,
          error TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workspace_index_files (
          workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
          path TEXT NOT NULL,
          sha256 TEXT NOT NULL,
          language TEXT NOT NULL,
          size INTEGER NOT NULL,
          symbols_json TEXT NOT NULL DEFAULT '[]',
          indexed_at TEXT NOT NULL,
          PRIMARY KEY (workspace_id, path)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workspace_index_files_workspace "
        "ON workspace_index_files(workspace_id, path)"
    )


def _migration_chat_internet_access(conn: sqlite3.Connection) -> None:
    # NULL inherits the global setting. Existing conversations therefore stay
    # offline unless the user later enables internet access globally.
    _add_column_if_missing(conn, "chat_sessions", "internet_enabled", "INTEGER")


def _migration_character_agents(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS characters (
          id TEXT PRIMARY KEY,
          user_id TEXT NOT NULL,
          name TEXT NOT NULL,
          role TEXT NOT NULL,
          goal TEXT NOT NULL,
          backstory TEXT NOT NULL DEFAULT '',
          style_instructions TEXT NOT NULL DEFAULT '',
          model_override TEXT,
          allow_web_search INTEGER NOT NULL DEFAULT 0,
          allow_web_fetch INTEGER NOT NULL DEFAULT 0,
          allowed_mcp_urls_json TEXT NOT NULL DEFAULT '[]',
          import_source TEXT,
          archived_at TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          UNIQUE(user_id, import_source)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS character_notes (
          id TEXT PRIMARY KEY,
          character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
          type TEXT NOT NULL CHECK(type IN ('memory', 'lore')),
          title TEXT NOT NULL,
          keywords TEXT NOT NULL DEFAULT '',
          content TEXT NOT NULL,
          normalized_hash TEXT NOT NULL,
          source_session_id TEXT REFERENCES chat_sessions(id) ON DELETE SET NULL,
          auto_generated INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          UNIQUE(character_id, type, normalized_hash)
        )
        """
    )
    _add_column_if_missing(
        conn,
        "chat_sessions",
        "character_id",
        "TEXT REFERENCES characters(id) ON DELETE SET NULL",
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_characters_user_archived "
        "ON characters(user_id, archived_at, updated_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_character_notes_character_type "
        "ON character_notes(character_id, type, created_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sessions_character ON chat_sessions(character_id)"
    )


def _migration_character_avatars(conn: sqlite3.Connection) -> None:
    # Avatar files live beside the SQLite database in api/data. The timestamp
    # is both the presence marker and a cache-busting version for web clients.
    _add_column_if_missing(conn, "characters", "avatar_updated_at", "TEXT")


def _migration_scene_summary(conn: sqlite3.Connection) -> None:
    # A short, continuously-updated "what's happening right now" paragraph per
    # session (api/character_memory.py), distinct from characters' durable
    # memory/lore notes which deliberately exclude transient scene state.
    _add_column_if_missing(conn, "chat_sessions", "scene_summary", "TEXT")


def _migration_visual_reference(conn: sqlite3.Connection) -> None:
    # One JSON provenance record per session describing whichever image
    # should seed the *next* scene render — either the character's own
    # profile picture or a previously generated image (see
    # api/visual_reference.py). Kept as a single JSON blob (same pattern as
    # chat_messages.attachment) rather than several columns, since it's
    # always read/written as one unit and never queried by field.
    _add_column_if_missing(conn, "chat_sessions", "visual_reference_json", "TEXT")


def _migration_chat_generation_controls(conn: sqlite3.Connection) -> None:
    # Per-conversation inference controls. Existing chats preserve the prior
    # general-chat behaviour: temperature 0.9 and no explicit output cap.
    _add_column_if_missing(conn, "chat_sessions", "temperature", "REAL NOT NULL DEFAULT 0.9")
    _add_column_if_missing(conn, "chat_sessions", "max_output_tokens", "INTEGER NOT NULL DEFAULT -1")


def _migration_image_lora_library(conn: sqlite3.Connection) -> None:
    """Catalog image LoRAs independently from base checkpoints.

    Files remain in ComfyUI's models/loras directory; this table stores only
    stable logical ids and user-editable metadata. Character defaults are
    keyed by LoRA training family so switching from SDXL to Flux cannot
    silently apply an incompatible adapter.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS image_loras (
          id TEXT PRIMARY KEY,
          file_name TEXT NOT NULL UNIQUE,
          label TEXT NOT NULL,
          family TEXT NOT NULL DEFAULT 'unconfigured',
          trigger_words_json TEXT NOT NULL DEFAULT '[]',
          default_strength REAL NOT NULL DEFAULT 1.0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS character_lora_defaults (
          character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
          family TEXT NOT NULL,
          stack_json TEXT NOT NULL DEFAULT '[]',
          updated_at TEXT NOT NULL,
          PRIMARY KEY (character_id, family)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_loras_family_label "
        "ON image_loras(family, label COLLATE NOCASE)"
    )


def _migration_download_queue(conn: sqlite3.Connection) -> None:
    """Add durable transfer metadata without changing existing job callers.

    Older databases keep their generation rows and status values intact. The
    new fields are deliberately additive so the queue can present model and
    Library transfers while the existing image/video polling contracts remain
    unchanged.
    """
    _add_column_if_missing(conn, "jobs", "display_name", "TEXT")
    _add_column_if_missing(conn, "jobs", "source_label", "TEXT")
    _add_column_if_missing(conn, "jobs", "license_label", "TEXT")
    _add_column_if_missing(conn, "jobs", "resumable", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "jobs", "bytes_done", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "jobs", "bytes_total", "INTEGER")
    _add_column_if_missing(conn, "jobs", "speed_bps", "REAL")
    _add_column_if_missing(conn, "jobs", "eta_seconds", "REAL")
    _add_column_if_missing(conn, "jobs", "pause_requested", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "jobs", "retry_of", "TEXT")
    # Jobs created by the pre-queue downloader already have enough metadata
    # to resume from their ``.part`` file. Backfill that capability instead
    # of making an upgrade strand those rows as read-only history.
    conn.execute(
        "UPDATE jobs SET resumable = 1 "
        "WHERE kind IN (?, ?) AND COALESCE(resumable, 0) = 0",
        ("model_download", "model_catalog_download"),
    )


def _migration_model_assets(conn: sqlite3.Connection) -> None:
    """Persist explicit Model Library ownership and verification metadata.

    Model weights stay on the selected runtime/model filesystem.  SQLite keeps
    only the durable inventory record needed to explain provenance and to make
    removal/move decisions safe after a restart.  ``files_json`` contains
    relative paths and digests, never file contents.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS model_assets (
          id TEXT PRIMARY KEY,
          user_id TEXT NOT NULL,
          kind TEXT NOT NULL CHECK(kind IN ('chat', 'image', 'video', 'lora')),
          key TEXT NOT NULL,
          label TEXT NOT NULL,
          version TEXT,
          source_url TEXT,
          source_revision TEXT,
          license_identifier TEXT,
          license_url TEXT,
          attribution TEXT,
          ownership TEXT NOT NULL CHECK(ownership IN ('managed', 'connected')),
          root_path TEXT NOT NULL,
          files_json TEXT NOT NULL DEFAULT '[]',
          content_identity_json TEXT NOT NULL DEFAULT '{}',
          capabilities_json TEXT NOT NULL DEFAULT '[]',
          hardware_json TEXT NOT NULL DEFAULT '{}',
          metadata_status TEXT NOT NULL DEFAULT 'imported',
          lora_family TEXT,
          base_model_key TEXT,
          trigger_words_json TEXT NOT NULL DEFAULT '[]',
          default_strength REAL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          UNIQUE(user_id, kind, key, root_path)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_model_assets_user_kind "
        "ON model_assets(user_id, kind, updated_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_model_assets_user_key "
        "ON model_assets(user_id, kind, key)"
    )


def _migration_model_asset_content_identity(conn: sqlite3.Connection) -> None:
    """Add provider-owned identity separate from filesystem manifests.

    Ollama owns a shared content-addressed store, so a chat model cannot be
    represented as a list of paths that Jinx may hash, move, or unlink. The
    identity is instead the provider's verified metadata (the digest returned
    by ``/api/tags`` plus bounded ``/api/show`` facts). Keep this additive for
    databases created before chat assets were tracked.
    """

    _add_column_if_missing(conn, "model_assets", "content_identity_json", "TEXT NOT NULL DEFAULT '{}'")


_MIGRATIONS = (
    (1, _migration_base),
    (2, _migration_chat_metadata),
    (3, _migration_jobs),
    (4, _migration_job_control),
    (5, _migration_generation_provenance),
    (6, _migration_chat_workflows),
    (7, _migration_workspaces),
    (8, _migration_workspace_index),
    (9, _migration_chat_internet_access),
    (10, _migration_character_agents),
    (11, _migration_character_avatars),
    (12, _migration_scene_summary),
    (13, _migration_visual_reference),
    (14, _migration_chat_generation_controls),
    (15, _migration_image_lora_library),
    (16, _migration_download_queue),
    (17, _migration_model_assets),
    (18, _migration_model_asset_content_identity),
)


def _apply_migrations(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {
        row["version"]
        for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
    }
    for version, migration in _MIGRATIONS:
        if version in applied:
            continue
        migration(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (version, _now()),
        )
        conn.execute(f"PRAGMA user_version = {version}")


def init_db():
    with _connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(_SCHEMA)
        _apply_migrations(conn)
        # This index must be created after the additive migration above.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_user_pinned_updated "
            "ON chat_sessions(user_id, pinned DESC, updated_at DESC)"
        )
        # A process restart cannot resume Python threads safely. Make that
        # interruption explicit instead of leaving clients polling forever —
        # `interrupted` (not `error`) so a genuine failure and "we killed you
        # via restart" are distinguishable in the UI.
        now = _now()
        conn.execute(
            "UPDATE jobs SET status = ?, error = ?, finished_at = ?, updated_at = ? "
            "WHERE status IN (?, ?)",
            (job_states.INTERRUPTED, "job interrupted by backend restart", now, now,
             job_states.QUEUED, job_states.RUNNING),
        )


# --- durable background jobs -----------------------------------------------

TRANSFER_JOB_KINDS = frozenset({"model_download", "model_catalog_download", "library_move", "model_asset_move"})
RESUMABLE_JOB_KINDS = frozenset({"model_download", "model_catalog_download"})

_JOB_FIELDS = frozenset({
    "status", "progress", "status_text", "error", "result_file", "model",
    "display_name", "source_label", "license_label", "resumable", "bytes_done",
    "bytes_total", "speed_bps", "eta_seconds", "operation", "provider",
    "params_json", "started_at", "finished_at", "pause_requested", "retry_of",
})


def create_job(
    user_id: str,
    kind: str,
    model: str | None = None,
    *,
    display_name: str | None = None,
    source_label: str | None = None,
    license_label: str | None = None,
    resumable: bool = False,
    bytes_total: int | None = None,
) -> str:
    job_id = uuid.uuid4().hex
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO jobs ("
            "id, user_id, kind, model, display_name, source_label, license_label, resumable, "
            "status, progress, bytes_done, bytes_total, speed_bps, eta_seconds, status_text, "
            "error, result_file, pause_requested, retry_of, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, ?, NULL, NULL, NULL, NULL, NULL, 0, NULL, ?, ?)",
            (
                job_id,
                user_id,
                kind,
                model,
                display_name,
                source_label,
                license_label,
                int(resumable),
                job_states.QUEUED,
                bytes_total,
                now,
                now,
            ),
        )
    return job_id


def update_job(job_id: str, **fields: object) -> bool:
    unsupported = set(fields).difference(_JOB_FIELDS)
    if unsupported:
        raise ValueError(f"Unsupported job fields: {sorted(unsupported)}")
    if not fields:
        return False
    assignments = ", ".join(f"{field} = ?" for field in fields)
    values = [fields[field] for field in fields]
    with _connect() as conn:
        cursor = conn.execute(
            f"UPDATE jobs SET {assignments}, updated_at = ? WHERE id = ?",
            (*values, _now(), job_id),
        )
    return cursor.rowcount > 0


def mark_job_running(job_id: str) -> bool:
    """The queued→running transition, stamping `started_at` — the gap
    between `created_at` and `started_at` is genuine queue-wait time now that
    job_runner.py bounds concurrency instead of spawning a thread per job."""
    now = _now()
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE jobs SET status = ?, started_at = ?, updated_at = ? "
            "WHERE id = ? AND status = ? AND cancel_requested = 0 AND pause_requested = 0",
            (job_states.RUNNING, now, now, job_id, job_states.QUEUED),
        )
    return cursor.rowcount > 0


def mark_job_finished(job_id: str, status: str, **fields: object) -> bool:
    """Any terminal transition (done/error/cancelled) — the one call site
    that stamps `finished_at`, so `finished_at - started_at` is a meaningful
    duration for every job kind. Prefer this over `update_job(status=...)`
    for a job's last update."""
    if status not in job_states.TERMINAL_STATUSES:
        raise ValueError(f"not a terminal status: {status!r}")
    unsupported = set(fields).difference(_JOB_FIELDS)
    if unsupported:
        raise ValueError(f"Unsupported job fields: {sorted(unsupported)}")
    now = _now()
    assignments = "".join(f", {field} = ?" for field in fields)
    values = [fields[field] for field in fields]
    with _connect() as conn:
        cursor = conn.execute(
            f"UPDATE jobs SET status = ?, finished_at = ?, updated_at = ?, "
            f"pause_requested = 0, cancel_requested = 0, eta_seconds = NULL{assignments} WHERE id = ?",
            (status, now, now, *values, job_id),
        )
    return cursor.rowcount > 0


def mark_job_paused(job_id: str, status_text: str = "Paused") -> bool:
    """Persist the non-terminal pause state for a resumable transfer."""
    now = _now()
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE jobs SET status = ?, status_text = ?, error = NULL, "
            "pause_requested = 0, cancel_requested = 0, finished_at = NULL, updated_at = ? "
            "WHERE id = ? AND status IN (?, ?)",
            (job_states.PAUSED, status_text, now, job_id, job_states.QUEUED, job_states.RUNNING),
        )
    return cursor.rowcount > 0


def job_cancel_requested(job_id: str) -> bool:
    """Cheap poll target for a running job's own loop — a single-column
    lookup rather than the full `get_job` row."""
    with _connect() as conn:
        row = conn.execute("SELECT cancel_requested FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return bool(row and row["cancel_requested"])


def job_pause_requested(job_id: str) -> bool:
    """Cheap poll target for a running resumable transfer."""
    with _connect() as conn:
        row = conn.execute("SELECT pause_requested FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return bool(row and row["pause_requested"])


def request_job_cancel(job_id: str, user_id: str | None = None) -> str | None:
    """Flags a job for cooperative cancellation. Returns the job's status at
    the time of the request, or None if it doesn't exist / isn't owned by
    `user_id`. Only queued/running jobs actually get flagged — cancelling a
    job that already reached a terminal status is a deliberate no-op (the
    caller can tell by checking the returned status), not an error."""
    with _connect() as conn:
        if user_id is None:
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT status FROM jobs WHERE id = ? AND user_id = ?",
                (job_id, user_id),
            ).fetchone()
        if row is None:
            return None
        if row["status"] in job_states.ACTIVE_STATUSES:
            conn.execute(
                "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                (_now(), job_id),
            )
        elif row["status"] == job_states.PAUSED:
            conn.execute(
                "UPDATE jobs SET status = ?, error = NULL, finished_at = ?, "
                "pause_requested = 0, cancel_requested = 0, updated_at = ? WHERE id = ?",
                (job_states.CANCELLED, _now(), _now(), job_id),
            )
    return row["status"]


def request_job_pause(job_id: str, user_id: str | None = None) -> str | None:
    """Request a cooperative pause and return the observed job status.

    Queued jobs can transition immediately. Running jobs retain their worker
    until the next bounded transfer chunk, at which point ``run_job`` records
    ``paused`` and leaves the partial file available for resume.
    """
    with _connect() as conn:
        if user_id is None:
            row = conn.execute("SELECT status, resumable FROM jobs WHERE id = ?", (job_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT status, resumable FROM jobs WHERE id = ? AND user_id = ?",
                (job_id, user_id),
            ).fetchone()
        if row is None:
            return None
        if row["resumable"] and row["status"] == job_states.QUEUED:
            conn.execute(
                "UPDATE jobs SET status = ?, status_text = ?, pause_requested = 0, "
                "cancel_requested = 0, updated_at = ? WHERE id = ? AND status = ?",
                (job_states.PAUSED, "Paused", _now(), job_id, job_states.QUEUED),
            )
        elif row["resumable"] and row["status"] == job_states.RUNNING:
            conn.execute(
                "UPDATE jobs SET pause_requested = 1, updated_at = ? WHERE id = ? AND status = ?",
                (_now(), job_id, job_states.RUNNING),
            )
        current = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return current["status"] if current else row["status"]


def requeue_job(job_id: str, user_id: str | None = None) -> dict | None:
    """Requeue a resumable transfer after pause, interruption, or failure."""
    with _connect() as conn:
        where = "id = ?"
        values: list[object] = [job_id]
        if user_id is not None:
            where += " AND user_id = ?"
            values.append(user_id)
        row = conn.execute(f"SELECT * FROM jobs WHERE {where}", values).fetchone()
        if row is None or not row["resumable"] or row["status"] not in job_states.RESUMABLE_STATUSES:
            return None
        conn.execute(
            "UPDATE jobs SET status = ?, error = NULL, status_text = ?, finished_at = NULL, "
            "cancel_requested = 0, pause_requested = 0, updated_at = ? WHERE id = ?",
            (job_states.QUEUED, "Queued", _now(), job_id),
        )
        updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(updated) if updated else None


def delete_job(job_id: str, user_id: str | None = None) -> bool:
    """Remove queue metadata only after a job is no longer active.

    This never deletes model files, generated artifacts, or Library content.
    """
    with _connect() as conn:
        where = "id = ? AND status IN (?, ?, ?, ?)"
        values: list[object] = [job_id, *job_states.TERMINAL_STATUSES]
        if user_id is not None:
            where += " AND user_id = ?"
            values.append(user_id)
        cursor = conn.execute(f"DELETE FROM jobs WHERE {where}", values)
    return cursor.rowcount > 0


# --- Model Library assets --------------------------------------------------

_MODEL_ASSET_JSON_FIELDS = frozenset(
    {"files", "content_identity", "capabilities", "hardware", "trigger_words"}
)


def _decode_model_asset(row: sqlite3.Row | dict) -> dict:
    """Convert the compact SQLite representation to the client shape."""

    item = dict(row)
    for field, column, fallback in (
        ("files", "files_json", []),
        ("content_identity", "content_identity_json", {}),
        ("capabilities", "capabilities_json", []),
        ("hardware", "hardware_json", {}),
        ("trigger_words", "trigger_words_json", []),
    ):
        try:
            value = json.loads(item.pop(column))
        except (TypeError, ValueError, json.JSONDecodeError):
            value = fallback
        if field == "files" and not isinstance(value, list):
            value = []
        if field == "content_identity" and not isinstance(value, dict):
            value = {}
        if field == "capabilities" and not isinstance(value, list):
            value = []
        if field == "hardware" and not isinstance(value, dict):
            value = {}
        if field == "trigger_words" and not isinstance(value, list):
            value = []
        item[field] = value
    item["files"] = [file for file in item["files"] if isinstance(file, dict)]
    item["capabilities"] = [value for value in item["capabilities"] if isinstance(value, str)]
    item["trigger_words"] = [value for value in item["trigger_words"] if isinstance(value, str)]
    return item


def _normalize_model_asset(asset: dict[str, object]) -> dict[str, object]:
    """Validate and normalize the JSON fields shared by insert and upsert."""

    required = ("id", "user_id", "kind", "key", "label", "ownership", "root_path")
    missing = [field for field in required if not str(asset.get(field) or "").strip()]
    if missing:
        raise ValueError(f"missing model asset fields: {', '.join(missing)}")
    kind = str(asset["kind"]).strip().casefold()
    if kind not in {"chat", "image", "video", "lora"}:
        raise ValueError("model asset kind is invalid")
    ownership = str(asset["ownership"]).strip().casefold()
    if ownership not in {"managed", "connected"}:
        raise ValueError("model asset ownership is invalid")
    metadata_status = str(asset.get("metadata_status") or "imported").strip().casefold()
    if metadata_status not in {"supported", "imported", "unavailable", "missing"}:
        raise ValueError("model asset metadata status is invalid")
    files = asset.get("files", [])
    content_identity = asset.get("content_identity", {})
    capabilities = asset.get("capabilities", [])
    hardware = asset.get("hardware", {})
    trigger_words = asset.get("trigger_words", [])
    if (
        not isinstance(files, list)
        or not isinstance(content_identity, dict)
        or not isinstance(capabilities, list)
        or not isinstance(hardware, dict)
        or not isinstance(trigger_words, list)
    ):
        raise ValueError("model asset metadata has an invalid JSON field")
    normalized = dict(asset)
    normalized.update(
        {
            "user_id": str(asset["user_id"]),
            "kind": kind,
            "ownership": ownership,
            "metadata_status": metadata_status,
            "files": files,
            "content_identity": content_identity,
            "capabilities": capabilities,
            "hardware": hardware,
            "trigger_words": trigger_words,
        }
    )
    return normalized


def _model_asset_values(asset: dict[str, object], now: str, *, asset_id: str | None = None) -> tuple[object, ...]:
    """Return the SQLite values for a validated asset record."""

    return (
        asset_id or str(asset["id"]),
        str(asset["user_id"]),
        str(asset["kind"]),
        str(asset["key"]),
        str(asset["label"]),
        asset.get("version"),
        asset.get("source_url"),
        asset.get("source_revision"),
        asset.get("license_identifier"),
        asset.get("license_url"),
        asset.get("attribution"),
        str(asset["ownership"]),
        str(asset["root_path"]),
        json.dumps(asset["files"], separators=(",", ":")),
        json.dumps(asset["content_identity"], separators=(",", ":")),
        json.dumps(asset["capabilities"], separators=(",", ":")),
        json.dumps(asset["hardware"], separators=(",", ":")),
        str(asset["metadata_status"]),
        asset.get("lora_family"),
        asset.get("base_model_key"),
        json.dumps(asset["trigger_words"], separators=(",", ":")),
        asset.get("default_strength"),
        now,
        now,
    )


def create_model_asset(asset: dict[str, object]) -> dict:
    """Insert one explicit asset record and return its normalized shape."""

    normalized = _normalize_model_asset(asset)
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO model_assets ("
            "id, user_id, kind, key, label, version, source_url, source_revision, "
            "license_identifier, license_url, attribution, ownership, root_path, files_json, "
            "content_identity_json, capabilities_json, hardware_json, metadata_status, lora_family, base_model_key, "
            "trigger_words_json, default_strength, created_at, updated_at"
            ") VALUES (" + ", ".join("?" for _ in range(24)) + ")",
            _model_asset_values(normalized, now),
        )
        row = conn.execute("SELECT * FROM model_assets WHERE id = ?", (str(normalized["id"]),)).fetchone()
    return _decode_model_asset(row) if row else {}


def find_model_asset_by_identity(
    kind: str,
    key: str,
    root_path: str,
    user_id: str = "local",
) -> dict | None:
    """Find the owner-scoped row for one logical asset location."""

    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM model_assets WHERE user_id = ? AND kind = ? AND key = ? AND root_path = ?",
            (user_id.strip() or "local", kind, key, root_path),
        ).fetchone()
    return _decode_model_asset(row) if row else None


def upsert_model_asset(asset: dict[str, object]) -> dict:
    """Insert or reconcile one logical asset without changing its stable id.

    A retry can observe a changed file manifest, so the deterministic manifest
    id is not the conflict key.  The durable identity is the owner/kind/key/
    root tuple; keeping the existing row id preserves references and guards.
    """

    normalized = _normalize_model_asset(asset)
    now = _now()
    owner = str(normalized["user_id"])
    kind = str(normalized["kind"])
    key = str(normalized["key"])
    root_path = str(normalized["root_path"])
    with _connect() as conn:
        conn.execute(
            "INSERT INTO model_assets ("
            "id, user_id, kind, key, label, version, source_url, source_revision, "
            "license_identifier, license_url, attribution, ownership, root_path, files_json, "
            "content_identity_json, capabilities_json, hardware_json, metadata_status, lora_family, base_model_key, "
            "trigger_words_json, default_strength, created_at, updated_at"
            ") VALUES (" + ", ".join("?" for _ in range(24)) + ") "
            "ON CONFLICT(user_id, kind, key, root_path) DO UPDATE SET "
            "label = excluded.label, version = excluded.version, source_url = excluded.source_url, "
            "source_revision = excluded.source_revision, license_identifier = excluded.license_identifier, "
            "license_url = excluded.license_url, attribution = excluded.attribution, "
            "ownership = excluded.ownership, files_json = excluded.files_json, "
            "content_identity_json = excluded.content_identity_json, "
            "capabilities_json = excluded.capabilities_json, hardware_json = excluded.hardware_json, "
            "metadata_status = excluded.metadata_status, lora_family = excluded.lora_family, "
            "base_model_key = excluded.base_model_key, trigger_words_json = excluded.trigger_words_json, "
            "default_strength = excluded.default_strength, updated_at = excluded.updated_at",
            _model_asset_values(normalized, now),
        )
        row = conn.execute(
            "SELECT * FROM model_assets WHERE user_id = ? AND kind = ? AND key = ? AND root_path = ?",
            (owner, kind, key, root_path),
        ).fetchone()
    return _decode_model_asset(row) if row else {}


def list_model_assets(user_id: str = "local") -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM model_assets WHERE user_id = ? "
            "ORDER BY CASE kind WHEN 'chat' THEN 0 WHEN 'image' THEN 1 WHEN 'video' THEN 2 ELSE 3 END, "
            "label COLLATE NOCASE, id",
            (user_id.strip() or "local",),
        ).fetchall()
    return [_decode_model_asset(row) for row in rows]


def get_model_asset(asset_id: str, user_id: str = "local") -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM model_assets WHERE id = ? AND user_id = ?",
            (asset_id, user_id.strip() or "local"),
        ).fetchone()
    return _decode_model_asset(row) if row else None


def find_model_asset_by_file_hash(
    sha256: str,
    user_id: str = "local",
    *,
    exclude_id: str | None = None,
) -> dict | None:
    """Find an owner-scoped asset containing one exact file digest.

    The inventory deliberately stores file metadata as JSON because the
    number of files per model is small and the table is an application-owned
    catalog, not a bulk content index.  Decode candidates in Python rather
    than using a substring query so a prefix collision cannot mark an import
    as a duplicate.
    """

    digest = str(sha256 or "").strip().casefold()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        return None
    for asset in list_model_assets(user_id):
        if exclude_id and asset.get("id") == exclude_id:
            continue
        for file in asset.get("files", []):
            if isinstance(file, dict) and str(file.get("sha256") or "").casefold() == digest:
                return asset
    return None


def update_model_asset_metadata(
    asset_id: str,
    user_id: str = "local",
    **fields: object,
) -> dict | None:
    """Update user-editable asset metadata without changing its location."""

    allowed = {
        "label", "version", "source_url", "source_revision", "license_identifier",
        "license_url", "attribution", "metadata_status", "lora_family", "base_model_key",
        "default_strength", "trigger_words_json", "capabilities_json", "hardware_json",
    }
    update = {key: value for key, value in fields.items() if key in allowed}
    if not update:
        return get_model_asset(asset_id, user_id)
    if "metadata_status" in update and str(update["metadata_status"]).casefold() not in {
        "supported", "imported", "unavailable", "missing",
    }:
        raise ValueError("model asset metadata status is invalid")
    now = _now()
    with _connect() as conn:
        assignments = ", ".join(f"{key} = ?" for key in update)
        conn.execute(
            f"UPDATE model_assets SET {assignments}, updated_at = ? "
            "WHERE id = ? AND user_id = ?",
            (*update.values(), now, asset_id, user_id.strip() or "local"),
        )
        row = conn.execute(
            "SELECT * FROM model_assets WHERE id = ? AND user_id = ?",
            (asset_id, user_id.strip() or "local"),
        ).fetchone()
    return _decode_model_asset(row) if row else None


def delete_model_asset(asset_id: str, user_id: str = "local") -> bool:
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM model_assets WHERE id = ? AND user_id = ?",
            (asset_id, user_id.strip() or "local"),
        )
    return cursor.rowcount == 1


def update_model_asset_location(
    asset_id: str,
    root_path: str,
    files: list[dict],
    user_id: str = "local",
    *,
    ownership: str | None = None,
) -> dict | None:
    now = _now()
    if ownership is not None and ownership not in {"managed", "connected"}:
        raise ValueError("model asset ownership is invalid")
    with _connect() as conn:
        if ownership is None:
            conn.execute(
                "UPDATE model_assets SET root_path = ?, files_json = ?, updated_at = ? "
                "WHERE id = ? AND user_id = ?",
                (
                    root_path,
                    json.dumps(files, separators=(",", ":")),
                    now,
                    asset_id,
                    user_id.strip() or "local",
                ),
            )
        else:
            conn.execute(
                "UPDATE model_assets SET root_path = ?, files_json = ?, ownership = ?, updated_at = ? "
                "WHERE id = ? AND user_id = ?",
                (
                    root_path,
                    json.dumps(files, separators=(",", ":")),
                    ownership,
                    now,
                    asset_id,
                    user_id.strip() or "local",
                ),
            )
        row = conn.execute(
            "SELECT * FROM model_assets WHERE id = ? AND user_id = ?",
            (asset_id, user_id.strip() or "local"),
        ).fetchone()
    return _decode_model_asset(row) if row else None


def model_asset_references(asset: dict[str, object], user_id: str = "local") -> list[dict[str, str]]:
    """Return durable references for a Model Library confirmation preview.

    The result intentionally contains categories and safe labels rather than
    prompts, messages, or other user text.  Historical conversations and
    generated artifacts are informational references: removing their source
    model must not delete or strand those records.  Callers that mutate model
    storage should use :func:`blocking_model_asset_references` for the smaller
    set of references that still requires an action first.
    """
    owner = user_id.strip() or "local"
    key = str(asset.get("key") or "")
    kind = str(asset.get("kind") or "")
    asset_id = str(asset.get("id") or "")
    references: list[dict[str, str]] = []

    with _connect() as conn:
        settings = conn.execute(
            "SELECT key, value FROM settings WHERE key IN ('chat_model', 'image_model', 'video_model')"
        ).fetchall()
        for row in settings:
            expected_kind = row["key"].removesuffix("_model")
            if expected_kind == kind and row["value"] == key:
                references.append({"type": "default", "label": f"Default {expected_kind} model"})

        sessions = conn.execute(
            "SELECT id FROM chat_sessions WHERE user_id = ? AND model = ? LIMIT 25",
            (owner, key),
        ).fetchall()
        references.extend(
            {"type": "conversation", "label": "Conversation history references this model"}
            for _ in sessions
        )

        generations = conn.execute(
            "SELECT id FROM generations WHERE user_id = ? AND model = ? LIMIT 25",
            (owner, key),
        ).fetchall()
        references.extend(
            {"type": "artifact", "label": "Generated artifacts reference this model"}
            for _ in generations
        )

        characters = conn.execute(
            "SELECT id FROM characters WHERE user_id = ? AND model_override = ? LIMIT 25",
            (owner, key),
        ).fetchall()
        references.extend(
            {"type": "character", "label": "A character uses this model"}
            for _ in characters
        )

        jobs = conn.execute(
            "SELECT id FROM jobs WHERE user_id = ? AND status IN (?, ?) "
            "AND (model = ? OR model = ? OR model = ? OR model = ? OR params_json LIKE ? OR params_json LIKE ?) LIMIT 25",
            (
                owner,
                job_states.QUEUED,
                job_states.RUNNING,
                key,
                f"{kind}:{key}",
                f"catalog:{key}",
                f"asset:{asset_id}",
                f"%{key}%",
                f"%{asset_id}%",
            ),
        ).fetchall()
        references.extend(
            {"type": "in-progress", "label": "An active transfer or generation is using this asset"}
            for _ in jobs
        )

        if kind == "lora":
            # The durable character stack uses the logical LoRA id derived
            # from its ComfyUI-relative filename, while Model Library assets
            # use a content/location id. Check both forms conservatively.
            lora_ids = {asset_id}
            try:
                from api import image_loras

                for file in asset.get("files", []):
                    if isinstance(file, dict):
                        relative = str(file.get("relative_path") or "").replace("\\", "/")
                        if relative.casefold().startswith("loras/"):
                            relative = relative[6:]
                        if relative:
                            lora_ids.add(image_loras._logical_id(relative))
            except ImportError:
                pass
            defaults = []
            for lora_id in lora_ids:
                defaults.extend(
                    conn.execute(
                        "SELECT character_id FROM character_lora_defaults "
                        "WHERE character_id IN (SELECT id FROM characters WHERE user_id = ?) "
                        "AND stack_json LIKE ? LIMIT 25",
                        (owner, f"%{lora_id}%"),
                    ).fetchall()
                )
            references.extend(
                {"type": "character-default", "label": "A character has this LoRA in its defaults"}
                for _ in defaults
            )
            lora_generations: list[sqlite3.Row] = []
            for lora_id in lora_ids:
                lora_generations.extend(
                    conn.execute(
                        "SELECT id FROM generations WHERE user_id = ? AND params_json LIKE ? LIMIT 25",
                        (owner, f"%{lora_id}%"),
                    ).fetchall()
                )
            references.extend(
                {"type": "artifact", "label": "Generated artifacts reference this LoRA"}
                for _ in lora_generations
            )

    # Keep each guard category once; callers only need an actionable reason.
    unique: dict[str, dict[str, str]] = {}
    for item in references:
        unique.setdefault(item["type"], item)
    return list(unique.values())


# Historical rows are safe to preserve while removing an asset.  Defaults,
# character selections, and live work need an explicit switch/stop first so a
# future turn cannot attempt to load a file that the user just removed.
MODEL_ASSET_BLOCKING_REFERENCE_TYPES = frozenset(
    {"default", "character", "character-default", "in-progress"}
)


def blocking_model_asset_references(
    asset: dict[str, object], user_id: str = "local"
) -> list[dict[str, str]]:
    """Return references that must be cleared before moving/removing files."""

    return [
        reference
        for reference in model_asset_references(asset, user_id)
        if reference.get("type") in MODEL_ASSET_BLOCKING_REFERENCE_TYPES
    ]


def get_job(job_id: str, user_id: str | None = None) -> dict | None:
    with _connect() as conn:
        if user_id is None:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM jobs WHERE id = ? AND user_id = ?",
                (job_id, user_id),
            ).fetchone()
    return dict(row) if row else None


def list_jobs(
    user_id: str | None = None,
    *,
    kinds: frozenset[str] | set[str] | tuple[str, ...] | None = None,
    statuses: frozenset[str] | set[str] | tuple[str, ...] | None = None,
    resumable: bool | None = None,
    limit: int = 100,
) -> list[dict]:
    """List owner-scoped jobs with active work ordered ahead of history."""
    clauses: list[str] = []
    values: list[object] = []
    if user_id is not None:
        clauses.append("user_id = ?")
        values.append(user_id)
    if kinds:
        ordered = tuple(sorted(kinds))
        clauses.append(f"kind IN ({','.join('?' for _ in ordered)})")
        values.extend(ordered)
    if statuses:
        ordered = tuple(sorted(statuses))
        clauses.append(f"status IN ({','.join('?' for _ in ordered)})")
        values.extend(ordered)
    if resumable is not None:
        clauses.append("resumable = ?")
        values.append(int(resumable))
    bounded_limit = max(1, min(int(limit), 500))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs "
            f"{where} ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 "
            "WHEN 'paused' THEN 2 WHEN 'error' THEN 3 WHEN 'interrupted' THEN 4 "
            "WHEN 'cancelled' THEN 5 WHEN 'done' THEN 6 ELSE 7 END, updated_at DESC LIMIT ?",
            (*values, bounded_limit),
        ).fetchall()
    return [dict(row) for row in rows]


def list_queue_jobs(user_id: str = "local", limit: int = 100) -> list[dict]:
    return list_jobs(user_id.strip() or "local", kinds=TRANSFER_JOB_KINDS, limit=limit)


def job_activity_counts(user_id: str = "local") -> dict[str, int]:
    """Count active durable work for updater gating and the queue summary."""
    owner = user_id.strip() or "local"
    with _connect() as conn:
        row = conn.execute(
            "SELECT "
            "SUM(CASE WHEN status IN (?, ?) THEN 1 ELSE 0 END) AS active_jobs, "
            "SUM(CASE WHEN kind IN (?, ?, ?, ?) AND status IN (?, ?) THEN 1 ELSE 0 END) AS active_transfers "
            "FROM jobs WHERE user_id = ?",
            (
                job_states.QUEUED,
                job_states.RUNNING,
                "model_download",
                "model_catalog_download",
                "library_move",
                "model_asset_move",
                job_states.QUEUED,
                job_states.RUNNING,
                owner,
            ),
        ).fetchone()
    return {
        "active_jobs": int(row["active_jobs"] or 0) if row else 0,
        "active_transfers": int(row["active_transfers"] or 0) if row else 0,
    }


# --- settings ----------------------------------------------------------------

def seed_setting_defaults(defaults: dict[str, str]):
    """INSERT OR IGNORE so an existing user-edited value is never clobbered
    on restart — only fills in keys that have never been set."""
    with _connect() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            list(defaults.items()),
        )


def get_settings(keys: list[str]) -> dict[str, str]:
    with _connect() as conn:
        placeholders = ",".join("?" for _ in keys)
        rows = conn.execute(f"SELECT key, value FROM settings WHERE key IN ({placeholders})", keys).fetchall()
    return {r["key"]: r["value"] for r in rows}


def set_settings(values: dict[str, str]):
    with _connect() as conn:
        conn.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            list(values.items()),
        )


# --- local workspaces -------------------------------------------------------

def create_or_touch_workspace(user_id: str, relative_path: str, name: str) -> dict:
    now = _now()
    workspace_id = uuid.uuid4().hex
    with _connect() as conn:
        existing = conn.execute(
            "SELECT id FROM workspaces WHERE user_id = ? AND relative_path = ?",
            (user_id, relative_path),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO workspaces "
                "(id, user_id, relative_path, name, created_at, last_opened_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (workspace_id, user_id, relative_path, name, now, now),
            )
        else:
            workspace_id = str(existing["id"])
            conn.execute(
                "UPDATE workspaces SET name = ?, last_opened_at = ? "
                "WHERE id = ? AND user_id = ?",
                (name, now, workspace_id, user_id),
            )
        row = conn.execute(
            "SELECT id, user_id, relative_path, name, created_at, last_opened_at "
            "FROM workspaces WHERE id = ? AND user_id = ?",
            (workspace_id, user_id),
        ).fetchone()
        return dict(row)


def list_workspaces(user_id: str) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, user_id, relative_path, name, created_at, last_opened_at "
            "FROM workspaces WHERE user_id = ? ORDER BY last_opened_at DESC",
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_workspace(workspace_id: str, user_id: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, user_id, relative_path, name, created_at, last_opened_at "
            "FROM workspaces WHERE id = ? AND user_id = ?",
            (workspace_id, user_id),
        ).fetchone()
        return dict(row) if row else None


def touch_workspace(workspace_id: str, user_id: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE workspaces SET last_opened_at = ? WHERE id = ? AND user_id = ?",
            (_now(), workspace_id, user_id),
        )
        return cursor.rowcount == 1


def delete_workspace(workspace_id: str, user_id: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM workspaces WHERE id = ? AND user_id = ?",
            (workspace_id, user_id),
        )
        return cursor.rowcount == 1


def get_active_workspace_id(user_id: str) -> str | None:
    key = f"workspace.active.{user_id}"
    return get_settings([key]).get(key)


def set_active_workspace_id(user_id: str, workspace_id: str | None) -> None:
    key = f"workspace.active.{user_id}"
    set_settings({key: workspace_id or ""})


# --- workspace intelligence index ----------------------------------------

def get_workspace_index_meta(workspace_id: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT workspace_id, status, scanned_files, indexed_files, symbol_count, "
            "started_at, completed_at, error FROM workspace_index_meta WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
        return dict(row) if row else None


def set_workspace_index_meta(workspace_id: str, **values: object) -> dict:
    allowed = {
        "status", "scanned_files", "indexed_files", "symbol_count",
        "started_at", "completed_at", "error",
    }
    update = {key: value for key, value in values.items() if key in allowed}
    if not update:
        current = get_workspace_index_meta(workspace_id)
        return current or {
            "workspace_id": workspace_id,
            "status": "idle",
            "scanned_files": 0,
            "indexed_files": 0,
            "symbol_count": 0,
            "started_at": None,
            "completed_at": None,
            "error": None,
        }
    with _connect() as conn:
        existing = conn.execute(
            "SELECT workspace_id FROM workspace_index_meta WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
        if existing is None:
            defaults: dict[str, object] = {
                "status": "idle",
                "scanned_files": 0,
                "indexed_files": 0,
                "symbol_count": 0,
                "started_at": None,
                "completed_at": None,
                "error": None,
            }
            defaults.update(update)
            conn.execute(
                "INSERT INTO workspace_index_meta "
                "(workspace_id, status, scanned_files, indexed_files, symbol_count, started_at, completed_at, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    workspace_id,
                    defaults["status"],
                    defaults["scanned_files"],
                    defaults["indexed_files"],
                    defaults["symbol_count"],
                    defaults["started_at"],
                    defaults["completed_at"],
                    defaults["error"],
                ),
            )
        else:
            assignments = ", ".join(f"{key} = ?" for key in update)
            conn.execute(
                f"UPDATE workspace_index_meta SET {assignments} WHERE workspace_id = ?",
                (*update.values(), workspace_id),
            )
        row = conn.execute(
            "SELECT workspace_id, status, scanned_files, indexed_files, symbol_count, "
            "started_at, completed_at, error FROM workspace_index_meta WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
        return dict(row)


def clear_workspace_index_files(workspace_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM workspace_index_files WHERE workspace_id = ?", (workspace_id,))


def upsert_workspace_index_file(
    workspace_id: str,
    path: str,
    sha256: str,
    language: str,
    size: int,
    symbols_json: str,
) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO workspace_index_files "
            "(workspace_id, path, sha256, language, size, symbols_json, indexed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(workspace_id, path) DO UPDATE SET "
            "sha256 = excluded.sha256, language = excluded.language, size = excluded.size, "
            "symbols_json = excluded.symbols_json, indexed_at = excluded.indexed_at",
            (workspace_id, path, sha256, language, size, symbols_json, _now()),
        )


def get_workspace_index_file(workspace_id: str, path: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT workspace_id, path, sha256, language, size, symbols_json, indexed_at "
            "FROM workspace_index_files WHERE workspace_id = ? AND path = ?",
            (workspace_id, path),
        ).fetchone()
        return dict(row) if row is not None else None


def delete_missing_workspace_index_files(workspace_id: str, paths: list[str]) -> None:
    with _connect() as conn:
        if not paths:
            conn.execute("DELETE FROM workspace_index_files WHERE workspace_id = ?", (workspace_id,))
            return
        keep = set(paths)
        existing = [
            row["path"]
            for row in conn.execute(
                "SELECT path FROM workspace_index_files WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchall()
        ]
        stale = [path for path in existing if path not in keep]
        for offset in range(0, len(stale), 500):
            batch = stale[offset : offset + 500]
            placeholders = ",".join("?" for _ in batch)
            conn.execute(
                f"DELETE FROM workspace_index_files WHERE workspace_id = ? AND path IN ({placeholders})",
                (workspace_id, *batch),
            )


def list_workspace_index_files(workspace_id: str) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT workspace_id, path, sha256, language, size, symbols_json, indexed_at "
            "FROM workspace_index_files WHERE workspace_id = ? ORDER BY path",
            (workspace_id,),
        ).fetchall()
        return [dict(row) for row in rows]


# --- image LoRA library ----------------------------------------------------

def sync_image_lora_files(files: list[dict]) -> None:
    """Register newly discovered ComfyUI LoRA files without overwriting metadata."""
    now = _now()
    with _connect() as conn:
        for item in files:
            raw_trigger_words = item.get("trigger_words_json")
            if isinstance(raw_trigger_words, str):
                try:
                    parsed_trigger_words = json.loads(raw_trigger_words)
                except (TypeError, ValueError, json.JSONDecodeError):
                    parsed_trigger_words = []
            else:
                parsed_trigger_words = item.get("trigger_words", [])
            trigger_words = (
                [value.strip() for value in parsed_trigger_words if isinstance(value, str) and value.strip()]
                if isinstance(parsed_trigger_words, list)
                else []
            )
            raw_strength = item.get("default_strength", 1.0)
            try:
                default_strength = float(raw_strength)
            except (TypeError, ValueError):
                default_strength = 1.0
            if not math.isfinite(default_strength) or not -2.0 <= default_strength <= 2.0:
                default_strength = 1.0
            conn.execute(
                "INSERT OR IGNORE INTO image_loras "
                "(id, file_name, label, family, trigger_words_json, default_strength, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item["id"],
                    item["file_name"],
                    item["label"],
                    item["family"],
                    json.dumps(trigger_words, separators=(",", ":")),
                    default_strength,
                    now,
                    now,
                ),
            )


def list_image_loras() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, file_name, label, family, trigger_words_json, default_strength, "
            "created_at, updated_at FROM image_loras ORDER BY label COLLATE NOCASE, id"
        ).fetchall()
    result: list[dict] = []
    for row in rows:
        item = dict(row)
        try:
            triggers = json.loads(item.pop("trigger_words_json"))
        except (TypeError, ValueError):
            triggers = []
        item["trigger_words"] = (
            [value for value in triggers if isinstance(value, str)]
            if isinstance(triggers, list)
            else []
        )
        result.append(item)
    return result


def update_image_lora(lora_id: str, fields: dict[str, object]) -> dict | None:
    allowed = {"label", "family", "trigger_words_json", "default_strength"}
    unsupported = set(fields).difference(allowed)
    if unsupported:
        raise ValueError(f"Unsupported LoRA fields: {sorted(unsupported)}")
    if not fields:
        return next((item for item in list_image_loras() if item["id"] == lora_id), None)
    assignments = ", ".join(f"{field} = ?" for field in fields)
    with _connect() as conn:
        cursor = conn.execute(
            f"UPDATE image_loras SET {assignments}, updated_at = ? WHERE id = ?",
            (*fields.values(), _now(), lora_id),
        )
        if cursor.rowcount == 0:
            return None
    return next((item for item in list_image_loras() if item["id"] == lora_id), None)


def replace_character_lora_defaults(
    character_id: str,
    user_id: str,
    defaults: dict[str, list[dict]],
) -> bool:
    now = _now()
    with _connect() as conn:
        if not _character_owned(conn, character_id, user_id):
            return False
        conn.execute("DELETE FROM character_lora_defaults WHERE character_id = ?", (character_id,))
        for family, stack in defaults.items():
            if not stack:
                continue
            conn.execute(
                "INSERT INTO character_lora_defaults (character_id, family, stack_json, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (character_id, family, json.dumps(stack, separators=(",", ":")), now),
            )
        conn.execute("UPDATE characters SET updated_at = ? WHERE id = ?", (now, character_id))
    return True


# --- character agents ------------------------------------------------------

def _character_lora_defaults(conn: sqlite3.Connection, character_id: str) -> dict[str, list[dict]]:
    rows = conn.execute(
        "SELECT family, stack_json FROM character_lora_defaults "
        "WHERE character_id = ? ORDER BY family",
        (character_id,),
    ).fetchall()
    defaults: dict[str, list[dict]] = {}
    for row in rows:
        try:
            stack = json.loads(row["stack_json"])
        except (TypeError, ValueError):
            stack = []
        if isinstance(stack, list):
            defaults[row["family"]] = [item for item in stack if isinstance(item, dict)]
    return defaults


def _character_dict(row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict:
    character = dict(row)
    character["allow_web_search"] = bool(character["allow_web_search"])
    character["allow_web_fetch"] = bool(character["allow_web_fetch"])
    try:
        allowed_urls = json.loads(character.pop("allowed_mcp_urls_json"))
    except (TypeError, ValueError):
        allowed_urls = []
    character["allowed_mcp_urls"] = (
        [value for value in allowed_urls if isinstance(value, str)]
        if isinstance(allowed_urls, list)
        else []
    )
    character["lora_defaults"] = (
        _character_lora_defaults(conn, character["id"]) if conn is not None else {}
    )
    return character


def create_character(
    user_id: str,
    *,
    name: str,
    role: str,
    goal: str,
    backstory: str,
    style_instructions: str,
    model_override: str | None,
    allow_web_search: bool,
    allow_web_fetch: bool,
    allowed_mcp_urls: list[str],
    import_source: str | None = None,
    lora_defaults: dict[str, list[dict]] | None = None,
) -> dict:
    character_id = uuid.uuid4().hex
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO characters "
            "(id, user_id, name, role, goal, backstory, style_instructions, model_override, "
            "allow_web_search, allow_web_fetch, allowed_mcp_urls_json, import_source, "
            "archived_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
            (
                character_id,
                user_id,
                name,
                role,
                goal,
                backstory,
                style_instructions,
                model_override,
                1 if allow_web_search else 0,
                1 if allow_web_fetch else 0,
                json.dumps(allowed_mcp_urls, separators=(",", ":")),
                import_source,
                now,
                now,
            ),
        )
        for family, stack in (lora_defaults or {}).items():
            conn.execute(
                "INSERT INTO character_lora_defaults (character_id, family, stack_json, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (character_id, family, json.dumps(stack, separators=(",", ":")), now),
            )
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
        return _character_dict(row, conn)


def list_characters(user_id: str, include_archived: bool = False) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM characters WHERE user_id = ? "
            + ("" if include_archived else "AND archived_at IS NULL ")
            + "ORDER BY archived_at IS NOT NULL, updated_at DESC, name COLLATE NOCASE",
            (user_id,),
        ).fetchall()
        return [_character_dict(row, conn) for row in rows]


def get_character(character_id: str, user_id: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM characters WHERE id = ? AND user_id = ?",
            (character_id, user_id),
        ).fetchone()
        return _character_dict(row, conn) if row is not None else None


def get_character_by_import_source(user_id: str, import_source: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM characters WHERE user_id = ? AND import_source = ?",
            (user_id, import_source),
        ).fetchone()
        return _character_dict(row, conn) if row is not None else None


_CHARACTER_UPDATE_FIELDS = frozenset(
    {
        "name",
        "role",
        "goal",
        "backstory",
        "style_instructions",
        "model_override",
        "allow_web_search",
        "allow_web_fetch",
        "allowed_mcp_urls_json",
    }
)


def update_character(character_id: str, user_id: str, fields: dict[str, object]) -> dict | None:
    unsupported = set(fields).difference(_CHARACTER_UPDATE_FIELDS)
    if unsupported:
        raise ValueError(f"Unsupported character fields: {sorted(unsupported)}")
    if not fields:
        return get_character(character_id, user_id)
    assignments = ", ".join(f"{field} = ?" for field in fields)
    with _connect() as conn:
        cursor = conn.execute(
            f"UPDATE characters SET {assignments}, updated_at = ? WHERE id = ? AND user_id = ?",
            (*fields.values(), _now(), character_id, user_id),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
        return _character_dict(row, conn)


def set_character_avatar_updated_at(
    character_id: str,
    user_id: str,
    avatar_updated_at: str | None,
) -> dict | None:
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE characters SET avatar_updated_at = ?, updated_at = ? "
            "WHERE id = ? AND user_id = ?",
            (avatar_updated_at, _now(), character_id, user_id),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
        return _character_dict(row, conn)


def set_character_archived(character_id: str, user_id: str, archived: bool) -> dict | None:
    now = _now()
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE characters SET archived_at = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            (now if archived else None, now, character_id, user_id),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
        return _character_dict(row, conn)


def delete_character(character_id: str, user_id: str) -> bool:
    """Permanently delete one owned character.

    Foreign keys cascade its durable notes and clear the character link on
    historical chat sessions without deleting any chat messages.
    """
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM characters WHERE id = ? AND user_id = ?",
            (character_id, user_id),
        )
    return cursor.rowcount > 0


def _character_owned(conn: sqlite3.Connection, character_id: str, user_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM characters WHERE id = ? AND user_id = ?", (character_id, user_id)
    ).fetchone() is not None


def list_character_notes(character_id: str, user_id: str) -> list[dict] | None:
    with _connect() as conn:
        if not _character_owned(conn, character_id, user_id):
            return None
        rows = conn.execute(
            "SELECT id, character_id, type, title, keywords, content, normalized_hash, "
            "source_session_id, auto_generated, created_at, updated_at "
            "FROM character_notes WHERE character_id = ? ORDER BY type, created_at, id",
            (character_id,),
        ).fetchall()
    notes = [dict(row) for row in rows]
    for note in notes:
        note["auto_generated"] = bool(note["auto_generated"])
    return notes


def create_character_note(
    character_id: str,
    user_id: str,
    *,
    note_type: str,
    title: str,
    keywords: str,
    content: str,
    normalized_hash: str,
    source_session_id: str | None = None,
    auto_generated: bool = False,
) -> dict | None:
    note_id = uuid.uuid4().hex
    now = _now()
    with _connect() as conn:
        if not _character_owned(conn, character_id, user_id):
            return None
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM character_notes WHERE character_id = ? AND type = ?",
            (character_id, note_type),
        ).fetchone()["c"]
        if count >= 24:
            raise ValueError(f"a character can have at most 24 {note_type} notes")
        try:
            conn.execute(
                "INSERT INTO character_notes "
                "(id, character_id, type, title, keywords, content, normalized_hash, "
                "source_session_id, auto_generated, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    note_id,
                    character_id,
                    note_type,
                    title,
                    keywords,
                    content,
                    normalized_hash,
                    source_session_id,
                    1 if auto_generated else 0,
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise ValueError("that note is already saved") from exc
            raise
        row = conn.execute("SELECT * FROM character_notes WHERE id = ?", (note_id,)).fetchone()
    note = dict(row)
    note["auto_generated"] = bool(note["auto_generated"])
    return note


def update_character_note(
    character_id: str,
    note_id: str,
    user_id: str,
    *,
    title: str,
    keywords: str,
    content: str,
    normalized_hash: str,
) -> dict | None:
    with _connect() as conn:
        if not _character_owned(conn, character_id, user_id):
            return None
        try:
            cursor = conn.execute(
                "UPDATE character_notes SET title = ?, keywords = ?, content = ?, normalized_hash = ?, "
                "auto_generated = 0, updated_at = ? WHERE id = ? AND character_id = ?",
                (title, keywords, content, normalized_hash, _now(), note_id, character_id),
            )
        except sqlite3.IntegrityError as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise ValueError("that note is already saved") from exc
            raise
        if cursor.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM character_notes WHERE id = ?", (note_id,)).fetchone()
    note = dict(row)
    note["auto_generated"] = bool(note["auto_generated"])
    return note


def delete_character_note(character_id: str, note_id: str, user_id: str) -> bool:
    with _connect() as conn:
        if not _character_owned(conn, character_id, user_id):
            return False
        cursor = conn.execute(
            "DELETE FROM character_notes WHERE id = ? AND character_id = ?",
            (note_id, character_id),
        )
    return cursor.rowcount > 0


def save_auto_character_note(
    character_id: str,
    user_id: str,
    *,
    note_type: str,
    title: str,
    keywords: str,
    content: str,
    normalized_hash: str,
    source_session_id: str,
    replace_id: str | None = None,
) -> bool:
    """Save one bounded automatic note while preserving manual/imported data."""
    now = _now()
    with _connect() as conn:
        if not _character_owned(conn, character_id, user_id):
            return False
        duplicate = conn.execute(
            "SELECT id FROM character_notes WHERE character_id = ? AND type = ? AND normalized_hash = ?",
            (character_id, note_type, normalized_hash),
        ).fetchone()
        if duplicate is not None and duplicate["id"] != replace_id:
            return False
        if replace_id:
            replace = conn.execute(
                "SELECT id FROM character_notes WHERE id = ? AND character_id = ? "
                "AND type = ? AND auto_generated = 1",
                (replace_id, character_id, note_type),
            ).fetchone()
            if replace is not None:
                conn.execute(
                    "UPDATE character_notes SET title = ?, keywords = ?, content = ?, normalized_hash = ?, "
                    "source_session_id = ?, updated_at = ? WHERE id = ?",
                    (title, keywords, content, normalized_hash, source_session_id, now, replace_id),
                )
                return True
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM character_notes WHERE character_id = ? AND type = ?",
            (character_id, note_type),
        ).fetchone()["c"]
        if count >= 24:
            oldest_auto = conn.execute(
                "SELECT id FROM character_notes WHERE character_id = ? AND type = ? "
                "AND auto_generated = 1 ORDER BY created_at, id LIMIT 1",
                (character_id, note_type),
            ).fetchone()
            if oldest_auto is None:
                return False
            conn.execute("DELETE FROM character_notes WHERE id = ?", (oldest_auto["id"],))
        conn.execute(
            "INSERT INTO character_notes "
            "(id, character_id, type, title, keywords, content, normalized_hash, "
            "source_session_id, auto_generated, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (
                uuid.uuid4().hex,
                character_id,
                note_type,
                title,
                keywords,
                content,
                normalized_hash,
                source_session_id,
                now,
                now,
            ),
        )
    return True


# --- chat sessions ---------------------------------------------------------

def create_session(
    user_id: str,
    model: str | None = None,
    workflow: str = "general",
    internet_enabled: bool | None = None,
    character_id: str | None = None,
) -> str:
    session_id = uuid.uuid4().hex
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO chat_sessions "
            "(id, user_id, title, model, workflow, internet_enabled, character_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, user_id, "New chat", model, workflow, internet_enabled, character_id, now, now),
        )
    return session_id


def _matching_message_snippet(conn: sqlite3.Connection, session_id: str, query: str) -> str | None:
    row = conn.execute(
        "SELECT message FROM chat_messages "
        "WHERE session_id = ? AND instr(lower(message), lower(?)) > 0 "
        "ORDER BY id ASC LIMIT 1",
        (session_id, query),
    ).fetchone()
    if row is None:
        return None

    text = " ".join(row["message"].split())
    if not text:
        return None

    limit = 180
    match_at = text.lower().find(query.lower())
    if match_at < 0 or len(text) <= limit:
        return text[:limit]

    start = max(0, match_at - 56)
    end = min(len(text), start + limit)
    if end - start < limit:
        start = max(0, end - limit)
    return f"{'…' if start else ''}{text[start:end]}{'…' if end < len(text) else ''}"


def list_sessions(
    user_id: str,
    fallback_model: str | None = None,
    query: str | None = None,
) -> list[dict]:
    normalized_query = query.strip() if query else ""
    with _connect() as conn:
        if normalized_query:
            rows = conn.execute(
                "SELECT s.id, s.title, s.updated_at, COALESCE(s.model, ?) AS model, "
                "COALESCE(s.workflow, 'general') AS workflow, s.pinned, s.internet_enabled, "
                "s.temperature, s.max_output_tokens, "
                "s.character_id, c.name AS character_name, "
                "EXISTS(SELECT 1 FROM chat_messages AS lock_m WHERE lock_m.session_id = s.id) AS character_locked "
                "FROM chat_sessions AS s LEFT JOIN characters AS c ON c.id = s.character_id "
                "WHERE s.user_id = ? AND ("
                "instr(lower(s.title), lower(?)) > 0 OR EXISTS ("
                "SELECT 1 FROM chat_messages AS m "
                "WHERE m.session_id = s.id AND instr(lower(m.message), lower(?)) > 0"
                ")) ORDER BY s.pinned DESC, s.updated_at DESC",
                (fallback_model, user_id, normalized_query, normalized_query),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT s.id, s.title, s.updated_at, COALESCE(s.model, ?) AS model, "
                "COALESCE(s.workflow, 'general') AS workflow, s.pinned, s.internet_enabled, "
                "s.temperature, s.max_output_tokens, "
                "s.character_id, c.name AS character_name, "
                "EXISTS(SELECT 1 FROM chat_messages AS lock_m WHERE lock_m.session_id = s.id) AS character_locked "
                "FROM chat_sessions AS s LEFT JOIN characters AS c ON c.id = s.character_id "
                "WHERE s.user_id = ? ORDER BY s.pinned DESC, s.updated_at DESC",
                (fallback_model, user_id),
            ).fetchall()

        sessions = []
        for row in rows:
            session = dict(row)
            session["pinned"] = bool(session["pinned"])
            session["character_locked"] = bool(session["character_locked"])
            if session["internet_enabled"] is not None:
                session["internet_enabled"] = bool(session["internet_enabled"])
            session["snippet"] = (
                _matching_message_snippet(conn, session["id"], normalized_query)
                if normalized_query and normalized_query.lower() not in session["title"].lower()
                else None
            )
            sessions.append(session)
    return sessions


def get_session(session_id: str, user_id: str, fallback_model: str | None = None) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT s.id, s.title, s.updated_at, COALESCE(s.model, ?) AS model, "
            "COALESCE(s.workflow, 'general') AS workflow, s.pinned, s.internet_enabled, "
            "s.temperature, s.max_output_tokens, "
            "s.character_id, c.name AS character_name, s.scene_summary, s.visual_reference_json, "
            "EXISTS(SELECT 1 FROM chat_messages AS lock_m WHERE lock_m.session_id = s.id) AS character_locked "
            "FROM chat_sessions AS s LEFT JOIN characters AS c ON c.id = s.character_id "
            "WHERE s.id = ? AND s.user_id = ?",
            (fallback_model, session_id, user_id),
        ).fetchone()
    if row is None:
        return None
    session = dict(row)
    session["pinned"] = bool(session["pinned"])
    session["character_locked"] = bool(session["character_locked"])
    if session["internet_enabled"] is not None:
        session["internet_enabled"] = bool(session["internet_enabled"])
    session["snippet"] = None
    session["visual_reference"] = _decode_attachment(session.pop("visual_reference_json"))
    return session


def update_session_model(session_id: str, user_id: str, model: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE chat_sessions SET model = ? WHERE id = ? AND user_id = ?",
            (model, session_id, user_id),
        )
    return cur.rowcount > 0


def update_scene_summary(session_id: str, user_id: str, summary: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE chat_sessions SET scene_summary = ? WHERE id = ? AND user_id = ?",
            (summary, session_id, user_id),
        )
    return cur.rowcount > 0


def get_visual_reference(session_id: str, user_id: str) -> dict | None:
    """The chat's current "what image should seed the next scene" pointer —
    see api/visual_reference.py. Returns None for an unknown session/owner or
    a session with no reference set yet (a brand-new chat with nothing
    generated), not just a JSON decode failure."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT visual_reference_json FROM chat_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
    return _decode_attachment(row["visual_reference_json"]) if row else None


def set_visual_reference(session_id: str, user_id: str, reference: dict) -> bool:
    """Only ever called after a successful generation — a failed one must
    leave the previous reference (if any) untouched, so there is no
    corresponding "clear" function; callers simply don't call this on
    failure."""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE chat_sessions SET visual_reference_json = ? WHERE id = ? AND user_id = ?",
            (json.dumps(reference, separators=(",", ":")), session_id, user_id),
        )
    return cur.rowcount > 0


def update_session_character(session_id: str, user_id: str, character_id: str | None) -> str:
    """Assign a character to an empty owned session.

    The status result preserves useful 404/409 API distinctions without a
    race between separate ownership/message checks and the update.
    """
    with _connect() as conn:
        session = conn.execute(
            "SELECT id FROM chat_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if session is None:
            return "unknown"
        if conn.execute(
            "SELECT 1 FROM chat_messages WHERE session_id = ? LIMIT 1", (session_id,)
        ).fetchone() is not None:
            return "locked"
        if character_id is not None:
            character = conn.execute(
                "SELECT id FROM characters WHERE id = ? AND user_id = ? AND archived_at IS NULL",
                (character_id, user_id),
            ).fetchone()
            if character is None:
                return "character_unknown"
        conn.execute(
            "UPDATE chat_sessions SET character_id = ? WHERE id = ? AND user_id = ?",
            (character_id, session_id, user_id),
        )
    return "updated"


def update_session_metadata(
    session_id: str,
    user_id: str,
    *,
    title: str | None = None,
    pinned: bool | None = None,
    workflow: str | None = None,
    internet_enabled: bool | None = None,
    update_internet: bool = False,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> bool:
    assignments: list[str] = []
    values: list[object] = []
    if title is not None:
        title = title.strip()
        if not title:
            raise ValueError("title cannot be empty")
        if len(title) > 120:
            raise ValueError("title must be 120 characters or fewer")
        assignments.append("title = ?")
        values.append(title)
    if pinned is not None:
        assignments.append("pinned = ?")
        values.append(1 if pinned else 0)
    if workflow is not None:
        workflow = workflow.strip()
        if not workflow:
            raise ValueError("workflow cannot be empty")
        assignments.append("workflow = ?")
        values.append(workflow)
    if update_internet:
        assignments.append("internet_enabled = ?")
        values.append(None if internet_enabled is None else (1 if internet_enabled else 0))
    if temperature is not None:
        if not 0.0 <= temperature <= 2.0:
            raise ValueError("temperature must be between 0 and 2")
        assignments.append("temperature = ?")
        values.append(temperature)
    if max_output_tokens is not None:
        if max_output_tokens != -1 and not 64 <= max_output_tokens <= 4096:
            raise ValueError("max output tokens must be -1 or between 64 and 4096")
        assignments.append("max_output_tokens = ?")
        values.append(max_output_tokens)
    if not assignments:
        return False

    values.extend((session_id, user_id))
    with _connect() as conn:
        cur = conn.execute(
            f"UPDATE chat_sessions SET {', '.join(assignments)} WHERE id = ? AND user_id = ?",
            values,
        )
    return cur.rowcount > 0


def _session_owner(conn: sqlite3.Connection, session_id: str) -> str | None:
    row = conn.execute("SELECT user_id FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
    return row["user_id"] if row else None


def session_owner(session_id: str) -> str | None:
    with _connect() as conn:
        return _session_owner(conn, session_id)


def _decode_attachment(value: str | None) -> dict | None:
    if not value:
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def get_messages(session_id: str, user_id: str) -> list[dict] | None:
    with _connect() as conn:
        if _session_owner(conn, session_id) != user_id:
            return None
        rows = conn.execute(
            "SELECT role, message, attachment, created_at FROM chat_messages WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()
    return [
        {
            "role": row["role"],
            "message": row["message"],
            "attachment": _decode_attachment(row["attachment"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def recent_turns(session_id: str, limit: int) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT role, message, attachment FROM chat_messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    return [
        {
            "role": row["role"],
            "message": row["message"],
            "attachment": _decode_attachment(row["attachment"]),
        }
        for row in reversed(rows)
    ]


def append_turn(session_id: str, role: str, message: str, attachment: dict | None = None):
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO chat_messages (session_id, role, message, attachment, created_at) VALUES (?, ?, ?, ?, ?)",
            (session_id, role, message, json.dumps(attachment, separators=(",", ":")) if attachment else None, now),
        )
        if role == "USER":
            first_user_turn = conn.execute(
                "SELECT COUNT(*) AS c FROM chat_messages WHERE session_id = ? AND role = 'USER'",
                (session_id,),
            ).fetchone()["c"] == 1
            current_title = conn.execute(
                "SELECT title FROM chat_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if first_user_turn and current_title is not None and current_title["title"] == "New chat":
                title = message.strip()[:40]
                conn.execute("UPDATE chat_sessions SET title = ? WHERE id = ?", (title, session_id))
        conn.execute("UPDATE chat_sessions SET updated_at = ? WHERE id = ?", (now, session_id))


def delete_session(session_id: str, user_id: str) -> bool:
    with _connect() as conn:
        if _session_owner(conn, session_id) != user_id:
            return False
        conn.execute("UPDATE generations SET session_id = NULL WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
    return True


def branch_session(
    session_id: str,
    user_id: str,
    model: str | None = None,
    message_index: int | None = None,
) -> dict | None:
    """Create a new session from an existing conversation prefix.

    `message_index` is a zero-based inclusive message index. Omitting it copies
    the full conversation, which is useful for a clean branch before the next
    prompt. The original session remains untouched.
    """
    with _connect() as conn:
        source = conn.execute(
            "SELECT id, user_id, title, model, workflow, internet_enabled, temperature, "
            "max_output_tokens, character_id, scene_summary "
            "FROM chat_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if source is None:
            return None
        # A summary reflecting the full original conversation may describe
        # turns past a partial cut point, so only carry it forward on a full
        # branch — a partial one regenerates its own summary within a turn or
        # two from the copied messages that remain.
        branch_scene_summary = source["scene_summary"] if message_index is None else None

        rows = conn.execute(
            "SELECT role, message, attachment, created_at FROM chat_messages WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()
        if message_index is not None:
            rows = rows[: max(0, message_index + 1)]

        new_id = uuid.uuid4().hex
        now = _now()
        title = source["title"].strip() or "New chat"
        branch_title = f"{title} · branch"
        effective_model = model or source["model"]
        character_name_row = (
            conn.execute("SELECT name FROM characters WHERE id = ?", (source["character_id"],)).fetchone()
            if source["character_id"] is not None
            else None
        )
        # Re-derived from the copied messages rather than copying the source's
        # current visual_reference_json verbatim — that pointer may already
        # describe an image generated *after* a partial branch's cut point.
        # Scanning the (already-sliced) copied rows for the last generated
        # image is correct for both a partial branch and a full one (which is
        # just the case where every row is copied). No match at all — a
        # branch taken before any image existed — leaves the column NULL, so
        # the runtime resolver in api/visual_reference.py falls back to the
        # character portrait exactly as a brand-new chat would.
        branch_visual_reference = None
        for row in reversed(rows):
            if row["role"] != "CHATBOT":
                continue
            attachment = _decode_attachment(row["attachment"])
            if attachment is None or attachment.get("kind") != "image" or not attachment.get("generation_id"):
                continue
            branch_visual_reference = json.dumps(
                {
                    "type": "generated_image",
                    "generation_id": attachment["generation_id"],
                    "model": attachment.get("model"),
                    "method": attachment.get("source") or "chat_visual",
                    "character_id": source["character_id"],
                    "session_id": new_id,
                    "created_at": now,
                },
                separators=(",", ":"),
            )
            break
        conn.execute(
            "INSERT INTO chat_sessions "
            "(id, user_id, title, model, workflow, internet_enabled, temperature, max_output_tokens, "
            "character_id, scene_summary, "
            "visual_reference_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id,
                user_id,
                branch_title[:120],
                effective_model,
                source["workflow"] or "general",
                source["internet_enabled"],
                source["temperature"],
                source["max_output_tokens"],
                source["character_id"],
                branch_scene_summary,
                branch_visual_reference,
                now,
                now,
            ),
        )
        conn.executemany(
            "INSERT INTO chat_messages (session_id, role, message, attachment, created_at) VALUES (?, ?, ?, ?, ?)",
            [
                (
                    new_id,
                    row["role"],
                    row["message"],
                    row["attachment"],
                    row["created_at"],
                )
                for row in rows
            ],
        )
    return {
        "id": new_id,
        "title": branch_title[:120],
        "updated_at": now,
        "model": effective_model,
        "workflow": source["workflow"] or "general",
        "internet_enabled": (
            bool(source["internet_enabled"]) if source["internet_enabled"] is not None else None
        ),
        "temperature": source["temperature"],
        "max_output_tokens": source["max_output_tokens"],
        "character_id": source["character_id"],
        "character_name": character_name_row["name"] if character_name_row is not None else None,
        "character_locked": bool(rows),
        "pinned": False,
        "snippet": None,
    }


# --- generation archive ------------------------------------------------------

def record_generation(
    user_id: str, kind: str, model: str, prompt: str, file_name: str, gen_id: str | None = None,
    job_id: str | None = None, parent_id: str | None = None, operation: str | None = None,
    params_json: str | None = None, session_id: str | None = None,
) -> str:
    """`gen_id`, if given, is used verbatim instead of generating a fresh one
    — lets a caller that needs the id before the row exists (e.g. chat
    visuals, which returns it in the chat response) supply it up front.

    The rest are the provenance fields added in migration v5 — all optional
    and backward-compatible, so existing call sites need no changes unless
    they opt in. `parent_id` is the entire provenance mechanism a derived
    artifact (e.g. an upscale) needs: a self-referential FK to the
    `generations` row it came from."""
    gen_id = gen_id or uuid.uuid4().hex
    generation = {
        "id": gen_id,
        "user_id": user_id,
        "kind": kind,
        "model": model,
        "prompt": prompt,
        "file_name": file_name,
        "created_at": _now(),
        "job_id": job_id,
        "parent_id": parent_id,
        "operation": operation,
        "params_json": params_json,
        "session_id": session_id,
    }
    with _connect() as conn:
        conn.execute(
            "INSERT INTO generations "
            "(id, user_id, kind, model, prompt, file_name, created_at, "
            "job_id, parent_id, operation, params_json, session_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (gen_id, user_id, kind, model, prompt, file_name, generation["created_at"],
             job_id, parent_id, operation, params_json, session_id),
        )
        # Desktop archive rows have a portable sidecar beside their media.
        # Keep the write inside this transaction: if the selected Library is
        # unavailable or unsafe, do not report a successful generation with
        # missing provenance.  Self-hosted mode is intentionally a no-op.
        try:
            from api import artifacts

            artifacts.write_provenance(generation)
        except Exception:
            try:
                from api import artifacts

                artifacts.metadata_path(gen_id).unlink(missing_ok=True)
            except Exception:
                pass
            raise
    return gen_id


_GENERATION_FIELDS = (
    "id, kind, model, prompt, created_at, job_id, parent_id, operation, params_json, session_id"
)


def list_generations(user_id: str) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT {_GENERATION_FIELDS} FROM generations WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def list_generation_files(user_id: str) -> list[dict]:
    """List archive rows including their media filename for storage moves.

    The browser-facing archive contract deliberately omits this filesystem
    detail; the explicit Library migration needs it to copy only files
    referenced by durable provenance rows.
    """

    with _connect() as conn:
        rows = conn.execute(
            f"SELECT {_GENERATION_FIELDS}, file_name FROM generations WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_generation(gen_id: str, user_id: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            f"SELECT {_GENERATION_FIELDS}, file_name FROM generations WHERE id = ? AND user_id = ?",
            (gen_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def get_generation_by_job(job_id: str, user_id: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            f"SELECT {_GENERATION_FIELDS}, file_name FROM generations WHERE job_id = ? AND user_id = ?",
            (job_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def delete_generation(gen_id: str, user_id: str) -> dict | None:
    """Deletes the row and returns it (so the caller can remove the file too), or None if not found/owned."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, kind, model, prompt, file_name, created_at, params_json "
            "FROM generations WHERE id = ? AND user_id = ?",
            (gen_id, user_id),
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM generations WHERE id = ?", (gen_id,))
    return dict(row)


def delete_all_generations(user_id: str) -> list[dict]:
    """Delete every archive row owned by a user and return file metadata for cleanup."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, kind, model, prompt, file_name, created_at, params_json "
            "FROM generations WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        if rows:
            conn.execute("DELETE FROM generations WHERE user_id = ?", (user_id,))
    return [dict(row) for row in rows]


# --- mobile device pairing ----------------------------------------------------
# A device only ever proves itself with a token whose SHA-256 hash is stored
# here — the raw token is returned to the client exactly once, at pairing
# time, and is never persisted or logged in recoverable form.

def create_pairing_code(code: str, ttl_seconds: int):
    now = time.time()
    expires_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + ttl_seconds))
    with _connect() as conn:
        conn.execute(
            "INSERT INTO pairing_codes (code, created_at, expires_at, consumed) VALUES (?, ?, ?, 0)",
            (code, _now(), expires_at),
        )
    return expires_at


def consume_pairing_code(code: str) -> bool:
    """Marks the code consumed and returns True, or returns False if it's
    unknown, already used, or expired. Consumption and validity are checked
    atomically under one connection so a code can't be redeemed twice."""
    now = _now()
    with _connect() as conn:
        row = conn.execute(
            "SELECT expires_at, consumed FROM pairing_codes WHERE code = ?", (code,)
        ).fetchone()
        if row is None or row["consumed"] or row["expires_at"] < now:
            return False
        conn.execute("UPDATE pairing_codes SET consumed = 1 WHERE code = ?", (code,))
    return True


def create_device(device_id: str, name: str, token_hash: str):
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO devices (id, name, token_hash, created_at, last_seen_at, revoked_at) "
            "VALUES (?, ?, ?, ?, ?, NULL)",
            (device_id, name, token_hash, now, now),
        )


def get_device_by_token_hash(token_hash: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, name, revoked_at FROM devices WHERE token_hash = ?", (token_hash,)
        ).fetchone()
    if row is None or row["revoked_at"] is not None:
        return None
    return dict(row)


def touch_device(device_id: str):
    with _connect() as conn:
        conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (_now(), device_id))


def list_devices() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, name, created_at, last_seen_at, revoked_at FROM devices ORDER BY created_at DESC"
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "created_at": r["created_at"],
            "last_seen_at": r["last_seen_at"],
            "revoked": r["revoked_at"] is not None,
        }
        for r in rows
    ]


def revoke_device(device_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE devices SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (_now(), device_id)
        )
    return cur.rowcount > 0
