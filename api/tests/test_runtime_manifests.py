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

from scripts.runtime_manifest import (
    CompatibilityTarget,
    ManifestError,
    canonical_json,
    load_json,
    sign_payload,
    validate_manifest,
    verify_artifact_file,
    verify_envelope,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "runtime_manifest.py"
DEVELOPMENT_MANIFEST = ROOT / "runtime-manifests" / "development" / "manifest.json"
DEVELOPMENT_ENVELOPE = ROOT / "runtime-manifests" / "development" / "envelope.json"
DEVELOPMENT_PUBLIC_KEY = ROOT / "runtime-manifests" / "development" / "public-key.pub"
CONFORMANCE_VECTORS = ROOT / "runtime-manifests" / "conformance" / "vectors.json"


class RuntimeManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory(prefix="jinx-runtime-manifest-test-")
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

    def release_payload(self):
        payload = copy.deepcopy(load_json(DEVELOPMENT_MANIFEST))
        for artifact in payload["artifacts"]:
            artifact["url"] = f"https://downloads.example.com/{artifact['download_name']}"
            artifact["license"]["notice_url"] = f"https://licenses.example.com/{artifact['id']}.txt"
            artifact["provenance"].update(
                {
                    "audit_status": "audited",
                    "notices_url": f"https://licenses.example.com/{artifact['id']}.json",
                    "sbom_url": f"https://sbom.example.com/{artifact['id']}.json",
                    "source_revision": "release-2026.08.0",
                    "source_url": f"https://source.example.com/{artifact['component']}",
                }
            )
        return payload

    def envelope(self, payload=None):
        payload = payload or self.release_payload()
        signature = sign_payload(payload, self.private_key)
        return {
            "algorithm": "Ed25519",
            "envelope_version": 1,
            "key_id": "release-test-2026",
            "payload": payload,
            "payload_sha256": hashlib.sha256(canonical_json(payload)).hexdigest(),
            "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
        }

    def target(self, **changes):
        values = {
            "windows_build": 22621,
            "client_version": "0.1.2",
            "api_version": "0.1.0",
            "capabilities": frozenset({"chat", "image"}),
        }
        values.update(changes)
        return CompatibilityTarget(**values)

    @staticmethod
    def target_from_vector(vector):
        target = vector["target"]
        return CompatibilityTarget(
            os=target["os"],
            arch=target["arch"],
            windows_build=target["windows_build"],
            client_version=target["client_version"],
            api_version=target["api_version"],
            capabilities=frozenset(target["capabilities"]),
        )

    def test_tracked_development_fixture_verifies_without_ignored_pem(self):
        self.assertTrue(DEVELOPMENT_PUBLIC_KEY.exists())
        fresh_checkout = self.temp_path / "fresh-checkout"
        fresh_checkout.mkdir()
        fresh_envelope = fresh_checkout / "envelope.json"
        fresh_public_key = fresh_checkout / "public-key.pub"
        shutil.copyfile(DEVELOPMENT_ENVELOPE, fresh_envelope)
        shutil.copyfile(DEVELOPMENT_PUBLIC_KEY, fresh_public_key)
        vector = load_json(CONFORMANCE_VECTORS)["vectors"][0]
        verified = verify_envelope(
            load_json(fresh_envelope),
            fresh_public_key,
            expected_key_id=vector["key_id"],
            target=self.target_from_vector(vector),
            allow_development=True,
        )
        self.assertEqual(verified.payload["manifest_id"], "jinx-desktop-0.1.0-windows-x86_64")

    def test_conformance_vectors_have_the_declared_outcomes(self):
        conformance_root = CONFORMANCE_VECTORS.parent
        vectors = load_json(CONFORMANCE_VECTORS)["vectors"]
        self.assertEqual(
            [vector["id"] for vector in vectors],
            ["valid", "tampered-payload", "wrong-key", "incompatible-client"],
        )
        expected_errors = {
            "tampered-payload": "payload_sha256",
            "wrong-key": "signature verification failed",
            "incompatible-client": "desktop client is newer",
        }
        for vector in vectors:
            with self.subTest(vector=vector["id"]):
                envelope = load_json(conformance_root / vector["envelope"])
                mutation = vector.get("mutation")
                if mutation:
                    current = envelope
                    path_parts = mutation["path"].split(".")
                    for part in path_parts[:-1]:
                        current = current[part]
                    current[path_parts[-1]] = mutation["value"]
                try:
                    verify_envelope(
                        envelope,
                        conformance_root / vector["public_key"],
                        expected_key_id=vector["key_id"],
                        target=self.target_from_vector(vector),
                        allow_development=vector["allow_development"],
                    )
                except ManifestError as exc:
                    self.assertEqual(vector["expected"]["outcome"], "reject")
                    self.assertRegex(str(exc), expected_errors[vector["id"]])
                else:
                    self.assertEqual(vector["expected"]["outcome"], "accept")

    def test_valid_payload_and_envelope(self):
        payload = self.release_payload()
        validate_manifest(payload)
        verified = verify_envelope(
            self.envelope(payload),
            self.public_key,
            expected_key_id="release-test-2026",
            target=self.target(),
        )
        self.assertEqual(verified.payload["manifest_id"], payload["manifest_id"])
        self.assertEqual(verified.canonical_payload, canonical_json(payload))

    def test_dynamic_webview_strategy_has_no_staged_artifact(self):
        payload = self.release_payload()
        self.assertEqual(payload["components"]["webview2"]["artifact_ids"], [])
        payload["components"]["webview2"]["artifact_ids"] = ["webview2-bootstrapper"]
        with self.assertRaisesRegex(ManifestError, "must be empty for its dynamic strategy"):
            validate_manifest(payload)

        payload = self.release_payload()
        artifact = copy.deepcopy(payload["artifacts"][0])
        artifact["component"] = "webview2"
        artifact["id"] = "webview2-bootstrapper"
        payload["artifacts"].append(artifact)
        with self.assertRaisesRegex(ManifestError, "cannot be webview2"):
            validate_manifest(payload)

    def deferred_comfyui_payload(self):
        payload = self.release_payload()
        payload["artifacts"] = [artifact for artifact in payload["artifacts"] if artifact["component"] != "comfyui"]
        payload["components"]["comfyui"]["artifact_ids"] = []
        payload["compatibility"]["required_capabilities"] = ["chat"]
        payload["compatibility"]["required_components"] = ["backend", "ollama", "webview2"]
        payload["compatibility"]["capabilities"]["image"]["status"] = "unavailable"
        payload["compatibility"]["capabilities"]["video"]["status"] = "unavailable"
        return payload

    def test_beta_manifest_may_defer_comfyui(self):
        payload = self.deferred_comfyui_payload()
        validate_manifest(payload)
        verified = verify_envelope(
            self.envelope(payload),
            self.public_key,
            expected_key_id="release-test-2026",
            target=self.target(capabilities=frozenset({"chat"})),
        )
        self.assertEqual(verified.payload["components"]["comfyui"]["artifact_ids"], [])
        self.assertEqual(verified.payload["compatibility"]["capabilities"]["chat"]["status"], "supported")

    def test_deferred_comfyui_rejects_production_or_capability_omissions(self):
        cases = (
            ("stable", None, "only beta manifests may defer ComfyUI"),
            ("beta", ["backend", "comfyui", "ollama", "webview2"], "required_components"),
            ("beta", None, "image"),
            ("beta", None, "video"),
            ("beta", None, "required capability chat"),
            ("beta", None, "exactly backend and ollama"),
        )
        for channel, required_components, message in cases:
            with self.subTest(message=message):
                payload = self.deferred_comfyui_payload()
                payload["release"]["channel"] = channel
                if required_components is not None:
                    payload["compatibility"]["required_components"] = required_components
                elif message == "image":
                    payload["compatibility"]["capabilities"]["image"]["status"] = "supported"
                elif message == "video":
                    payload["compatibility"]["capabilities"]["video"]["status"] = "limited"
                elif message == "required capability chat":
                    payload["compatibility"]["capabilities"]["chat"]["status"] = "unavailable"
                elif message == "exactly backend and ollama":
                    payload["compatibility"]["capabilities"]["chat"]["requires"] = ["backend"]
                with self.assertRaisesRegex(ManifestError, message):
                    validate_manifest(payload, allow_development=True)

    def test_deferred_comfyui_rejects_malformed_or_missing_runtime_components(self):
        malformed = self.deferred_comfyui_payload()
        del malformed["components"]["comfyui"]["artifact_ids"]
        with self.assertRaisesRegex(ManifestError, "missing field.*artifact_ids"):
            validate_manifest(malformed)

        missing_backend = self.deferred_comfyui_payload()
        missing_backend["components"]["backend"]["artifact_ids"] = []
        with self.assertRaisesRegex(ManifestError, "backend.*cannot be empty"):
            validate_manifest(missing_backend)

        missing_ollama = self.deferred_comfyui_payload()
        missing_ollama["components"]["ollama"]["artifact_ids"] = []
        with self.assertRaisesRegex(ManifestError, "ollama.*cannot be empty"):
            validate_manifest(missing_ollama)

    def test_signing_is_deterministic(self):
        payload = self.release_payload()
        first = sign_payload(payload, self.private_key)
        second = sign_payload(payload, self.private_key)
        self.assertEqual(first, second)
        self.assertEqual(canonical_json(payload), canonical_json(json.loads(canonical_json(payload))))

    def test_tampered_payload_is_rejected(self):
        envelope = self.envelope()
        envelope["payload"]["release"]["app_version"] = "0.1.1"
        with self.assertRaisesRegex(ManifestError, "payload_sha256"):
            verify_envelope(envelope, self.public_key, expected_key_id="release-test-2026")

    def test_wrong_key_is_rejected(self):
        with self.assertRaisesRegex(ManifestError, "signature verification failed"):
            verify_envelope(
                self.envelope(),
                self.other_public_key,
                expected_key_id="release-test-2026",
            )

    def test_incompatible_desktop_is_rejected(self):
        with self.assertRaisesRegex(ManifestError, "Windows build"):
            verify_envelope(
                self.envelope(),
                self.public_key,
                expected_key_id="release-test-2026",
                target=self.target(windows_build=19045),
            )

    def test_unknown_and_malformed_fields_are_rejected(self):
        payload = self.release_payload()
        payload["unexpected"] = True
        with self.assertRaisesRegex(ManifestError, "unknown field"):
            validate_manifest(payload)

        malformed = self.temp_path / "malformed.json"
        malformed.write_text('{"schema": "one", "schema": "two"}', encoding="utf-8")
        with self.assertRaisesRegex(ManifestError, "duplicate JSON key"):
            load_json(malformed)

    def test_strict_url_hash_size_and_version_validation(self):
        checks = (
            ("url", "http://downloads.example.com/file.zip", "HTTPS URL"),
            ("sha256", "A" * 64, "invalid value"),
            ("size_bytes", 0, "positive integer"),
            ("version", "latest", "invalid value"),
        )
        for field, value, message in checks:
            with self.subTest(field=field):
                payload = self.release_payload()
                payload["artifacts"][0][field] = value
                with self.assertRaisesRegex(ManifestError, message):
                    validate_manifest(payload)

    def test_artifact_size_and_hash_are_verified(self):
        payload = self.release_payload()
        artifact_path = self.temp_path / payload["artifacts"][0]["download_name"]
        artifact_path.write_bytes(b"x")
        verify_artifact_file(payload, "backend-bundle", artifact_path)
        artifact_path.write_bytes(b"tampered")
        with self.assertRaisesRegex(ManifestError, "size mismatch"):
            verify_artifact_file(payload, "backend-bundle", artifact_path)

    def test_cli_sign_and_verify_commands(self):
        payload_path = self.temp_path / "manifest.json"
        envelope_path = self.temp_path / "envelope.json"
        payload_path.write_bytes(canonical_json(self.release_payload()))
        signed = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "sign",
                str(payload_path),
                "--private-key",
                str(self.private_key),
                "--key-id",
                "release-test-2026",
                "--output",
                str(envelope_path),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(signed.returncode, 0, signed.stderr)
        verified = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "verify",
                str(envelope_path),
                "--public-key",
                str(self.public_key),
                "--key-id",
                "release-test-2026",
                "--windows-build",
                "22621",
                "--client-version",
                "0.1.2",
                "--api-version",
                "0.1.0",
                "--capability",
                "chat",
                "--capability",
                "image",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)


if __name__ == "__main__":
    unittest.main()
