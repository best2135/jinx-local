"""Safe filesystem primitives for the local Code workspace.

The browser never supplies an arbitrary host path to these helpers.  The
backend exposes one configured root (``JINX_WORKSPACE_ROOT``), persists only
workspace-relative paths, and resolves every requested entry underneath the
selected workspace before touching the disk.  This keeps the Docker and local
development implementations interchangeable with a future native picker.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from api import data_paths

DEFAULT_ROOT = data_paths.root() / "workspaces"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_DIRECTORY_ENTRIES = 500
MAX_SEARCH_FILES = 5000
MAX_SEARCH_RESULTS = 100
MAX_INDEX_FILES = 10000
MAX_INDEX_FILE_BYTES = 512 * 1024
IGNORED_DIRECTORIES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".next",
        ".nuxt",
        ".turbo",
        "node_modules",
        "dist",
        "build",
        "coverage",
        "__pycache__",
        ".venv",
        "venv",
    }
)


class WorkspaceError(Exception):
    """A user-correctable workspace/filesystem error."""


class WorkspaceNotConfigured(WorkspaceError):
    pass


class WorkspacePathError(WorkspaceError):
    pass


class WorkspaceConflict(WorkspaceError):
    pass


def configured_root() -> Path:
    raw = os.getenv("JINX_WORKSPACE_ROOT", "").strip()
    root = Path(raw).expanduser() if raw else DEFAULT_ROOT
    try:
        return root.resolve()
    except OSError as exc:
        raise WorkspaceNotConfigured("the configured workspace root is not accessible") from exc


def ensure_root() -> Path:
    root = configured_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkspaceNotConfigured("the configured workspace root cannot be created") from exc
    if not root.is_dir():
        raise WorkspaceNotConfigured("the configured workspace root is not a directory")
    return root


def root_info() -> dict:
    try:
        root = ensure_root()
    except WorkspaceNotConfigured as exc:
        return {
            "configured": False,
            "root_name": "workspace root",
            "error": str(exc),
            "max_file_bytes": MAX_FILE_BYTES,
        }
    return {
        "configured": True,
        "root_name": root.name or root.anchor or "workspace root",
        "error": None,
        "max_file_bytes": MAX_FILE_BYTES,
    }


def normalize_relative_path(value: str | None, *, allow_empty: bool = True) -> str:
    raw = (value or "").strip().replace("\\", "/")
    if raw in {"", "."}:
        if allow_empty:
            return ""
        raise WorkspacePathError("a relative path is required")
    parsed = PurePosixPath(raw)
    if parsed.is_absolute() or ":" in parsed.parts[0]:
        raise WorkspacePathError("workspace paths must be relative")
    parts = [part for part in parsed.parts if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        raise WorkspacePathError("path traversal is not allowed")
    if any("\x00" in part for part in parts):
        raise WorkspacePathError("invalid path")
    return "/".join(parts)


def _under(root: Path, candidate: Path) -> Path:
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise WorkspacePathError("path escapes the workspace") from exc
    return candidate


def resolve_relative(root: Path, relative_path: str | None, *, allow_root: bool = True) -> tuple[Path, str]:
    normalized = normalize_relative_path(relative_path, allow_empty=allow_root)
    candidate = (root / Path(*normalized.split("/"))).resolve() if normalized else root.resolve()
    return _under(root.resolve(), candidate), normalized


def workspace_directory(relative_path: str) -> tuple[Path, str]:
    root = ensure_root()
    directory, normalized = resolve_relative(root, relative_path)
    if not directory.exists() or not directory.is_dir():
        raise WorkspacePathError("workspace folder does not exist")
    return directory, normalized


def workspace_entry(workspace_relative_path: str, entry_relative_path: str | None, *, allow_root: bool = False) -> tuple[Path, str]:
    workspace, workspace_path = workspace_directory(workspace_relative_path)
    entry, entry_path = resolve_relative(workspace, entry_relative_path, allow_root=allow_root)
    if entry == workspace and not allow_root:
        raise WorkspacePathError("the workspace root cannot be modified")
    return entry, "/".join(part for part in (workspace_path, entry_path) if part)


def _safe_name(name: str) -> str:
    value = name.strip()
    if not value or value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value:
        raise WorkspacePathError("entry names must be a single safe path segment")
    if len(value) > 160:
        raise WorkspacePathError("entry name is too long")
    return value


def _entry_kind(path: Path) -> str:
    if path.is_dir():
        return "directory"
    if path.is_file():
        return "file"
    return "other"


def _language(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".py": "python",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".js": "javascript",
        ".jsx": "javascript",
        ".json": "json",
        ".css": "css",
        ".scss": "scss",
        ".html": "html",
        ".md": "markdown",
        ".yml": "yaml",
        ".yaml": "yaml",
        ".sh": "shell",
        ".ps1": "powershell",
        ".sql": "sql",
        ".go": "go",
        ".rs": "rust",
        ".java": "java",
        ".kt": "kotlin",
    }.get(suffix, "plaintext")


def _entry_payload(path: Path, relative_path: str) -> dict:
    stat = path.stat()
    return {
        "name": path.name,
        "path": relative_path,
        "kind": _entry_kind(path),
        "size": stat.st_size if path.is_file() else None,
        "modified_at": stat.st_mtime,
        "language": _language(path) if path.is_file() else None,
    }


def list_directory(workspace_relative_path: str, directory_relative_path: str | None = None) -> dict:
    workspace, _ = workspace_directory(workspace_relative_path)
    directory, nested_path = resolve_relative(workspace, directory_relative_path)
    if not directory.exists() or not directory.is_dir():
        raise WorkspacePathError("directory does not exist")

    entries: list[dict] = []
    for child in sorted(directory.iterdir(), key=lambda item: (not item.is_dir(), item.name.casefold())):
        if child.name in IGNORED_DIRECTORIES:
            continue
        try:
            resolved = child.resolve()
            _under(workspace, resolved)
            kind = _entry_kind(child)
            if kind == "other":
                continue
            relative = "/".join(part for part in (nested_path, child.name) if part)
            entries.append(_entry_payload(child, relative))
        except (OSError, WorkspacePathError):
            continue
        if len(entries) >= MAX_DIRECTORY_ENTRIES:
            break
    return {
        "path": nested_path,
        "entries": entries,
        "truncated": len(entries) >= MAX_DIRECTORY_ENTRIES,
    }


def read_file(workspace_relative_path: str, file_relative_path: str) -> dict:
    workspace, _ = workspace_directory(workspace_relative_path)
    path, nested_path = resolve_relative(workspace, file_relative_path, allow_root=False)
    if not path.exists() or not path.is_file():
        raise WorkspacePathError("file does not exist")
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise WorkspaceConflict(f"file is larger than {MAX_FILE_BYTES // 1024 // 1024} MB")
    data = path.read_bytes()
    if b"\x00" in data:
        raise WorkspaceConflict("binary files are not editable in the workspace")
    content = data.decode("utf-8", errors="replace")
    return {
        "path": nested_path,
        "name": path.name,
        "language": _language(path),
        "content": content,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "modified_at": path.stat().st_mtime,
    }


def write_file(workspace_relative_path: str, file_relative_path: str, content: str, expected_sha256: str | None = None) -> dict:
    if not isinstance(content, str):
        raise WorkspaceConflict("file content must be text")
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_FILE_BYTES:
        raise WorkspaceConflict(f"file is larger than {MAX_FILE_BYTES // 1024 // 1024} MB")
    workspace, _ = workspace_directory(workspace_relative_path)
    path, nested_path = resolve_relative(workspace, file_relative_path, allow_root=False)
    if path.exists() and not path.is_file():
        raise WorkspacePathError("only files can be written")
    if expected_sha256 and path.exists():
        current = hashlib.sha256(path.read_bytes()).hexdigest()
        if current != expected_sha256:
            raise WorkspaceConflict("file changed since it was opened")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(encoded)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return read_file(workspace_relative_path, nested_path)


def create_entry(workspace_relative_path: str, parent_relative_path: str | None, name: str, kind: str) -> dict:
    workspace, _ = workspace_directory(workspace_relative_path)
    parent, parent_path = resolve_relative(workspace, parent_relative_path)
    if not parent.is_dir():
        raise WorkspacePathError("parent directory does not exist")
    target = _under(workspace, (parent / _safe_name(name)).resolve())
    if target.exists():
        raise WorkspaceConflict("an entry with that name already exists")
    if kind == "directory":
        target.mkdir()
    elif kind == "file":
        target.touch()
    else:
        raise WorkspaceConflict("kind must be file or directory")
    relative = "/".join(part for part in (parent_path, target.name) if part)
    return _entry_payload(target, relative)


def rename_entry(workspace_relative_path: str, entry_relative_path: str, name: str) -> dict:
    workspace, _ = workspace_directory(workspace_relative_path)
    source, _ = resolve_relative(workspace, entry_relative_path, allow_root=False)
    if not source.exists():
        raise WorkspacePathError("entry does not exist")
    target = _under(workspace, (source.parent / _safe_name(name)).resolve())
    if target.exists():
        raise WorkspaceConflict("an entry with that name already exists")
    source.rename(target)
    relative = target.relative_to(workspace).as_posix()
    return _entry_payload(target, relative)


def delete_entry(workspace_relative_path: str, entry_relative_path: str) -> None:
    workspace, _ = workspace_directory(workspace_relative_path)
    path, _ = resolve_relative(workspace, entry_relative_path, allow_root=False)
    if not path.exists():
        raise WorkspacePathError("entry does not exist")
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def search_files(workspace_relative_path: str, query: str) -> list[dict]:
    workspace, _ = workspace_directory(workspace_relative_path)
    needle = query.strip().casefold()
    if len(needle) < 2:
        return []
    results: list[dict] = []
    scanned = 0
    for directory, dir_names, file_names in os.walk(workspace, topdown=True, followlinks=False):
        dir_names[:] = [name for name in dir_names if name not in IGNORED_DIRECTORIES]
        for filename in file_names:
            scanned += 1
            if scanned > MAX_SEARCH_FILES or len(results) >= MAX_SEARCH_RESULTS:
                return results
            path = Path(directory) / filename
            try:
                resolved = path.resolve()
                _under(workspace, resolved)
                if path.stat().st_size > 256 * 1024:
                    continue
                data = path.read_bytes()
                if b"\x00" in data:
                    continue
                text = data.decode("utf-8", errors="replace")
            except (OSError, WorkspacePathError):
                continue
            relative = path.relative_to(workspace).as_posix()
            index = text.casefold().find(needle)
            path_match = needle in relative.casefold()
            if index < 0 and not path_match:
                continue
            line = text.count("\n", 0, max(index, 0)) + 1 if index >= 0 else None
            preview = " ".join(text.split())[0:180] if index < 0 else " ".join(text[max(0, index - 80): index + 140].split())
            results.append({"path": relative, "line": line, "preview": preview})
    return results


def iter_text_files(workspace_relative_path: str, *, max_files: int = MAX_INDEX_FILES):
    """Yield bounded, workspace-relative text files for project intelligence.

    This is intentionally a generator: indexing and future providers can stop
    after a budget without loading a whole repository into memory. Symlinks,
    ignored/generated directories, binary files, and oversized files are
    skipped before their contents leave the configured workspace.
    """
    workspace, _ = workspace_directory(workspace_relative_path)
    yielded = 0
    for directory, dir_names, file_names in os.walk(workspace, topdown=True, followlinks=False):
        dir_names[:] = [name for name in dir_names if name not in IGNORED_DIRECTORIES]
        for filename in sorted(file_names, key=str.casefold):
            if yielded >= max_files:
                return
            path = Path(directory) / filename
            try:
                resolved = path.resolve()
                _under(workspace, resolved)
                stat = path.stat()
                if stat.st_size > MAX_INDEX_FILE_BYTES:
                    continue
                data = path.read_bytes()
                if b"\x00" in data:
                    continue
                content = data.decode("utf-8", errors="replace")
            except (OSError, WorkspacePathError):
                continue
            yielded += 1
            yield {
                "path": path.relative_to(workspace).as_posix(),
                "name": path.name,
                "language": _language(path),
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "content": content,
                "modified_at": stat.st_mtime,
            }
