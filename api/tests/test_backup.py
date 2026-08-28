import hashlib
import io
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from api import backup, db
from api.main import backup_export_route, backup_import_route, backup_inspect_route


class BackupArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        self.original_image_dir = None
        self.original_video_dir = None
        db._DB_FILE = Path(self.temp_dir.name) / "source.db"
        db.init_db()
        from api import image_models, video_models

        self.original_image_dir = image_models.IMAGE_DIR
        self.original_video_dir = video_models.VIDEO_DIR
        image_models.IMAGE_DIR = Path(self.temp_dir.name) / "images"
        video_models.VIDEO_DIR = Path(self.temp_dir.name) / "videos"

    def tearDown(self):
        from api import image_models, video_models

        image_models.IMAGE_DIR = self.original_image_dir
        video_models.VIDEO_DIR = self.original_video_dir
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def _seed_state(self, *, media: bool = False) -> tuple[str, str]:
        session_id = db.create_session("local", "chat-model")
        db.append_turn(session_id, "USER", "A private authored message")
        now = db._now()
        generation_id = "generation-1"
        file_name = "created.png"
        with db._connect() as conn:
            conn.execute(
                "INSERT INTO generations "
                "(id, user_id, kind, model, prompt, file_name, created_at, job_id, parent_id, operation, params_json, session_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?)",
                (generation_id, "local", "image", "image-model", "private prompt", file_name, now, session_id),
            )
        db.seed_setting_defaults(
            {
                "assistant_name": "Jinx",
                "chat_model": "chat-model",
                "hf_token": "PRIVATE_TOKEN",
                "mcp_servers": '["https://example.test?token=PRIVATE_MCP_TOKEN"]',
            }
        )
        if media:
            from api import image_models

            image_models.IMAGE_DIR.mkdir(parents=True)
            (image_models.IMAGE_DIR / file_name).write_bytes(b"PNG fixture")
        return session_id, generation_id

    def _rewrite_zip(self, payload: bytes, transform):
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(payload), "r") as source, zipfile.ZipFile(
            output, "w", compression=zipfile.ZIP_DEFLATED
        ) as target:
            for info in source.infolist():
                data = source.read(info.filename)
                if info.filename == "manifest.json":
                    manifest = json.loads(data)
                    data = json.dumps(transform(manifest, None), sort_keys=True, indent=2).encode()
                elif info.filename == "state.json":
                    state = json.loads(data)
                    data = json.dumps(transform(None, state), sort_keys=True, indent=2).encode()
                target.writestr(info.filename, data)
        return output.getvalue()

    def test_export_manifest_checksums_and_sensitive_exclusions(self):
        self._seed_state(media=True)

        payload, filename = backup.export_backup(include_media=True)

        self.assertTrue(filename.startswith("jinx-backup-"))
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            self.assertEqual(set(archive.namelist()), {"manifest.json", "state.json", "media/images/created.png"})
            manifest = json.loads(archive.read("manifest.json"))
            state = json.loads(archive.read("state.json"))
            self.assertEqual(manifest["format"], "jinx-backup")
            self.assertEqual(manifest["version"], 1)
            self.assertEqual(manifest["files"][0]["path"], "state.json")
            state_bytes = archive.read("state.json")
            self.assertEqual(manifest["files"][0]["sha256"], hashlib.sha256(state_bytes).hexdigest())
            text = json.dumps(state)

        self.assertNotIn("PRIVATE_TOKEN", text)
        self.assertNotIn("mcp_servers", text)
        self.assertNotIn("jobs", text)
        self.assertEqual(backup.inspect_backup(payload).media_files, 1)

    def test_inspect_rejects_tampered_checksum_and_traversal(self):
        self._seed_state()
        payload, _ = backup.export_backup()

        def tamper(_manifest, state):
            if state is None:
                return _manifest
            state["tampered"] = True
            return state

        tampered = self._rewrite_zip(payload, tamper)
        with self.assertRaisesRegex(backup.BackupError, "checksum"):
            backup.inspect_backup(tampered)

        traversal = self._rewrite_zip(payload, lambda manifest, state: manifest if manifest else state)
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(traversal), "r") as source, zipfile.ZipFile(
            output, "w", compression=zipfile.ZIP_DEFLATED
        ) as target:
            for info in source.infolist():
                target.writestr(info, source.read(info.filename))
            target.writestr("../outside.txt", b"no")
        with self.assertRaisesRegex(backup.BackupError, "unsafe archive path"):
            backup.inspect_backup(output.getvalue())

    def test_import_merges_state_and_rolls_back_on_media_failure(self):
        source_session, _ = self._seed_state(media=True)
        from api import image_models

        second_generation = "generation-2"
        second_file = "created-2.png"
        now = db._now()
        with db._connect() as conn:
            conn.execute(
                "INSERT INTO generations "
                "(id, user_id, kind, model, prompt, file_name, created_at, job_id, parent_id, operation, params_json, session_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?)",
                (second_generation, "local", "image", "image-model", "second prompt", second_file, now, source_session),
            )
        (image_models.IMAGE_DIR / second_file).write_bytes(b"second PNG fixture")
        payload, _ = backup.export_backup(include_media=True)

        db._DB_FILE = Path(self.temp_dir.name) / "target.db"
        db.init_db()
        image_models.IMAGE_DIR = Path(self.temp_dir.name) / "target-images"
        existing_session = db.create_session("local", "existing-model")
        result = backup.import_backup(payload)

        self.assertEqual(result.inserted["chat_sessions"], 1)
        self.assertIsNotNone(db.get_session(existing_session, "local"))
        self.assertIsNotNone(db.get_session(source_session, "local"))
        self.assertEqual((image_models.IMAGE_DIR / "created.png").read_bytes(), b"PNG fixture")

        # A failed media stage must leave both authored rows and files untouched.
        db._DB_FILE = Path(self.temp_dir.name) / "rollback.db"
        db.init_db()
        image_models.IMAGE_DIR = Path(self.temp_dir.name) / "rollback-images"
        original_session = db.create_session("local", "keep-model")
        image_models.IMAGE_DIR.mkdir(parents=True)
        (image_models.IMAGE_DIR / second_file).write_bytes(b"different existing file")
        with patch("api.backup._copy_media", side_effect=backup.BackupError("forced media failure")):
            with self.assertRaisesRegex(backup.BackupError, "forced media failure"):
                backup.import_backup(payload)
        self.assertIsNotNone(db.get_session(original_session, "local"))
        self.assertIsNone(db.get_session(source_session, "local"))

        # A failure after the first media copy removes files created earlier in
        # the same import, too.
        shutil.rmtree(image_models.IMAGE_DIR, ignore_errors=True)
        image_models.IMAGE_DIR.mkdir(parents=True)
        (image_models.IMAGE_DIR / second_file).write_bytes(b"different existing file")
        with self.assertRaisesRegex(backup.BackupError, "already exists"):
            backup.import_backup(payload)
        self.assertFalse((image_models.IMAGE_DIR / "created.png").exists())

    def test_import_rejects_unsafe_generation_filename_before_writes(self):
        self._seed_state()
        payload, _ = backup.export_backup()

        def mutate(_manifest, state):
            if state is not None:
                state["tables"]["generations"][0]["file_name"] = "../escape.png"
                return state
            return _manifest

        with self.assertRaisesRegex(backup.BackupError, "unsafe generation filename"):
            backup.inspect_backup(self._rewrite_zip(payload, mutate))


