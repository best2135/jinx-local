from __future__ import annotations

import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "desktop-private-beta.yml"


class DesktopPrivateBetaWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = WORKFLOW.read_text(encoding="utf-8")

    def test_workflow_is_manual_windows_environment_only(self) -> None:
        self.assertRegex(self.source, r"(?m)^on:\s*$")
        self.assertRegex(self.source, r"(?m)^  workflow_dispatch:\s*$")
        self.assertNotRegex(self.source, r"(?m)^  (pull_request|push|schedule):")
        self.assertIn("runs-on: windows-2022", self.source)
        self.assertIn("name: desktop-private-beta", self.source)

    def test_production_trust_and_fail_closed_gates_are_present(self) -> None:
        self.assertIn("JINX_DESKTOP_TRUST_MODE: production", self.source)
        self.assertIn("desktop_bootstrap_preflight.py", self.source)
        self.assertIn("runtime_manifest.py verify", self.source)
        self.assertIn("model_catalog.py verify", self.source)
        self.assertIn("release_compliance.py generate", self.source)
        self.assertIn("--expect-compliance pass", self.source)
        self.assertNotIn("--development", self.source)
        self.assertNotIn("runtime-manifests/development", self.source)
        self.assertNotIn("model-catalog/development", self.source)
        self.assertNotRegex(self.source, r"(?i)codesign|authenticode|(?<!un)signed installer")

    def test_audited_runtime_urls_and_hashes_are_protected_and_bound(self) -> None:
        for component in ("BACKEND", "OLLAMA", "COMFYUI"):
            self.assertIn(f"JINX_PRIVATE_BETA_{component}_ARTIFACT_URL", self.source)
            self.assertIn(f"JINX_PRIVATE_BETA_{component}_ARTIFACT_SHA256", self.source)
        self.assertIn("artifact.url -cne", self.source)
        self.assertIn("artifact.sha256 -cne", self.source)
        self.assertIn("Get-FileHash", self.source)
        self.assertIn("--artifact-root $env:JINX_ARTIFACT_ROOT", self.source)
        self.assertNotRegex(self.source, r"(?m)^\s*(Write-Host|echo)\s+.*JINX_PRIVATE_BETA_")
        self.assertNotRegex(self.source, r"(?m)^\s*\"JINX_PRIVATE_BETA_.*\"\s*\|\s*Out-File")

    def test_unsigned_package_policy_handshake_and_evidence_upload_exist(self) -> None:
        self.assertIn("Build the unsigned current-user NSIS installer", self.source)
        self.assertIn("-Mode package", self.source)
        self.assertIn("no model weights, NVIDIA driver, or full CUDA toolkit", self.source)
        self.assertIn("Start the local API and verify the authenticated handshake", self.source)
        self.assertIn("backend_bundle.py verify", self.source)
        self.assertIn('$backendRoot "python\\python.exe"', self.source)
        self.assertIn('-FilePath $backendPython', self.source)
        self.assertNotIn('${{ github.workspace }}/${{ inputs.artifact_root }}', self.source)
        self.assertIn('"X-Internal-Secret"', Path(__file__).resolve().parents[2].joinpath("scripts/desktop_smoke.ps1").read_text(encoding="utf-8"))
        self.assertIn("Upload unsigned private-beta installer and evidence", self.source)
        self.assertIn("actions/upload-artifact@", self.source)
        self.assertIn("target/release/bundle/nsis", self.source)


if __name__ == "__main__":
    unittest.main()
