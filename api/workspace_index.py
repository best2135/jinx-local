"""Bounded local project intelligence for Code workspaces.

The index is deliberately lexical and incremental rather than an embedding
service. It records file hashes and lightweight symbols in SQLite, then reads
only the best matching files when the coding assistant asks for project
context. Nothing is sent to a cloud service and no repository-wide prompt is
assembled by default.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Literal

from api import db, workspace_fs, workspaces

MAX_CONTEXT_FILES = 6
MAX_RESULTS = 100
MAX_SYMBOLS_PER_FILE = 120
MAX_SEARCH_CONTENT_CHARS = 64_000

IndexStatus = Literal["idle", "queued", "running", "ready", "error"]

_SYMBOL_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "python": (
        re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*class\s+([A-Za-z_]\w*)", re.MULTILINE),
    ),
    "typescript": (
        re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=", re.MULTILINE),
    ),
    "javascript": (
        re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=", re.MULTILINE),
    ),
    "go": (
        re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*type\s+([A-Za-z_]\w*)", re.MULTILINE),
    ),
    "rust": (
        re.compile(r"^\s*(?:pub\s+)?fn\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:pub\s+)?struct\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:pub\s+)?enum\s+([A-Za-z_]\w*)", re.MULTILINE),
    ),
    "java": (
        re.compile(r"^\s*(?:public|private|protected)?\s*(?:static\s+)?(?:class|interface|enum)\s+([A-Za-z_]\w*)", re.MULTILINE),
        re.compile(r"^\s*(?:public|private|protected)?\s*(?:static\s+)?[\w<>\[\]]+\s+([A-Za-z_]\w*)\s*\(", re.MULTILINE),
    ),
}


class WorkspaceIndexError(Exception):
    """A user-correctable indexing or search error."""


def _symbols(content: str, language: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for pattern in _SYMBOL_PATTERNS.get(language, ()):
        for match in pattern.finditer(content):
            name = match.group(1)
            line = content.count("\n", 0, match.start()) + 1
            key = (name, line)
            if key in seen:
                continue
            seen.add(key)
            found.append({"name": name, "line": line, "kind": "symbol"})
            if len(found) >= MAX_SYMBOLS_PER_FILE:
                return found
    return sorted(found, key=lambda item: (item["line"], item["name"].casefold()))


def _meta(workspace_id: str) -> dict[str, Any]:
    return db.set_workspace_index_meta(workspace_id)


def index_workspace(workspace_id: str, user_id: str) -> dict[str, Any]:
    """Build a bounded index synchronously; callers run this in a worker."""
    row = workspaces.row_for_fs(workspace_id, user_id)
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    db.set_workspace_index_meta(
        workspace_id,
        status="running",
        scanned_files=0,
        indexed_files=0,
        symbol_count=0,
        started_at=started,
        completed_at=None,
        error=None,
    )
    paths: list[str] = []
    indexed = 0
    symbol_count = 0
    try:
        for item in workspace_fs.iter_text_files(row["relative_path"]):
            paths.append(item["path"])
            previous = db.get_workspace_index_file(workspace_id, item["path"])
            if previous and previous["sha256"] == item["sha256"] and previous["language"] == item["language"]:
                symbols = _parse_symbols(previous["symbols_json"])
            else:
                symbols = _symbols(item["content"], item["language"])
                db.upsert_workspace_index_file(
                    workspace_id,
                    item["path"],
                    item["sha256"],
                    item["language"],
                    int(item["size"]),
                    json.dumps(symbols, separators=(",", ":")),
                )
            indexed += 1
            symbol_count += len(symbols)
            if indexed % 20 == 0:
                db.set_workspace_index_meta(
                    workspace_id,
                    scanned_files=indexed,
                    indexed_files=indexed,
                    symbol_count=symbol_count,
                )
        db.delete_missing_workspace_index_files(workspace_id, paths)
        completed = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return db.set_workspace_index_meta(
            workspace_id,
            status="ready",
            scanned_files=indexed,
            indexed_files=indexed,
            symbol_count=symbol_count,
            completed_at=completed,
            error=None,
        )
    except Exception as exc:
        db.set_workspace_index_meta(
            workspace_id,
            status="error",
            scanned_files=indexed,
            indexed_files=indexed,
            symbol_count=symbol_count,
            error=str(exc)[:500],
        )
        raise


@dataclass
class _IndexTask:
    workspace_id: str
    user_id: str
    thread: threading.Thread


class IndexManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, _IndexTask] = {}

    def start(self, workspace_id: str, user_id: str) -> dict[str, Any]:
        with self._lock:
            active = self._tasks.get(workspace_id)
            if active and active.thread.is_alive():
                return _meta(workspace_id)
            db.set_workspace_index_meta(workspace_id, status="queued", error=None)

            def run() -> None:
                try:
                    index_workspace(workspace_id, user_id)
                except Exception:
                    # The detailed error is persisted in the index metadata;
                    # the API remains responsive for other workspaces.
                    pass
                finally:
                    with self._lock:
                        self._tasks.pop(workspace_id, None)

            thread = threading.Thread(target=run, name=f"jinx-index-{workspace_id[:8]}", daemon=True)
            self._tasks[workspace_id] = _IndexTask(workspace_id, user_id, thread)
            thread.start()
            return _meta(workspace_id)

    def status(self, workspace_id: str, user_id: str) -> dict[str, Any]:
        workspaces.row_for_fs(workspace_id, user_id)
        return _meta(workspace_id)


index_manager = IndexManager()


def _parse_symbols(raw: str) -> list[dict[str, Any]]:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def search_workspace(workspace_id: str, user_id: str, query: str, mode: str = "all") -> list[dict[str, Any]]:
    workspace = workspaces.row_for_fs(workspace_id, user_id)
    needle = query.strip().casefold()
    if len(needle) < 2:
        return []
    if mode not in {"all", "symbols", "references"}:
        raise WorkspaceIndexError("unknown index search mode")
    rows = db.list_workspace_index_files(workspace_id)
    results: list[dict[str, Any]] = []
    query_terms = [part for part in re.split(r"[^\w]+", needle) if part]
    for row in rows:
        path = str(row["path"])
        symbols = _parse_symbols(row["symbols_json"])
        matching_symbols = [item for item in symbols if needle in str(item.get("name", "")).casefold()]
        path_match = needle in path.casefold()
        if mode == "symbols" and not matching_symbols:
            continue
        content = ""
        try:
            content = workspace_fs.read_file(
                workspace["relative_path"],
                path,
            )["content"][:MAX_SEARCH_CONTENT_CHARS]
        except workspace_fs.WorkspaceError:
            continue
        folded = content.casefold()
        match_index = folded.find(needle)
        term_hits = sum(1 for term in query_terms if term in folded or term in path.casefold())
        if not path_match and not matching_symbols and match_index < 0:
            continue
        if mode == "references" and match_index < 0:
            continue
        score = (100 if path_match else 0) + len(matching_symbols) * 30 + max(0, term_hits * 5)
        if match_index >= 0:
            score += 20
            line = content.count("\n", 0, match_index) + 1
            preview = " ".join(content[max(0, match_index - 90): match_index + 180].split())
        else:
            line = matching_symbols[0].get("line") if matching_symbols else None
            preview = "symbols: " + ", ".join(str(item["name"]) for item in matching_symbols[:8])
        results.append({
            "path": path,
            "line": line,
            "preview": preview[:240],
            "kind": "symbol" if matching_symbols and match_index < 0 else "match",
            "score": score,
            "symbols": matching_symbols[:20],
        })
    results.sort(key=lambda item: (-int(item["score"]), str(item["path"]).casefold()))
    return results[:MAX_RESULTS]


def context_paths(workspace_id: str, user_id: str, query: str, limit: int = MAX_CONTEXT_FILES) -> list[str]:
    return [item["path"] for item in search_workspace(workspace_id, user_id, query)[: max(1, min(limit, MAX_CONTEXT_FILES))]]
