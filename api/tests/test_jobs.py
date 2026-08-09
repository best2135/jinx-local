import sqlite3
import tempfile
import unittest
from pathlib import Path

from api import db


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

        self.assertEqual(versions, [1, 2, 3])
        self.assertEqual(user_version, 3)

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
        self.assertEqual(job["status"], "error")
        self.assertEqual(job["error"], "job interrupted by backend restart")

    def test_job_updates_reject_unknown_columns(self):
        job_id = db.create_job("local", "download", "image:base")
        with self.assertRaises(ValueError):
            db.update_job(job_id, user_id="someone-else")


if __name__ == "__main__":
    unittest.main()
