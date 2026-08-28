import base64
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from scripts.update_manifest import (
    InstalledState,
    UpdateManifestError,
    canonical_json,
    installed_state_from_mapping,
    load_json,
    make_envelope,
    plan_rollback,
    plan_to_mapping,
    plan_update,
    validate_update_index,
    verify_update_artifact_file,
    verify_update_envelope,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "update_manifest.py"
DEVELOPMENT_INDEX = ROOT / "update-manifests" / "development" / "index.json"
DEVELOPMENT_ENVELOPE = ROOT / "update-manifests" / "development" / "envelope.json"
DEVELOPMENT_PUBLIC_KEY = ROOT / "update-manifests" / "development" / "public-key.pub"


class UpdateManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory(prefix="jinx-update-manifest-test-")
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

    def development_verified(self):
        return verify_update_envelope(
            load_json(DEVELOPMENT_ENVELOPE),
            DEVELOPMENT_PUBLIC_KEY,
            expected_key_id="dev-updates-2026",
            client_version="0.1.0",
            allow_development=True,
        )

    def release_payload(self):
        payload = copy.deepcopy(load_json(DEVELOPMENT_INDEX))

        def promote(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    value[key] = promote(item)
                if value.get("audit_status") == "example-only":
                    value["audit_status"] = "audited"
                return value
            if isinstance(value, list):
                return [promote(item) for item in value]
            if isinstance(value, str) and value.startswith("https://example.invalid/"):
                return value.replace("https://example.invalid/", "https://updates.example.com/", 1)
            return value

        return promote(payload)

    def production_envelope(self, payload=None):
        return make_envelope(
            payload or self.release_payload(),
            "updates-test-2026",
            self.private_key,
        )

    @staticmethod
    def state(**changes):
        values = {
            "channel": "stable",
            "app_version": "0.1.0",
            "runtime_manifest_version": "2026.08.0",
            "catalog_version": "2026.08.0",
            "db_schema_version": 2,
            "beta_opt_in": False,
            "active_jobs": False,
            "active_transfers": False,
            "pre_migration_snapshot_schema": 2,
            "previous_runtime_available": True,
        }
        values.update(changes)
        return InstalledState(**values)

    def test_development_fixture_verifies_and_contains_no_artifact_files(self):
        self.assertTrue(DEVELOPMENT_PUBLIC_KEY.exists())
        verified = self.development_verified()
        self.assertEqual(verified.payload["index_id"], "jinx-update-index-development")
        self.assertFalse(list(DEVELOPMENT_INDEX.parent.glob("*.exe")))

    def test_valid_stable_update_plans_download(self):
        plan = plan_update(self.development_verified(), self.state())
        self.assertEqual(plan.action, "download")
        self.assertEqual(plan.reason, "update-ready")
        self.assertEqual(plan.entry_id, "stable-0.1.1")
        self.assertFalse(plan.mandatory)

    def test_beta_requires_opt_in_and_explicit_channel_change(self):
        verified = self.development_verified()
        without_opt_in = plan_update(
            verified,
            self.state(),
            requested_channel="beta",
            channel_change_confirmed=True,
        )
        self.assertEqual(without_opt_in.action, "refuse")
        self.assertEqual(without_opt_in.reason, "beta-opt-in-required")

        with_opt_in = plan_update(
            verified,
            self.state(beta_opt_in=True),
            requested_channel="beta",
            channel_change_confirmed=True,
            rollout_bucket=1,
        )
        self.assertEqual(with_opt_in.action, "download")
        self.assertEqual(with_opt_in.entry_id, "beta-0.2.0-beta.1")

    def test_silent_channel_switch_is_rejected(self):
        plan = plan_update(
            self.development_verified(),
            self.state(beta_opt_in=True),
            requested_channel="beta",
        )
        self.assertEqual(plan.action, "refuse")
        self.assertEqual(plan.reason, "channel-switch-requires-confirmation")

    def test_downgrade_is_rejected(self):
        plan = plan_update(
            self.development_verified(),
            self.state(app_version="0.2.0"),
        )
        self.assertEqual(plan.action, "refuse")
        self.assertEqual(plan.reason, "downgrade-not-allowed")

    def test_active_jobs_or_transfers_wait_for_restart(self):
        verified = self.development_verified()
        active_job = plan_update(verified, self.state(active_jobs=True))
        active_transfer = plan_update(verified, self.state(active_transfers=True))
        self.assertEqual(active_job.action, "wait-for-restart")
        self.assertEqual(active_job.reason, "active-work")
        self.assertEqual(active_transfer.action, "wait-for-restart")

    def test_schema_change_requires_pre_migration_snapshot(self):
        plan = plan_update(
            self.development_verified(),
            self.state(pre_migration_snapshot_schema=None),
        )
        self.assertEqual(plan.action, "snapshot-required")
        self.assertEqual(plan.reason, "pre-migration-snapshot-required")

    def test_rollback_requires_previous_runtime_and_compatible_snapshot(self):
        verified = self.development_verified()
        failed_update = self.state(
            app_version="0.1.1",
            runtime_manifest_version="2026.09.0",
            catalog_version="2026.09.0",
            db_schema_version=3,
            previous_runtime_available=False,
        )
        incompatible = plan_rollback(verified, failed_update, entry_id="stable-0.1.1")
        self.assertEqual(incompatible.action, "refuse")
        self.assertEqual(incompatible.reason, "rollback-incompatible")

        missing_snapshot = plan_rollback(
            verified,
            replace(failed_update, previous_runtime_available=True, pre_migration_snapshot_schema=None),
            entry_id="stable-0.1.1",
        )
        self.assertEqual(missing_snapshot.action, "refuse")
        self.assertEqual(missing_snapshot.reason, "rollback-snapshot-required")

        compatible = plan_rollback(
            verified,
            self.state(
                app_version="0.1.1",
                runtime_manifest_version="2026.09.0",
                catalog_version="2026.09.0",
                db_schema_version=3,
            ),
            entry_id="stable-0.1.1",
        )
        self.assertEqual(compatible.action, "rollback")
        self.assertEqual(compatible.reason, "rollback-compatible")

    def test_tampered_payload_and_wrong_key_are_rejected(self):
        envelope = self.production_envelope()
        envelope["payload"]["entries"][0]["release_notes_url"] = "https://updates.example.com/jinx/releases/tampered"
        with self.assertRaisesRegex(UpdateManifestError, "payload_sha256"):
            verify_update_envelope(envelope, self.public_key, expected_key_id="updates-test-2026")

        with self.assertRaisesRegex(UpdateManifestError, "signature verification failed"):
            verify_update_envelope(
                self.production_envelope(),
                self.other_public_key,
                expected_key_id="updates-test-2026",
            )

    def test_downloaded_artifact_size_and_hash_are_verified(self):
        payload = self.release_payload()
        payload["entries"][0]["installer"]["sha256"] = hashlib.sha256(b"x").hexdigest()
        verified = verify_update_envelope(
            self.production_envelope(payload),
            self.public_key,
            expected_key_id="updates-test-2026",
        )
        artifact_path = self.temp_path / "installer.exe"
        artifact_path.write_bytes(b"x")
        verify_update_artifact_file(
            verified,
            entry_id="stable-0.1.1",
            artifact="installer",
            file_path=artifact_path,
        )
        artifact_path.write_bytes(b"y")
        with self.assertRaisesRegex(UpdateManifestError, "SHA-256 mismatch"):
            verify_update_artifact_file(
                verified,
                entry_id="stable-0.1.1",
                artifact="installer",
                file_path=artifact_path,
            )

    def test_deterministic_envelope_and_planner_output(self):
        first = self.production_envelope()
        second = self.production_envelope()
        self.assertEqual(canonical_json(first), canonical_json(second))
        self.assertEqual(
            first["payload_sha256"],
            hashlib.sha256(canonical_json(first["payload"])).hexdigest(),
        )
        self.assertEqual(len(base64.urlsafe_b64decode(first["signature"] + "==")), 64)
        verified = verify_update_envelope(first, self.public_key, expected_key_id="updates-test-2026")
        first_plan = plan_update(verified, self.state())
        second_plan = plan_update(verified, self.state())
        self.assertEqual(canonical_json(plan_to_mapping(first_plan)), canonical_json(plan_to_mapping(second_plan)))

    def test_planner_rejects_unsigned_payload(self):
        with self.assertRaisesRegex(UpdateManifestError, "signature-verified"):
            plan_update(load_json(DEVELOPMENT_INDEX), self.state())

        verified = self.development_verified()
        verified.payload["entries"][0]["release_notes_url"] = "https://example.invalid/tampered"
        with self.assertRaisesRegex(UpdateManifestError, "payload was modified"):
            plan_update(verified, self.state())

    def test_unknown_fields_urls_and_mismatched_release_sets_are_rejected(self):
        payload = self.release_payload()
        payload["unknown"] = True
        with self.assertRaisesRegex(UpdateManifestError, "unknown field"):
            validate_update_index(payload)

        payload = self.release_payload()
        payload["entries"][0]["installer"]["url"] = "http://updates.example.com/jinx.exe"
        with self.assertRaisesRegex(UpdateManifestError, "HTTPS URL"):
            validate_update_index(payload)

        payload = self.release_payload()
        payload["entries"][0]["catalog"]["release_set_id"] = "other-release-set"
        with self.assertRaisesRegex(UpdateManifestError, "release_set_id"):
            validate_update_index(payload)

    def test_missing_hash_size_or_provenance_is_rejected(self):
        checks = (
            ("sha256", "A" * 64, "invalid value"),
            ("size_bytes", 0, "positive integer"),
            ("provenance", None, "must be an object"),
        )
        for field, value, message in checks:
            with self.subTest(field=field):
                payload = self.release_payload()
                payload["entries"][0]["installer"][field] = value
                with self.assertRaisesRegex(UpdateManifestError, message):
                    validate_update_index(payload)

    def test_incompatible_rollback_metadata_is_rejected_at_validation(self):
        payload = self.release_payload()
        payload["entries"][0]["rollback"]["compatible"] = False
        with self.assertRaisesRegex(UpdateManifestError, "compatible must be true"):
            validate_update_index(payload)

    def test_state_loader_is_strict(self):
        state = installed_state_from_mapping(
            {
                "channel": "stable",
                "app_version": "0.1.0",
                "runtime_manifest_version": "2026.08.0",
                "catalog_version": "2026.08.0",
                "db_schema_version": 2,
            }
        )
        self.assertFalse(state.beta_opt_in)
        with self.assertRaisesRegex(UpdateManifestError, "unknown field"):
            installed_state_from_mapping(
                {
                    "channel": "stable",
                    "app_version": "0.1.0",
                    "runtime_manifest_version": "2026.08.0",
                    "catalog_version": "2026.08.0",
                    "db_schema_version": 2,
                    "unexpected": True,
                }
            )

    def test_cli_verify_and_plan_are_read_only(self):
        index_path = self.temp_path / "release-index.json"
        envelope_path = self.temp_path / "release-envelope.json"
        index_path.write_bytes(canonical_json(self.release_payload()))
        signed = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "sign",
                str(index_path),
                "--private-key",
                str(self.private_key),
                "--key-id",
                "updates-test-2026",
                "--output",
                str(envelope_path),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(signed.returncode, 0, signed.stderr)
        self.assertTrue(envelope_path.exists())

        state_path = self.temp_path / "state.json"
        state_path.write_bytes(
            canonical_json(
                {
                    "channel": "stable",
                    "app_version": "0.1.0",
                    "runtime_manifest_version": "2026.08.0",
                    "catalog_version": "2026.08.0",
                    "db_schema_version": 2,
                    "pre_migration_snapshot_schema": 2,
                    "previous_runtime_available": True,
                }
            )
        )
        original_state = state_path.read_bytes()
        verified = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "verify",
                str(DEVELOPMENT_ENVELOPE),
                "--public-key",
                str(DEVELOPMENT_PUBLIC_KEY),
                "--key-id",
                "dev-updates-2026",
                "--client-version",
                "0.1.0",
                "--development",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)
        planned = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "plan",
                str(DEVELOPMENT_ENVELOPE),
                "--public-key",
                str(DEVELOPMENT_PUBLIC_KEY),
                "--key-id",
                "dev-updates-2026",
                "--state",
                str(state_path),
                "--development",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(planned.returncode, 0, planned.stderr)
        self.assertEqual(json.loads(planned.stdout)["action"], "download")
        self.assertEqual(state_path.read_bytes(), original_state)


if __name__ == "__main__":
    unittest.main()
