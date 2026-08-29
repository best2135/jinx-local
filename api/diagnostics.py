"""Privacy-safe runtime diagnostics and support-bundle generation.

Diagnostics is deliberately a small, read-only view over the existing startup
handshake, health snapshot, and durable job status. It never reads chat
messages, prompts, generations, media files, settings, or credential stores.
The support bundle is assembled in memory as a bounded zip containing only
sanitized metadata and failure summaries; nothing is uploaded or persisted by
this module.
"""

from __future__ import annotations

import hashlib
import io
import json
import platform
import re
import sqlite3
import sys
import zipfile
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from api import db, desktop_handshake, system_health

DIAGNOSTICS_CONTRACT_VERSION = 1
SUPPORT_BUNDLE_VERSION = 1
MAX_FAILURES = 20
MAX_FAILURE_MESSAGE_LENGTH = 500
MAX_SUPPORT_BUNDLE_BYTES = 1_000_000

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]+")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?shared[_-]?secret|api[_-]?key|authorization|cookie|hf[_-]?token|password|secret|token)\b"
    r"\s*(?:=|:)\s*[^\s,;]+"
)
_BEARER_TOKEN = re.compile(r"(?i)\bBearer\s+[^\s,;]+")
_CREDENTIAL_TARGET = re.compile(r"(?i)Jinx\\Credentials\\v1\\[^\s,;)}\]]+")
_USER_CONTENT_ASSIGNMENT = re.compile(
    r"(?i)\b(prompt|message|conversation|content|attachment|params_json|system_prompt|backstory)\b"
    r"\s*(?:=|:)\s*.*"
)
_QUOTED_LITERAL = re.compile(r"(['\"])(?:\\.|(?!\1).)*\1")
_POSIX_PATH = re.compile(
    r"(?<![\w])/(?:home|Users|root|tmp|private|opt|mnt|workspace)(?:/|\\)[^\s,;)}\]]*"
)
_WINDOWS_PATH = re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s,;)}\]]*")

FailureStatus = Literal["error", "cancelled", "interrupted"]
DiagnosticActionStatus = Literal["supported", "unavailable"]


class DiagnosticGpu(BaseModel):
    index: int
    name: str
    utilization_pct: int
    vram_used_mb: int
    vram_total_mb: int
    temp_c: int


class DiagnosticService(BaseModel):
    name: str
    status: Literal["healthy", "degraded", "unavailable"]
    detail: str | None = None


class DiagnosticHealth(BaseModel):
    gpu: list[DiagnosticGpu] = Field(default_factory=list)
    services: list[DiagnosticService] = Field(default_factory=list)


class DiagnosticFailure(BaseModel):
    id: str
    kind: str
    status: FailureStatus
    message: str
    occurred_at: str
    fingerprint: str


class DiagnosticAction(BaseModel):
    id: str
    label: str
    status: DiagnosticActionStatus
    description: str
    reason: str | None = None
    component: str | None = None


class DiagnosticSystemFacts(BaseModel):
    os: str
    os_release: str
    python: str
    gpu_count: int


class DiagnosticsResponse(BaseModel):
    contract_version: Literal[1] = DIAGNOSTICS_CONTRACT_VERSION
    collected_at: str
    handshake: desktop_handshake.DesktopHandshakeResponse
    health: DiagnosticHealth
    failures: list[DiagnosticFailure] = Field(default_factory=list)
    actions: list[DiagnosticAction] = Field(default_factory=list)
    system: DiagnosticSystemFacts


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _safe_text(value: object, *, fallback: str, limit: int = MAX_FAILURE_MESSAGE_LENGTH) -> str:
    """Bound and redact text that may have originated in an exception.

    Job errors are runtime-owned, but provider libraries can echo request
    values or filesystem paths. Redacting before the value enters either the
    API response or the zip keeps the support bundle useful without treating
    an exception string as a trusted diagnostic document.
    """

    text = str(value or "").strip()
    text = _CONTROL_CHARS.sub(" ", text)
    text = _USER_CONTENT_ASSIGNMENT.sub(lambda match: f"{match.group(1)}=<redacted>", text)
    text = _SECRET_ASSIGNMENT.sub(lambda match: f"{match.group(1)}=<redacted>", text)
    text = _BEARER_TOKEN.sub("Bearer <redacted>", text)
    text = _CREDENTIAL_TARGET.sub("<credential-target>", text)
    text = _QUOTED_LITERAL.sub("<redacted>", text)
    text = _WINDOWS_PATH.sub("<path>", text)
    text = _POSIX_PATH.sub("<path>", text)
    text = " ".join(text.split())
    if not text:
        return fallback
    if len(text) > limit:
        return f"{text[: limit - 1].rstrip()}…"
    return text


def _failure_rows() -> list[dict[str, object]]:
    """Return only bounded terminal-job metadata; ignore unreadable stores."""

    try:
        # `db._connect` is the existing short-lived SQLite boundary. Keeping
        # this query here avoids widening the persistence API for a read-only
        # diagnostics view while still using the configured database location.
        with db._connect() as conn:
            rows = conn.execute(
                "SELECT id, kind, status, error, updated_at "
                "FROM jobs WHERE status IN ('error', 'cancelled', 'interrupted') "
                "ORDER BY updated_at DESC LIMIT ?",
                (MAX_FAILURES,),
            ).fetchall()
    except (OSError, sqlite3.Error):
        return []

    return [dict(row) for row in rows]


