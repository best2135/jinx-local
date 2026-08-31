"""Resolve Jinx-owned mutable backend state through one durable seam.

Self-hosted deployments keep their historical ``api/data`` default. The
desktop shell supplies ``JINX_DATA_DIR`` before Python starts so SQLite,
relocation journals, avatars, and default workspaces live outside the
replaceable verified runtime.
"""

from __future__ import annotations

import os
from pathlib import Path

DATA_DIR_ENV = "JINX_DATA_DIR"


def root() -> Path:
    """Return the configured Jinx data root without discovering user files."""

    configured = os.getenv(DATA_DIR_ENV, "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parent / "data"
