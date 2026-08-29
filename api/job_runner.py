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
        if db.job_pause_requested(job_id):
            db.mark_job_paused(job_id)
            return
        # A queued job can be cancelled or paused atomically after the first
        # checks above but before this worker claims it. Treat a failed claim
        # as a no-op instead of reviving a paused row or running work after a
        # restart; finish the small cancel race so no queued row is stranded
        # with only ``cancel_requested`` set.
        if not db.mark_job_running(job_id):
            pending = db.get_job(job_id)
            if pending and pending.get("status") == job_states.QUEUED:
                if pending.get("cancel_requested"):
                    db.mark_job_finished(job_id, job_states.CANCELLED)
                elif pending.get("pause_requested"):
                    db.mark_job_paused(job_id)
            return
        try:
            extra = work() or {}
            db.mark_job_finished(job_id, job_states.DONE, **extra)
        except job_states.JobPausedError:
            db.mark_job_paused(job_id)
        except job_states.JobCancelledError:
            db.mark_job_finished(job_id, job_states.CANCELLED)
        except ProviderError as e:
            print(f"[api/job_runner] {label} {job_id} failed (provider error): {e}")
            db.mark_job_finished(job_id, job_states.ERROR, error=str(e))
        except Exception as e:
            print(f"[api/job_runner] {label} {job_id} failed: {e}")
            db.mark_job_finished(job_id, job_states.ERROR, error=str(e))

    return _executor.submit(_runner)


def resume_transfer(job: dict) -> concurrent.futures.Future | None:
    """Submit a known resumable transfer using its durable job metadata.

    Imports stay inside the function to avoid a module cycle: both download
    adapters depend on this runner for their bounded execution. Library moves
    and generation jobs intentionally have no automatic resume path.
    """
    kind = job.get("kind")
    if kind == "model_download":
        from api import models_download

        return models_download.resume_download_job(job)
    if kind == "model_catalog_download":
        from api import model_catalog

        return model_catalog.resume_catalog_download_job(job)
    if kind == "model_asset_move":
        from api import model_assets

        return model_assets.resume_move_job(job)
    return None


def recover_resumable_jobs() -> list[concurrent.futures.Future]:
    """Recover only interrupted model transfers after backend startup.

    ``db.init_db`` marks every previously running job as interrupted because a
    Python worker cannot survive process restart. Only rows explicitly marked
    resumable are submitted again; generation and filesystem jobs remain
    interrupted for a user-directed retry/repair path.
    """
    recovered: list[concurrent.futures.Future] = []
    jobs = db.list_jobs(statuses={job_states.INTERRUPTED}, resumable=True)
    for job in jobs:
        # ``run_job`` claims only queued rows. Requeue the recovered row first
        # so startup recovery actually resumes it instead of silently
        # returning a future whose worker never runs.
        queued = db.requeue_job(job["id"], job.get("user_id"))
        if queued is None:
            continue
        future = resume_transfer(queued)
        if future is not None:
            recovered.append(future)
        else:
            db.mark_job_finished(
                job["id"],
                job_states.ERROR,
                error="job cannot be resumed",
            )
    return recovered
