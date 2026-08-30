import asyncio
import ctypes
import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException

from api import db, image_loras, image_models, job_runner, job_states, model_assets
from api.main import (
    ModelAssetImportRequest,
    ModelAssetRemovalRequest,
    desktop_model_asset_remove,
    desktop_model_assets_import,
)


class ModelAssetTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="jinx-model-assets-")
        self.root = Path(self.temp_dir.name)
        self.original_db_file = db._DB_FILE
        db._DB_FILE = self.root / "jinx.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def _file(self, path: str, contents: bytes = b"model-bytes") -> Path:
        result = self.root / path
        result.parent.mkdir(parents=True, exist_ok=True)
        result.write_bytes(contents)
        return result

    def _wait_for_job(self, job_id: str) -> dict:
        for _ in range(200):
            job = db.get_job(job_id, "local")
            if job and job["status"] in job_states.TERMINAL_STATUSES:
                return job
            time.sleep(0.01)
        self.fail(f"job {job_id} did not reach a terminal state")

    def _import_asset(self, relative: str = "source/model.gguf", contents: bytes = b"move-me") -> tuple[dict, Path]:
        file = self._file(relative, contents)
        asset = model_assets.import_folder(str(file.parent), "image")["assets"][0]
        return asset, file

    def test_import_matches_registry_and_second_scan_reports_exact_duplicate(self):
        models = self.root / "models"
        self._file("models/checkpoints/sd_xl_base_1.0.safetensors")
        with patch.object(model_assets, "COMFYUI_MODELS_DIR", str(models)):
            first = model_assets.import_folder(str(models), "image")
            second = model_assets.import_folder(str(models), "image")

        self.assertEqual(first["assets"][0]["key"], "base")
        self.assertTrue(first["assets"][0]["verified"])
        self.assertEqual(len(second["assets"]), 0)
        self.assertEqual(second["duplicates"][0]["reason"], "matching SHA-256 file set")

    def test_import_rejects_symlinked_folder_component(self):
        selected = self.root / "selected"
        selected.mkdir()
        target = self.root / "real"
        target.mkdir()
        try:
            (selected / "models").symlink_to(target, target_is_directory=True)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("directory symlinks require Windows Developer Mode or elevation")
            raise

        with self.assertRaisesRegex(model_assets.ModelAssetError, "symlink"):
            model_assets.import_folder(str(selected / "models"), "image")

    def test_write_journal_fsyncs_before_promotion_and_syncs_new_parent(self):
        db._DB_FILE = self.root / "journal-parent" / "jinx.db"
        journal = {"version": 2, "move_id": "f" * 32, "phase": "copying"}
        original_open = Path.open
        original_fsync = model_assets.os.fsync
        original_replace = model_assets._replace_durably
        original_sync_directory = model_assets._fsync_directory
        events = []
        directory_syncing = False

        def track_open(path, mode="r", *args, **kwargs):
            events.append(("open", mode))
            return original_open(path, mode, *args, **kwargs)

        def track_fsync(file_descriptor):
            events.append("directory_fsync" if directory_syncing else "file_fsync")
            return original_fsync(file_descriptor)

        def track_replace(source, destination):
            events.append("durable_replace")
            return original_replace(source, destination)

        def track_directory_sync(path):
            nonlocal directory_syncing
            events.append(("directory_fsync", Path(path)))
            directory_syncing = True
            try:
                return original_sync_directory(path)
            finally:
                directory_syncing = False

        with patch.object(model_assets, "_is_windows", return_value=False), patch.object(
            Path, "open", new=track_open
        ), patch.object(model_assets.os, "fsync", new=track_fsync), patch.object(
            model_assets, "_replace_durably", new=track_replace
        ), patch.object(model_assets, "_fsync_directory", new=track_directory_sync):
            model_assets._write_journal(journal)

        labels = [event[0] if isinstance(event, tuple) else event for event in events]
        self.assertEqual(labels[:3], ["open", "file_fsync", "durable_replace"])
        self.assertNotIn(("open", "rb"), events)
        self.assertLess(labels.index("file_fsync"), labels.index("durable_replace"))
        directory_events = [event for event in events if isinstance(event, tuple) and event[0] == "directory_fsync"]
        self.assertEqual(
            [event[1] for event in directory_events],
            [db._DB_FILE.parent, db._DB_FILE.parent.parent],
        )
        directory_fsync_supported = bool(getattr(model_assets.os, "O_DIRECTORY", 0))
        self.assertEqual(labels.count("directory_fsync"), 4 if directory_fsync_supported else 2)
        self.assertEqual(model_assets._read_journal(), journal)

    def test_write_journal_preserves_primary_promotion_error_when_cleanup_also_fails(self):
        old_journal = {"version": 2, "move_id": "1" * 32, "phase": "copying"}
        new_journal = {"version": 2, "move_id": "2" * 32, "phase": "ready_to_switch"}
        model_assets._write_journal(old_journal)
        original_unlink = Path.unlink

        def reject_temp_cleanup(path, *args, **kwargs):
            if path.parent == model_assets._journal_path().parent and path.name.startswith(".") and path.name.endswith(".tmp"):
                raise PermissionError("simulated Windows cleanup sharing violation")
            return original_unlink(path, *args, **kwargs)

        def reject_replace(source, destination):
            raise OSError("simulated journal promotion failure")

        with patch.object(model_assets, "_replace_durably", new=reject_replace), patch.object(
            Path, "unlink", new=reject_temp_cleanup
        ):
            with self.assertRaises(model_assets.ModelAssetError) as raised:
                model_assets._write_journal(new_journal)

        self.assertEqual(str(raised.exception), "could not write the model move journal")
        self.assertIsInstance(raised.exception.__cause__, OSError)
        self.assertEqual(str(raised.exception.__cause__), "simulated journal promotion failure")
        self.assertEqual(model_assets._read_journal(), old_journal)

    def test_write_journal_windows_fsyncs_before_write_through_promotion(self):
        journal = {"version": 2, "move_id": "3" * 32, "phase": "switching"}
        original_open = Path.open
        original_fsync = model_assets.os.fsync
        original_os_replace = model_assets.os.replace
        events = []

        def track_open(path, mode="r", *args, **kwargs):
            events.append(("open", mode))
            return original_open(path, mode, *args, **kwargs)

        def track_fsync(file_descriptor):
            events.append("file_fsync")
            return original_fsync(file_descriptor)

        def write_through(source, destination):
            events.append("write_through")
            return original_os_replace(source, destination)

        with patch.object(model_assets, "_is_windows", return_value=True), patch.object(
            Path, "open", new=track_open
        ), patch.object(model_assets.os, "fsync", new=track_fsync), patch.object(
            model_assets, "_replace_windows_write_through", new=write_through
        ):
            model_assets._write_journal(journal)

        self.assertEqual(events, [("open", "w"), "file_fsync", "write_through"])
        self.assertEqual(model_assets._read_journal(), journal)

    def test_write_journal_windows_failure_preserves_active_journal(self):
        old_journal = {"version": 2, "move_id": "4" * 32, "phase": "copying"}
        new_journal = {"version": 2, "move_id": "5" * 32, "phase": "switching"}
        model_assets._write_journal(old_journal)

        with patch.object(model_assets, "_is_windows", return_value=True), patch.object(
            model_assets,
            "_replace_windows_write_through",
            side_effect=OSError("simulated write-through failure"),
        ):
            with self.assertRaises(model_assets.ModelAssetError) as raised:
                model_assets._write_journal(new_journal)

        self.assertEqual(str(raised.exception), "could not write the model move journal")
        self.assertIsInstance(raised.exception.__cause__, OSError)
        self.assertEqual(model_assets._read_journal(), old_journal)

    def test_archive_journal_fsyncs_before_replace_and_clears_active_journal_last(self):
        journal = {
            "version": 2,
            "move_id": "a" * 32,
            "job_id": "job-1",
            "phase": "completed",
        }
        model_assets._write_journal(journal)
        original_open = Path.open
        original_fsync = model_assets.os.fsync
        original_replace = model_assets.os.replace
        original_clear = model_assets._clear_journal
        original_sync_directory = model_assets._fsync_directory
        events = []
        directory_syncing = False

        def track_open(path, mode="r", *args, **kwargs):
            events.append(("open", mode))
            return original_open(path, mode, *args, **kwargs)

        def track_fsync(file_descriptor):
            events.append("directory_fsync" if directory_syncing else "file_fsync")
            return original_fsync(file_descriptor)

        def track_replace(source, destination):
            events.append("replace")
            return original_replace(source, destination)

        def track_clear():
            events.append("clear")
            return original_clear()

        def track_directory_sync(path):
            nonlocal directory_syncing
            events.append(("directory_fsync", Path(path)))
            directory_syncing = True
            try:
                return original_sync_directory(path)
            finally:
                directory_syncing = False

        with patch.object(Path, "open", new=track_open), patch.object(
            model_assets.os, "fsync", new=track_fsync
        ), patch.object(model_assets.os, "replace", new=track_replace), patch.object(
            model_assets, "_clear_journal", new=track_clear
        ), patch.object(model_assets, "_fsync_directory", new=track_directory_sync):
            model_assets._archive_journal(journal)

        labels = [event[0] if isinstance(event, tuple) else event for event in events]
        self.assertEqual(labels[:3], ["open", "file_fsync", "replace"])
        directory_fsync_supported = os.name != "nt" and bool(getattr(os, "O_DIRECTORY", 0))
        expected_directory_fsyncs = 6 if directory_fsync_supported else 3
        self.assertEqual(labels.count("directory_fsync"), expected_directory_fsyncs)
        self.assertLess(labels.index("replace"), labels.index("clear"))
        self.assertEqual(events[0], ("open", "w"))
        self.assertNotIn(("open", "rb"), events)
        directory_events = [event for event in events if isinstance(event, tuple) and event[0] == "directory_fsync"]
        self.assertEqual(
            [event[1] for event in directory_events],
            [model_assets._history_dir(), model_assets._journal_path().parent, model_assets._journal_path().parent],
        )
        archive = model_assets._history_dir() / f"{journal['move_id']}.json"
        self.assertEqual(json.loads(archive.read_text(encoding="utf-8")), journal)
        self.assertFalse(model_assets._journal_path().exists())

    def test_archive_journal_preserves_replace_error_when_temp_cleanup_also_fails(self):
        journal = {
            "version": 2,
            "move_id": "b" * 32,
            "job_id": "job-2",
            "phase": "completed",
        }
        model_assets._write_journal(journal)
        original_unlink = Path.unlink

        def reject_temp_cleanup(path, *args, **kwargs):
            if path.parent == model_assets._history_dir() and path.name.startswith(".") and path.name.endswith(".tmp"):
                error = PermissionError("simulated Windows cleanup sharing violation")
                error.winerror = 32
                raise error
            return original_unlink(path, *args, **kwargs)

        def reject_replace(source, destination):
            raise OSError("simulated archive replace failure")

        with patch.object(model_assets.os, "replace", new=reject_replace), patch.object(
            Path, "unlink", new=reject_temp_cleanup
        ):
            with self.assertRaises(model_assets.ModelAssetError) as raised:
                model_assets._archive_journal(journal)

        self.assertEqual(str(raised.exception), "could not archive the model move journal")
        self.assertIsInstance(raised.exception.__cause__, OSError)
        self.assertEqual(str(raised.exception.__cause__), "simulated archive replace failure")
        self.assertTrue(model_assets._journal_path().exists())

    def test_windows_replace_uses_write_through_flags(self):
        source = self.root / "source.tmp"
        destination = self.root / "archive.json"
        with patch.object(ctypes, "WinDLL", create=True) as win_dll:
            move_file_ex = win_dll.return_value.MoveFileExW
            move_file_ex.return_value = 1
            model_assets._replace_windows_write_through(source, destination)

        move_file_ex.assert_called_once_with(
            str(source),
            str(destination),
            model_assets.MOVEFILE_REPLACE_EXISTING | model_assets.MOVEFILE_WRITE_THROUGH,
        )

    def test_windows_replace_converts_move_file_error(self):
        source = self.root / "source.tmp"
        destination = self.root / "archive.json"
        with patch.object(ctypes, "WinDLL", create=True) as win_dll, patch.object(
            ctypes, "get_last_error", create=True, return_value=5
        ), patch.object(ctypes, "FormatError", create=True, return_value="Access is denied"):
            move_file_ex = win_dll.return_value.MoveFileExW
            move_file_ex.return_value = 0
            with self.assertRaises(OSError) as raised:
                model_assets._replace_windows_write_through(source, destination)

        self.assertEqual(raised.exception.strerror, "Access is denied")
        self.assertEqual(raised.exception.filename, str(source))
        self.assertEqual(raised.exception.filename2, str(destination))

    def test_windows_move_error_passes_integer_winerror_and_both_filenames(self):
        source = self.root / "source.tmp"
        destination = self.root / "archive.json"
        constructor = Mock(side_effect=RuntimeError("captured OSError constructor"))
        with patch.object(model_assets, "OSError", new=constructor, create=True):
            with self.assertRaisesRegex(RuntimeError, "captured OSError constructor"):
                model_assets._windows_move_error(5, "Access is denied", source, destination)

        args = constructor.call_args.args
        self.assertEqual(len(args), 5)
        self.assertIsInstance(args[0], int)
        self.assertEqual(args[2], str(source))
        self.assertIsInstance(args[3], int)
        self.assertEqual(args[3], 5)
        self.assertEqual(args[4], str(destination))

    def test_archive_windows_clears_active_journal_only_after_write_through(self):
        journal = {
            "version": 2,
            "move_id": "c" * 32,
            "job_id": "job-3",
            "phase": "completed",
        }
        model_assets._write_journal(journal)
        events = []
        original_clear = model_assets._clear_journal

        def write_through(source, destination):
            events.append("write_through")

        def clear_journal():
            events.append("clear")
            return original_clear()

        with patch.object(model_assets, "_is_windows", return_value=True), patch.object(
            model_assets, "_replace_windows_write_through", new=write_through
        ), patch.object(model_assets, "_clear_journal", new=clear_journal):
            model_assets._archive_journal(journal)

        self.assertEqual(events, ["write_through", "clear"])
        self.assertFalse(model_assets._journal_path().exists())

    def test_archive_windows_write_through_failure_preserves_active_journal(self):
        journal = {
            "version": 2,
            "move_id": "d" * 32,
            "job_id": "job-4",
            "phase": "completed",
        }
        model_assets._write_journal(journal)
        clear_journal = patch.object(model_assets, "_clear_journal")

        with patch.object(model_assets, "_is_windows", return_value=True), patch.object(
            model_assets,
            "_replace_windows_write_through",
            side_effect=OSError("simulated write-through failure"),
        ), clear_journal as clear:
            with self.assertRaises(model_assets.ModelAssetError) as raised:
                model_assets._archive_journal(journal)

        self.assertEqual(str(raised.exception), "could not archive the model move journal")
        clear.assert_not_called()
        self.assertTrue(model_assets._journal_path().exists())

    def test_archive_rearchives_both_record_crash_state_idempotently(self):
        journal = {
            "version": 2,
            "move_id": "e" * 32,
            "job_id": "job-5",
            "phase": "completed",
        }
        model_assets._write_journal(journal)
        history = model_assets._history_dir()
        history.mkdir(parents=True, exist_ok=True)
        archive = history / f"{journal['move_id']}.json"
        archive.write_text(json.dumps(journal), encoding="utf-8")

        model_assets._archive_journal(journal)

        self.assertFalse(model_assets._journal_path().exists())
        self.assertEqual(json.loads(archive.read_text(encoding="utf-8")), journal)

    def test_directory_fsync_is_explicitly_skipped_on_windows(self):
        with patch.object(model_assets, "_is_windows", return_value=True), patch.object(model_assets.os, "open") as opened:
            model_assets._fsync_directory(self.root)
        opened.assert_not_called()

    def test_connected_remove_keeps_user_file_and_managed_remove_requires_reference_clear(self):
        external = self._file("external/style.safetensors", b"style")
        imported = model_assets.import_folder(str(external.parent), "lora")
        asset = imported["assets"][0]

        with self.assertRaisesRegex(model_assets.ModelAssetError, "confirmation"):
            model_assets.remove_asset(asset["id"])
        with self.assertRaisesRegex(model_assets.ModelAssetError, "connected"):
            model_assets.remove_asset(asset["id"], confirm=True, delete_files=True)
        result = model_assets.remove_asset(asset["id"], confirm=True)
        self.assertTrue(result["ok"])
        self.assertTrue(external.exists())

        managed = self.root / "managed"
        managed_file = self._file("managed/checkpoints/sd_xl_base_1.0.safetensors", b"base")
        with patch.object(model_assets, "COMFYUI_MODELS_DIR", str(managed)):
            managed_asset = model_assets.import_folder(str(managed), "image")["assets"][0]
            db.set_settings({"image_model": "base"})
            preview = model_assets.removal_preview(managed_asset["id"])
            self.assertFalse(preview["can_remove"])
            with self.assertRaises(model_assets.ModelAssetConflict):
                model_assets.remove_asset(managed_asset["id"], confirm=True, delete_files=True)
            db.set_settings({"image_model": ""})
            result = model_assets.remove_asset(managed_asset["id"], confirm=True, delete_files=True)

        self.assertTrue(result["files_deleted"])
        self.assertFalse(managed_file.exists())

    def test_historical_references_are_shown_but_survive_inventory_removal(self):
        selected = self.root / "history"
        self._file("history/model.gguf", b"historical-model")
        asset = model_assets.import_folder(str(selected), "image")["assets"][0]
        now = db._now()
        with db._connect() as conn:
            conn.execute(
                "INSERT INTO chat_sessions "
                "(id, user_id, title, model, workflow, created_at, updated_at) "
                "VALUES (?, 'local', 'History', ?, 'general', ?, ?)",
                ("history-session", asset["key"], now, now),
            )
            conn.execute(
                "INSERT INTO generations "
                "(id, user_id, kind, model, prompt, file_name, created_at) "
                "VALUES (?, 'local', 'image', ?, 'kept', 'kept.png', ?)",
                ("history-generation", asset["key"], now),
            )

        preview = model_assets.removal_preview(asset["id"])
        self.assertFalse(preview["can_delete_files"])
        self.assertTrue(preview["can_remove"])
        self.assertEqual({item["type"] for item in preview["references"]}, {"conversation", "artifact"})
        result = model_assets.remove_asset(asset["id"], confirm=True)
        self.assertTrue(result["ok"])
        with db._connect() as conn:
            self.assertIsNotNone(conn.execute("SELECT id FROM chat_sessions WHERE id = ?", ("history-session",)).fetchone())
            self.assertIsNotNone(conn.execute("SELECT id FROM generations WHERE id = ?", ("history-generation",)).fetchone())

    def test_active_job_blocks_removal_and_imported_lora_syncs_compatibility_metadata(self):
        selected = self.root / "active"
        self._file("active/model.gguf", b"active-model")
        asset = model_assets.import_folder(str(selected), "image")["assets"][0]
        db.create_job("local", "image", asset["key"])
        preview = model_assets.removal_preview(asset["id"])
        self.assertFalse(preview["can_remove"])
        self.assertIn("in-progress", {item["type"] for item in preview["references"]})
        with self.assertRaises(model_assets.ModelAssetConflict):
            model_assets.remove_asset(asset["id"], confirm=True)

        lora_root = self.root / "lora-models"
        self._file("lora-models/loras/flux_style.safetensors", b"flux-lora")
        with patch.object(model_assets, "COMFYUI_MODELS_DIR", str(lora_root)), patch.object(
            image_loras, "COMFYUI_MODELS_DIR", str(lora_root)
        ):
            imported = model_assets.import_folder(str(lora_root), "lora")
            self.assertEqual(imported["assets"][0]["lora_family"], "flux")
            loras = image_loras.list_loras(image_models.MODEL_CHOICES)
        self.assertEqual(loras[0]["family"], "flux")
        self.assertTrue(loras[0]["installed"])
        self.assertIn("flux", loras[0]["compatible_model_keys"])

    def test_move_verifies_then_switches_and_rolls_back_without_losing_source(self):
        source = self.root / "source"
        target = self.root / "target"
        original = self._file("source/checkpoints/sd_xl_base_1.0.safetensors", b"move-me")
        with patch.object(model_assets, "COMFYUI_MODELS_DIR", str(source)):
            asset = model_assets.import_folder(str(source), "image")["assets"][0]
            job_id = model_assets.start_move(asset["id"], str(target))
            for _ in range(100):
                job = db.get_job(job_id, "local")
                if job and job["status"] in job_states.TERMINAL_STATUSES:
                    break
                time.sleep(0.01)
            self.assertEqual(db.get_job(job_id, "local")["status"], job_states.DONE)
            self.assertEqual(model_assets.move_status()["status"], "completed")
            self.assertEqual(model_assets.move_status()["phase"], "completed")
            self.assertFalse(model_assets._journal_path().exists())
            self.assertEqual((target / "checkpoints/sd_xl_base_1.0.safetensors").read_bytes(), b"move-me")
            self.assertTrue(original.exists())
            self.assertEqual(model_assets.rollback_move()["status"], "rolled_back")
        self.assertEqual(model_assets.list_assets()[0]["root_path"], str(source))
        self.assertFalse((target / "checkpoints/sd_xl_base_1.0.safetensors").exists())

    def test_completed_move_is_archived_and_does_not_block_a_subsequent_move(self):
        source = self.root / "source"
        first_target = self.root / "first-target"
        second_target = self.root / "second-target"
        original = self._file("source/model.gguf", b"move-twice")
        with patch.object(model_assets, "COMFYUI_MODELS_DIR", str(source)):
            asset = model_assets.import_folder(str(source), "image")["assets"][0]
            first_job = model_assets.start_move(asset["id"], str(first_target))
            self.assertEqual(self._wait_for_job(first_job)["status"], job_states.DONE)
            self.assertEqual(model_assets.move_status()["phase"], "completed")
            self.assertFalse(model_assets._journal_path().exists())
            self.assertTrue(original.exists())

            second_job = model_assets.start_move(asset["id"], str(second_target))
            self.assertEqual(self._wait_for_job(second_job)["status"], job_states.DONE)

        self.assertEqual(model_assets.list_assets()[0]["root_path"], str(second_target.resolve()))
        self.assertEqual((second_target / "model.gguf").read_bytes(), b"move-twice")
        history = model_assets._history_dir()
        self.assertGreaterEqual(len(list(history.glob("*.json"))), 2)

    def test_recovery_after_switching_finalizes_without_requiring_source_bytes(self):
        source = self.root / "source"
        target = self.root / "target"
        source_file = self._file("source/model.gguf", b"switch-recovery")
        with patch.object(model_assets, "COMFYUI_MODELS_DIR", str(source)):
            asset = model_assets.import_folder(str(source), "image")["assets"][0]
            target.mkdir()
            target_file = target / "model.gguf"
            shutil.copy2(source_file, target_file)
            files = asset["files"]
            db.update_model_asset_location(
                asset["id"], str(target.resolve()), files, ownership="connected"
            )
            job_id = db.create_job("local", "model_asset_move", f"asset:{asset['id']}", resumable=True)
            journal = {
                "version": 2,
                "move_id": "a" * 32,
                "job_id": job_id,
                "asset_id": asset["id"],
                "user_id": "local",
                "source_root": str(source.resolve()),
                "target_root": str(target.resolve()),
                "phase": "switching",
                "files": files,
                "created_files": ["model.gguf"],
                "completed_files": ["model.gguf"],
            }
            model_assets._write_journal(journal)
            shutil.rmtree(source)

            result = model_assets._run_move(job_id, journal)

        self.assertEqual(result["progress"], 1.0)
        self.assertEqual(model_assets.move_status()["phase"], "completed")
        self.assertFalse(model_assets._journal_path().exists())
        self.assertEqual(db.get_model_asset(asset["id"])["root_path"], str(target.resolve()))
        self.assertTrue(target_file.exists())

    def test_backend_restart_requeues_an_interrupted_pre_switch_move(self):
        source = self.root / "source"
        target = self.root / "target"
        asset, source_file = self._import_asset(contents=b"restart-move")
        job_id = db.create_job("local", "model_asset_move", f"asset:{asset['id']}", resumable=True)
        journal = {
            "version": 2,
            "move_id": "c" * 32,
            "job_id": job_id,
            "asset_id": asset["id"],
            "user_id": "local",
            "source_root": str(source.resolve()),
            "target_root": str(target.resolve()),
            "phase": "copying",
            "files": asset["files"],
            "created_files": [],
            "completed_files": [],
        }
        model_assets._write_journal(journal)
        db.update_job(job_id, status=job_states.RUNNING)

        db.init_db()
        recovered = job_runner.recover_resumable_jobs()
        self.assertEqual(len(recovered), 1)
        recovered[0].result(timeout=5)

        self.assertEqual(db.get_job(job_id)["status"], job_states.DONE)
        self.assertTrue(source_file.exists())
        self.assertTrue((target / "model.gguf").exists())
        self.assertFalse(model_assets._journal_path().exists())

    def test_pre_switch_recovery_reuses_verified_target_and_switches_once(self):
        source = self.root / "source"
        target = self.root / "target"
        asset, source_file = self._import_asset(contents=b"pre-switch")
        target.mkdir()
        target_file = target / "model.gguf"
        shutil.copy2(source_file, target_file)
        job_id = db.create_job("local", "model_asset_move", f"asset:{asset['id']}", resumable=True)
        journal = {
            "version": 2,
            "move_id": "b" * 32,
            "job_id": job_id,
            "asset_id": asset["id"],
            "user_id": "local",
            "source_root": str(source.resolve()),
            "target_root": str(target.resolve()),
            "phase": "ready_to_switch",
            "files": asset["files"],
            "created_files": ["model.gguf"],
            "completed_files": ["model.gguf"],
        }
        model_assets._write_journal(journal)

        model_assets._run_move(job_id, journal)

        self.assertEqual(db.get_model_asset(asset["id"])["root_path"], str(target.resolve()))
        self.assertTrue(source_file.exists())
        self.assertTrue(target_file.exists())
        self.assertFalse(model_assets._journal_path().exists())

    def test_queued_cancel_finishes_job_and_archives_journal_without_touching_source(self):
        target = self.root / "target"
        asset, source_file = self._import_asset(contents=b"cancel-me")
        with patch.object(model_assets.job_runner, "run_job", return_value=None):
            job_id = model_assets.start_move(asset["id"], str(target))
            self.assertTrue(model_assets.cancel_move(job_id))

        self.assertEqual(db.get_job(job_id)["status"], job_states.CANCELLED)
        self.assertEqual(model_assets.move_status()["status"], "idle")
        self.assertTrue(source_file.exists())
        self.assertFalse(target.exists())

    def test_failed_move_preserves_source_and_requires_explicit_verified_rollback(self):
        target = self.root / "target"
        asset, source_file = self._import_asset(contents=b"failure")
        with patch.object(model_assets, "_copy_one", side_effect=model_assets.ModelAssetConflict("copy failed")):
            job_id = model_assets.start_move(asset["id"], str(target))
            self.assertEqual(self._wait_for_job(job_id)["status"], job_states.ERROR)

        self.assertEqual(model_assets.move_status()["status"], "failed")
        self.assertTrue(source_file.exists())
        self.assertEqual(model_assets.rollback_move()["status"], "rolled_back")
        self.assertTrue(source_file.exists())
        self.assertFalse(model_assets._journal_path().exists())

    def test_api_import_requires_internal_secret_and_returns_normalized_inventory(self):
        selected = self.root / "selected"
        file = self._file("selected/model.gguf", b"gguf")
        with patch("api.main.INTERNAL_SECRET", "secret"):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(desktop_model_assets_import(ModelAssetImportRequest(path=str(selected), kind="image"), "bad"))
            result = asyncio.run(desktop_model_assets_import(ModelAssetImportRequest(path=str(selected), kind="image"), "secret"))
        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(result.files_scanned, 1)
        self.assertEqual(result.assets[0].files[0].sha256, hashlib.sha256(file.read_bytes()).hexdigest())

    def test_api_remove_surfaces_reference_conflict(self):
        selected = self.root / "selected"
        self._file("selected/model.gguf")
        asset = model_assets.import_folder(str(selected), "image")["assets"][0]
        db.set_settings({"image_model": asset["key"]})
        with patch("api.main.INTERNAL_SECRET", "secret"):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(
                    desktop_model_asset_remove(
                        asset["id"], ModelAssetRemovalRequest(confirm=True), "secret"
                    )
                )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("references", raised.exception.detail)


if __name__ == "__main__":
    unittest.main()
