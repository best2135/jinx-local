import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from scripts.desktop_release import (
    DesktopReleaseError,
    find_nsis_installer,
    inspect_desktop_bundle_config,
    inspect_installer,
    stage_installer,
    validate_webview2_manifest_binding,
    verify_release_inputs,
)

ROOT = Path(__file__).resolve().parents[2]
DESKTOP_RELEASE_SCRIPT = ROOT / "scripts" / "desktop_release.py"
SMOKE_SCRIPT = ROOT / "scripts" / "desktop_smoke.ps1"
SIGN_SCRIPT = ROOT / "scripts" / "desktop_sign.ps1"
RUNTIME_ENVELOPE = ROOT / "runtime-manifests" / "development" / "envelope.json"
RUNTIME_PUBLIC_KEY = ROOT / "runtime-manifests" / "development" / "public-key.pub"
CATALOG_ENVELOPE = ROOT / "model-catalog" / "development" / "envelope.json"
CATALOG_PUBLIC_KEY = ROOT / "model-catalog" / "development" / "public-key.pub"
COMPLIANCE_REPORT = ROOT / "compliance" / "development" / "output" / "report.json"


class DesktopReleaseHelperTests(unittest.TestCase):
    def test_development_inputs_verify_and_cli_output_is_deterministic(self):
        kwargs = {
            "runtime_manifest": RUNTIME_ENVELOPE,
            "runtime_public_key": RUNTIME_PUBLIC_KEY,
            "runtime_key_id": "dev-example-2026",
            "catalog_envelope": CATALOG_ENVELOPE,
            "catalog_public_key": CATALOG_PUBLIC_KEY,
            "catalog_key_id": "dev-catalog-2026",
            "compliance_report": COMPLIANCE_REPORT,
            "compliance_bundle": COMPLIANCE_REPORT.parent,
            "expected_compliance": "blocked",
            "allow_development": True,
            "expected_app_version": "0.1.0",
            "tauri_config": ROOT / "src-tauri" / "tauri.conf.json",
        }
        first = verify_release_inputs(**kwargs)
        second = verify_release_inputs(**kwargs)
        self.assertEqual(asdict(first), asdict(second))
        self.assertEqual(first.compliance_outcome, "blocked")
        self.assertEqual(first.runtime_manifest_key_id, "dev-example-2026")
        self.assertEqual(first.catalog_key_id, "dev-catalog-2026")

        command = [
            sys.executable,
            str(DESKTOP_RELEASE_SCRIPT),
            "verify-inputs",
            "--runtime-manifest",
            str(RUNTIME_ENVELOPE),
            "--runtime-public-key",
            str(RUNTIME_PUBLIC_KEY),
            "--runtime-key-id",
            "dev-example-2026",
            "--catalog-envelope",
            str(CATALOG_ENVELOPE),
            "--catalog-public-key",
            str(CATALOG_PUBLIC_KEY),
            "--catalog-key-id",
            "dev-catalog-2026",
            "--compliance-report",
            str(COMPLIANCE_REPORT),
            "--compliance-dir",
            str(COMPLIANCE_REPORT.parent),
            "--expect-compliance",
            "blocked",
            "--app-version",
            "0.1.0",
            "--development",
            "--tauri-config",
            str(ROOT / "src-tauri" / "tauri.conf.json"),
        ]
        first_run = subprocess.run(command, check=True, capture_output=True, text=True)
        second_run = subprocess.run(command, check=True, capture_output=True, text=True)
        self.assertEqual(first_run.stdout, second_run.stdout)
        self.assertEqual(json.loads(first_run.stdout)["catalog_id"], "jinx-model-catalog-development")

    def test_tampered_envelope_and_wrong_outcome_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-release-test-") as directory:
            root = Path(directory)
            tampered = root / "tampered.json"
            envelope = json.loads(RUNTIME_ENVELOPE.read_text(encoding="utf-8"))
            envelope["payload"]["release"]["channel"] = "stable"
            tampered.write_text(json.dumps(envelope), encoding="utf-8")
            with self.assertRaisesRegex(DesktopReleaseError, "runtime manifest verification failed"):
                verify_release_inputs(
                    runtime_manifest=tampered,
                    runtime_public_key=RUNTIME_PUBLIC_KEY,
                    runtime_key_id="dev-example-2026",
                    catalog_envelope=CATALOG_ENVELOPE,
                    catalog_public_key=CATALOG_PUBLIC_KEY,
                    catalog_key_id="dev-catalog-2026",
                    compliance_report=COMPLIANCE_REPORT,
                    expected_compliance="blocked",
                    allow_development=True,
                    tauri_config=ROOT / "src-tauri" / "tauri.conf.json",
                )
        with self.assertRaisesRegex(DesktopReleaseError, "compliance outcome"):
            verify_release_inputs(
                runtime_manifest=RUNTIME_ENVELOPE,
                runtime_public_key=RUNTIME_PUBLIC_KEY,
                runtime_key_id="dev-example-2026",
                catalog_envelope=CATALOG_ENVELOPE,
                catalog_public_key=CATALOG_PUBLIC_KEY,
                catalog_key_id="dev-catalog-2026",
                compliance_report=COMPLIANCE_REPORT,
                expected_compliance="pass",
                allow_development=True,
                tauri_config=ROOT / "src-tauri" / "tauri.conf.json",
            )

    def test_webview2_manifest_strategy_is_bound_to_tauri_install_mode(self):
        config = inspect_desktop_bundle_config(
            ROOT / "src-tauri" / "tauri.conf.json",
            expected_version="0.1.0",
            package_json=ROOT / "package.json",
            lockfile=ROOT / "package-lock.json",
        )
        envelope = json.loads(RUNTIME_ENVELOPE.read_text(encoding="utf-8"))
        payload = envelope["payload"]
        binding = validate_webview2_manifest_binding(
            payload,
            tauri_install_mode=config.webview_install_mode,
            tauri_runtime_bundled=config.webview_runtime_bundled,
        )
        self.assertEqual(binding.manifest_strategy, "microsoft-evergreen-bootstrapper")
        self.assertFalse(binding.runtime_bytes_bundled)

        payload["components"]["webview2"]["strategy"] = "microsoft-fixed-runtime"
        with self.assertRaisesRegex(DesktopReleaseError, "WebView2 strategy mismatch"):
            validate_webview2_manifest_binding(
                payload,
                tauri_install_mode=config.webview_install_mode,
                tauri_runtime_bundled=config.webview_runtime_bundled,
            )

    def test_webview2_embedded_tauri_modes_fail_closed_until_manifest_supports_them(self):
        config = json.loads((ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
        config["bundle"]["windows"]["webviewInstallMode"] = {
            "type": "embedBootstrapper",
            "silent": True,
        }
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-webview-config-test-") as directory:
            config_path = Path(directory) / "tauri.conf.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(DesktopReleaseError, "WebView2 install mode"):
                inspect_desktop_bundle_config(config_path, expected_version="0.1.0")
            with self.assertRaisesRegex(DesktopReleaseError, "WebView2 install mode"):
                verify_release_inputs(
                    runtime_manifest=RUNTIME_ENVELOPE,
                    runtime_public_key=RUNTIME_PUBLIC_KEY,
                    runtime_key_id="dev-example-2026",
                    catalog_envelope=CATALOG_ENVELOPE,
                    catalog_public_key=CATALOG_PUBLIC_KEY,
                    catalog_key_id="dev-catalog-2026",
                    compliance_report=COMPLIANCE_REPORT,
                    expected_compliance="blocked",
                    allow_development=True,
                    expected_app_version="0.1.0",
                    tauri_config=config_path,
                )

    def test_tauri_sign_only_overlay_preserves_the_webview_binding(self):
        sign_overlay = {
            "bundle": {
                "windows": {
                    "signCommand": {
                        "cmd": "pwsh",
                        "args": ["scripts/desktop_sign.ps1", "%1"],
                    }
                }
            }
        }
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-sign-overlay-test-") as directory:
            overlay_path = Path(directory) / "signing.json"
            overlay_path.write_text(json.dumps(sign_overlay), encoding="utf-8")
            config = inspect_desktop_bundle_config(
                ROOT / "src-tauri" / "tauri.conf.json",
                expected_version="0.1.0",
                config_overlays=(overlay_path,),
            )
        self.assertEqual(config.webview_install_mode, "downloadBootstrapper")
        self.assertTrue(config.webview_install_silent)
        self.assertFalse(config.webview_runtime_bundled)

    def test_tauri_config_environment_overlay_uses_recursive_cli_merge(self):
        overlay = {
            "bundle": {
                "windows": {
                    "signCommand": {
                        "cmd": "pwsh",
                        "args": ["scripts/desktop_sign.ps1", "%1"],
                    }
                }
            }
        }
        with patch.dict(os.environ, {"TAURI_CONFIG": json.dumps(overlay)}):
            config = inspect_desktop_bundle_config(
                ROOT / "src-tauri" / "tauri.conf.json",
                expected_version="0.1.0",
            )
        self.assertEqual(config.webview_install_mode, "downloadBootstrapper")
        self.assertTrue(config.webview_install_silent)

    def test_tauri_cli_overlay_cannot_change_webview_mode_or_silence(self):
        malicious_overlays = (
            {"bundle": {"windows": {"webviewInstallMode": {"type": "embedBootstrapper", "silent": True}}}},
            {"bundle": {"windows": {"webviewInstallMode": {"type": "downloadBootstrapper", "silent": False}}}},
        )
        for overlay in malicious_overlays:
            with self.subTest(overlay=overlay):
                with self.assertRaisesRegex(DesktopReleaseError, "WebView2"):
                    inspect_desktop_bundle_config(
                        ROOT / "src-tauri" / "tauri.conf.json",
                        expected_version="0.1.0",
                        config_overlays=(overlay,),
                    )

    def test_windows_platform_config_is_merged_before_cli_overlay(self):
        base = json.loads((ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
        platform = {
            "bundle": {
                "windows": {
                    "webviewInstallMode": {"type": "downloadBootstrapper", "silent": True},
                    "nsis": {"installMode": "currentUser"},
                }
            }
        }
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-platform-config-test-") as directory:
            root = Path(directory)
            base_path = root / "tauri.conf.json"
            base_path.write_text(json.dumps(base), encoding="utf-8")
            (root / "tauri.windows.conf.json").write_text(json.dumps(platform), encoding="utf-8")
            config = inspect_desktop_bundle_config(base_path, expected_version="0.1.0")
        self.assertEqual(config.webview_install_mode, "downloadBootstrapper")
        self.assertEqual(config.install_mode, "currentUser")

    def test_manifest_webview_artifact_contradiction_fails_closed(self):
        payload = json.loads(RUNTIME_ENVELOPE.read_text(encoding="utf-8"))["payload"]
        payload["components"]["webview2"]["artifact_ids"] = ["webview2-bootstrapper"]
        with self.assertRaisesRegex(DesktopReleaseError, "must not stage proprietary"):
            validate_webview2_manifest_binding(
                payload,
                tauri_install_mode="downloadBootstrapper",
                tauri_runtime_bundled=False,
            )

        payload["components"]["webview2"]["artifact_ids"] = []
        payload["artifacts"].append({"component": "webview2", "id": "webview2-bootstrapper"})
        with self.assertRaisesRegex(DesktopReleaseError, "staged WebView2 artifact"):
            validate_webview2_manifest_binding(
                payload,
                tauri_install_mode="downloadBootstrapper",
                tauri_runtime_bundled=False,
            )

    def test_compliance_report_must_bind_to_the_verified_manifest(self):
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-release-report-test-") as directory:
            report_path = Path(directory) / "report.json"
            report = json.loads(COMPLIANCE_REPORT.read_text(encoding="utf-8"))
            report["runtime_manifest"]["envelope_sha256"] = "0" * 64
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(DesktopReleaseError, "does not match the verified envelope"):
                verify_release_inputs(
                    runtime_manifest=RUNTIME_ENVELOPE,
                    runtime_public_key=RUNTIME_PUBLIC_KEY,
                    runtime_key_id="dev-example-2026",
                    catalog_envelope=CATALOG_ENVELOPE,
                    catalog_public_key=CATALOG_PUBLIC_KEY,
                    catalog_key_id="dev-catalog-2026",
                    compliance_report=report_path,
                    expected_compliance="blocked",
                    allow_development=True,
                    tauri_config=ROOT / "src-tauri" / "tauri.conf.json",
                )

    def test_runtime_envelope_is_not_eol_normalized_by_git(self):
        result = subprocess.run(
            ["git", "check-attr", "text", "--", "runtime-manifests/development/envelope.json"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "runtime-manifests/development/envelope.json: text: unset")

    def test_blocked_compliance_report_cannot_claim_zero_blockers(self):
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-release-report-test-") as directory:
            report_path = Path(directory) / "report.json"
            report = json.loads(COMPLIANCE_REPORT.read_text(encoding="utf-8"))
            report["blockers"] = []
            report["blocker_count"] = 0
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(DesktopReleaseError, "at least one blocker"):
                verify_release_inputs(
                    runtime_manifest=RUNTIME_ENVELOPE,
                    runtime_public_key=RUNTIME_PUBLIC_KEY,
                    runtime_key_id="dev-example-2026",
                    catalog_envelope=CATALOG_ENVELOPE,
                    catalog_public_key=CATALOG_PUBLIC_KEY,
                    catalog_key_id="dev-catalog-2026",
                    compliance_report=report_path,
                    expected_compliance="blocked",
                    allow_development=True,
                )

    def test_nsis_installer_metadata_and_forbidden_payload_gate(self):
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-package-test-") as directory:
            root = Path(directory)
            nsis = root / "nsis"
            nsis.mkdir()
            installer = nsis / "Jinx_0.1.0_x64-setup.exe"
            installer.write_bytes(b"synthetic installer")
            found = find_nsis_installer(root, expected_version="0.1.0")
            self.assertEqual(found, installer)
            inspection = inspect_installer(installer, expected_version="0.1.0", package_root=root)
            self.assertEqual(inspection.size_bytes, len(b"synthetic installer"))
            self.assertEqual(inspection.forbidden_paths, ())

            model = root / "models" / "starter.safetensors"
            model.parent.mkdir()
            model.write_bytes(b"not a real model")
            with self.assertRaisesRegex(DesktopReleaseError, "forbidden model"):
                inspect_installer(installer, expected_version="0.1.0", package_root=root)

    def test_installer_name_and_version_are_strict(self):
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-package-test-") as directory:
            root = Path(directory)
            wrong = root / "Jinx-setup.exe"
            wrong.write_bytes(b"synthetic installer")
            with self.assertRaisesRegex(DesktopReleaseError, "filename"):
                inspect_installer(wrong, expected_version="0.1.0")

            bundle = root / "bundle"
            bundle.mkdir()
            with self.assertRaisesRegex(DesktopReleaseError, "was not found"):
                find_nsis_installer(bundle, expected_version="0.1.0")

    def test_stage_installer_uses_the_inventory_declared_relative_path(self):
        with tempfile.TemporaryDirectory(prefix="jinx-desktop-stage-test-") as directory:
            root = Path(directory)
            source = root / "Jinx_0.1.0_x64-setup.exe"
            source.write_bytes(b"final signed candidate")
            artifact_root = root / "artifacts"
            staged = stage_installer(source, ROOT / "compliance/development/inventory.json", artifact_root)
            destination = artifact_root / "Jinx-Setup.exe"
            self.assertEqual(staged.destination, "Jinx-Setup.exe")
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertEqual(staged.sha256, hashlib.sha256(source.read_bytes()).hexdigest())

    def test_smoke_script_contains_target_only_and_secret_safety_gates(self):
        source = SMOKE_SCRIPT.read_text(encoding="utf-8")
        for required in (
            '"metadata"',
            '"process"',
            '"handshake"',
            '"redaction"',
            '"sign"',
            "$ApplicationPath",
            "currentUser",
            "downloadBootstrapper",
            "Get-AuthenticodeSignature",
            "signtool.exe",
            "Invoke-RestMethod",
            "Stop-Process",
            "WINDOWS_CODESIGN_CERTIFICATE_PASSWORD",
            "[redacted]",
        ):
            self.assertIn(required, source)

    def test_release_signing_uses_tauri_hook_and_verifies_clean_install(self):
        release = (ROOT / ".github" / "workflows" / "desktop-release.yml").read_text(encoding="utf-8")
        sign_script = SIGN_SCRIPT.read_text(encoding="utf-8")
        smoke = SMOKE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("scripts/desktop_sign.ps1", release)
        self.assertIn("signCommand =", release)
        self.assertIn("--config $signConfigPath", release)
        self.assertIn("-Mode install", release)
        self.assertIn("-RequireTimestamp", release)
        self.assertIn("TimeStamperCertificate", sign_script)
        self.assertIn("/tr", sign_script)
        self.assertIn("/td", sign_script)
        self.assertIn('"install"', smoke)
        self.assertIn("Start-Process -FilePath $installer.FullName", smoke)

        build_index = release.index("--config $signConfigPath")
        standalone_sign_index = release.index("-Mode sign", build_index)
        install_verify_index = release.index("-Mode install", standalone_sign_index)
        upload_index = release.index("name: jinx-desktop-signed-candidate-")
        self.assertLess(build_index, standalone_sign_index)
        self.assertLess(standalone_sign_index, install_verify_index)
        self.assertLess(install_verify_index, upload_index)

    def test_signed_release_uploads_only_after_all_verification(self):
        release = (ROOT / ".github" / "workflows" / "desktop-release.yml").read_text(encoding="utf-8")
        signed_upload = release.index("name: jinx-desktop-signed-candidate-")
        runtime_upload = release.index("name: jinx-desktop-runtime-staging-")
        signed_block = release[signed_upload - 180 : signed_upload + 700]
        runtime_block = release[runtime_upload - 180 : runtime_upload + 500]
        self.assertIn("if: success()", signed_block)
        self.assertIn("if: success()", runtime_block)
        self.assertNotIn("if: always()", signed_block)
        self.assertNotIn("if: always()", runtime_block)

    def test_workflows_are_sha_pinned_and_release_is_manual_protected(self):
        verification = (ROOT / ".github" / "workflows" / "desktop-verification.yml").read_text(encoding="utf-8")
        release = (ROOT / ".github" / "workflows" / "desktop-release.yml").read_text(encoding="utf-8")
        cargo_manifest = (ROOT / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
        rust_version = re.search(r'(?m)^rust-version\s*=\s*"([^"]+)"$', cargo_manifest)
        self.assertIsNotNone(rust_version)
        self.assertEqual(rust_version.group(1), "1.98.0")
        for workflow in (verification, release):
            self.assertIn("runs-on: windows-2022", workflow)
            self.assertIn("actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683", workflow)
            self.assertIn("actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020", workflow)
            self.assertIn("actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065", workflow)
            self.assertIn("dtolnay/rust-toolchain@6c977a6ca4077a0ceb28ffbe03f59d46e9ac8772", workflow)
            workflow_rust_version = re.search(r'(?m)^\s+toolchain:\s*"([^"]+)"$', workflow)
            self.assertIsNotNone(workflow_rust_version)
            self.assertEqual(workflow_rust_version.group(1), rust_version.group(1))
            self.assertIn("actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02", workflow)
            self.assertIn("cargo fmt --manifest-path src-tauri/Cargo.toml --all -- --check", workflow)
            self.assertNotIn("cargo fmt --all -- --check", workflow)
            for action in re.findall(r"uses:\s*([^\s#]+)", workflow):
                self.assertRegex(action, r"@[0-9a-f]{40}$", action)
        self.assertIn("workflow_dispatch:", release)
        self.assertIn("name: desktop-release", release)
        self.assertIn("WINDOWS_CODESIGN_CERTIFICATE_BASE64", release)
        self.assertNotIn("softprops/action-gh-release", release)
        self.assertIn("--runtime-manifest runtime-manifests/development/envelope.json", verification)
        self.assertIn('--runtime-manifest "${{ inputs.runtime_manifest }}"', release)

    def test_unsigned_verification_runs_on_desktop_branch_without_process_smoke(self):
        verification = (ROOT / ".github" / "workflows" / "desktop-verification.yml").read_text(encoding="utf-8")
        self.assertIn("branches: [master, codex/desktop-client-boundary]", verification)
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.process_smoke == true", verification)
        self.assertIn("name: jinx-desktop-unsigned-${{ github.run_id }}", verification)
        self.assertIn("src-tauri/target/release/bundle/nsis", verification)


if __name__ == "__main__":
    unittest.main()