class BackupRouteTests(unittest.TestCase):
    def test_export_route_returns_download_headers(self):
        with patch("api.main.INTERNAL_SECRET", "expected-secret"), patch(
            "api.main.backup.export_backup", return_value=(b"zip-bytes", "jinx-backup-test.zip")
        ):
            import asyncio

            response = asyncio.run(backup_export_route(backup.BackupExportOptions(include_media=True), "expected-secret"))

        self.assertEqual(response.media_type, "application/zip")
        self.assertEqual(response.headers["content-length"], "9")
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="jinx-backup-test.zip"')

    def test_export_route_requires_internal_secret(self):
        with patch("api.main.INTERNAL_SECRET", "expected-secret"):
            with self.assertRaises(HTTPException) as raised:
                import asyncio

                asyncio.run(backup_export_route(backup.BackupExportOptions(), "wrong-secret"))
        self.assertEqual(raised.exception.status_code, 401)

    def test_upload_routes_require_internal_secret_before_reading_files(self):
        from fastapi import UploadFile

        upload = UploadFile(file=io.BytesIO(b"not-read"), filename="backup.zip")
        with patch("api.main.INTERNAL_SECRET", "expected-secret"):
            for route in (backup_inspect_route, backup_import_route):
                with self.subTest(route=route.__name__), self.assertRaises(HTTPException) as raised:
                    import asyncio

                    asyncio.run(route(upload, "wrong-secret"))
                self.assertEqual(raised.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