def get_recent_failures() -> list[DiagnosticFailure]:
    failures: list[DiagnosticFailure] = []
    for row in _failure_rows():
        status = str(row.get("status") or "error")
        if status not in {"error", "cancelled", "interrupted"}:
            continue
        raw_error = str(row.get("error") or "")
        safe_message = _safe_text(
            raw_error,
            fallback=f"{status.capitalize()} local job; no additional detail was recorded.",
        )
        # Fingerprint only the already-sanitized message. Hashing a raw
        # exception could preserve a guessable credential-derived identifier.
        fingerprint = hashlib.sha256(safe_message.encode("utf-8")).hexdigest()[:12]
        failures.append(
            DiagnosticFailure(
                id=_safe_text(row.get("id"), fallback="unknown-job", limit=120),
                kind=_safe_text(row.get("kind"), fallback="local job", limit=80),
                status=status,
                message=safe_message,
                occurred_at=_safe_text(row.get("updated_at"), fallback="unknown time", limit=40),
                fingerprint=fingerprint,
            )
        )
    return failures


def _services(snapshot: dict) -> list[DiagnosticService]:
    services: list[DiagnosticService] = []
    for item in snapshot.get("containers", []):
        name = _safe_text(item.get("name"), fallback="local service", limit=40)
        raw_status = str(item.get("status") or "unavailable")
        status: Literal["healthy", "degraded", "unavailable"]
        if raw_status == "healthy":
            status = "healthy"
            detail = None
        elif raw_status in {"degraded", "down"}:
            status = "degraded" if raw_status == "degraded" else "unavailable"
            detail = f"{name} is not reachable from the local API"
        else:
            status = "unavailable"
            detail = "The local API could not classify this service"
        services.append(DiagnosticService(name=name, status=status, detail=detail))
    return services


def _actions(handshake: desktop_handshake.DesktopHandshakeResponse) -> list[DiagnosticAction]:
    actions = [
        DiagnosticAction(
            id="retry-health",
            label="Check again",
            status="supported",
            description="Run a fresh local handshake and component health check.",
        )
    ]
    for component, health in handshake.components.items():
        if health.status == "healthy":
            continue
        actions.append(
            DiagnosticAction(
                id=f"restart-{component}",
                label=f"Restart {component}",
                status="unavailable",
                description=f"Restart the managed {component} process.",
                reason=(
                    "This self-hosted runtime is managed outside Jinx. Restart it from its service manager, "
                    "then check again."
                    if health.status != "healthy"
                    else "Component repair is not exposed by the self-hosted edition."
                ),
                component=component,
            )
        )
    return actions


def get_diagnostics(snapshot: dict | None = None) -> DiagnosticsResponse:
    """Collect a bounded, read-only diagnostics snapshot."""

    health_snapshot = snapshot if snapshot is not None else system_health.get_health_snapshot()
    handshake = desktop_handshake.get_handshake(health_snapshot)
    gpu = [DiagnosticGpu(**item) for item in health_snapshot.get("gpu", [])]
    return DiagnosticsResponse(
        collected_at=_now(),
        handshake=handshake,
        health=DiagnosticHealth(gpu=gpu, services=_services(health_snapshot)),
        failures=get_recent_failures(),
        actions=_actions(handshake),
        system=DiagnosticSystemFacts(
            os=platform.system() or "unknown",
            os_release=platform.release() or "unknown",
            python=sys.version.split()[0],
            gpu_count=len(gpu),
        ),
    )


def build_support_bundle(snapshot: dict | None = None) -> tuple[bytes, str]:
    """Build an in-memory reviewable bundle with no user-content sources."""

    diagnostics = get_diagnostics(snapshot)
    generated_at = diagnostics.collected_at
    manifest = {
        "bundle_version": SUPPORT_BUNDLE_VERSION,
        "generated_at": generated_at,
        "purpose": "reviewable local runtime diagnostics",
        "files": ["manifest.json", "diagnostics.json"],
        "includes": [
            "desktop handshake contract and component status",
            "GPU and local service health facts",
            "bounded, sanitized terminal job summaries",
        ],
        "excludes": [
            "credentials and tokens",
            "chat prompts and conversations",
            "generated media and attachments",
            "model weights",
            "SQLite databases and arbitrary filesystem paths",
            "automatic telemetry or uploads",
        ],
    }
    documents = {
        "manifest.json": manifest,
        "diagnostics.json": diagnostics.model_dump(mode="json"),
    }

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, value in documents.items():
            encoded = json.dumps(value, indent=2, sort_keys=True).encode("utf-8")
            bundle.writestr(name, encoded)
    payload = archive.getvalue()
    if len(payload) > MAX_SUPPORT_BUNDLE_BYTES:
        raise ValueError("support bundle exceeded the diagnostics size limit")
    timestamp = generated_at.replace("-", "").replace(":", "").replace("T", "-").replace("Z", "")
    return payload, f"jinx-support-{timestamp}.zip"
