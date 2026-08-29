"""Archive artifact path and provenance helpers.

The generation modules keep their historical ``IMAGE_DIR``/``VIDEO_DIR``
aliases for self-hosted compatibility.  This module provides the desktop-safe
path and sidecar contract without exposing arbitrary filesystem paths to API
callers.
"""

from __future__ import annotations

from pathlib import Path

from api import storage


def path_for(kind: str, file_name: object) -> Path:
    """Resolve one archived artifact through the active storage layout."""

    return storage.media_path(kind, file_name)


def metadata_path(generation_id: str) -> Path:
    return storage.artifact_metadata_path(generation_id)


def write_provenance(generation: dict) -> None:
    """Write a desktop Library sidecar; self-hosted mode is a no-op."""

    storage.write_artifact_metadata(generation)
