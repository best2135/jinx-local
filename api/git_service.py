"""Read-only local Git observability for a Code workspace.

The browser cannot supply Git arguments. Every invocation uses a fixed
allowlist, runs inside the already validated workspace directory, and is
bounded by a short timeout/output cap. There is deliberately no remote,
push, hook, or AI-triggered Git operation here.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

MAX_OUTPUT_CHARS = 60_000
TIMEOUT_SECONDS = 8


class GitError(Exception):
    pass


def _run(cwd: Path, args: list[str]) -> str:
    if not args or any("\x00" in item for item in args):
        raise GitError("invalid Git request")
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            check=False,
            env=os.environ.copy(),
        )
    except FileNotFoundError as exc:
        raise GitError("Git is not installed on this machine") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError("Git took too long to respond") from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip()
        if "not a git repository" in message.lower():
            raise GitError("this workspace is not a Git repository")
        raise GitError(message[:500] or "Git command failed")
    return result.stdout[:MAX_OUTPUT_CHARS]


def _status(cwd: Path) -> dict[str, Any]:
    output = _run(cwd, ["status", "--porcelain=v1", "-b"])
    lines = output.splitlines()
    branch_line = lines[0] if lines and lines[0].startswith("## ") else "## (unknown)"
    branch = branch_line[3:].strip()
    ahead = behind = 0
    tracking = re.search(r"\[ahead (\d+)(?:, behind (\d+))?\]", branch)
    if tracking:
        ahead = int(tracking.group(1))
        behind = int(tracking.group(2) or 0)
    else:
        tracking = re.search(r"\[behind (\d+)\]", branch)
        if tracking:
            behind = int(tracking.group(1))
    changes: list[dict[str, str]] = []
    for line in lines[1:]:
        if len(line) < 3:
            continue
        code = line[:2]
        path = line[3:].strip()
        if " -> " in path:
            path = path.rsplit(" -> ", 1)[-1]
        changes.append({"code": code, "path": path})
    return {
        "available": True,
        "branch": branch.split("...", 1)[0].split(" [", 1)[0],
        "tracking": branch if "..." in branch else None,
        "ahead": ahead,
        "behind": behind,
        "clean": not changes,
        "changes": changes[:500],
    }


def snapshot(cwd: Path) -> dict[str, Any]:
    """Return status, bounded diff, and a short local history."""
    status = _status(cwd)
    try:
        diff = _run(cwd, ["diff", "--no-ext-diff", "--unified=3"])
        log_raw = _run(cwd, ["log", "-8", "--date=iso-strict", "--format=%H%x09%ad%x09%an%x09%s"])
    except GitError:
        raise
    commits: list[dict[str, str]] = []
    for line in log_raw.splitlines():
        parts = line.split("\t", 3)
        if len(parts) == 4:
            commits.append({"sha": parts[0], "date": parts[1], "author": parts[2], "subject": parts[3]})
    return {**status, "diff": diff, "commits": commits}


def is_repository(cwd: Path) -> bool:
    try:
        _run(cwd, ["rev-parse", "--show-toplevel"])
    except GitError:
        return False
    return True
