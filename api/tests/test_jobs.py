import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from api import db, job_runner, job_states
from api.providers import ProviderUnavailableError


class DurableJobTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def test_schema_versions_are_recorded(self):
        conn = sqlite3.connect(db._DB_FILE)
        try:
            versions = [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
            user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()

        self.assertEqual(versions, list(range(1, len(db._MIGRATIONS) + 1)))
        self.assertEqual(user_version, len(db._MIGRATIONS))

    def test_job_updates_are_persisted_and_owner_scoped(self):
        job_id = db.create_job("local", "video", "wan22")
        self.assertEqual(db.get_job(job_id, "local")["status"], "queued")
        self.assertIsNone(db.get_job(job_id, "other"))

        self.assertTrue(db.update_job(job_id, status="done", progress=1.0, result_file="clip.mp4"))
        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result_file"], "clip.mp4")

    def test_restart_marks_active_jobs_as_interrupted(self):
        job_id = db.create_job("local", "video", "wan22")
        db.update_job(job_id, status="running")

        db.init_db()

        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], "interrupted")
        self.assertEqual(job["error"], "job interrupted by backend restart")
        self.assertIsNotNone(job["finished_at"])

    def test_job_updates_reject_unknown_columns(self):
        job_id = db.create_job("local", "download", "image:base")
        with self.assertRaises(ValueError):
            db.update_job(job_id, user_id="someone-else")

    def test_record_generation_uses_supplied_gen_id(self):
        # image_models.start_job's `gen_id` passthrough (Phase 3) relies on
        # this — chat_visuals needs the generation id before the job that
        # will eventually call record_generation() even starts.
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "abc.png", gen_id="pregenerated-id")
        self.assertEqual(gen_id, "pregenerated-id")
        self.assertEqual(db.get_generation("pregenerated-id", "local")["file_name"], "abc.png")

    def test_record_generation_generates_id_when_not_supplied(self):
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "abc.png")
        self.assertTrue(gen_id)
        self.assertEqual(db.get_generation(gen_id, "local")["file_name"], "abc.png")

    def test_record_generation_provenance_fields_round_trip(self):
        job_id = db.create_job("local", "image", "juggernaut")
        params_json = '{"seed":42,"steps":30}'

        gen_id = db.record_generation(
            "local", "image", "juggernaut", "a cat", "abc.png",
            job_id=job_id, params_json=params_json,
        )

        row = db.get_generation(gen_id, "local")
        self.assertEqual(row["job_id"], job_id)
        self.assertEqual(row["params_json"], params_json)
        self.assertIsNone(row["parent_id"])
        self.assertIsNone(row["operation"])
        self.assertIsNone(row["session_id"])

    def test_record_generation_parent_id_links_a_derived_artifact(self):
        original_id = db.record_generation("local", "image", "juggernaut", "a cat", "abc.png")

        derived_id = db.record_generation(
            "local", "image", "juggernaut", "a cat", "abc-upscaled.png",
            parent_id=original_id, operation="upscale_image",
        )

        row = db.get_generation(derived_id, "local")
        self.assertEqual(row["parent_id"], original_id)
        self.assertEqual(row["operation"], "upscale_image")

    def test_record_generation_provenance_fields_stay_null_for_untouched_call_sites(self):
        # Backward compatibility: callers that don't opt into the new
        # provenance kwargs get NULLs, not an error or a default value.
        gen_id = db.record_generation("local", "video", "wan22", "a dog", "clip.mp4")
        row = db.get_generation(gen_id, "local")
        self.assertIsNone(row["job_id"])
        self.assertIsNone(row["parent_id"])
        self.assertIsNone(row["operation"])
        self.assertIsNone(row["params_json"])
        self.assertIsNone(row["session_id"])

    def test_list_generations_includes_provenance_fields(self):
        job_id = db.create_job("local", "image", "juggernaut")
        db.record_generation("local", "image", "juggernaut", "a cat", "abc.png", job_id=job_id, operation="generate_image")

        generations = db.list_generations("local")
        self.assertEqual(generations[0]["job_id"], job_id)
        self.assertEqual(generations[0]["operation"], "generate_image")

    def test_mark_job_running_then_finished_stamp_timestamps(self):
        job_id = db.create_job("local", "video", "wan22")
        self.assertIsNone(db.get_job(job_id, "local")["started_at"])

        db.mark_job_running(job_id)
        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], "running")
        self.assertIsNotNone(job["started_at"])
        self.assertIsNone(job["finished_at"])

        db.mark_job_finished(job_id, job_states.DONE, result_file="clip.mp4")
        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result_file"], "clip.mp4")
        self.assertIsNotNone(job["finished_at"])

    def test_mark_job_finished_rejects_non_terminal_status(self):
        job_id = db.create_job("local", "video", "wan22")
        with self.assertRaises(ValueError):
            db.mark_job_finished(job_id, job_states.RUNNING)


class JobCancellationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def test_request_job_cancel_flags_active_job_and_noops_on_terminal(self):
        job_id = db.create_job("local", "video", "wan22")

        self.assertEqual(db.request_job_cancel(job_id, "local"), "queued")
        self.assertTrue(db.job_cancel_requested(job_id))

        db.mark_job_finished(job_id, job_states.DONE, result_file="clip.mp4")
        # Cancelling an already-finished job is a no-op, surfaced via the
        # returned status rather than re-flagging or raising.
        self.assertEqual(db.request_job_cancel(job_id, "local"), "done")

    def test_request_job_cancel_returns_none_for_unknown_or_unowned_job(self):
        self.assertIsNone(db.request_job_cancel("does-not-exist", "local"))

        job_id = db.create_job("local", "video", "wan22")
        self.assertIsNone(db.request_job_cancel(job_id, "someone-else"))
        self.assertFalse(db.job_cancel_requested(job_id))

    def test_run_job_skips_work_when_already_cancelled_before_pickup(self):
        job_id = db.create_job("local", "video", "wan22")
        db.request_job_cancel(job_id, "local")

        called = []
        job_runner.run_job(job_id, lambda: called.append(True)).result(timeout=5)

        self.assertEqual(called, [])
        self.assertEqual(db.get_job(job_id, "local")["status"], "cancelled")

    def test_run_job_finishes_cancel_race_before_claim(self):
        job_id = db.create_job("local", "video", "wan22")
        original_mark_running = db.mark_job_running

        def cancel_before_claim(candidate_id):
            db.request_job_cancel(candidate_id, "local")
            return original_mark_running(candidate_id)

        called = []
        with patch.object(db, "mark_job_running", side_effect=cancel_before_claim):
            job_runner.run_job(job_id, lambda: called.append(True)).result(timeout=5)

        self.assertEqual(called, [])
        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], job_states.CANCELLED)
        self.assertEqual(job["cancel_requested"], 0)

    def test_run_job_translates_job_cancelled_error_to_cancelled_status(self):
        job_id = db.create_job("local", "video", "wan22")

        def work():
            raise job_states.JobCancelledError("stop")

        job_runner.run_job(job_id, work).result(timeout=5)
        self.assertEqual(db.get_job(job_id, "local")["status"], "cancelled")

    def test_run_job_translates_other_exceptions_to_error_status(self):
        job_id = db.create_job("local", "video", "wan22")

        def work():
            raise RuntimeError("boom")

        job_runner.run_job(job_id, work).result(timeout=5)
        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], "error")
        self.assertEqual(job["error"], "boom")

    def test_run_job_translates_provider_errors_to_error_status(self):
        job_id = db.create_job("local", "video", "wan22")

        def work():
            raise ProviderUnavailableError("could not reach ComfyUI")

        job_runner.run_job(job_id, work).result(timeout=5)
        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], "error")
        self.assertEqual(job["error"], "could not reach ComfyUI")

    def test_run_job_done_status_persists_extra_fields(self):
        job_id = db.create_job("local", "video", "wan22")

        job_runner.run_job(job_id, lambda: {"result_file": "clip.mp4"}).result(timeout=5)

        job = db.get_job(job_id, "local")
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result_file"], "clip.mp4")

    def test_resumable_transfer_pause_resume_retry_and_remove_transitions(self):
        job_id = db.create_job(
            "local",
            "model_download",
            "chat:qwen3:8b",
            display_name="Qwen 3.5 8B",
            source_label="Ollama model registry",
            license_label="Declared by model source",
            resumable=True,
            bytes_total=100,
        )

        # A queued transfer can be paused before the bounded worker claims it.
        self.assertEqual(db.request_job_pause(job_id, "local"), job_states.PAUSED)
        self.assertEqual(db.get_job(job_id, "local")["status"], job_states.PAUSED)
        self.assertEqual(db.requeue_job(job_id, "local")["status"], job_states.QUEUED)

        def pause_work():
            db.request_job_pause(job_id, "local")
            raise job_states.JobPausedError("pause at chunk boundary")

        job_runner.run_job(job_id, pause_work).result(timeout=5)
        paused = db.get_job(job_id, "local")
        self.assertEqual(paused["status"], job_states.PAUSED)
        self.assertEqual(paused["bytes_total"], 100)

        # Cancelling a paused row is immediate and does not delete metadata.
        self.assertEqual(db.request_job_cancel(job_id, "local"), job_states.PAUSED)
        self.assertEqual(db.get_job(job_id, "local")["status"], job_states.CANCELLED)

        # Retry reuses the same durable row and keeps its transfer metadata.
        retried = db.requeue_job(job_id, "local")
        self.assertEqual(retried["status"], job_states.QUEUED)
        self.assertEqual(retried["display_name"], "Qwen 3.5 8B")
        job_runner.run_job(job_id, lambda: {"progress": 1.0, "bytes_done": 100}).result(timeout=5)
        self.assertEqual(db.get_job(job_id, "local")["status"], job_states.DONE)

        self.assertTrue(db.delete_job(job_id, "local"))
        self.assertIsNone(db.get_job(job_id, "local"))

    def test_queue_activity_counts_include_generations_and_transfer_jobs(self):
        generation = db.create_job("local", "image", "base")
        transfer = db.create_job("local", "model_download", "image:base", resumable=True)
        self.assertEqual(db.job_activity_counts("local"), {"active_jobs": 2, "active_transfers": 1})

        db.mark_job_finished(generation, job_states.DONE)
        db.request_job_pause(transfer, "local")
        self.assertEqual(db.job_activity_counts("local"), {"active_jobs": 0, "active_transfers": 0})

    def test_restart_recovery_only_submits_explicitly_resumable_transfers(self):
        resumable = db.create_job("local", "model_download", "chat:qwen3:8b", resumable=True)
        unsafe = db.create_job("local", "library_move")
        db.update_job(resumable, status=job_states.RUNNING)
        db.update_job(unsafe, status=job_states.RUNNING)

        db.init_db()
        self.assertEqual(db.get_job(resumable, "local")["status"], job_states.INTERRUPTED)
        self.assertEqual(db.get_job(unsafe, "local")["status"], job_states.INTERRUPTED)

        with patch("api.models_download.resume_download_job", return_value=object()) as resume:
            recovered = job_runner.recover_resumable_jobs()
        self.assertEqual(len(recovered), 1)
        resume.assert_called_once()
        self.assertEqual(resume.call_args.args[0]["id"], resumable)
        self.assertEqual(resume.call_args.args[0]["status"], job_states.QUEUED)


class JobRunnerConcurrencyTests(unittest.TestCase):
    """JOB_CONCURRENCY defaults to 1 (no env override in this test process) —
    see job_runner.py's note on why that's the right default for a
    single-GPU local setup."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def test_concurrent_jobs_are_bounded_by_job_concurrency(self):
        concurrency = job_runner.JOB_CONCURRENCY
        job_ids = [db.create_job("local", "video", "wan22") for _ in range(concurrency + 2)]

        active = 0
        max_active = 0
        lock = threading.Lock()
        release = threading.Event()

        def work():
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            release.wait(timeout=5)
            with lock:
                active -= 1
            return None

        futures = [job_runner.run_job(job_id, work) for job_id in job_ids]
        time.sleep(0.3)  # let the pool actually pick up as much work as it's going to
        self.assertLessEqual(max_active, concurrency)

        release.set()
        for future in futures:
            future.result(timeout=5)

        for job_id in job_ids:
            self.assertEqual(db.get_job(job_id, "local")["status"], "done")


if __name__ == "__main__":
    unittest.main()
