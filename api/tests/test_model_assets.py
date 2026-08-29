import asyncio
import hashlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from api import db, image_loras, image_models, job_states, model_assets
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
        (selected / "models").symlink_to(target, target_is_directory=True)

        with self.assertRaisesRegex(model_assets.ModelAssetError, "symlink"):
            model_assets.import_folder(str(selected / "models"), "image")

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
            self.assertEqual(model_assets.move_status()["status"], "switched")
            self.assertEqual((target / "checkpoints/sd_xl_base_1.0.safetensors").read_bytes(), b"move-me")
            self.assertTrue(original.exists())
            self.assertEqual(model_assets.rollback_move()["status"], "rolled_back")
            self.assertEqual(model_assets.list_assets()[0]["root_path"], str(source))
            self.assertFalse((target / "checkpoints/sd_xl_base_1.0.safetensors").exists())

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
