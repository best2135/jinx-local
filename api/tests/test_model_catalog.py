import base64
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.model_catalog import (
    CatalogError,
    canonical_json,
    catalog_report,
    downloadable_entries,
    load_json,
    make_envelope,
    requires_renewed_acceptance,
    validate_catalog,
    verify_catalog_envelope,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "model_catalog.py"
DEVELOPMENT_CATALOG = ROOT / "model-catalog" / "development" / "catalog.json"
DEVELOPMENT_ENVELOPE = ROOT / "model-catalog" / "development" / "envelope.json"
DEVELOPMENT_PUBLIC_KEY = ROOT / "model-catalog" / "development" / "public-key.pub"


class ModelCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory(prefix="jinx-model-catalog-test-")
        cls.temp_path = Path(cls.tempdir.name)
        cls.private_key = cls.temp_path / "private.pem"
        cls.public_key = cls.temp_path / "public.pem"
        cls.other_private_key = cls.temp_path / "other-private.pem"
        cls.other_public_key = cls.temp_path / "other-public.pem"
        if shutil.which("openssl") is None:
            raise unittest.SkipTest("OpenSSL is required for Ed25519 test keys")
        for private_key, public_key in (
            (cls.private_key, cls.public_key),
            (cls.other_private_key, cls.other_public_key),
        ):
            subprocess.run(
                ["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private_key)],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["openssl", "pkey", "-in", str(private_key), "-pubout", "-out", str(public_key)],
                check=True,
                capture_output=True,
            )

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    def release_catalog(self):
        catalog = copy.deepcopy(load_json(DEVELOPMENT_CATALOG))

        def replace_urls(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    value[key] = replace_urls(item)
                if "provenance" in value and value["provenance"]:
                    value["provenance"]["status"] = "audited"
                    value["provenance"]["notes"] = "Test-only audited metadata."
                return value
            if isinstance(value, list):
                return [replace_urls(item) for item in value]
            if isinstance(value, str) and value.startswith("https://example.invalid/"):
                return value.replace("https://example.invalid/", "https://catalog.example.com/", 1)
            return value

        return replace_urls(catalog)

    def envelope(self, catalog=None, key_id="catalog-test-2026"):
        return make_envelope(catalog or self.release_catalog(), key_id, self.private_key)

    def test_valid_catalog_and_envelope(self):
        catalog = self.release_catalog()
        validate_catalog(catalog)
        verified = verify_catalog_envelope(
            self.envelope(catalog),
            self.public_key,
            expected_key_id="catalog-test-2026",
            client_version="0.1.2",
        )
        self.assertEqual(verified.payload["catalog_id"], catalog["catalog_id"])
        self.assertEqual(verified.report.catalog_id, catalog["catalog_id"])

    def test_deterministic_serialization_and_signature(self):
        catalog = self.release_catalog()
        first = make_envelope(catalog, "catalog-test-2026", self.private_key)
        second = make_envelope(catalog, "catalog-test-2026", self.private_key)
        self.assertEqual(canonical_json(first), canonical_json(second))
        self.assertEqual(
            first["payload_sha256"],
            hashlib.sha256(canonical_json(catalog)).hexdigest(),
        )
        self.assertEqual(len(base64.urlsafe_b64decode(first["signature"] + "==")), 64)

    def test_tampered_payload_is_rejected(self):
        envelope = self.envelope()
        envelope["payload"]["catalog_version"] = "2026.08.1"
        with self.assertRaisesRegex(CatalogError, "payload_sha256"):
            verify_catalog_envelope(envelope, self.public_key, expected_key_id="catalog-test-2026")

    def test_wrong_key_is_rejected(self):
        with self.assertRaisesRegex(CatalogError, "signature verification failed"):
            verify_catalog_envelope(
                self.envelope(),
                self.other_public_key,
                expected_key_id="catalog-test-2026",
            )

    def test_unknown_field_and_insecure_url_are_rejected(self):
        catalog = self.release_catalog()
        catalog["unexpected"] = True
        with self.assertRaisesRegex(CatalogError, "unknown field"):
            validate_catalog(catalog)

        catalog = self.release_catalog()
        catalog["entries"][0]["source"]["url"] = "http://catalog.example.com/model"
        with self.assertRaisesRegex(CatalogError, "HTTPS URL"):
            validate_catalog(catalog)

    def test_missing_license_and_hash_are_reported_as_blocked(self):
        catalog = self.release_catalog()
        catalog["entries"][0]["license"] = None
        catalog["entries"][0]["files"][0]["sha256"] = None
        validate_catalog(catalog)
        report = catalog_report(catalog)
        base = next(entry for entry in report.entries if entry.key == "base")
        self.assertEqual(base.status, "unavailable")
        self.assertIn("missing_license", base.blocked_reasons)
        self.assertIn("missing_hash", base.blocked_reasons)
        verified = verify_catalog_envelope(
            self.envelope(catalog),
            self.public_key,
            expected_key_id="catalog-test-2026",
        )
        self.assertEqual({entry["key"] for entry in downloadable_entries(verified)}, {"qwen3.5:9b", "wan22"})

    def test_gated_and_noncommercial_sources_cannot_be_mirrored(self):
        catalog = self.release_catalog()
        catalog["entries"][1]["acquisition"]["mirror_policy"] = "upstream-only"
        with self.assertRaisesRegex(CatalogError, "gated/manual"):
            validate_catalog(catalog)

        catalog = self.release_catalog()
        catalog["entries"][0]["acquisition"]["mode"] = "direct"
        catalog["entries"][0]["acquisition"]["requires_user_acceptance"] = False
        catalog["entries"][0]["acquisition"]["mirror_policy"] = "allowed-after-audit"
        with self.assertRaisesRegex(CatalogError, "non-commercial/restricted"):
            validate_catalog(catalog)

    def test_material_license_or_source_change_requires_acceptance(self):
        previous = self.release_catalog()["entries"][0]
        unchanged_hash_update = copy.deepcopy(previous)
        unchanged_hash_update["version"] = "1.0.1"
        self.assertFalse(requires_renewed_acceptance(previous, unchanged_hash_update))

        license_change = copy.deepcopy(previous)
        license_change["license"]["identifier"] = "LicenseRef-New-Terms"
        self.assertTrue(requires_renewed_acceptance(previous, license_change))

        source_change = copy.deepcopy(previous)
        source_change["source"]["revision"] = "new-upstream-revision"
        self.assertTrue(requires_renewed_acceptance(previous, source_change))

    def test_incomplete_registry_entry_is_unavailable(self):
        catalog = load_json(DEVELOPMENT_CATALOG)
        validate_catalog(catalog, allow_development=True)
        report = catalog_report(catalog)
        wai = next(entry for entry in report.entries if entry.key == "wai_nsfw_illustrious")
        self.assertEqual(wai.status, "unavailable")
        self.assertFalse(wai.downloadable)
        self.assertIn("missing_source", wai.blocked_reasons)
        self.assertIn("missing_license", wai.blocked_reasons)

    def test_researched_starters_keep_exact_provider_and_file_identity(self):
        catalog = load_json(DEVELOPMENT_CATALOG)
        qwen = next(entry for entry in catalog["entries"] if entry["key"] == "qwen3.5:9b")
        self.assertEqual(qwen["source"], {
            "provider": "ollama",
            "revision": "6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7",
            "url": "https://ollama.com/library/qwen3.5%3A9b",
        })
        self.assertEqual(qwen["files"], [])
        self.assertEqual(qwen["provider_identity"]["model"], "qwen3.5:9b")
        self.assertEqual(
            qwen["provider_identity"]["manifest_sha256"],
            "6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7",
        )
        self.assertEqual(qwen["provider_identity"]["size_bytes"], 6594474711)
        self.assertEqual(
            [(layer["id"], layer["sha256"], layer["size_bytes"]) for layer in qwen["provider_identity"]["layers"]],
            [
                ("license", "7339fa418c9ad3e8e12e74ad0fd26a9cc4be8703f9c110728a992b193be85cb2", 11355),
                ("model", "dec52a44569a2a25341c4e4d3fee25846eed4f6f0b936278e3a3c900bb99d37c", 6594462816),
                ("params", "9371364b27a52acac9d87f88bd93c9db1174d8d6ec57f6888925cdc1788871ff", 65),
            ],
        )

        sdxl = next(entry for entry in catalog["entries"] if entry["key"] == "base")
        self.assertEqual(sdxl["source"]["revision"], "462165984030d82259a11f4367a4eed129e94a7b")
        self.assertEqual(sdxl["files"][0]["sha256"], "31e35c80fc4829d14f90153f4c74cd59c90b779f6afe05a74cd6120b893f7e5b")
        self.assertEqual(sdxl["files"][0]["size_bytes"], 6938078334)
        self.assertEqual(sdxl["license"]["identifier"], "LicenseRef-CreativeML-Open-RAIL++-M")
        self.assertTrue(sdxl["license"]["acceptance_required"])
        self.assertEqual(sdxl["acquisition"]["mode"], "gated-user-authorized")

    def test_ollama_identity_is_required_for_provider_downloads(self):
        catalog = self.release_catalog()
        qwen = next(entry for entry in catalog["entries"] if entry["key"] == "qwen3.5:9b")
        qwen.pop("provider_identity")
        validate_catalog(catalog)
        report = next(item for item in catalog_report(catalog).entries if item.key == "qwen3.5:9b")
        self.assertEqual(report.status, "unavailable")
        self.assertIn("missing_provider_identity", report.blocked_reasons)

    def test_terms_acceptance_controls_download_actions(self):
        catalog = self.release_catalog()
        verified = verify_catalog_envelope(
            self.envelope(catalog),
            self.public_key,
            expected_key_id="catalog-test-2026",
        )
        without_acceptance = {entry["key"] for entry in downloadable_entries(verified)}
        with_acceptance = {entry["key"] for entry in downloadable_entries(verified, {"base", "flux"})}
        self.assertEqual(without_acceptance, {"qwen3.5:9b", "wan22"})
        self.assertEqual(with_acceptance, {"qwen3.5:9b", "base", "flux", "wan22"})

    def test_declared_unavailable_entry_cannot_be_promoted_to_download(self):
        catalog = self.release_catalog()
        catalog["entries"][0]["status"] = "unavailable"
        verified = verify_catalog_envelope(
            self.envelope(catalog),
            self.public_key,
            expected_key_id="catalog-test-2026",
        )
        report = next(entry for entry in verified.report.entries if entry.key == "base")
        self.assertEqual(report.status, "unavailable")
        self.assertIn("inconsistent_status", report.blocked_reasons)
        self.assertNotIn("base", {entry["key"] for entry in downloadable_entries(verified)})

    def test_development_report_cli_surfaces_blocked_entries(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "report", str(DEVELOPMENT_CATALOG), "--development"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["blocked_count"], 1)
        self.assertEqual(
            {entry["key"] for entry in report["entries"] if entry["status"] == "unavailable"},
            {"wai_nsfw_illustrious"},
        )

    def test_development_envelope_fixture_verifies(self):
        verified = verify_catalog_envelope(
            load_json(DEVELOPMENT_ENVELOPE),
            DEVELOPMENT_PUBLIC_KEY,
            expected_key_id="dev-catalog-2026",
            client_version="0.1.2",
            allow_development=True,
        )
        self.assertEqual(verified.report.catalog_id, "jinx-model-catalog-development")


if __name__ == "__main__":
    unittest.main()
