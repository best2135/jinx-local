import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from api import db, job_states
from api.main import download_queue, pause_job, remove_job, resume_job, retry_job


class DownloadQueueApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="jinx-download-queue-")
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def test_queue_projects_safe_metadata_and_activity_counts(self):
        transfer = db.create_job(
            "local",
            "model_catalog_download",
            "catalog:base",
            display_name="SDXL Base 1.0",
            source_label="https://models.example.test/base",
            license_label="CreativeML Open RAIL++-M",
            resumable=True,
            bytes_total=100,
        )
        generation = db.create_job("local", "image", "base")
        db.mark_job_running(generation)
        db.update_job(transfer, progress=0.25, bytes_done=25, speed_bps=10.0, eta_seconds=7.5)

        with patch("api.main.INTERNAL_SECRET", "secret"):
            response = asyncio.run(download_queue("local", "secret"))

        self.assertEqual(response.active_job_count, 2)
        self.assertEqual(response.active_transfer_count, 1)
        self.assertEqual(len(response.jobs), 1)
        item = response.jobs[0]
        self.assertEqual(item.id, transfer)
        self.assertEqual(item.display_name, "SDXL Base 1.0")
        self.assertEqual(item.source, "https://models.example.test/base")
        self.assertEqual(item.license, "CreativeML Open RAIL++-M")
        self.assertEqual(item.bytes_done, 25)
        self.assertEqual(item.bytes_total, 100)
        self.assertTrue(item.can_pause)
        self.assertTrue(item.can_cancel)

    def test_queue_requires_internal_secret(self):
        with patch("api.main.INTERNAL_SECRET", "secret"):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(download_queue("local", "wrong"))
        self.assertEqual(raised.exception.status_code, 401)

    def test_pause_retry_and_remove_are_owner_scoped(self):
        transfer = db.create_job("local", "model_download", "chat:qwen3:8b", resumable=True)

        with patch("api.main.INTERNAL_SECRET", "secret"):
            paused = asyncio.run(pause_job(transfer, "local", "secret"))
        self.assertEqual(paused.status, job_states.PAUSED)
        self.assertTrue(paused.ok)

        with patch("api.main.INTERNAL_SECRET", "secret"), patch(
            "api.main.job_runner.resume_transfer", return_value=object()
        ) as resume:
            resumed = asyncio.run(resume_job(transfer, "local", "secret"))
        self.assertEqual(resumed.status, job_states.QUEUED)
        self.assertTrue(resumed.ok)
        resume.assert_called_once()

        db.mark_job_finished(transfer, job_states.ERROR, error="source unavailable")
        with patch("api.main.INTERNAL_SECRET", "secret"), patch(
            "api.main.job_runner.resume_transfer", return_value=object()
        ) as retry:
            retried = asyncio.run(retry_job(transfer, "local", "secret"))
        self.assertEqual(retried.status, job_states.QUEUED)
        self.assertTrue(retried.ok)
        retry.assert_called_once()

        db.mark_job_finished(transfer, job_states.DONE)
        with patch("api.main.INTERNAL_SECRET", "secret"):
            removed = asyncio.run(remove_job(transfer, "local", "secret"))
        self.assertTrue(removed.ok)
        self.assertEqual(removed.status, "removed")

    def test_unsafe_jobs_cannot_be_paused_or_removed_while_active(self):
        job_id = db.create_job("local", "library_move")
        db.mark_job_running(job_id)
        with patch("api.main.INTERNAL_SECRET", "secret"):
            with self.assertRaises(HTTPException) as pause_error:
                asyncio.run(pause_job(job_id, "local", "secret"))
            with self.assertRaises(HTTPException) as remove_error:
                asyncio.run(remove_job(job_id, "local", "secret"))
        self.assertEqual(pause_error.exception.status_code, 409)
        self.assertEqual(remove_error.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
