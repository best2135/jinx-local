import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import db, image_loras, image_models, model_assets, models_download


class ModelDownloadAssetIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="jinx-model-download-assets-")
        self.root = Path(self.temp_dir.name)
        self.original_db_file = db._DB_FILE
        db._DB_FILE = self.root / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def test_starter_download_registers_exact_managed_asset_and_resume_is_idempotent(self):
        payload = b"starter-model-bytes"
        profile = {
            "label": "Starter SDXL",
            "type": "sdxl",
            "lora_family": "sdxl",
            "capabilities": ["text_to_image", "upscale"],
            "install": {
                "source_url": "https://models.example.test/starter",
                "license": "open",
                "license_note": "Starter model terms",
                "files": [
                    {
                        "url": "https://models.example.test/starter/model.safetensors",
                        "subfolder": "checkpoints",
                        "filename": "starter.safetensors",
                        "size_bytes": len(payload),
                    }
                ],
            },
        }

        class Response:
            status_code = 200
            headers = {"Content-Length": str(len(payload))}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                self.seen_chunk_size = chunk_size
                yield payload

        with patch.object(models_download, "COMFYUI_MODELS_DIR", str(self.root / "models")), patch.object(
            model_assets, "COMFYUI_MODELS_DIR", str(self.root / "models")
        ), patch.object(models_download, "_registry_for", return_value={"starter": profile}), patch.object(
            models_download.requests, "get", return_value=Response()
        ) as get, patch.object(models_download.job_runner, "run_job") as run_job:
            job_id = models_download.start_download_job("image", "starter")
            first_work = run_job.call_args.args[1]
            first_work()

            # Simulate a process interruption/retry.  The destination is now
            # complete, so recovery should reconcile it without downloading a
            # second copy or inserting a second inventory row.
            db.mark_job_finished(job_id, "error", error="simulated interruption")
            requeued = db.requeue_job(job_id, "local")
            self.assertIsNotNone(requeued)
            models_download.resume_download_job(requeued)
            resume_work = run_job.call_args.args[1]
            resume_work()

        destination = self.root / "models" / "checkpoints" / "starter.safetensors"
        self.assertEqual(destination.read_bytes(), payload)
        get.assert_called_once()
        assets = db.list_model_assets()
        self.assertEqual(len(assets), 1)
        asset = assets[0]
        self.assertEqual(asset["kind"], "image")
        self.assertEqual(asset["key"], "starter")
        self.assertEqual(asset["ownership"], "managed")
        self.assertEqual(asset["root_path"], str((self.root / "models").resolve()))
        self.assertEqual(asset["source_url"], profile["install"]["source_url"])
        self.assertEqual(asset["license_identifier"], "open")
        self.assertEqual(asset["attribution"], profile["install"]["license_note"])
        self.assertEqual(asset["files"], [
            {
                "relative_path": "checkpoints/starter.safetensors",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
            }
        ])

    def test_managed_lora_reconcile_records_provenance_and_preserves_user_metadata(self):
        models_root = self.root / "models"
        lora_path = models_root / "loras" / "flux_style.safetensors"
        lora_path.parent.mkdir(parents=True)
        payload = b"flux-lora-bytes"
        lora_path.write_bytes(payload)

        with patch.object(model_assets, "COMFYUI_MODELS_DIR", str(models_root)), patch.object(
            image_loras, "COMFYUI_MODELS_DIR", str(models_root)
        ):
            first = model_assets.reconcile_managed_asset(
                "lora",
                "catalog:flux-style",
                [
                    {
                        "subfolder": "loras",
                        "filename": "flux_style.safetensors",
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "size_bytes": len(payload),
                    }
                ],
                label="Flux Style",
                version="1.2.0",
                source_url="https://models.example.test/flux-style",
                source_revision="revision-1",
                license_identifier="Apache-2.0",
                license_url="https://models.example.test/license",
                attribution="Model author",
                capabilities=["text_to_image"],
                hardware={"gpu_vendor": "nvidia"},
                lora_family="flux",
                trigger_words=["style"],
                default_strength=0.65,
            )
            lora_id = image_loras._logical_id("flux_style.safetensors")
            initial_lora = next(item for item in db.list_image_loras() if item["id"] == lora_id)
            self.assertEqual(initial_lora["trigger_words"], ["style"])
            self.assertEqual(initial_lora["default_strength"], 0.65)
            db.update_model_asset_metadata(
                first["id"],
                trigger_words_json='["asset keyword"]',
                default_strength=0.55,
            )
            db.update_image_lora(
                lora_id,
                {
                    "trigger_words_json": '["custom keyword"]',
                    "default_strength": 0.4,
                },
            )
            second = model_assets.reconcile_managed_asset(
                "lora",
                "catalog:flux-style",
                [{"relative_path": "loras/flux_style.safetensors"}],
            )
            listed = image_loras.list_loras(image_models.MODEL_CHOICES)

        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["lora_family"], "flux")
        self.assertEqual(second["trigger_words"], ["asset keyword"])
        self.assertEqual(second["default_strength"], 0.55)
        self.assertEqual(second["source_revision"], "revision-1")
        self.assertEqual(second["license_identifier"], "Apache-2.0")
        self.assertEqual(second["files"][0]["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(len(db.list_model_assets()), 1)
        self.assertEqual(listed[0]["family"], "flux")
        self.assertTrue(listed[0]["installed"])

    def test_registration_failure_raises_instead_of_reporting_a_successful_install(self):
        payload = b"unregistered-model-bytes"
        profile = {
            "label": "Unregistered SDXL",
            "type": "sdxl",
            "install": {
                "source_url": "https://models.example.test/unregistered",
                "license": "open",
                "files": [
                    {
                        "url": "https://models.example.test/unregistered/model.safetensors",
                        "subfolder": "checkpoints",
                        "filename": "unregistered.safetensors",
                    }
                ],
            },
        }

        class Response:
            status_code = 200
            headers = {"Content-Length": str(len(payload))}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                yield payload

        with patch.object(models_download, "COMFYUI_MODELS_DIR", str(self.root / "models")), patch.object(
            model_assets, "COMFYUI_MODELS_DIR", str(self.root / "models")
        ), patch.object(models_download, "_registry_for", return_value={"broken": profile}), patch.object(
            models_download.requests, "get", return_value=Response()
        ), patch.object(
            model_assets,
            "reconcile_managed_asset",
            side_effect=model_assets.ModelAssetError("database unavailable"),
        ):
            job_id = db.create_job("local", "model_download", "image:broken", resumable=True)
            with self.assertRaisesRegex(RuntimeError, "could not be recorded"):
                models_download._run_image_video_download(job_id, "image", "broken")

        self.assertEqual(db.list_model_assets(), [])
        self.assertTrue((self.root / "models" / "checkpoints" / "unregistered.safetensors").is_file())


if __name__ == "__main__":
    unittest.main()
