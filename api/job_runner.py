"""Bounded background-job execution over the existing `jobs` table.

Replaces the previous pattern in video_models.py/models_download.py of
spawning one unbounded `threading.Thread(daemon=True)` per job with a single
shared thread pool sized by `JOB_CONCURRENCY` (default 1 — this machine has
one GPU and one ComfyUI instance, which has no concurrency of its own to
exploit; per-provider limits, e.g. letting Ollama run alongside a ComfyUI job,
remain outside this runner). The `jobs` table with `status='queued'`
rows already *is* the durable queue (see ARCHITECTURE.md, "Orchestration") — this
module only bounds how many of those rows execute at once, and gives every
job kind the same queued→running→terminal lifecycle, including cooperative
cancellation via `job_states.JobCancelledError`.
"""
import concurrent.futures
import os
from collections.abc import Callable

from api import db, job_states
from api.providers import ProviderError

JOB_CONCURRENCY = max(1, int(os.getenv("JOB_CONCURRENCY", "1")))

_executor = concurrent.futures.ThreadPoolExecutor(max_workers=JOB_CONCURRENCY, thread_name_prefix="jinx-job")


def submit(fn: Callable, *args, **kwargs) -> concurrent.futures.Future:
    """Raw pass-through to the bounded pool, for callers that manage a job's
    status transitions themselves. Prefer `run_job` for anything with a
    normal queued→running→terminal lifecycle."""
    return _executor.submit(fn, *args, **kwargs)


def run_job(job_id: str, work: Callable[[], dict | None], label: str = "job") -> concurrent.futures.Future:
    """Runs `work` under the bounded pool with the lifecycle every job kind
    needs: skip entirely if the job was already cancelled while still queued,
    mark it running, then translate the outcome into a terminal status —
    `JobCancelledError` becomes `cancelled`, any other exception becomes
    `error`, and a normal return becomes `done`. `work` takes no arguments
    (the caller closes over whatever it needs) and may return a dict of extra
    job fields to persist alongside the `done` status (e.g. `result_file`).
    `label` only affects the failure log line (e.g. "video job", "chat pull
    job") — it isn't persisted anywhere."""

    def _runner():
        if db.job_cancel_requested(job_id):
            db.mark_job_finished(job_id, job_states.CANCELLED)
            return
        db.mark_job_running(job_id)
        try:
            extra = work() or {}
            db.mark_job_finished(job_id, job_states.DONE, **extra)
        except job_states.JobCancelledError:
            db.mark_job_finished(job_id, job_states.CANCELLED)
        except ProviderError as e:
            print(f"[api/job_runner] {label} {job_id} failed (provider error): {e}")
            db.mark_job_finished(job_id, job_states.ERROR, error=str(e))
        except Exception as e:
            print(f"[api/job_runner] {label} {job_id} failed: {e}")
            db.mark_job_finished(job_id, job_states.ERROR, error=str(e))

    return _executor.submit(_runner)
