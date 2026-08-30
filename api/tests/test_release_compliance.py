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

from scripts.release_compliance import (
    NO_ARTIFACT_SHA256,
    ComplianceError,
    audit_inventory,
    build_report,
    generate_bundle,
    load_json,
    validate_inventory,
    verify_runtime_manifest_file,
)
from scripts.runtime_manifest import canonical_json as manifest_canonical_json
from scripts.runtime_manifest import load_json as load_manifest_json
from scripts.runtime_manifest import sign_payload

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_compliance.py"
DEVELOPMENT_INVENTORY = ROOT / "compliance" / "development" / "inventory.json"
DEVELOPMENT_MANIFEST = ROOT / "runtime-manifests" / "development" / "manifest.json"
DEVELOPMENT_ENVELOPE = ROOT / "runtime-manifests" / "development" / "envelope.json"
DEVELOPMENT_PUBLIC_KEY = ROOT / "runtime-manifests" / "development" / "public-key.pub"


class ReleaseComplianceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which("openssl") is None:
            raise unittest.SkipTest("OpenSSL is required for runtime-manifest test keys")
        cls.tempdir = tempfile.TemporaryDirectory(prefix="jinx-release-compliance-test-")
        cls.temp_path = Path(cls.tempdir.name)
        cls.private_key = cls.temp_path / "private.pem"
        cls.public_key = cls.temp_path / "public.pem"
        cls.other_private_key = cls.temp_path / "other-private.pem"
        cls.other_public_key = cls.temp_path / "other-public.pem"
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

    @staticmethod
    def _replace_example_urls(value):
        if isinstance(value, dict):
            return {key: ReleaseComplianceTests._replace_example_urls(item) for key, item in value.items()}
        if isinstance(value, list):
            return [ReleaseComplianceTests._replace_example_urls(item) for item in value]
        if isinstance(value, str) and value.startswith("https://example.invalid/"):
            return value.replace("https://example.invalid/", "https://release.example.com/", 1)
        return value

    def clean_release(self):
        inventory = self._replace_example_urls(copy.deepcopy(load_json(DEVELOPMENT_INVENTORY)))
        for component in inventory["components"]:
            component["audit_status"] = "audited"
            if component["distribution"] == "metadata-only":
                component["sha256"] = NO_ARTIFACT_SHA256
                component["size_bytes"] = 0
                component["hash_verified"] = False
                component["size_verified"] = False
            else:
                component["hash_verified"] = True
                component["size_verified"] = True
            component["source_offer"]["status"] = "available"
            component["notice"]["status"] = "included"
            component["redistribution_evidence"]["status"] = "verified"
            component["build"]["reproducible"] = True
        inventory_component = {item["id"]: item for item in inventory["components"]}
        inventory_component["ruff-dev"]["production"] = False
        inventory_component["backend-bundle"]["license_id"] = "Apache-2.0 AND PSF-2.0"

        inventory["controls"]["comfyui"]["gpl_source_status"] = "included"
        inventory["controls"]["ffmpeg"]["buildconf"] = "ffmpeg version 7.0 --enable-gpl"
        inventory["controls"]["ffmpeg"]["enabled_features"] = ["enable-gpl"]
        inventory["controls"]["ffmpeg"]["source_offer_status"] = "available"
        inventory["controls"]["ffmpeg"]["source_offer_url"] = inventory["components"][1]["source_offer"]["url"]
        inventory_component["comfyui-runtime"]["build"]["flags"] = ["enable-gpl"]
        inventory_component["comfyui-runtime"]["build"]["ffmpeg_buildconf"] = inventory["controls"]["ffmpeg"]["buildconf"]
        inventory["controls"]["ollama"]["notice_status"] = "included"
        inventory["controls"]["ollama"]["notice_path"] = inventory_component["ollama-standalone"]["notice"]["path"]
        inventory["controls"]["cpython"]["notice_status"] = "included"
        inventory["controls"]["cpython"]["notice_path"] = inventory_component["backend-bundle"]["notice"]["path"]
        inventory["controls"]["webview2"]["redistribution_status"] = "verified"
        inventory["controls"]["pytorch"]["wheel_license_ids"] = ["BSD-3-Clause"]
        inventory["controls"]["pytorch"]["notice_status"] = "included"
        inventory["controls"]["pytorch"]["notice_path"] = inventory_component["comfyui-runtime"]["notice"]["path"]
        inventory["controls"]["nvidia"]["distribution_scope"] = "runtime-dll-only"
        inventory["controls"]["nvidia"]["runtime_dll_allowlist"] = ["cudnn64_9.dll"]
        inventory["controls"]["nvidia"]["host_driver_required"] = True
        inventory["controls"]["installer"]["model_weights_present"] = False
        inventory["controls"]["installer"]["weight_paths"] = []

        payload = self._replace_example_urls(copy.deepcopy(load_manifest_json(DEVELOPMENT_MANIFEST)))
        for artifact in payload["artifacts"]:
            artifact["provenance"]["audit_status"] = "audited"
            artifact["provenance"]["source_revision"] = f"release-{artifact['id']}"
            if artifact["id"] == "backend-bundle":
                artifact["license"]["spdx_id"] = "Apache-2.0 AND PSF-2.0"
            component = inventory_component[artifact["id"]]
            component["source_url"] = artifact["provenance"]["source_url"]
            component["source_revision"] = artifact["provenance"]["source_revision"]
            component["license_id"] = artifact["license"]["spdx_id"]
        comfy = inventory_component["comfyui-runtime"]
        inventory["controls"]["comfyui"]["source_url"] = comfy["source_url"]
        inventory["controls"]["comfyui"]["source_revision"] = comfy["source_revision"]

        signature = sign_payload(payload, self.private_key)
        envelope = {
            "algorithm": "Ed25519",
            "envelope_version": 1,
            "key_id": "release-test-2026",
            "payload": payload,
            "payload_sha256": hashlib.sha256(manifest_canonical_json(payload)).hexdigest(),
            "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
        }
        manifest_path = self.temp_path / "clean-envelope.json"
        manifest_path.write_bytes(manifest_canonical_json(envelope) + b"\n")
        inventory["runtime_manifest"]["manifest_id"] = payload["manifest_id"]
        inventory["runtime_manifest"]["key_id"] = envelope["key_id"]
        inventory["runtime_manifest"]["payload_sha256"] = envelope["payload_sha256"]
        inventory["runtime_manifest"]["envelope_sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        inventory["runtime_manifest"]["signature_verified"] = True
        return inventory, manifest_path

    def verified_clean_release(self):
        inventory, envelope_path = self.clean_release()
        runtime = verify_runtime_manifest_file(
            envelope_path,
            self.public_key,
            expected_key_id="release-test-2026",
        )
        return inventory, runtime

    def test_development_fixture_reports_current_blockers(self):
        result = audit_inventory(load_json(DEVELOPMENT_INVENTORY), allow_development=True)
        self.assertFalse(result.passed)
        codes = {item["code"] for item in result.blockers}
        self.assertIn("component-unaudited", codes)
        self.assertIn("ffmpeg-nonfree", codes)
        self.assertIn("nvidia-forbidden-distribution", codes)
        self.assertIn("model-weight-in-installer", codes)
        self.assertIn("ruff-production-leak", codes)

    def test_clean_synthetic_release_passes(self):
        inventory, runtime = self.verified_clean_release()
        result = audit_inventory(inventory, runtime)
        self.assertTrue(result.passed, build_report(result))

    def test_dynamic_webview_metadata_cannot_bind_staged_bytes(self):
        inventory, _ = self.clean_release()
        webview = next(item for item in inventory["components"] if item["id"] == "webview2-runtime")
        webview["distribution"] = "external-runtime"
        webview["sha256"] = "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"
        webview["size_bytes"] = 1
        webview["hash_verified"] = True
        webview["size_verified"] = True
        webview["manifest_artifact_id"] = "webview2-bootstrapper"
        with self.assertRaisesRegex(ComplianceError, "production metadata-only component for WebView2"):
            validate_inventory(inventory)

    def test_dynamic_webview_evidence_remains_blocked_until_audited(self):
        inventory, runtime = self.verified_clean_release()
        webview = next(item for item in inventory["components"] if item["id"] == "webview2-runtime")
        webview["audit_status"] = "placeholder"
        inventory["controls"]["webview2"]["redistribution_status"] = "verified"
        result = audit_inventory(inventory, runtime)
        self.assertIn("webview2-evidence", {item["code"] for item in result.blockers})

    def test_dynamic_webview_inventory_is_bound_to_zero_staged_bytes(self):
        inventory, runtime = self.verified_clean_release()
        webview = next(item for item in inventory["components"] if item["id"] == "webview2-runtime")
        self.assertEqual(webview["distribution"], "metadata-only")
        self.assertEqual(webview["size_bytes"], 0)
        self.assertEqual(webview["sha256"], NO_ARTIFACT_SHA256)
        self.assertFalse(webview["hash_verified"])
        self.assertFalse(webview["size_verified"])
        result = audit_inventory(inventory, runtime)
        self.assertTrue(result.passed, build_report(result))

        for field, value in (
            ("size_bytes", 1),
            ("size_bytes", 0.0),
            ("sha256", "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"),
            ("hash_verified", True),
        ):
            changed = copy.deepcopy(inventory)
            changed_webview = next(item for item in changed["components"] if item["id"] == "webview2-runtime")
            changed_webview[field] = value
            with self.subTest(field=field):
                with self.assertRaises(ComplianceError):
                    validate_inventory(changed)

    def test_dynamic_webview_strategy_and_component_identity_are_bound(self):
        inventory, _ = self.clean_release()
        inventory["controls"]["webview2"]["strategy"] = "standalone"
        with self.assertRaisesRegex(ComplianceError, "evergreen-bootstrapper"):
            validate_inventory(inventory)

        inventory, _ = self.clean_release()
        inventory["controls"]["webview2"]["component_id"] = "ruff-dev"
        with self.assertRaisesRegex(ComplianceError, "production metadata-only component for WebView2"):
            validate_inventory(inventory)

    def test_sbom_and_provenance_do_not_present_dynamic_webview_as_artifact(self):
        inventory, runtime = self.verified_clean_release()
        result = audit_inventory(inventory, runtime)
        output_dir = self.temp_path / "dynamic-webview-bundle"
        generate_bundle(inventory, output_dir, runtime)
        sbom = json.loads((output_dir / "sbom.cyclonedx.json").read_text(encoding="utf-8"))
        webview_sbom = next(item for item in sbom["components"] if item["bom-ref"] == "webview2-runtime")
        self.assertNotIn("hashes", webview_sbom)
        self.assertIn({"name": "jinx:artifact-bytes", "value": "none"}, webview_sbom["properties"])
        provenance = json.loads((output_dir / "provenance.json").read_text(encoding="utf-8"))
        webview_provenance = next(item for item in provenance["components"] if item["id"] == "webview2-runtime")
        self.assertIsNone(webview_provenance["sha256"])
        self.assertEqual(webview_provenance["artifact_bytes"], "none")
        self.assertTrue(result.passed)

    def test_deterministic_bundle_outputs(self):
        inventory, runtime = self.verified_clean_release()
        first = self.temp_path / "bundle-one"
        second = self.temp_path / "bundle-two"
        generate_bundle(inventory, first, runtime)
        generate_bundle(inventory, second, runtime)
        first_files = sorted(path.name for path in first.iterdir())
        second_files = sorted(path.name for path in second.iterdir())
        self.assertEqual(first_files, second_files)
        for name in first_files:
            self.assertEqual((first / name).read_bytes(), (second / name).read_bytes(), name)
        sbom = json.loads((first / "sbom.cyclonedx.json").read_text(encoding="utf-8"))
        self.assertEqual(sbom["bomFormat"], "CycloneDX")
        self.assertEqual(sbom["metadata"]["properties"][3]["value"], "pass")

    def test_missing_license_source_or_hash_is_rejected(self):
        inventory, _ = self.clean_release()
        for field, value in (("license_id", ""), ("source_url", None), ("sha256", None)):
            changed = copy.deepcopy(inventory)
            changed["components"][0][field] = value
            with self.assertRaises(ComplianceError):
                validate_inventory(changed)

    def test_forbidden_model_weight_is_blocked(self):
        inventory, runtime = self.verified_clean_release()
        inventory["controls"]["installer"]["model_weights_present"] = True
        inventory["controls"]["installer"]["weight_paths"] = ["models/weights.safetensors"]
        result = audit_inventory(inventory, runtime)
        self.assertIn("model-weight-in-installer", {item["code"] for item in result.blockers})

    def test_artifact_root_hash_is_verified_when_supplied(self):
        inventory, runtime = self.verified_clean_release()
        artifact_root = self.temp_path / "artifact-root"
        artifact_root.mkdir(exist_ok=True)
        for component in inventory["components"]:
            if component["distribution"] != "metadata-only":
                path = artifact_root / component["artifact_path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"y")
        result = audit_inventory(inventory, runtime, artifact_root=artifact_root)
        self.assertIn("component-artifact-hash-mismatch", {item["code"] for item in result.blockers})

    def test_driver_and_full_toolkit_are_blocked(self):
        for scope in ("driver", "full-toolkit"):
            inventory, runtime = self.verified_clean_release()
            inventory["controls"]["nvidia"]["distribution_scope"] = scope
            result = audit_inventory(inventory, runtime)
            self.assertIn("nvidia-forbidden-distribution", {item["code"] for item in result.blockers})

    def test_ffmpeg_nonfree_is_blocked(self):
        inventory, runtime = self.verified_clean_release()
        inventory["controls"]["ffmpeg"]["enabled_features"] = ["enable-gpl", "enable-nonfree"]
        inventory["controls"]["ffmpeg"]["buildconf"] = "ffmpeg version 7.0 --enable-gpl --enable-nonfree"
        inventory["components"][1]["build"]["flags"] = ["enable-gpl", "enable-nonfree"]
        inventory["components"][1]["build"]["ffmpeg_buildconf"] = inventory["controls"]["ffmpeg"]["buildconf"]
        result = audit_inventory(inventory, runtime)
        self.assertIn("ffmpeg-nonfree", {item["code"] for item in result.blockers})

    def test_comfyui_gpl_source_obligation_is_blocked(self):
        inventory, runtime = self.verified_clean_release()
        inventory["controls"]["comfyui"]["gpl_source_status"] = "missing"
        result = audit_inventory(inventory, runtime)
        self.assertIn("comfyui-gpl-source-bundle", {item["code"] for item in result.blockers})

    def test_ruff_production_leak_is_blocked(self):
        inventory, runtime = self.verified_clean_release()
        next(item for item in inventory["components"] if item["id"] == "ruff-dev")["production"] = True
        result = audit_inventory(inventory, runtime)
        self.assertIn("ruff-production-leak", {item["code"] for item in result.blockers})

    def test_wrong_key_and_malformed_inventory_fail_closed(self):
        inventory, envelope_path = self.clean_release()
        with self.assertRaisesRegex(ComplianceError, "signature verification failed"):
            verify_runtime_manifest_file(envelope_path, self.other_public_key, expected_key_id="release-test-2026")
        malformed = copy.deepcopy(inventory)
        malformed["unexpected"] = True
        with self.assertRaisesRegex(ComplianceError, "unknown field"):
            validate_inventory(malformed)

    def test_cli_writes_blocked_development_bundle(self):
        output_dir = self.temp_path / "development-output"
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "generate",
                str(DEVELOPMENT_INVENTORY),
                "--runtime-manifest",
                str(DEVELOPMENT_ENVELOPE),
                "--public-key",
                str(DEVELOPMENT_PUBLIC_KEY),
                "--key-id",
                "dev-example-2026",
                "--development",
                "--output-dir",
                str(output_dir),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads((output_dir / "report.json").read_text(encoding="utf-8"))["outcome"], "blocked")
        self.assertTrue((output_dir / "THIRD-PARTY-NOTICES.txt").is_file())


if __name__ == "__main__":
    unittest.main()
