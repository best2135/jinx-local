from __future__ import annotations

import copy
import hashlib
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.ollama_runtime import OllamaRuntimeError, load_json, stage_runtime, validate_lock, verify_runtime

ROOT = Path(__file__).resolve().parents[2]
LOCK_PATH = ROOT / "ollama-runtime" / "private-beta" / "lock.json"
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ollama-runtime.yml"


class OllamaRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(prefix="jinx-ollama-runtime-")
        self.root = Path(self.tempdir.name)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def make_archive(self, members: list[tuple[str, bytes]]) -> Path:
        archive = self.root / "ollama-windows-amd64.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name, data in members:
                info = zipfile.ZipInfo(name)
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                bundle.writestr(info, data)
        return archive

    def fixture_inputs(self) -> tuple[dict, Path, Path, Path]:
        members = [
            ("lib/runtime.dll", b"runtime"),
            ("ollama.exe", b"binary"),
            ("vc_redist.x64.exe", b"redist"),
        ]
        archive = self.make_archive(members)
        checksum = self.root / "sha256sum.txt"
        checksum.write_text(
            "0000000000000000000000000000000000000000000000000000000000000000  ./other.zip\n"
            f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  ./ollama-windows-amd64.zip\n",
            encoding="ascii",
        )
        license_file = self.root / "LICENSE.txt"
        license_file.write_bytes(
            b"MIT License\nCopyright (c) Ollama\nPermission is hereby granted\n"
        )
        lock = copy.deepcopy(load_json(LOCK_PATH))
        lock["archive"]["members"] = sorted(name for name, _ in members)
        lock["artifact"]["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        lock["artifact"]["size_bytes"] = archive.stat().st_size
        lock["source"]["checksum_sha256"] = hashlib.sha256(checksum.read_bytes()).hexdigest()
        lock["source"]["checksum_size_bytes"] = checksum.stat().st_size
        lock["license"]["sha256"] = hashlib.sha256(license_file.read_bytes()).hexdigest()
        return lock, archive, checksum, license_file

    def test_checked_in_lock_binds_official_release_and_license_evidence(self) -> None:
        lock = load_json(LOCK_PATH)
        validate_lock(lock)
        self.assertEqual(lock["runtime_version"], "0.33.2")
        self.assertEqual(
            lock["artifact"]["url"],
            "https://github.com/ollama/ollama/releases/download/v0.33.2/ollama-windows-amd64.zip",
        )
        self.assertEqual(lock["artifact"]["sha256"], "2439cbea65310b1aadf7d8fc41d7faf5d033f920d42e00a476c58bf9bff6950e")
        self.assertEqual(lock["artifact"]["size_bytes"], 1_460_134_793)
        self.assertEqual(lock["source"]["revision"], "f96e7aa0513b9973a0ccc71be414c2ecb9d65b1a")
        self.assertEqual(lock["source"]["checksum_sha256"], "dd6bd75add32357ccc62585bfe04c899dd10d28b23dec8d99330a8bc1272ed25")
        self.assertEqual(lock["source"]["checksum_size_bytes"], 1_472)
        self.assertEqual(lock["license"]["spdx_id"], "MIT")
        self.assertEqual(lock["license"]["sha256"], "5934ed2ce0d15154bcdb9c85203210abac0da4314af34081e36df4599f90b226")
        self.assertEqual(lock["license"]["notice_status"], "not-present-in-archive")

    def test_lock_rejects_dynamic_or_mismatched_official_urls(self) -> None:
        lock = load_json(LOCK_PATH)
        for path, value, message in (
            ("artifact.url", "https://ollama.com/download/ollama-windows-amd64.zip", "pinned official"),
            ("artifact.url", "https://github.com/ollama/ollama/releases/download/v0.11.0/ollama-windows-amd64.zip", "pinned official"),
            ("source.revision", "latest", "invalid value"),
            ("license.spdx_id", "Apache-2.0", "must be MIT"),
        ):
            changed = copy.deepcopy(lock)
            target, field = path.split(".")
            changed[target][field] = value
            with self.subTest(path=path):
                with self.assertRaisesRegex(OllamaRuntimeError, message):
                    validate_lock(changed)

        duplicate_member_lock = copy.deepcopy(lock)
        duplicate_member_lock["archive"]["members"] = ["OLLAMA.EXE", "ollama.exe"]
        with self.assertRaisesRegex(OllamaRuntimeError, "sorted, unique"):
            validate_lock(duplicate_member_lock)

    def test_verify_checks_archive_checksum_release_checksum_and_license(self) -> None:
        lock, archive, checksum, license_file = self.fixture_inputs()
        evidence = verify_runtime(lock, archive, checksum, license_file)
        self.assertEqual(evidence["verification"]["status"], "verified")
        self.assertEqual(evidence["artifact"]["verified_sha256"], lock["artifact"]["sha256"])
        self.assertEqual(evidence["archive"]["notice_status"], "not-present-in-archive")
        self.assertEqual(evidence["license"]["verified"]["spdx_id"], "MIT")

        checksum.write_text(checksum.read_text(encoding="ascii").replace("./other.zip", "./tampered.zip"), encoding="ascii")
        with self.assertRaisesRegex(OllamaRuntimeError, "checksum file"):
            verify_runtime(lock, archive, checksum, license_file)

    def test_stage_is_atomic_and_keeps_exact_bytes_with_evidence(self) -> None:
        lock, archive, checksum, license_file = self.fixture_inputs()
        destination = self.root / "staged" / "ollama-0.33.2-windows-x86_64"
        evidence = stage_runtime(lock, archive, checksum, license_file, destination)
        self.assertEqual(evidence["verification"]["status"], "verified")
        self.assertEqual((destination / "ollama-windows-amd64.zip").read_bytes(), archive.read_bytes())
        self.assertEqual((destination / "sha256sum.txt").read_bytes(), checksum.read_bytes())
        self.assertEqual((destination / "LICENSE.txt").read_bytes(), license_file.read_bytes())
        self.assertEqual(json.loads((destination / "runtime.json").read_text(encoding="utf-8")), lock)
        self.assertEqual(json.loads((destination / "audit.json").read_text(encoding="utf-8")), evidence)
        with self.assertRaisesRegex(OllamaRuntimeError, "overwrite"):
            stage_runtime(lock, archive, checksum, license_file, destination)

    def test_stage_does_not_leave_destination_when_license_evidence_fails(self) -> None:
        lock, archive, checksum, license_file = self.fixture_inputs()
        license_file.write_text("not the pinned license\n", encoding="ascii")
        destination = self.root / "staged"
        with self.assertRaisesRegex(OllamaRuntimeError, "license evidence"):
            stage_runtime(lock, archive, checksum, license_file, destination)
        self.assertFalse(destination.exists())

    def test_windows_publisher_downloads_and_publishes_only_verified_bytes(self) -> None:
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        for marker in (
            "runs-on: windows-2022",
            "ollama-runtime/private-beta/lock.json",
            "Invoke-WebRequest",
            "Get-FileHash",
            "size_bytes",
            "scripts/ollama_runtime.py stage",
            "--checksum $env:JINX_OLLAMA_CHECKSUM",
            "--license $env:JINX_OLLAMA_LICENSE",
            "actions/upload-artifact@",
            "if: success()",
            "compression-level: 0",
        ):
            self.assertIn(marker, workflow)
        self.assertNotIn("${{ secrets.", workflow)
        self.assertNotIn("--development", workflow)


if __name__ == "__main__":
    unittest.main()
