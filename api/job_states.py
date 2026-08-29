"""Centralized `jobs.status` literals.

Before this, 'queued'/'running'/'done'/'error' were scattered as bare string
literals across db.py, video_models.py, and models_download.py. This module
is the single source of truth for that set — import the constants instead of
re-typing the strings, so a typo can't silently produce a value nothing polls
for.

`paused` is a cooperative user pause for resumable transfers. `cancelled` is a
user-initiated stop via `POST /jobs/{id}/cancel`, `interrupted` is what
`db.init_db()` now flips a still-`queued`/`running` job to on backend restart —
previously indistinguishable from a genuine `error`, since a process restart
can't resume a Python thread.
"""
from typing import Literal

QUEUED: Literal["queued"] = "queued"
RUNNING: Literal["running"] = "running"
DONE: Literal["done"] = "done"
ERROR: Literal["error"] = "error"
CANCELLED: Literal["cancelled"] = "cancelled"
INTERRUPTED: Literal["interrupted"] = "interrupted"
PAUSED: Literal["paused"] = "paused"

JobStatus = Literal["queued", "running", "paused", "done", "error", "cancelled", "interrupted"]

TERMINAL_STATUSES: frozenset[str] = frozenset({DONE, ERROR, CANCELLED, INTERRUPTED})
ACTIVE_STATUSES: frozenset[str] = frozenset({QUEUED, RUNNING})
RESUMABLE_STATUSES: frozenset[str] = frozenset({PAUSED, INTERRUPTED, ERROR, CANCELLED})


class JobCancelledError(Exception):
    """Raised by a running job's own code when it observes `cancel_requested`
    set on its row — the cooperative half of cancellation (the other half is
    whatever provider-specific interrupt call the job makes, e.g. ComfyUI's
    `POST /interrupt`). Caught once, at the job_runner boundary."""


class JobPausedError(Exception):
    """Raised by a resumable transfer after it observes a pause request.

    The worker leaves the partial file in place and records ``paused`` rather
    than treating a user pause as a failed transfer. A later explicit resume
    requeues the same durable row and lets range support pick up the partial
    file.
    """
