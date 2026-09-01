from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "windows_first_chat_smoke.ps1"
WORKFLOW = ROOT / ".github" / "workflows" / "windows-first-chat-smoke.yml"
RELEASE_README = ROOT / "desktop-private-beta-release" / "README.md"
VALIDATION_REQUEST = (
    ROOT / "desktop-private-beta-release" / "first-chat-validation-request.json"
)


class WindowsFirstChatSmokeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = SCRIPT.read_text(encoding="utf-8")
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")
        cls.release_readme = RELEASE_README.read_text(encoding="utf-8")
        cls.validation_request = json.loads(
            VALIDATION_REQUEST.read_text(encoding="utf-8")
        )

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
            "$expectedOllamaVersion",
            "runtimePayload.components.ollama.version",
            "ollamaArtifact.version",
            "signed runtime Ollama version does not match the verified milestone",
            "Get-FileHash",
            'Get-Command python -CommandType Application',
            'Select-Object -First 1',
            'publisher Python executable could not be resolved',
            "JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT = \"0\"",
        ):
            self.assertIn(marker, self.script)
        # A development-only envelope is not an acceptable test input.  The
        # verifier is deliberately called without its opt-in flag.
        self.assertNotIn('"--development"', self.script)
        self.assertNotIn('"--development"', self.workflow)
        self.assertNotIn(
            "$runtimeVersion -cne [string]$releasePlan.verified_milestones.ollama.runtime_version",
            self.script,
        )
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
            "USERPROFILE",
            "SystemRoot",
            "$temporaryRoot",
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
        self.assertNotRegex(self.script, r"New-Item[^\r\n]*-LiteralPath")
        self.assertIn("[IO.Directory]::CreateDirectory($workingPath)", self.script)
        self.assertIn("[IO.Directory]::CreateDirectory($directory)", self.script)

    def test_workflow_selects_runner_and_environment_per_event(self) -> None:
        self.assertRegex(self.workflow, r"(?m)^on:\s*$")
        self.assertRegex(self.workflow, r"(?m)^  push:\s*$")
        self.assertRegex(self.workflow, r"(?m)^    branches:\s*$")
        self.assertIn("- codex/desktop-client-boundary", self.workflow)
        self.assertRegex(self.workflow, r"(?m)^    paths:\s*$")
        push_start = self.workflow.index("\n  push:\n")
        dispatch_start = self.workflow.index("\n  workflow_dispatch:\n", push_start)
        push_trigger = self.workflow[push_start:dispatch_start]
        paths_start = push_trigger.index("\n    paths:\n")
        self.assertEqual(
            re.findall(r"(?m)^      - (.+)$", push_trigger[paths_start:]),
            ["desktop-private-beta-release/first-chat-validation-request.json"],
        )
        self.assertRegex(self.workflow, r"(?m)^  workflow_dispatch:\s*$")
        self.assertIn(
            "runs-on: ${{ github.event_name == 'push' && 'windows-2025' || fromJSON('[\"self-hosted\", \"windows\", \"x64\", \"nvidia\"]') }}",
            self.workflow,
        )
        self.assertIn(
            "name: ${{ github.event_name == 'push' && 'desktop-private-beta-release' || 'desktop-private-beta' }}",
            self.workflow,
        )
        self.assertIn("self-hosted", self.workflow)
        self.assertIn("windows-2025", self.workflow)
        self.assertNotIn("windows-2022", self.workflow)
        self.assertIn("desktop-private-beta-release", self.workflow)
        self.assertIn("desktop-private-beta", self.workflow)
        self.assertIn("shell: pwsh", self.workflow)
        self.assertIn("timeout-minutes: 120", self.workflow)
        self.assertIn("if: always()", self.workflow)
        self.assertNotRegex(self.workflow, r"(?m)^\s+(pull_request|schedule):")
        self.assertNotIn("ubuntu-latest", self.workflow)
        self.assertIn("secrets.JINX_RUNTIME_MANIFEST_PUBLIC_KEY", self.workflow)
        self.assertIn("secrets.JINX_MODEL_CATALOG_PUBLIC_KEY", self.workflow)
        self.assertIn("actions: read", self.workflow)
        self.assertNotRegex(self.workflow, r"New-Item[^\r\n]*-LiteralPath")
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
        self.assertIn(
            "${{ runner.temp }}/jinx-first-chat-*/work/first-chat-evidence.json",
            self.workflow,
        )
        self.assertIn(
            "${{ runner.temp }}/jinx-first-chat-*/work/logs/*.log",
            self.workflow,
        )
        self.assertNotIn("${{ runner.temp }}/jinx-first-chat-*/work/**", self.workflow)
        self.assertIn("Remove push-only candidate and trust material", self.workflow)

    def test_push_request_strictly_binds_candidate_and_versions(self) -> None:
        for marker in (
            "id: resolve_inputs",
            '$event -eq "push"',
            'first-chat-validation-request.json',
            '$env:GITHUB_REF -cne "refs/heads/codex/desktop-client-boundary"',
            'push event does not match the checked-in first-chat validation request',
            '"candidate_artifact"',
            '"candidate_run_id"',
            '"runtime_manifest_public_key_path"',
            '"catalog_public_key_path"',
            'candidate_artifact -cne $expectedArtifact',
            'candidate_run_id -notmatch "^[1-9][0-9]*$"',
            'hosted_runner -cne "windows-2025"',
            'validation_revision -notmatch "^[1-9][0-9]*$"',
            'candidate_artifact }}',
            'run-id: ${{ steps.resolve_inputs.outputs.candidate_run_id }}',
            'github-token: ${{ github.token }}',
            '$pushInputKeys = @(',
            'PUSH_RUNTIME_MANIFEST_PUBLIC_KEY',
            'PUSH_MODEL_CATALOG_PUBLIC_KEY',
            '$trustRoot = Join-Path $candidateRoot "trust"',
            '[IO.File]::WriteAllText($runtimePublicKeyPath, $env:PUSH_RUNTIME_MANIFEST_PUBLIC_KEY)',
            '[IO.File]::WriteAllText($catalogPublicKeyPath, $env:PUSH_MODEL_CATALOG_PUBLIC_KEY)',
            'missing the production public-key secrets',
            "Verify branch candidate versions before first-chat smoke",
            "candidate signed metadata does not match the checked-in validation request versions",
            "-ClientVersion $env:FIRST_CHAT_APP_VERSION",
            "-ApiVersion $env:FIRST_CHAT_API_VERSION",
            '$source = "checked-in validation request"',
            '$source = "workflow_dispatch inputs"',
            "$env:GITHUB_OUTPUT",
            "$env:GITHUB_ENV",
        ):
            self.assertIn(marker, self.workflow)
        self.assertNotIn(
            '"runtime_manifest_public_key_path", "catalog_public_key_path"',
            self.workflow[self.workflow.index('if ($event -eq "push")'):self.workflow.index('} elseif ($event -eq "workflow_dispatch")')],
        )
        resolver_start = self.workflow.index("id: resolve_inputs")
        for match in re.finditer(r"\$\{\{\s*inputs\.[A-Za-z0-9_]+\s*\}\}", self.workflow):
            self.assertGreater(match.start(), resolver_start)
            self.assertLess(match.start(), self.workflow.index("\n        run:", resolver_start))
        self.assertIn(
            "The checked-in push request is strict:",
            self.release_readme,
        )
        self.assertIn("first-chat-validation-request.json", self.release_readme)

    def test_checked_in_request_targets_verified_candidate(self) -> None:
        self.assertEqual(
            self.validation_request,
            {
                "schema": "jinx.windows-first-chat-validation-request",
                "schema_version": 1,
                "event": "push",
                "branch": "codex/desktop-client-boundary",
                "workflow": ".github/workflows/windows-first-chat-smoke.yml",
                "inputs": {
                    "candidate_run_id": "33487269835",
                    "candidate_artifact": "jinx-desktop-private-beta-release-candidate-0.1.0-33487269835",
                    "hosted_runner": "windows-2025",
                    "validation_revision": "6",
                    "app_version": "0.1.0",
                    "api_version": "0.1.0",
                    "runtime_version": "2026.08.0",
                    "catalog_version": "2026.08.0",
                },
            },
        )


if __name__ == "__main__":
    unittest.main()
