"""Typed startup contract shared by the desktop adapter and FastAPI.

The self-hosted edition uses the same response as the future desktop loopback
adapter. Runtime ownership and bearer-token authentication belong to the
desktop process; this module only reports the current API/runtime state.
"""

from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel, Field

from api import system_health

DESKTOP_HANDSHAKE_CONTRACT_VERSION = 1
# This is a build-embedded API contract.  The managed desktop launcher may
# select a signed runtime manifest, but it must never be able to change the
# API version the backend reports through its environment.
API_VERSION = "0.1.0"
RUNTIME_MANIFEST_VERSION = os.getenv("JINX_RUNTIME_MANIFEST_VERSION", "self-hosted-v1")

ComponentStatus = Literal["healthy", "degraded", "unavailable"]
CapabilityStatus = Literal["supported", "limited", "unavailable"]


class ComponentHealth(BaseModel):
    status: ComponentStatus
    detail: str | None = None


class CapabilitySupport(BaseModel):
    status: CapabilityStatus
    reason: str | None = None


class DesktopHandshakeResponse(BaseModel):
    contract_version: Literal[1] = Field(default=DESKTOP_HANDSHAKE_CONTRACT_VERSION)
    api_version: str = Field(min_length=1)
    runtime_manifest_version: str = Field(min_length=1)
    components: dict[str, ComponentHealth]
    capabilities: dict[str, CapabilitySupport]


def _component_status(snapshot: dict, name: str) -> ComponentHealth:
    if name == "api":
        return ComponentHealth(status="healthy")

    entry = next((item for item in snapshot.get("containers", []) if item.get("name") == name), None)
    if entry and entry.get("status") == "healthy":
        return ComponentHealth(status="healthy")
    return ComponentHealth(status="unavailable", detail=f"{name} is not reachable")


def _capability(status: ComponentHealth, name: str) -> CapabilitySupport:
    if status.status == "healthy":
        return CapabilitySupport(status="supported")
    return CapabilitySupport(status="unavailable", reason=f"{name} requires its local runtime component")


def get_handshake(snapshot: dict | None = None) -> DesktopHandshakeResponse:
    """Return the fail-closed startup contract for the current local runtime."""

    health = snapshot if snapshot is not None else system_health.get_health_snapshot()
    components = {
        name: _component_status(health, name)
        for name in ("api", "ollama", "comfyui")
    }
    return DesktopHandshakeResponse(
        api_version=API_VERSION,
        runtime_manifest_version=RUNTIME_MANIFEST_VERSION,
        components=components,
        capabilities={
            "chat": _capability(components["ollama"], "chat"),
            "image": _capability(components["comfyui"], "image"),
            "video": _capability(components["comfyui"], "video"),
        },
    )
