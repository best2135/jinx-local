from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.backend_bundle import (
    BackendBundleError,
    build_bundle,
    validate_lock,
    verify_bundle,
)


class BackendBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(prefix="jinx-backend-bundle-test-")
        self.root = Path(self.tempdir.name)
        self.api_root = self.root / "api"
        self.api_root.mkdir()
        (self.api_root / "main.py").write_text("app = object()\n", encoding="utf-8")
        (self.api_root / "models").mkdir()
        (self.api_root / "models" / "image.json").write_text("{}\n", encoding="utf-8")
        (self.api_root / "models" / "README.md").write_text("registry documentation\n", encoding="utf-8")
        self.scripts_root = self.root / "scripts"
        self.scripts_root.mkdir()
        (self.scripts_root / "model_catalog.py").write_text("def verify_catalog_envelope(value): return value\n", encoding="utf-8")
        (self.scripts_root / "runtime_manifest.py").write_text("def verify_envelope(value): return value\n", encoding="utf-8")
        self.wheelhouse = self.root / "wheelhouse"
        self.wheelhouse.mkdir()
        self.cpython = self.root / "python-3.12.8-embed-amd64.zip"
        with zipfile.ZipFile(self.cpython, "w") as archive:
            for name, data in {
                "python.exe": b"exe",
                "python312.dll": b"dll",
                "python312.zip": b"stdlib",
                "python312._pth": b"old\n",
                "LICENSE.txt": b"PSF License 2.0\n",
            }.items():
                archive.writestr(name, data)
        self.wheel = self.wheelhouse / "demo_backend-1.0.0-py3-none-any.whl"
        self._write_wheel(self.wheel)
        self.lock = self._make_lock()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    @staticmethod
    def _digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _write_wheel(self, path: Path, *, platform: str = "any", python: str = "py3", abi: str = "none") -> None:
        dist_info = "demo_backend-1.0.0.dist-info"
        members = {
            "demo_backend/__init__.py": b"VALUE = 1\n",
            f"{dist_info}/METADATA": (
                b"Metadata-Version: 2.1\nName: demo-backend\nVersion: 1.0.0\n\n"
            ),
            f"{dist_info}/WHEEL": (
                f"Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\n"
                f"Tag: {python}-{abi}-{platform}\n\n"
            ).encode(),
            f"{dist_info}/LICENSE.txt": b"MIT License\n",
        }
        record = io.StringIO()
        writer = csv.writer(record, lineterminator="\n")
        for name, data in members.items():
            writer.writerow([name, f"sha256={hashlib.sha256(data).hexdigest()}", str(len(data))])
        writer.writerow([f"{dist_info}/RECORD", "", ""])
        members[f"{dist_info}/RECORD"] = record.getvalue().encode()
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)

    def _make_lock(self, *, wheel: Path | None = None, wheel_name: str = "demo-backend") -> dict:
        wheel = wheel or self.wheel
        return {
            "schema": "jinx.backend-bundle-lock",
            "schema_version": 1,
            "bundle_version": "1.0.0",
            "python": {
                "version": "3.12.8",
                "filename": self.cpython.name,
                "url": f"https://example.invalid/ftp/python/3.12.8/{self.cpython.name}",
                "sha256": self._digest(self.cpython),
                "python_tag": "cp312",
                "license": {
                    "spdx_id": "PSF-2.0",
                    "url": "https://example.invalid/licenses/psf-2.0",
                    "files": ["LICENSE.txt"],
                },
            },
            "wheels": [
                {
                    "filename": wheel.name,
                    "name": wheel_name,
                    "version": "1.0.0",
                    "url": f"https://example.invalid/wheels/{wheel.name}",
                    "source_url": "https://example.invalid/source/demo-backend",
                    "source_revision": "fixture-revision",
                    "sha256": self._digest(wheel),
                    "license": {
                        "spdx_id": "MIT",
                        "url": "https://example.invalid/licenses/mit",
                        "files": ["demo_backend-1.0.0.dist-info/LICENSE.txt"],
                    },
                    "python_tags": ["py3"],
                    "abi_tags": ["none"],
                    "platform_tags": ["any"],
                }
            ],
            "api": {
                "source_revision": "fixture-revision",
                "source_url": "https://example.invalid/source/jinx-api",
            },
        }

    def _validated_lock(self, lock: dict | None = None):
        return validate_lock(lock or self.lock, allow_development=True)

    def _build(self, output: Path, lock: dict | None = None, cpython: Path | None = None):
        return build_bundle(
            self._validated_lock(lock),
            cpython_archive=cpython or self.cpython,
            wheelhouse=self.wheelhouse,
            api_root=self.api_root,
            scripts_root=self.scripts_root,
            output=output,
        )

    def test_build_is_deterministic_and_matches_managed_runtime_layout(self) -> None:
        first = self._build(self.root / "first.zip")
        second = self._build(self.root / "second.zip")
        self.assertEqual(first.output.read_bytes(), second.output.read_bytes())
        self.assertEqual(first.archive_sha256, second.archive_sha256)
        self.assertEqual(first.payload_sha256, second.payload_sha256)
        bundle = verify_bundle(first.output)
        self.assertEqual(bundle["runtime"]["python_executable"], "python/python.exe")
        self.assertEqual(bundle["runtime"]["working_directory"], "backend")
        self.assertEqual(bundle["runtime"]["entrypoint"], "backend/entrypoint.py")
        with zipfile.ZipFile(first.output) as archive:
            self.assertEqual(
                archive.read("python/python312._pth"),
                b"python312.zip\n.\nLib/site-packages\n../backend\nimport site\n",
            )
            names = set(archive.namelist())
            self.assertIn("backend/api/main.py", names)
            self.assertIn("backend/api/models/image.json", names)
            self.assertNotIn("backend/models/README.md", names)
            self.assertNotIn("api/tests/test_main.py", names)

    def test_sidecar_inventory_and_sbom_bind_every_dependency(self) -> None:
        result = self._build(self.root / "bundle.zip")
        inventory = json.loads((result.metadata_dir / "inventory.json").read_text(encoding="utf-8"))
        provenance = json.loads((result.metadata_dir / "provenance.json").read_text(encoding="utf-8"))
        sbom = json.loads((result.metadata_dir / "sbom.cyclonedx.json").read_text(encoding="utf-8"))
        self.assertEqual(inventory["archive_sha256"], result.archive_sha256)
        self.assertEqual(inventory["dependency_scope"], "production")
        self.assertEqual(inventory["artifact"]["scope"], "production")
        self.assertEqual(inventory["artifact"]["requirements_input"], "api/requirements.txt")
        self.assertTrue(all(item["scope"] == "production" for item in inventory["components"]))
        self.assertEqual(inventory["artifact"]["manifest_artifact_id"], "backend-bundle")
        self.assertRegex(provenance["lock_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(sbom["bomFormat"], "CycloneDX")
        self.assertEqual(
            {component["name"] for component in sbom["components"]},
            {"CPython embeddable distribution", "demo-backend"},
        )
        self.assertIn("demo_backend-1.0.0.dist-info/LICENSE.txt", "\n".join(
            json.dumps(component) for component in inventory["components"]
        ))

    def test_cpython_hash_mismatch_fails_closed(self) -> None:
        lock = json.loads(json.dumps(self.lock))
        lock["python"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(BackendBundleError, "CPython.*SHA-256"):
            self._build(self.root / "blocked.zip", lock)

    def test_wheel_hash_mismatch_fails_closed(self) -> None:
        lock = json.loads(json.dumps(self.lock))
        lock["wheels"][0]["sha256"] = "0" * 64
        with self.assertRaisesRegex(BackendBundleError, "wheel.*SHA-256"):
            self._build(self.root / "blocked.zip", lock)

    def test_unsafe_cpython_archive_member_is_rejected(self) -> None:
        unsafe = self.root / "python-3.12.8-embed-amd64-unsafe.zip"
        with zipfile.ZipFile(unsafe, "w") as archive:
            for name in ("python.exe", "python312.dll", "python312.zip", "python312._pth", "LICENSE.txt", "../escape"):
                archive.writestr(name, b"x")
        lock = json.loads(json.dumps(self.lock))
        lock["python"]["filename"] = unsafe.name
        lock["python"]["url"] = f"https://example.invalid/ftp/python/3.12.8/{unsafe.name}"
        lock["python"]["sha256"] = self._digest(unsafe)
        with self.assertRaisesRegex(BackendBundleError, "unsafe archive member"):
            self._build(self.root / "blocked.zip", lock, cpython=unsafe)

    def test_wrong_platform_or_abi_wheel_is_rejected(self) -> None:
        wrong = self.wheelhouse / "demo_backend-1.0.0-cp311-cp311-manylinux_2_17_x86_64.whl"
        self._write_wheel(wrong, platform="manylinux_2_17_x86_64", python="cp311", abi="cp311")
        lock = self._make_lock(wheel=wrong)
        lock["wheels"][0]["python_tags"] = ["cp311"]
        lock["wheels"][0]["abi_tags"] = ["cp311"]
        lock["wheels"][0]["platform_tags"] = ["manylinux_2_17_x86_64"]
        with self.assertRaisesRegex(BackendBundleError, "non-Windows|incompatible"):
            self._validated_lock(lock)

    def test_development_tool_and_unexpected_wheel_are_rejected(self) -> None:
        lock = json.loads(json.dumps(self.lock))
        lock["wheels"][0]["filename"] = "ruff-1.0.0-py3-none-any.whl"
        lock["wheels"][0]["name"] = "ruff"
        lock["wheels"][0]["version"] = "1.0.0"
        with self.assertRaisesRegex(BackendBundleError, "development tooling"):
            self._validated_lock(lock)
        (self.wheelhouse / "unexpected.whl").write_bytes(b"extra")
        with self.assertRaisesRegex(BackendBundleError, "inventory mismatch"):
            self._build(self.root / "blocked.zip")

    def test_secret_and_user_data_are_never_staged(self) -> None:
        (self.api_root / ".env.local").write_text("API_SHARED_SECRET=secret\n", encoding="utf-8")
        with self.assertRaisesRegex(BackendBundleError, "forbidden user/dev data"):
            self._build(self.root / "blocked.zip")
        (self.api_root / ".env.local").unlink()
        (self.api_root / "data").mkdir()
        (self.api_root / "data" / "jinx.db").write_bytes(b"secret")
        with self.assertRaisesRegex(BackendBundleError, "forbidden user/dev data"):
            self._build(self.root / "blocked-again.zip")

    def test_invalid_release_url_requires_development_mode(self) -> None:
        with self.assertRaisesRegex(BackendBundleError, "development-only host"):
            validate_lock(self.lock)
        validate_lock(self.lock, allow_development=True)

    def test_directory_output_is_supported(self) -> None:
        result = self._build(self.root / "directory")
        self.assertTrue((result.output / "python" / "python.exe").is_file())
        verify_bundle(result.output)


if __name__ == "__main__":
    unittest.main()
