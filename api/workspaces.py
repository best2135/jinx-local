"""Workspace orchestration over the configured root and SQLite metadata."""

from __future__ import annotations

from api import db, workspace_fs


def _public(row: dict, active_id: str | None) -> dict:
    return {
        "id": row["id"],
        "relative_path": row["relative_path"],
        "name": row["name"],
        "created_at": row["created_at"],
        "last_opened_at": row["last_opened_at"],
        "active": row["id"] == active_id,
    }


def list_for_user(user_id: str) -> list[dict]:
    active_id = db.get_active_workspace_id(user_id)
    return [_public(row, active_id) for row in db.list_workspaces(user_id)]


def get_for_user(workspace_id: str, user_id: str) -> dict | None:
    row = db.get_workspace(workspace_id, user_id)
    if row is None:
        return None
    return _public(row, db.get_active_workspace_id(user_id))


def open_for_user(user_id: str, relative_path: str) -> dict:
    directory, normalized = workspace_fs.workspace_directory(relative_path)
    name = directory.name or workspace_fs.ensure_root().name or "Workspace"
    row = db.create_or_touch_workspace(user_id, normalized, name)
    db.set_active_workspace_id(user_id, row["id"])
    return _public(row, row["id"])


def touch_for_user(workspace_id: str, user_id: str) -> dict | None:
    if not db.touch_workspace(workspace_id, user_id):
        return None
    db.set_active_workspace_id(user_id, workspace_id)
    return get_for_user(workspace_id, user_id)


def close_for_user(workspace_id: str, user_id: str) -> dict | None:
    row = db.get_workspace(workspace_id, user_id)
    if row is None:
        return None
    if db.get_active_workspace_id(user_id) == workspace_id:
        db.set_active_workspace_id(user_id, None)
    return _public(row, None)


def delete_for_user(workspace_id: str, user_id: str) -> bool:
    if db.get_active_workspace_id(user_id) == workspace_id:
        db.set_active_workspace_id(user_id, None)
    return db.delete_workspace(workspace_id, user_id)


def row_for_fs(workspace_id: str, user_id: str) -> dict:
    row = db.get_workspace(workspace_id, user_id)
    if row is None:
        raise workspace_fs.WorkspacePathError("unknown workspace")
    # Verify the persisted relative path every time. A mount can disappear or
    # be remapped between requests; never trust stale metadata as a path.
    workspace_fs.workspace_directory(row["relative_path"])
    return row
