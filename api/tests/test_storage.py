import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import db, image_models, job_states, storage, video_models


class LibraryStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.original_db = db._DB_FILE
        self.original_images = image_models.IMAGE_DIR
        self.original_videos = video_models.VIDEO_DIR
        self.original_journal = storage.JOURNAL_PATH
        self.original_active = storage._active_root
        self.original_desktop = os.environ.get(storage.DESKTOP_RUNTIME_ENV)
        self.original_library = os.environ.get(storage.LIBRARY_PATH_ENV)
        db._DB_FILE = self.root / "source.db"
        storage.JOURNAL_PATH = self.root / "library-move.json"
        image_models.IMAGE_DIR = self.root / "source-images"
        video_models.VIDEO_DIR = self.root / "source-videos"
        storage._active_root = None
        os.environ[storage.DESKTOP_RUNTIME_ENV] = "1"
        os.environ.pop(storage.LIBRARY_PATH_ENV, None)
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db
        image_models.IMAGE_DIR = self.original_images
        video_models.VIDEO_DIR = self.original_videos
        storage.JOURNAL_PATH = self.original_journal
        storage._active_root = self.original_active
        if self.original_desktop is None:
            os.environ.pop(storage.DESKTOP_RUNTIME_ENV, None)
        else:
            os.environ[storage.DESKTOP_RUNTIME_ENV] = self.original_desktop
        if self.original_library is None:
            os.environ.pop(storage.LIBRARY_PATH_ENV, None)
        else:
            os.environ[storage.LIBRARY_PATH_ENV] = self.original_library
        self.temp_dir.cleanup()

    def _generation(self, *, generation_id="generation-1", file_name="created.png", params=None):
        image_models.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        data = b"PNG fixture bytes"
        (image_models.IMAGE_DIR / file_name).write_bytes(data)
        now = db._now()
        with db._connect() as conn:
            conn.execute(
                "INSERT INTO generations "
                "(id, user_id, kind, model, prompt, file_name, created_at, job_id, parent_id, operation, params_json, session_id) "
                "VALUES (?, 'local', 'image', 'image-model', 'private prompt', ?, ?, NULL, NULL, NULL, ?, NULL)",
                (generation_id, file_name, now, json.dumps(params) if params is not None else None),
            )
        return data

    def test_self_hosted_resolution_keeps_existing_directories(self):
        os.environ.pop(storage.DESKTOP_RUNTIME_ENV, None)
        os.environ[storage.LIBRARY_PATH_ENV] = str(self.root / "ignored")

        self.assertEqual(storage.initial_media_dir("image"), storage.DEFAULT_MEDIA_DIRS["image"])
        self.assertEqual(storage.status()["mode"], "self-hosted")

    def test_desktop_resolution_requires_explicit_path_and_does_not_move_data(self):
        selected = self.root / "library"

        self.assertFalse(storage.status()["configured"])
        validation = storage.validate_library_path(str(selected))
        self.assertTrue(validation.valid)
        self.assertEqual(validation.status, "new")
        self.assertFalse(selected.exists())

        os.environ[storage.LIBRARY_PATH_ENV] = str(selected)
        initialized = storage.initialize()
        self.assertTrue(initialized.valid)
        self.assertEqual(image_models.IMAGE_DIR, selected / "archive" / "images")
        self.assertFalse(selected.exists())

        selected.mkdir()
        with self.assertRaisesRegex(storage.StorageError, "current storage root"):
            storage.move_library(str(selected / "nested"))

    def test_path_validation_rejects_traversal(self):
        self.assertFalse(storage.validate_library_path("relative/library").valid)
        self.assertFalse(storage.validate_library_path(str(self.root / ".." / "escape")).valid)

    def test_path_validation_rejects_symlink_roots(self):
        link = self.root / "link"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("directory symlinks require Windows Developer Mode or elevation")
            raise
        result = storage.validate_library_path(str(link))
        self.assertFalse(result.valid)
        self.assertEqual(result.status, "invalid")

    def test_desktop_generation_writes_portable_provenance_sidecar(self):
        selected = self.root / "library"
        os.environ[storage.LIBRARY_PATH_ENV] = str(selected)
        storage.initialize()
        storage.ensure_generation_storage()
        payload = b"desktop image"
        image_models.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        (image_models.IMAGE_DIR / "created.png").write_bytes(payload)

        generation_id = db.record_generation(
            "local", "image", "image-model", "private prompt", "created.png", gen_id="portable-1",
            params_json='{"seed":7}', operation="upscale_image",
        )

        metadata = selected / "metadata" / "generations" / f"{generation_id}.json"
        document = json.loads(metadata.read_text(encoding="utf-8"))
        self.assertEqual(document["format"], storage.ARTIFACT_FORMAT)
        self.assertIsNone(document["generation"]["parent_id"])
        self.assertEqual(document["parameters"], {"seed": 7})
        self.assertEqual(document["artifact"]["path"], "archive/images/created.png")
        self.assertEqual(document["artifact"]["sha256"], hashlib.sha256(payload).hexdigest())

    def test_move_preserves_sqlite_provenance_and_switches_archive_atomically(self):
        payload = self._generation(params={"seed": 3})
        target = self.root / "selected-library"

        result = storage.move_library(str(target))

        self.assertEqual(result["status"], "completed")
        self.assertFalse((self.root / "source-images" / "created.png").exists())
        destination = target / "archive" / "images" / "created.png"
        self.assertEqual(destination.read_bytes(), payload)
        self.assertEqual(storage.active_library_root(), target)
        self.assertEqual(db.get_generation("generation-1", "local")["parent_id"], None)
        self.assertTrue((target / "metadata" / "generations" / "generation-1.json").is_file())
        self.assertEqual(storage.move_status()["status"], "idle")

    def test_interrupted_move_can_roll_back_or_resume(self):
        payload = self._generation()
        target = self.root / "interrupted-library"
        job_id = db.create_job("local", "library_move")
        db.request_job_cancel(job_id, "local")

        with self.assertRaises(Exception) as raised:
            storage.move_library(str(target), job_id=job_id)
        self.assertIn("cancel", str(raised.exception).lower())
        self.assertTrue((image_models.IMAGE_DIR / "created.png").exists())
        self.assertEqual(storage.move_status()["status"], "interrupted")

        resumed = storage.move_library(str(target))
        self.assertEqual(resumed["status"], "completed")
        self.assertEqual((target / "archive" / "images" / "created.png").read_bytes(), payload)

        # A second interrupted staging journal can be explicitly discarded;
        # rollback never touches the source archive.
        image_models.IMAGE_DIR = self.root / "second-source"
        storage._active_root = None
        db.set_settings({storage.LIBRARY_SETTING_KEY: ""})
        self._generation(generation_id="generation-2", file_name="second.png")
        second_target = self.root / "second-library"
        second_job = db.create_job("local", "library_move")
        db.request_job_cancel(second_job, "local")
        with self.assertRaises(job_states.JobCancelledError):
            storage.move_library(str(second_target), job_id=second_job)
        rollback = storage.rollback_library_move()
        self.assertEqual(rollback["status"], "rolled_back")
        self.assertTrue((image_models.IMAGE_DIR / "second.png").exists())

    def test_low_space_and_checksum_conflicts_leave_source_untouched(self):
        payload = self._generation()
        target = self.root / "space-library"
        with patch("api.storage._disk_free", return_value=0):
            with self.assertRaisesRegex(storage.StorageError, "needs"):
                storage.move_library(str(target))
        self.assertTrue((image_models.IMAGE_DIR / "created.png").exists())
        self.assertFalse(target.exists())

        destination = self.root / "staged" / "file.bin"
        item = storage._PlannedFile(None, "archive/images/file.bin", "0" * 64, len(payload), payload)
        with self.assertRaisesRegex(storage.StorageError, "checksum"):
            with patch("api.storage._sha256_file", return_value=("bad", len(payload))):
                storage._copy_verified(item, destination)
        self.assertFalse(destination.exists())

    def test_rollback_removes_only_a_verified_target_after_rename_interruption(self):
        self._generation()
        target = self.root / "rename-interruption"
        original_write = storage._journal_write

        def fail_after_switch(journal):
            if journal.get("phase") == "switched_pending_cleanup":
                raise OSError("simulated journal interruption")
            original_write(journal)

        with patch("api.storage._journal_write", side_effect=fail_after_switch):
            with self.assertRaisesRegex(OSError, "interruption"):
                storage.move_library(str(target))
        self.assertTrue(target.exists())
        self.assertTrue((image_models.IMAGE_DIR / "created.png").exists())

        rollback = storage.rollback_library_move()

        self.assertEqual(rollback["status"], "rolled_back")
        self.assertFalse(target.exists())
        self.assertTrue((image_models.IMAGE_DIR / "created.png").exists())


if __name__ == "__main__":
    unittest.main()
