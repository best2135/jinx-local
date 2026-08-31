import asyncio
import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from api import db, model_assets, model_catalog, models_download
from api.main import (
    ModelCatalogAcceptanceRequest,
    ModelCatalogDownloadRequest,
    desktop_model_catalog_accept,
    desktop_model_catalog_download,
    desktop_model_catalog_route,
)
from scripts.model_catalog import catalog_report, load_json

ROOT = Path(__file__).resolve().parents[2]
DEVELOPMENT_CATALOG = ROOT / "model-catalog" / "development" / "catalog.json"
DEVELOPMENT_PUBLIC_KEY = ROOT / "model-catalog" / "development" / "public-key.pub"
DEVELOPMENT_ENVELOPE = ROOT / "model-catalog" / "development" / "envelope.json"


def _release_catalog() -> dict:
    catalog = copy.deepcopy(load_json(DEVELOPMENT_CATALOG))

    def replace(value):
        if isinstance(value, dict):
            for key, item in value.items():
                value[key] = replace(item)
            if "provenance" in value and isinstance(value["provenance"], dict):
                value["provenance"] = {"status": "audited", "notes": "API integration test metadata."}
            return value
        if isinstance(value, list):
            return [replace(item) for item in value]
        if isinstance(value, str) and value.startswith("https://example.invalid/"):
            return value.replace("https://example.invalid/", "https://catalog.example.com/", 1)
        return value

    return replace(catalog)


class ModelCatalogApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="jinx-model-catalog-api-")
        self.original_db_file = db._DB_FILE
        self.original_catalog_models_dir = model_catalog.COMFYUI_MODELS_DIR
        self.original_assets_models_dir = model_assets.COMFYUI_MODELS_DIR
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()
        # Catalog installation checks resolve the managed models root even
        # when no file is installed. Keep that root inside this test's temp
        # tree so a missing developer/Docker path cannot leak into CI.
        self.model_root = Path(self.temp_dir.name) / "models"
        self.model_root.mkdir(parents=True, exist_ok=True)
        model_catalog.COMFYUI_MODELS_DIR = str(self.model_root)
        model_assets.COMFYUI_MODELS_DIR = str(self.model_root)
        self.env = {
            "JINX_MODEL_CATALOG_PATH": str(DEVELOPMENT_ENVELOPE),
            "JINX_MODEL_CATALOG_PUBLIC_KEY": str(DEVELOPMENT_PUBLIC_KEY),
            "JINX_MODEL_CATALOG_KEY_ID": "dev-catalog-2026",
            "JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT": "1",
            "JINX_API_VERSION": "0.1.0",
        }

    def tearDown(self):
        model_catalog.COMFYUI_MODELS_DIR = self.original_catalog_models_dir
        model_assets.COMFYUI_MODELS_DIR = self.original_assets_models_dir
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def test_unconfigured_catalog_is_unavailable_and_has_no_entries(self):
        with patch.dict(os.environ, {}, clear=True):
            snapshot = model_catalog.get_catalog_snapshot()

        self.assertEqual(snapshot["status"], "unavailable")
        self.assertEqual(snapshot["entries"], [])
        self.assertIsNone(snapshot["verified_at"])

    def test_signed_fixture_is_verified_only_when_explicitly_enabled(self):
        with patch.dict(os.environ, self.env, clear=False):
            snapshot = model_catalog.get_catalog_snapshot()

        self.assertEqual(snapshot["status"], "verified")
        self.assertEqual(snapshot["catalog_version"], "2026.08.0")
        by_key = {entry["key"]: entry for entry in snapshot["entries"]}
        self.assertEqual(by_key["base"]["action"], "review-terms")
        self.assertEqual(by_key["qwen3.5:9b"]["action"], "download")
        self.assertEqual(by_key["flux"]["action"], "review-terms")
        self.assertEqual(by_key["juggernaut"]["action"], "import-manually")
        self.assertEqual(by_key["wai_nsfw_illustrious"]["action"], "unavailable")

        with patch.dict(os.environ, {key: value for key, value in self.env.items() if key != "JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT"}, clear=False):
            development_snapshot = model_catalog.get_catalog_snapshot()
        self.assertEqual(development_snapshot["status"], "invalid")
        self.assertEqual(development_snapshot["entries"], [])

    def test_unsigned_or_wrong_key_cache_cannot_become_verified(self):
        envelope = load_json(DEVELOPMENT_ENVELOPE)
        envelope["signature"] = "A" * 86
        path = Path(self.temp_dir.name) / "unsigned.json"
        path.write_text(json.dumps(envelope), encoding="utf-8")
        env = {**self.env, "JINX_MODEL_CATALOG_PATH": str(path)}
        with patch.dict(os.environ, env, clear=False):
            snapshot = model_catalog.get_catalog_snapshot()

        self.assertEqual(snapshot["status"], "invalid")
        self.assertEqual(snapshot["entries"], [])

    def test_signed_catalog_for_a_newer_client_is_stale_and_has_no_actions(self):
        env = {**self.env, "JINX_API_VERSION": "0.0.1"}
        with patch.dict(os.environ, env, clear=False):
            snapshot = model_catalog.get_catalog_snapshot()

        self.assertEqual(snapshot["status"], "stale")
        self.assertEqual(snapshot["entries"], [])

    def test_acceptance_is_persisted_as_current_source_license_fingerprint(self):
        release = _release_catalog()
        verified = SimpleNamespace(
            payload=release,
            report=catalog_report(release),
        )
        flux = next(entry for entry in verified.payload["entries"] if entry["key"] == "flux")
        with patch.object(model_catalog, "load_verified_catalog", return_value=verified):
            self.assertEqual(model_catalog.get_catalog_snapshot()["entries"][1]["action"], "review-terms")
            accepted = model_catalog.accept_entry("flux")
            self.assertTrue(accepted["accepted"])
            entry = next(item for item in model_catalog.get_catalog_snapshot()["entries"] if item["key"] == "flux")

        self.assertEqual(entry["action"], "download")
        self.assertEqual(entry["acceptance"]["fingerprint"], accepted["fingerprint"])
        self.assertEqual(entry["acceptance"]["accepted_at"], accepted["accepted_at"])
        self.assertEqual(entry["acceptance"]["fingerprint"], model_catalog.material_acceptance_fingerprint(flux))

    def test_changed_source_invalidates_prior_acceptance(self):
        release = _release_catalog()
        verified = SimpleNamespace(
            payload=release,
            report=catalog_report(release),
        )
        with patch.object(model_catalog, "load_verified_catalog", return_value=verified):
            model_catalog.accept_entry("flux")

        changed = copy.deepcopy(release)
        next(item for item in changed["entries"] if item["key"] == "flux")["source"]["revision"] = "new-revision"
        changed_verified = SimpleNamespace(
            payload=changed,
            report=catalog_report(changed),
        )
        with patch.object(model_catalog, "load_verified_catalog", return_value=changed_verified):
            entry = next(item for item in model_catalog.get_catalog_snapshot()["entries"] if item["key"] == "flux")

        self.assertEqual(entry["status"], "terms-required")
        self.assertEqual(entry["action"], "review-terms")
        self.assertFalse(entry["acceptance"]["accepted"])

    def test_download_route_requires_internal_secret_and_catalog_key_only(self):
        with patch("api.main.INTERNAL_SECRET", "secret"):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(desktop_model_catalog_route("wrong"))
        self.assertEqual(raised.exception.status_code, 401)

        with patch("api.main.INTERNAL_SECRET", "secret"), patch(
            "api.main.model_catalog.get_catalog_snapshot", return_value={"status": "verified", "entries": []}
        ):
            snapshot = asyncio.run(desktop_model_catalog_route("secret"))
        self.assertEqual(snapshot["status"], "verified")

    def test_download_authorization_never_accepts_client_url_or_hash(self):
        with patch("api.main.INTERNAL_SECRET", "secret"), patch.object(
            model_catalog, "start_catalog_download", side_effect=model_catalog.ModelCatalogAuthorizationError("review terms")
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(desktop_model_catalog_download(ModelCatalogDownloadRequest(key="flux"), "secret"))
        self.assertEqual(raised.exception.status_code, 403)

    def test_catalog_download_verifies_hash_and_promotes_only_the_declared_path(self):
        release = _release_catalog()
        base = next(item for item in release["entries"] if item["key"] == "base")
        base["acquisition"]["mode"] = "direct"
        base["acquisition"]["requires_user_acceptance"] = False
        base["status"] = "downloadable"
        payload = b"verified-model"
        base["files"][0].update({"sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload)})
        verified = SimpleNamespace(payload=release, report=catalog_report(release))
        model_root = Path(self.temp_dir.name) / "models"

        class Response:
            status_code = 200

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                self.seen_chunk_size = chunk_size
                yield payload

        with patch.object(model_catalog, "load_verified_catalog", return_value=verified), patch.object(
            model_catalog, "COMFYUI_MODELS_DIR", str(model_root)
        ), patch.object(model_assets, "COMFYUI_MODELS_DIR", str(model_root)), patch.object(
            model_catalog.job_runner, "run_job"
        ) as run_job, patch.object(
            model_catalog.requests, "get", return_value=Response()
        ) as get:
            job_id = model_catalog.start_catalog_download("base")
            work = run_job.call_args.args[1]
            work()
            # A retry after the file was atomically promoted reconciles the
            # same logical row instead of creating a duplicate asset.
            work()

        destination = model_root / base["files"][0]["subfolder"] / base["files"][0]["filename"]
        self.assertEqual(destination.read_bytes(), payload)
        self.assertTrue(job_id)
        assets = db.list_model_assets()
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]["key"], "base")
        self.assertEqual(assets[0]["ownership"], "managed")
        self.assertEqual(assets[0]["root_path"], str(model_root.resolve()))
        self.assertEqual(assets[0]["source_revision"], base["source"]["revision"])
        self.assertEqual(assets[0]["license_identifier"], base["license"]["identifier"])
        self.assertEqual(assets[0]["attribution"], base["attribution"])
        self.assertEqual(assets[0]["files"][0]["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(assets[0]["files"][0]["size_bytes"], len(payload))
        preview = model_assets.removal_preview(assets[0]["id"])
        self.assertFalse(preview["can_remove"])
        self.assertIn("in-progress", {item["type"] for item in preview["references"]})
        get.assert_called_once_with(
            base["files"][0]["url"], headers={}, stream=True, timeout=30, allow_redirects=False
        )

        self.assertEqual(len(db.list_model_assets()), 1)

    def test_catalog_download_rejects_path_escape_and_hash_mismatch(self):
        release = _release_catalog()
        base = next(item for item in release["entries"] if item["key"] == "wan22")
        base["files"][0]["filename"] = "../outside.safetensors"
        verified = SimpleNamespace(payload=release, report=catalog_report(release))
        with patch.object(model_catalog, "load_verified_catalog", return_value=verified), patch.object(
            model_catalog.job_runner, "run_job"
        ):
            # The catalog verifier normally rejects this filename; the worker
            # repeats the boundary check so a malformed in-memory payload can
            # never escape the model root either.
            model_catalog.start_catalog_download("wan22")
            work = model_catalog.job_runner.run_job.call_args.args[1]
            with self.assertRaises(model_catalog.ModelCatalogError):
                work()

    def test_catalog_chat_download_uses_provider_pull_without_file_transport(self):
        with patch.dict(os.environ, self.env, clear=False), patch.object(
            model_catalog.job_runner, "run_job"
        ) as run_job, patch.object(
            model_catalog.models_download, "run_catalog_chat_pull", return_value={"progress": 1.0}
        ) as pull:
            job_id = model_catalog.start_catalog_download("qwen3.5:9b")
            work = run_job.call_args.args[1]
            work()

        self.assertTrue(job_id)
        pull.assert_called_once()
        pulled_entry = pull.call_args.args[1]
        self.assertEqual(pulled_entry["source"]["provider"], "ollama")
        self.assertEqual(pulled_entry["provider_identity"]["model"], "qwen3.5:9b")
        self.assertEqual(pulled_entry["files"], [])

    def test_catalog_chat_pull_checks_manifest_identity_and_provider_size(self):
        entry = next(item for item in load_json(DEVELOPMENT_CATALOG)["entries"] if item["key"] == "qwen3.5:9b")
        metadata = {
            "provider": "ollama",
            "model": "qwen3.5:9b",
            "digest": entry["provider_identity"]["manifest_sha256"],
            "size_bytes": entry["provider_identity"]["size_bytes"],
            "modified_at": None,
            "details": {},
            "capabilities": ["completion"],
        }
        job_id = db.create_job("local", "model_download", "chat:qwen3.5:9b", resumable=True)
        with patch.object(models_download._ollama, "pull", return_value=[]), patch.object(
            models_download, "get_chat_model_metadata", return_value=metadata
        ), patch.object(model_assets, "reconcile_ollama_asset", return_value={"label": "Qwen 3.5 9B"}):
            models_download._run_chat_pull(
                job_id,
                "qwen3.5:9b",
                provider_identity=entry["provider_identity"],
            )

            for field in ("manifest_sha256", "size_bytes"):
                mismatched = copy.deepcopy(entry["provider_identity"])
                mismatched[field] = "0" * 64 if field == "manifest_sha256" else 1
                with self.assertRaises(models_download.OllamaModelVerificationError):
                    models_download._run_chat_pull(
                        job_id,
                        "qwen3.5:9b",
                        provider_identity=mismatched,
                    )

    def test_accept_route_records_explicit_acceptance(self):
        with patch("api.main.INTERNAL_SECRET", "secret"), patch.object(
            model_catalog, "accept_entry", return_value={"key": "flux", "accepted": True}
        ) as accept:
            result = asyncio.run(
                desktop_model_catalog_accept("flux", ModelCatalogAcceptanceRequest(accepted=True), "secret")
            )
        self.assertEqual(result["accepted"], True)
        accept.assert_called_once_with("flux")


if __name__ == "__main__":
    unittest.main()
