"""Discover user-visible local project tasks without executing them."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from api import workspace_fs

MAX_TASKS = 80
_TARGET = re.compile(r"^([A-Za-z0-9_.:/-]+)\s*:(?:\s|$)")


class ProjectTaskError(Exception):
    pass


def _package_tasks(root: Path) -> list[dict[str, Any]]:
    package = root / "package.json"
    if not package.is_file():
        return []
    try:
        data = json.loads(package.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return []
    return [
        {"id": f"npm:{name}", "label": str(name), "command": f"npm run {name}", "kind": "script", "source": "package.json"}
        for name in list(scripts)[:MAX_TASKS]
        if isinstance(name, str) and name.strip()
    ]


def _make_tasks(root: Path) -> list[dict[str, Any]]:
    makefile = root / "Makefile"
    if not makefile.is_file():
        return []
    try:
        lines = makefile.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    names: list[str] = []
    for line in lines:
        match = _TARGET.match(line)
        if match and not match.group(1).startswith("."):
            name = match.group(1)
            if name not in names:
                names.append(name)
    return [
        {"id": f"make:{name}", "label": name, "command": f"make {name}", "kind": "make", "source": "Makefile"}
        for name in names[:MAX_TASKS]
    ]


def _python_tasks(root: Path) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    if (root / "pytest.ini").is_file() or (root / "pyproject.toml").is_file() or (root / "tests").is_dir():
        candidates.extend(
            [
                {"id": "python:tests", "label": "Run Python tests", "command": "python -m pytest", "kind": "test", "source": "Python project"},
                {"id": "python:compile", "label": "Compile Python", "command": "python -m compileall -q .", "kind": "check", "source": "Python project"},
            ]
        )
    return candidates


def discover(workspace_relative_path: str) -> list[dict[str, Any]]:
    root, _ = workspace_fs.workspace_directory(workspace_relative_path)
    seen: set[str] = set()
    tasks: list[dict[str, Any]] = []
    for candidate in (_package_tasks(root), _make_tasks(root), _python_tasks(root)):
        for task in candidate:
            if task["id"] in seen:
                continue
            seen.add(task["id"])
            tasks.append(task)
            if len(tasks) >= MAX_TASKS:
                return tasks
    return tasks
