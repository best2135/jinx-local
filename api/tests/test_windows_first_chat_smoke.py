from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "windows_first_chat_smoke.ps1"
WORKFLOW = ROOT / ".github" / "workflows" / "windows-first-chat-smoke.yml"


class WindowsFirstChatSmokeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = SCRIPT.read_text(encoding="utf-8")
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_script_requires_signed_runtime_and_catalog_inputs(self) -> None:
        for parameter in (
            "ReleaseCandidateRoot",
            "RuntimeManifestPublicKeyPath",
            "CatalogPublicKeyPath",
        ):
            self.assertIn(f"${parameter}", self.script)
        for marker in (
            "runtime_manifest.py",
            "model_catalog.py",
            '"--public-key"',
            '"--key-id"',
            '"--target-os", "windows"',
            '"--target-arch", "x86_64"',
            '"--client-version", $ClientVersion',
            '"--api-version", $ApiVersion',
            '"--windows-build"',
            "signed-inputs.json",
            "source-runs.json",
            "release-plan.json",
            "assets",
            "candidateRoot",
            "candidateAssets",
            "candidateEvidence",
            "candidateMetadata",
            "Get-RequiredRecordValue",
            "Assert-RecordSha256",
            "Assert-RecordRunId",
            "Assert-PlanTarget",
            "signedInputs.runtime.manifest_id",
            "signedInputs.catalog.catalog_id",
            "runtimePayload.release.app_version",
            "runtimePayload.target.min_windows_build",
            "planMinimumBuild",
            "windowsBuild",
            "22000",
            "sourceRuns.backend",
            "sourceRuns.ollama",
            "verified_milestones",
            "Get-FileHash",
            'Get-Command python -CommandType Application',
            "JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT = \"0\"",
        ):
            self.assertIn(marker, self.script)
        # A development-only envelope is not an acceptable test input.  The
        # verifier is deliberately called without its opt-in flag.
        self.assertNotIn('"--development"', self.script)
        self.assertNotIn('"--development"', self.workflow)
        for legacy_parameter in (
            "BackendBundlePath",
            "BackendBundleSha256",
            "OllamaArchivePath",
            "OllamaArchiveSha256",
            "RuntimeManifestPath",
            "RuntimeManifestSha256",
            "RuntimeManifestKeyId",
            "CatalogPath",
            "CatalogSha256",
            "CatalogKeyId",
        ):
            self.assertNotIn(f"${legacy_parameter}", self.script)

    def test_script_binds_the_exact_signed_ollama_identity(self) -> None:
        for marker in (
            '"qwen3.5:9b"',
            "provider_identity",
            "manifest_sha256",
            "entry.source.revision",
            "layers",
            "size_bytes",
            "Assert-ManifestArtifactInput",
            "$backslash = [string][char]92",
            "IndexOf([char]0)",
            "signed provider identity",
            '"ollama"',
            '"downloadable"',
            '"audited"',
        ):
            self.assertIn(marker, self.script)
        self.assertIn('identity.manifest_sha256 -notmatch "^[0-9a-f]{64}$"', self.script)
        self.assertRegex(self.script, r"identity\.size_bytes\s*-le\s*0")
        self.assertIn("storage.download_size_bytes", self.script)

    def test_script_uses_the_user_visible_local_api_and_persists_chat(self) -> None:
        for marker in (
            '"/desktop/model-catalog"',
            '"/desktop/model-catalog/download"',
            '"/desktop/model-catalog/download/status/',
            '"/jobs/{0}/pause?user_id=local"',
            '"/jobs/{0}/resume?user_id=local"',
            '"/models/chat-status?tag=',
            '"/desktop/model-assets?kind=chat"',
            '"/chat/sessions"',
            '"/chat"',
            '"X-Internal-Secret"',
            'internet_enabled = $false',
            'allow_image_generation = $false',
            'image_mode = "chat"',
            '"local:{0}" -f $StarterModelKey',
            'chatResponse.mode -cne "chat"',
            "chat_reply_non_empty = $true",
            '"USER"',
            '"CHATBOT"',
        ):
            self.assertIn(marker, self.script)
        self.assertRegex(
            self.script,
            r"Invoke-ApiJson\s+\$apiBaseUri\s+\"/desktop/model-catalog/download\"\s+\"POST\"\s+@\{\s*key\s*=\s*\$StarterModelKey\s*\}",
        )
        # The seam must exercise the catalog adapter, not bypass it with a
        # direct provider command or a caller-supplied URL/hash.
        self.assertNotRegex(self.script, r"(?i)(^|[\s\"'])ollama\s+pull(?:[\s\"']|$)")
        self.assertNotIn("Invoke-WebRequest", self.script)

    def test_script_proves_durable_pause_restart_resume(self) -> None:
        for marker in (
            "durable-data",
            "models",
            "OLLAMA_MODELS",
            "JINX_DATA_DIR",
            "JINX_LIBRARY_PATH",
            "Assert-EvidencePath",
            "inside the isolated working root",
            "Stop-IsolatedProcess",
            "$script:Evidence.restarted = $true",
            "$script:Evidence.resumed = $true",
            "afterRestart",
            '$afterRestart.status -notin @("paused", "interrupted")',
            '"/jobs/{0}/resume?user_id=local"',
            '"queued"',
            '"done"',
            "bytes_done",
            "bytes_total",
        ):
            self.assertIn(marker, self.script)
        self.assertRegex(self.script, r"\$jobId\s*=\s*\[string\]\$download\.job_id")
        self.assertRegex(self.script, r"\$afterRestart\s*=\s*Get-JobStatus\s+\$apiBaseUri\s+\$jobId")
        self.assertIn("$startInfo.Environment.Clear()", self.script)
        self.assertIn("$Handle.Process.Kill($true)", self.script)
        self.assertNotIn("Start-Process", self.script)

    def test_workflow_is_manual_release_gated_and_self_hosted(self) -> None:
        self.assertRegex(self.workflow, r"(?m)^on:\s*$")
        self.assertRegex(self.workflow, r"(?m)^  workflow_dispatch:\s*$")
        self.assertIn("runs-on: [self-hosted, windows, x64, nvidia]", self.workflow)
        self.assertIn("environment: desktop-private-beta", self.workflow)
        self.assertIn("shell: pwsh", self.workflow)
        self.assertIn("timeout-minutes: 120", self.workflow)
        self.assertIn("if: always()", self.workflow)
        self.assertNotRegex(self.workflow, r"(?m)^\s+(push|pull_request|schedule):")
        self.assertNotIn("windows-2022", self.workflow)
        self.assertNotIn("ubuntu-latest", self.workflow)
        self.assertNotIn("${{ secrets.", self.workflow)
        self.assertEqual(len(re.findall(r"required:\s+true", self.workflow)), 3)
        for parameter in (
            "RELEASE_CANDIDATE_ROOT",
            "RUNTIME_MANIFEST_PUBLIC_KEY_PATH",
            "CATALOG_PUBLIC_KEY_PATH",
        ):
            self.assertIn(parameter, self.workflow)
        self.assertIn("-ReleaseCandidateRoot $env:RELEASE_CANDIDATE_ROOT", self.workflow)
        self.assertIn("signed-inputs.json", self.script)
        self.assertIn("source-runs.json", self.script)
        for legacy_parameter in (
            "BACKEND_BUNDLE_PATH",
            "BACKEND_BUNDLE_SHA256",
            "OLLAMA_ARCHIVE_PATH",
            "OLLAMA_ARCHIVE_SHA256",
            "RUNTIME_MANIFEST_PATH",
            "RUNTIME_MANIFEST_SHA256",
            "RUNTIME_MANIFEST_KEY_ID",
            "CATALOG_PATH",
            "CATALOG_SHA256",
            "CATALOG_KEY_ID",
        ):
            self.assertNotIn(legacy_parameter, self.workflow)
        self.assertIn('-StarterModelKey "qwen3.5:9b"', self.workflow)
        self.assertIn("actions/upload-artifact@", self.workflow)


if __name__ == "__main__":
    unittest.main()
