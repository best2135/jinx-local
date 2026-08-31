from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class WindowsImageSmokeContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.script = (ROOT / "scripts" / "windows_image_smoke.ps1").read_text(encoding="utf-8")
        self.workflow = (ROOT / ".github" / "workflows" / "windows-image-smoke.yml").read_text(encoding="utf-8")

    def test_script_uses_external_signed_inputs_and_tauri_runtime_shape(self) -> None:
        for parameter in (
            "ComfyUiRoot",
            "ModelsRoot",
            "CheckpointPath",
            "RuntimeManifestPath",
            "RuntimeManifestSha256",
            "RuntimeManifestPublicKeyPath",
            "CatalogPath",
            "CatalogSha256",
            "CatalogPublicKeyPath",
        ):
            self.assertIn(f"${parameter}", self.script)
        self.assertIn('python\\python.exe', self.script)
        self.assertIn('main.py', self.script)
        self.assertIn('"--listen", "127.0.0.1"', self.script)
        self.assertIn('"--port", [string]$ListenPort', self.script)
        self.assertIn('"--disable-auto-launch"', self.script)
        self.assertIn('$startInfo.Environment.Clear()', self.script)
        self.assertIn('$startInfo.Environment["PATH"] = $nativeDllPath', self.script)
        self.assertIn('nvidia-smi.exe', self.script)
        self.assertIn('"$baseUri/system_stats"', self.script)
        self.assertIn('"$baseUri/object_info"', self.script)
        self.assertIn('"$baseUri/history/$promptId"', self.script)
        self.assertIn('"$baseUri/view?$query"', self.script)
        self.assertIn('$bytes[0..7] -join ","', self.script)
        self.assertIn('finally {', self.script)
        self.assertIn('$process.Kill($true)', self.script)
        self.assertNotIn('Start-Process', self.script)

    def test_graph_and_network_contract_are_loopback_only(self) -> None:
        for node in ("CheckpointLoaderSimple", "EmptyLatentImage", "CLIPTextEncode", "KSampler", "VAEDecode", "SaveImage"):
            self.assertIn(f'class_type = "{node}"', self.script)
        self.assertNotRegex(self.script, r"https?://(?!127\.0\.0\.1)")
        self.assertNotIn("Start-BitsTransfer", self.script)
        self.assertNotIn("Invoke-WebRequest -Uri http", self.script)

    def test_workflow_is_manual_and_requires_self_hosted_nvidia_labels(self) -> None:
        self.assertRegex(self.workflow, r"(?m)^\s+workflow_dispatch:\s*$")
        self.assertIn("runs-on: [self-hosted, windows, x64, nvidia]", self.workflow)
        self.assertNotIn("windows-2022", self.workflow)
        self.assertNotIn("ubuntu-latest", self.workflow)
        self.assertNotIn("pull_request:", self.workflow)
        self.assertNotIn("push:", self.workflow)
        self.assertEqual(len(re.findall(r"required:\s+true", self.workflow)), 11)


if __name__ == "__main__":
    unittest.main()
