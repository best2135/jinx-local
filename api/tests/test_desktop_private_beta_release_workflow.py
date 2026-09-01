from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from scripts.model_catalog import validate_catalog

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-private-beta-release.yml"
PLAN = ROOT / "desktop-private-beta-release" / "release-plan.json"
CATALOG = ROOT / "desktop-private-beta-release" / "catalog.json"
VALIDATION_REQUEST = ROOT / "desktop-private-beta-release" / "validation-request.json"
FIRST_CHAT_WORKFLOW = ROOT / ".github" / "workflows" / "windows-first-chat-smoke.yml"
FIRST_CHAT_SCRIPT = ROOT / "scripts" / "windows_first_chat_smoke.ps1"


class DesktopPrivateBetaReleaseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = WORKFLOW.read_text(encoding="utf-8")
        cls.plan = json.loads(PLAN.read_text(encoding="utf-8"))
        cls.catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
        cls.validation_request = json.loads(VALIDATION_REQUEST.read_text(encoding="utf-8"))
        cls.first_chat_workflow = FIRST_CHAT_WORKFLOW.read_text(encoding="utf-8")
        cls.first_chat_script = FIRST_CHAT_SCRIPT.read_text(encoding="utf-8")

    def test_manual_windows_environment_and_nonpublishing_boundary(self) -> None:
        self.assertRegex(self.source, r"(?m)^on:\s*$")
        self.assertRegex(self.source, r"(?m)^  push:\s*$")
        self.assertRegex(self.source, r"(?m)^    branches:\s*$")
        self.assertIn("- codex/desktop-client-boundary", self.source)
        self.assertRegex(self.source, r"(?m)^    paths:\s*$")
        push_start = self.source.index("\n  push:\n")
        dispatch_start = self.source.index("\n  workflow_dispatch:\n", push_start)
        push_trigger = self.source[push_start:dispatch_start]
        paths_start = push_trigger.index("\n    paths:\n")
        self.assertEqual(
            re.findall(r"(?m)^      - (.+)$", push_trigger[paths_start:]),
            ["desktop-private-beta-release/validation-request.json"],
        )
        self.assertRegex(self.source, r"(?m)^  workflow_dispatch:\s*$")
        self.assertNotRegex(self.source, r"(?m)^  (pull_request|schedule):")
        self.assertIn("runs-on: windows-2022", self.source)
        self.assertIn("name: desktop-private-beta-release", self.source)
        self.assertIn("contents: read", self.source)
        self.assertIn("actions: read", self.source)
        self.assertIn("cancel-in-progress: false", self.source)
        self.assertIn("if: success()", self.source)
        self.assertIn("actions/upload-artifact@", self.source)
        self.assertIn("if-no-files-found: error", self.source)
        self.assertNotIn("softprops/action-gh-release", self.source)
        self.assertNotIn("create-release", self.source)
        self.assertNotIn("gh release", self.source)
        self.assertNotRegex(self.source, r"(?m)^\s*git\s+(push|tag)\b")

    def test_branch_validation_request_is_concrete_and_event_bound(self) -> None:
        self.assertEqual(
            self.validation_request,
            {
                "schema": "jinx.desktop-private-beta-release-validation-request",
                "schema_version": 1,
                "event": "push",
                "branch": "codex/desktop-client-boundary",
                "workflow": ".github/workflows/desktop-private-beta-release.yml",
                "inputs": {
                    "release_tag": "desktop-beta-v0.1.0",
                    "app_version": "0.1.0",
                    "api_version": "0.1.0",
                    "runtime_version": "2026.08.0",
                    "catalog_version": "2026.08.0",
                    "backend_run_id": "33466954264",
                    "ollama_run_id": "33486918418",
                    "installer_run_id": "33466954176",
                },
            },
        )
        for marker in (
            "id: resolve_inputs",
            '$event -eq "push"',
            'validation-request.json',
            '$env:GITHUB_REF -cne "refs/heads/codex/desktop-client-boundary"',
            'push event does not match the checked-in validation request',
            '$source = "checked-in validation request"',
            '$source = "workflow_dispatch inputs"',
            "$env:GITHUB_OUTPUT",
            "$env:GITHUB_ENV",
            'Set-Item -Path "Env:$name" -Value $environmentValue',
        ):
            self.assertIn(marker, self.source)
        resolver_start = self.source.index("id: resolve_inputs")
        for match in re.finditer(r"\$\{\{\s*inputs\.[A-Za-z0-9_]+\s*\}\}", self.source):
            self.assertGreater(match.start(), resolver_start)
            self.assertLess(match.start(), self.source.index("\n        run:", resolver_start))

    def test_assembly_root_uses_step_environment_not_runner_job_context(self) -> None:
        jobs_start = self.source.index("jobs:")
        job_env_start = self.source.index("\n    env:\n", jobs_start)
        job_env_end = self.source.index("\n\n    steps:", job_env_start)
        job_env = self.source[job_env_start:job_env_end]
        self.assertNotRegex(job_env, r"\$\{\{\s*runner\.")
        self.assertNotIn("runner.temp", job_env)
        self.assertIn("$env:RUNNER_TEMP", self.source)
        self.assertIn("$env:GITHUB_RUN_ID", self.source)
        self.assertIn('"JINX_ASSEMBLY_ROOT=$assembly" | Out-File -FilePath $env:GITHUB_ENV', self.source)
        self.assertNotRegex(self.source, r"New-Item[^\r\n]*-LiteralPath")

    def test_dispatch_inputs_and_verified_source_runs_are_explicit(self) -> None:
        inputs = self.plan["dispatch_inputs"]
        for name in (
            "release_tag",
            "app_version",
            "api_version",
            "runtime_version",
            "catalog_version",
            "backend_run_id",
            "ollama_run_id",
            "installer_run_id",
        ):
            self.assertTrue(inputs[name]["required"], name)
        self.assertEqual(self.plan["verified_milestones"]["backend"]["run_id"], "33466954264")
        self.assertEqual(self.plan["verified_milestones"]["ollama"]["run_id"], "33486918418")
        self.assertEqual(
            self.plan["verified_milestones"]["ollama"]["artifact"],
            "jinx-ollama-runtime-33486918418",
        )
        self.assertEqual(self.plan["verified_milestones"]["ollama"]["runtime_version"], "0.33.2")
        self.assertEqual(self.plan["verified_milestones"]["installer_baseline"]["run_id"], "33466954176")
        self.assertIn('default: "33466954264"', self.source)
        self.assertIn('default: "33486918418"', self.source)
        self.assertIn('default: "33466954176"', self.source)
        for expression in (
            "name: jinx-backend-bundle-${{ steps.resolve_inputs.outputs.backend_run_id }}",
            "name: jinx-ollama-runtime-${{ steps.resolve_inputs.outputs.ollama_run_id }}",
            "name: jinx-desktop-unsigned-${{ steps.resolve_inputs.outputs.installer_run_id }}",
            'artifact = "jinx-desktop-unsigned-$($env:JINX_INSTALLER_RUN_ID)"',
            "run-id: ${{ steps.resolve_inputs.outputs.backend_run_id }}",
            "run-id: ${{ steps.resolve_inputs.outputs.ollama_run_id }}",
            "run-id: ${{ steps.resolve_inputs.outputs.installer_run_id }}",
        ):
            self.assertIn(expression, self.source)
        self.assertIn("backend-bundle/private-beta/lock.json", self.source)
        self.assertIn("ollama-runtime/private-beta/lock.json", self.source)

        installer = self.plan["verified_milestones"]["installer_baseline"]
        self.assertEqual(installer["workflow"], ".github/workflows/desktop-verification.yml")
        self.assertEqual(installer["artifact"], "jinx-desktop-unsigned-33466954176")
        installer_source = self.plan["artifact_sources"]["installer_baseline"]
        self.assertEqual(installer_source["workflow"], installer["workflow"])
        self.assertEqual(installer_source["artifact_name"], "jinx-desktop-unsigned-{run_id}")
        self.assertEqual(
            installer["artifact"],
            installer_source["artifact_name"].replace("{run_id}", installer["run_id"]),
        )

    def test_exact_bytes_sidecars_and_asset_allowlist_are_gated(self) -> None:
        for text in (
            "backend_bundle.py verify",
            "ollama_runtime.py stage",
            "Get-FileHash",
            "jinx-backend-$($backendLock.bundle_version)-windows-x86_64.zip",
            "ollama-windows-amd64.zip",
            "Jinx_$($env:JINX_DESKTOP_VERSION)_x64-setup.exe",
            "release candidate asset names differ from the exact allow-list",
            "persistent_asset_base_url",
        ):
            self.assertIn(text, self.source)
        self.assertEqual(self.plan["artifact_sources"]["backend"]["asset_name"], "jinx-backend-{bundle_version}-windows-x86_64.zip")
        self.assertEqual(self.plan["artifact_sources"]["ollama"]["asset_name"], "ollama-windows-amd64.zip")
        self.assertIn("provenance.json", self.plan["artifact_sources"]["backend"]["required_sidecars"])
        self.assertIn("sbom.cyclonedx.json", self.plan["artifact_sources"]["backend"]["required_sidecars"])
        self.assertIn("runtime.json", self.plan["artifact_sources"]["ollama"]["required_sidecars"])
        self.assertIn("audit.json", self.plan["artifact_sources"]["ollama"]["required_sidecars"])

    def test_production_signing_and_trust_pins_are_bound(self) -> None:
        for secret in (
            "JINX_UPDATE_PUBLIC_KEY",
            "JINX_UPDATE_KEY_ID",
            "JINX_RUNTIME_MANIFEST_PRIVATE_KEY",
            "JINX_RUNTIME_MANIFEST_PUBLIC_KEY",
            "JINX_RUNTIME_MANIFEST_KEY_ID",
            "JINX_MODEL_CATALOG_PRIVATE_KEY",
            "JINX_MODEL_CATALOG_PUBLIC_KEY",
            "JINX_MODEL_CATALOG_KEY_ID",
        ):
            self.assertIn(f"{secret}: ${{{{ secrets.{secret} }}}}", self.source)
        for command in (
            "runtime_manifest.py validate",
            "runtime_manifest.py sign",
            "runtime_manifest.py verify",
            "model_catalog.py validate",
            "model_catalog.py sign",
            "model_catalog.py verify",
            "desktop_bootstrap_preflight.py",
            "desktop_release.py preflight",
            "desktop_smoke.ps1",
            "JINX_DESKTOP_TRUST_MODE: production",
        ):
            self.assertIn(command, self.source)
        self.assertNotIn("--development", self.source)
        self.assertNotIn("runtime-manifests/development", self.source)
        self.assertNotIn("model-catalog/development", self.source)
        self.assertNotRegex(self.source, r"(?m)^\s*[^#\r\n]*JINX_[A-Z0-9_]*PRIVATE_KEY[^\r\n]*\|\s*Out-File")
        self.assertIn("Remove-Item -LiteralPath $path -Force", self.source)

    def test_live_ollama_audit_precedes_and_binds_catalog_signing(self) -> None:
        audit_step = self.source.index("name: Audit the exact Ollama runtime and live beta starter model")
        signing_step = self.source.index("name: Generate and sign production beta runtime and catalog envelopes")
        self.assertLess(audit_step, signing_step)
        source_cleanup = self.source.index("Remove-Item -LiteralPath $ollamaRoot -Recurse -Force")
        audit_cleanup = self.source.index("foreach ($directory in @($modelRoot, $runtimeRoot, $temporaryRoot, $logRoot))")
        self.assertLess(source_cleanup, audit_step)
        self.assertLess(audit_cleanup, signing_step)
        for marker in (
            "Start-IsolatedOllamaProcess",
            "Write-IsolatedOllamaFailureExcerpt",
            "Get-Content -LiteralPath $path -Tail 80",
            'Write-Host ("ollama-log: {0}" -f $safeLine)',
            "Move-Item -LiteralPath $sourcePath -Destination $destinationPath",
            "Remove-Item -LiteralPath $ollamaRoot -Recurse -Force",
            "$minimumFreeBytes = [int64]$spaceEntries[0].provider_identity.size_bytes + 2GB",
            "insufficient free disk for the exact starter model and bounded audit overhead",
            "OLLAMA_MODELS = $modelRoot",
            "model store must start empty",
            "runtime directory must start empty",
            "staged Ollama archive must not be a reparse-point",
            "fresh isolated Ollama model storage",
            '@("pull", $starterModel)',
            "scripts/model_catalog.py audit-ollama",
            "--audit-output $auditEvidence",
            "https://registry.ollama.ai",
            "JINX_CATALOG_AUDITED_PATH",
            "JINX_OLLAMA_CATALOG_AUDIT_PATH",
            "JINX_OLLAMA_AUDIT_MODEL",
            "expectedIdentity",
            "expectedLayers",
            "exact checked-in qwen3.5:9b",
            "ollama-catalog-audit.json",
            "catalog-audited.json",
            'ollama_catalog_audit = "evidence/ollama-catalog-audit.json"',
            'audited_catalog = "evidence/catalog-audited.json"',
        ):
            self.assertIn(marker, self.source)
        self.assertNotIn(
            "$catalog = Get-Content -Raw -LiteralPath $env:JINX_CATALOG_SOURCE_PATH",
            self.source,
        )
        self.assertIn(
            "$catalog = Get-Content -Raw -LiteralPath $env:JINX_CATALOG_AUDITED_PATH",
            self.source,
        )
        audit_plan = self.plan["catalog"]["audit"]
        self.assertEqual(audit_plan["runtime_archive"], "ollama-windows-amd64.zip")
        self.assertEqual(audit_plan["registry_url"], "https://registry.ollama.ai")
        self.assertTrue(audit_plan["requires_fresh_isolated_model_store"])
        self.assertTrue(audit_plan["pull_required"])
        self.assertEqual(audit_plan["audit_evidence"], "evidence/ollama-catalog-audit.json")
        self.assertEqual(audit_plan["audited_catalog"], "evidence/catalog-audited.json")

    def test_chat_only_manifest_contract_defers_comfyui(self) -> None:
        manifest = self.plan["runtime_manifest"]
        self.assertEqual(self.plan["channel"], "beta")
        self.assertEqual(manifest["compatibility"]["required_components"], ["backend", "ollama", "webview2"])
        self.assertEqual(manifest["compatibility"]["required_capabilities"], ["chat"])
        self.assertEqual(manifest["components"]["comfyui"]["artifact_ids"], [])
        self.assertEqual(manifest["components"]["webview2"]["artifact_ids"], [])
        self.assertEqual(manifest["compatibility"]["capabilities"]["image"]["status"], "unavailable")
        self.assertEqual(manifest["compatibility"]["capabilities"]["video"]["status"], "unavailable")
        self.assertEqual(self.plan["release_assets"]["base_url"], "https://github.com/{repository}/releases/download/{release_tag}")
        self.assertFalse(self.plan["publication"]["workflow_may_create_release"])
        self.assertFalse(self.plan["publication"]["workflow_may_push"])

    def test_release_catalog_is_real_metadata_and_production_valid(self) -> None:
        validate_catalog(self.catalog)
        self.assertEqual([entry["key"] for entry in self.catalog["entries"]], ["base", "qwen3.5:9b"])
        self.assertTrue(all(entry["provenance"]["status"] == "audited" for entry in self.catalog["entries"]))
        encoded = CATALOG.read_text(encoding="utf-8").lower()
        self.assertNotIn(".invalid", encoded)
        self.assertNotIn("example-only", encoded)
        self.assertNotRegex(encoded, re.compile(r"\bplaceholder\b"))

    def test_release_plan_catalog_and_first_chat_bind_one_exact_starter(self) -> None:
        starter = self.plan["catalog"]["starter_model_key"]
        self.assertEqual(starter, "qwen3.5:9b")
        entry = next(item for item in self.catalog["entries"] if item["key"] == starter)
        identity = entry["provider_identity"]
        self.assertEqual(identity["provider"], "ollama")
        self.assertEqual(identity["model"], starter)
        self.assertEqual(entry["source"]["revision"], identity["manifest_sha256"])
        self.assertEqual(entry["storage"]["download_size_bytes"], identity["size_bytes"])
        self.assertEqual(entry["storage"]["install_size_bytes"], identity["size_bytes"])
        self.assertIn(f'-StarterModelKey "{starter}"', self.first_chat_workflow)
        self.assertIn(f'$StarterModelKey -cne "{starter}"', self.first_chat_script)
        self.assertIn("provider_manifest_sha256", self.first_chat_script)
        self.assertIn("identity.manifest_sha256", self.first_chat_script)


if __name__ == "__main__":
    unittest.main()
