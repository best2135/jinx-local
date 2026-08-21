"""Optional local Language Server Protocol bridge.

Servers are configured by the machine owner through ``JINX_LSP_COMMANDS``;
the browser can choose only an operation and a relative document path. A
fresh short-lived process is used per request so sessions cannot linger or
execute AI-generated commands. When no server is configured, the API returns
an explicit unavailable state and the editor continues to work normally.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Literal

from api import workspace_fs

MAX_MESSAGES = 64
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
LspOperation = Literal["diagnostics", "completion"]


class LanguageServiceError(Exception):
    pass


def configured_commands() -> dict[str, list[str]]:
    raw = os.getenv("JINX_LSP_COMMANDS", "").strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise LanguageServiceError("JINX_LSP_COMMANDS must be valid JSON") from exc
    if not isinstance(value, dict):
        raise LanguageServiceError("JINX_LSP_COMMANDS must be an object")
    commands: dict[str, list[str]] = {}
    for language, command in value.items():
        if not isinstance(language, str) or not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
            continue
        commands[language] = command[:16]
    return commands


def available() -> list[str]:
    return sorted(configured_commands())


def _language_id(language: str) -> str:
    return {"typescript": "typescript", "javascript": "javascript", "python": "python"}.get(language, language)


class _Client:
    def __init__(self, command: list[str], cwd: Path):
        try:
            self.process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except (OSError, ValueError) as exc:
            raise LanguageServiceError("configured language server could not start") from exc
        if self.process.stdin is None or self.process.stdout is None:
            self.close()
            raise LanguageServiceError("language server did not expose stdio")
        self._messages: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, name="jinx-lsp-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        stream = self.process.stdout
        try:
            while self.process.poll() is None:
                headers: dict[str, str] = {}
                while True:
                    line = stream.readline()
                    if not line:
                        return
                    decoded = line.decode("ascii", errors="replace").strip()
                    if not decoded:
                        break
                    if ":" in decoded:
                        key, value = decoded.split(":", 1)
                        headers[key.lower().strip()] = value.strip()
                length = int(headers.get("content-length", "0"))
                if length <= 0 or length > MAX_MESSAGE_BYTES:
                    continue
                raw = stream.read(length)
                if not raw:
                    return
                try:
                    message = json.loads(raw.decode("utf-8"))
                except (TypeError, ValueError):
                    continue
                if isinstance(message, dict):
                    self._messages.put(message)
        finally:
            self._messages.put(None)

    def send(self, payload: dict[str, Any]) -> None:
        if self.process.stdin is None:
            raise LanguageServiceError("language server stdin is closed")
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.process.stdin.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
        self.process.stdin.flush()

    def wait_for(self, request_id: int, timeout: float = 5.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                message = self._messages.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                continue
            if message is None:
                break
            if message.get("id") == request_id:
                return message
        raise LanguageServiceError("language server did not answer in time")

    def notifications(self, timeout: float = 1.0) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while len(items) < MAX_MESSAGES and time.monotonic() < deadline:
            try:
                message = self._messages.get(timeout=max(0.02, deadline - time.monotonic()))
            except queue.Empty:
                continue
            if message is None:
                break
            if "method" in message and "id" not in message:
                items.append(message)
        return items

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()


def _request(
    workspace_relative_path: str,
    path: str,
    language: str,
    operation: LspOperation,
    line: int = 1,
    column: int = 1,
) -> dict[str, Any]:
    commands = configured_commands()
    command = commands.get(language)
    if not command:
        return {"available": False, "language": language, "diagnostics": [], "items": []}
    workspace, _ = workspace_fs.workspace_directory(workspace_relative_path)
    file = workspace_fs.read_file(workspace_relative_path, path)
    uri = (workspace / Path(*file["path"].split("/"))).resolve().as_uri()
    client = _Client(command, workspace)
    try:
        client.send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "processId": os.getpid(),
                "rootUri": workspace.as_uri(),
                "capabilities": {},
                "workspaceFolders": [{"uri": workspace.as_uri(), "name": workspace.name}],
            },
        })
        initialized = client.wait_for(1)
        if "error" in initialized:
            raise LanguageServiceError("language server initialization failed")
        client.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        client.send({
            "jsonrpc": "2.0",
            "method": "textDocument/didOpen",
            "params": {
                "textDocument": {
                    "uri": uri,
                    "languageId": _language_id(language),
                    "version": 1,
                    "text": file["content"],
                }
            },
        })
        if operation == "diagnostics":
            diagnostics = [
                message.get("params", {})
                for message in client.notifications(1.5)
                if message.get("method") == "textDocument/publishDiagnostics"
                and message.get("params", {}).get("uri") == uri
            ]
            return {
                "available": True,
                "language": language,
                "diagnostics": diagnostics[-1].get("diagnostics", []) if diagnostics else [],
                "items": [],
            }
        request_line = max(0, int(line) - 1)
        request_column = max(0, int(column) - 1)
        client.send({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "textDocument/completion",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": request_line, "character": request_column},
            },
        })
        response = client.wait_for(2)
        result = response.get("result") if isinstance(response, dict) else None
        items = result.get("items", []) if isinstance(result, dict) else result if isinstance(result, list) else []
        return {"available": True, "language": language, "diagnostics": [], "items": items[:100]}
    finally:
        client.close()


def request(
    workspace_relative_path: str,
    path: str,
    language: str,
    operation: LspOperation,
    line: int = 1,
    column: int = 1,
) -> dict[str, Any]:
    if operation not in {"diagnostics", "completion"}:
        raise LanguageServiceError("unknown language-service operation")
    if line < 1 or column < 1 or line > 1_000_000 or column > 1_000_000:
        raise LanguageServiceError("editor position is invalid")
    return _request(workspace_relative_path, path, language, operation, line, column)
