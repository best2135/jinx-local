"""Workspace-scoped pseudo-terminal sessions.

The terminal is intentionally opt-in and short-lived.  A Next.js request
obtains a one-time opaque token from :class:`TerminalManager`; only a browser
holding that token can upgrade to the FastAPI WebSocket.  No internal API
secret or arbitrary cwd is accepted over the socket.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import secrets
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOKEN_TTL_SECONDS = 120
MAX_INPUT_BYTES = 64 * 1024
MAX_COLS = 400
MAX_ROWS = 200


class TerminalSessionError(Exception):
    pass


class _Pty:
    def read(self, size: int = 4096) -> str:
        raise NotImplementedError

    def write(self, data: str) -> None:
        raise NotImplementedError

    def resize(self, rows: int, cols: int) -> None:
        raise NotImplementedError

    def alive(self) -> bool:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class _PosixPty(_Pty):
    def __init__(self, cwd: Path):
        import fcntl
        import pty
        import termios

        self._fcntl = fcntl
        self._termios = termios
        self._master, slave = pty.openpty()
        shell = os.getenv("SHELL") or "/bin/bash"
        try:
            self._process = subprocess.Popen(
                [shell],
                cwd=cwd,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                close_fds=True,
                start_new_session=True,
                env=os.environ.copy(),
            )
        finally:
            os.close(slave)
        self.resize(32, 120)

    def read(self, size: int = 4096) -> str:
        return os.read(self._master, size).decode("utf-8", errors="replace")

    def write(self, data: str) -> None:
        os.write(self._master, data.encode("utf-8", errors="replace"))

    def resize(self, rows: int, cols: int) -> None:
        import struct

        winsize = struct.pack("HHHH", rows, cols, 0, 0)
        self._fcntl.ioctl(self._master, self._termios.TIOCSWINSZ, winsize)

    def alive(self) -> bool:
        return self._process.poll() is None

    def close(self) -> None:
        if self.alive():
            self._process.terminate()
            try:
                self._process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._process.kill()
        try:
            os.close(self._master)
        except OSError:
            pass


class _WindowsPty(_Pty):
    def __init__(self, cwd: Path):
        try:
            from winpty import PtyProcess
        except ImportError as exc:
            raise TerminalSessionError("Windows PTY support is not installed") from exc
        shell = os.getenv("COMSPEC") or "cmd.exe"
        self._process = PtyProcess.spawn(shell, cwd=str(cwd), env=os.environ.copy())
        self.resize(32, 120)

    def read(self, size: int = 4096) -> str:
        return self._process.read(size)

    def write(self, data: str) -> None:
        self._process.write(data)

    def resize(self, rows: int, cols: int) -> None:
        if hasattr(self._process, "setwinsize"):
            self._process.setwinsize(rows, cols)
        elif hasattr(self._process, "set_size"):
            self._process.set_size(cols, rows)

    def alive(self) -> bool:
        return bool(self._process.isalive())

    def close(self) -> None:
        self._process.close(force=True)


def _spawn(cwd: Path) -> _Pty:
    return _WindowsPty(cwd) if os.name == "nt" else _PosixPty(cwd)


@dataclass
class TerminalSession:
    terminal_id: str
    workspace_id: str
    user_id: str
    cwd: Path
    pty: _Pty
    output: queue.Queue[str | None] = field(default_factory=queue.Queue)
    closed: threading.Event = field(default_factory=threading.Event)
    reader: threading.Thread | None = None

    def start_reader(self) -> None:
        def read_loop() -> None:
            try:
                while not self.closed.is_set() and self.pty.alive():
                    chunk = self.pty.read()
                    if chunk:
                        self.output.put(chunk)
            except (EOFError, OSError, ValueError):
                pass
            finally:
                self.output.put(None)

        self.reader = threading.Thread(target=read_loop, name=f"jinx-terminal-{self.terminal_id}", daemon=True)
        self.reader.start()

    def close(self) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        self.pty.close()


@dataclass
class _PendingToken:
    token_hash: str
    terminal_id: str
    workspace_id: str
    user_id: str
    cwd: Path
    expires_at: float


class TerminalManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._pending: dict[str, _PendingToken] = {}
        self._sessions: dict[str, TerminalSession] = {}

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _cleanup(self) -> None:
        now = time.time()
        for key, pending in list(self._pending.items()):
            if pending.expires_at <= now:
                self._pending.pop(key, None)

    def issue(self, workspace_id: str, user_id: str, cwd: Path) -> dict:
        token = secrets.token_urlsafe(32)
        terminal_id = uuid.uuid4().hex
        pending = _PendingToken(
            token_hash=self._hash(token),
            terminal_id=terminal_id,
            workspace_id=workspace_id,
            user_id=user_id,
            cwd=cwd,
            expires_at=time.time() + TOKEN_TTL_SECONDS,
        )
        with self._lock:
            self._cleanup()
            self._pending[pending.token_hash] = pending
        return {
            "terminal_id": terminal_id,
            "token": token,
            "expires_in": TOKEN_TTL_SECONDS,
            "websocket_path": f"/workspaces/{workspace_id}/terminal/{terminal_id}",
        }

    def accept(self, workspace_id: str, terminal_id: str, token: str) -> TerminalSession | None:
        token_hash = self._hash(token)
        with self._lock:
            self._cleanup()
            pending = self._pending.get(token_hash)
            if pending is None or pending.terminal_id != terminal_id or pending.workspace_id != workspace_id:
                return None
            self._pending.pop(token_hash, None)
            try:
                session = TerminalSession(
                    terminal_id=terminal_id,
                    workspace_id=workspace_id,
                    user_id=pending.user_id,
                    cwd=pending.cwd,
                    pty=_spawn(pending.cwd),
                )
            except (OSError, TerminalSessionError):
                return None
            session.start_reader()
            self._sessions[terminal_id] = session
            return session

    def get(self, terminal_id: str) -> TerminalSession | None:
        with self._lock:
            return self._sessions.get(terminal_id)

    def close(self, terminal_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(terminal_id, None)
        if session:
            session.close()


terminal_manager = TerminalManager()


async def next_output(session: TerminalSession) -> str | None:
    try:
        return await asyncio.to_thread(session.output.get, True, 0.25)
    except queue.Empty:
        return ""


def parse_message(raw: str) -> dict[str, Any]:
    if len(raw.encode("utf-8")) > MAX_INPUT_BYTES:
        raise TerminalSessionError("terminal message is too large")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise TerminalSessionError("terminal messages must be JSON") from exc
    if not isinstance(payload, dict):
        raise TerminalSessionError("terminal message must be an object")
    return payload


def resize(session: TerminalSession, payload: dict[str, Any]) -> None:
    try:
        cols = max(20, min(MAX_COLS, int(payload.get("cols", 120))))
        rows = max(5, min(MAX_ROWS, int(payload.get("rows", 32))))
    except (TypeError, ValueError) as exc:
        raise TerminalSessionError("terminal dimensions are invalid") from exc
    session.pty.resize(rows, cols)
