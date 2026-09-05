from __future__ import annotations

import json
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "backend-bundle.yml"
SMOKE = Path(__file__).resolve().parents[2] / "scripts" / "desktop_smoke.ps1"
LOCK = Path(__file__).resolve().parents[2] / "backend-bundle" / "private-beta" / "lock.json"


class BackendBundleWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = WORKFLOW.read_text(encoding="utf-8")
        cls.smoke_source = SMOKE.read_text(encoding="utf-8")

    def test_yaml_and_trigger_scope(self) -> None:
        self.assertRegex(self.source, r"(?m)^on:\s*$")
        self.assertRegex(self.source, r"(?m)^  workflow_dispatch:\s*$")
        self.assertRegex(self.source, r"(?m)^  push:\s*$")
        for path in (
            ".gitattributes",
            ".github/workflows/backend-bundle.yml",
            "backend-bundle/private-beta/**",
            "scripts/backend_bundle.py",
            "scripts/check_python_requirements.py",
            "scripts/model_catalog.py",
            "scripts/runtime_manifest.py",
            "LICENSE",
            "api/requirements*.txt",
            "api/tests/test_backend_bundle.py",
            "api/tests/test_backend_bundle_workflow.py",
            "api/tests/test_python_requirements.py",
        ):
            self.assertIn(f'      - "{path}"', self.source)
        self.assertNotRegex(self.source, r"(?m)^  (pull_request|schedule):")

    def test_windows_read_only_no_stored_secrets(self) -> None:
        self.assertIn("runs-on: windows-2022", self.source)
        self.assertRegex(self.source, r"(?ms)^permissions:\s*\n\s+contents: read\s*$")
        self.assertNotIn("${{ secrets.", self.source)

    def test_downloads_and_validates_the_complete_locked_graph(self) -> None:
        lock = json.loads(LOCK.read_text(encoding="utf-8"))
        self.assertEqual(len(lock["wheels"]), 25)
        for marker in (
            "private-beta/lock.json",
            "private-beta/resolver.json",
            "private-beta/cpython.json",
            "Get-FileHash",
            "ExpectedSize",
            "ExpectedSha256",
            "Invoke-WebRequest",
            "JINX_BACKEND_BUNDLE_WHEELHOUSE",
            "exactly the locked wheels",
            "${filename}: $field",
        ):
            self.assertIn(marker, self.source)
        self.assertNotIn("pip install", self.source)

    def test_reproducible_source_export_build_verify_and_smoke(self) -> None:
        for marker in (
            "generate-resolver-report",
            "generate-lock",
            "git cat-file -e",
            "git archive --format=zip",
            "lock.api.source_revision",
            "JINX_BACKEND_BUNDLE_BUILDER build",
            "JINX_BACKEND_BUNDLE_BUILDER verify",
            "--license-file $env:JINX_BACKEND_BUNDLE_LICENSE",
            "--builder-file $env:JINX_BACKEND_BUNDLE_BUILDER",
            "JINX_DATA_DIR",
            "Expand-Archive",
            '"-m", "uvicorn", "api.main:app"',
            "-WorkingDirectory $backendRoot",
            "-Mode handshake",
            "desktop_smoke.ps1",
            "actions/upload-artifact@",
            "/output/*.zip",
            "/output/*.zip.metadata/**",
            "evidence/**",
        ):
            self.assertIn(marker, self.source)
        self.assertNotIn("runner.temp }}/jinx-backend-bundle-${{ github.run_id }}/*.zip", self.source)
        self.assertIn("if: success()", self.source)
        self.assertIn("if: failure()", self.source)
        self.assertIn('if (-not $?) { throw "authenticated desktop handshake smoke failed" }', self.source)
        self.assertNotIn(
            'if ($LASTEXITCODE -ne 0) { throw "authenticated desktop handshake smoke failed" }',
            self.source,
        )
        self.assertIn("jinx-backend-bundle-failed-evidence-${{ github.run_id }}", self.source)
        failure_step = self.source.split("Publish failed smoke evidence without a runtime bundle", 1)[1]
        self.assertNotIn("/output/*.zip", failure_step)
        self.assertNotIn("if: always()", self.source)
        self.assertIn('"X-Internal-Secret"', self.smoke_source)

    def test_bundle_excludes_model_and_external_runtime_payloads(self) -> None:
        source = self.source.casefold()
        for marker in ("models", "ollama", "comfyui"):
            self.assertIn(marker, source)
        self.assertNotIn("ollama.exe", self.source)
        self.assertNotIn("comfyui.exe", self.source)

    def test_embedded_python_verifies_catalog_before_publishing(self) -> None:
        smoke = self.source.split("Extract bundle and smoke-test embedded API handshake", 1)[1]
        smoke = smoke.split("Publish smoke-tested backend bundle", 1)[0]
        self.assertIn('& $backendPython -c "from cryptography.hazmat.primitives.asymmetric import ed25519"', smoke)
        self.assertIn('& $backendPython -m scripts.model_catalog verify', smoke)
        self.assertIn('--key-id "dev-catalog-2026" --client-version "0.1.0" --development', smoke)
        self.assertIn('if ($LASTEXITCODE -ne 0) { throw "embedded catalog signature verification failed" }', smoke)
        self.assertLess(smoke.index("scripts.model_catalog verify"), smoke.index("Start-Process"))


if __name__ == "__main__":
    unittest.main()
