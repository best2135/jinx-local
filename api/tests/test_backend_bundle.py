from __future__ import annotations

import base64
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
    _dependency_specifier_matches,
    _is_upstream_wheel_only_path,
    _marker_selected,
    _source_input_bindings,
    _zip_members,
    build_bundle,
    generate_lock,
    generate_resolver_report,
    validate_lock,
    validate_lock_requirements,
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
        self.builder = self.scripts_root / "backend_bundle.py"
        self.builder.write_text("BUILDER = 1\n", encoding="utf-8")
        self.license = self.root / "LICENSE"
        self.license.write_text("Apache License\nVersion 2.0, January 2004\n", encoding="utf-8")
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
        self.production_requirements = self.api_root / "requirements.txt"
        self.production_requirements.write_text("demo-backend==1.0.0\n", encoding="utf-8")
        self.lock = self._make_lock()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    @staticmethod
    def _digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _write_wheel(
        self,
        path: Path,
        *,
        platform: str = "any",
        python: str = "py3",
        abi: str = "none",
        name: str = "demo-backend",
        version: str = "1.0.0",
        requires: tuple[str, ...] = (),
    ) -> None:
        normalized_name = name.replace("-", "_")
        dist_info = f"{normalized_name}-{version}.dist-info"
        members = {
            f"{normalized_name}/__init__.py": b"VALUE = 1\n",
            f"{normalized_name}/py.typed": b"",
            f"{dist_info}/METADATA": (
                f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
                + "".join(f"Requires-Dist: {requirement}\n" for requirement in requires)
                + "\n"
            ).encode(),
            f"{dist_info}/WHEEL": (
                f"Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\n"
                f"Tag: {python}-{abi}-{platform}\n\n"
            ).encode(),
            f"{dist_info}/LICENSE.txt": b"MIT License\n",
        }
        record = io.StringIO()
        writer = csv.writer(record, lineterminator="\n")
        for name, data in members.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
            writer.writerow([name, f"sha256={digest}", str(len(data))])
        writer.writerow([f"{dist_info}/RECORD", "", ""])
        members[f"{dist_info}/RECORD"] = record.getvalue().encode()
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)

    def _make_lock(self, *, wheel: Path | None = None, wheel_name: str = "demo-backend") -> dict:
        wheel = wheel or self.wheel
        input_bindings = _source_input_bindings(
            self.api_root,
            self.scripts_root,
            self.license,
            self.builder,
        )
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
                **input_bindings,
            },
        }

    def _validated_lock(self, lock: dict | None = None):
        return validate_lock(lock or self.lock, allow_development=True)

    def _resolver_inputs(self, report: dict | None = None):
        cpython_metadata = self.root / "cpython.json"
        cpython_metadata.write_text(
            json.dumps(
                {
                    "schema": "jinx.cpython-archive-metadata",
                    "schema_version": 1,
                    "version": "3.12.8",
                    "filename": self.cpython.name,
                    "url": f"https://example.invalid/ftp/python/3.12.8/{self.cpython.name}",
                    "sha256": self._digest(self.cpython),
                    "size_bytes": self.cpython.stat().st_size,
                    "python_tag": "cp312",
                    "license": {
                        "spdx_id": "PSF-2.0",
                        "url": "https://example.invalid/licenses/psf-2.0",
                        "files": ["LICENSE.txt"],
                    },
                }
            ),
            encoding="utf-8",
        )
        wheel = self.lock["wheels"][0]
        default_report = {
            "schema": "jinx.backend-bundle-resolver-report",
            "schema_version": 1,
            "target": {"python_version": "3.12.8", "python_tag": "cp312", "os": "windows", "arch": "x86_64"},
            "requirements": {
                "path": "api/requirements.txt",
                "scope": "production",
                "sha256": self._digest(self.production_requirements),
            },
            "api": {"source_revision": "fixture-revision", "source_url": "https://example.invalid/source/jinx-api"},
            "wheels": [
                {
                    **wheel,
                    "size_bytes": self.wheel.stat().st_size,
                    "dependencies": [],
                }
            ],
        }
        report_path = self.root / "resolver.json"
        report_path.write_text(json.dumps(report or default_report), encoding="utf-8")
        return cpython_metadata, report_path

    def _audit_manifest(self, *, wheel: Path | None = None, updates: dict | None = None) -> Path:
        wheel = wheel or self.wheel
        manifest = {
            "schema": "jinx.backend-bundle-audit-input",
            "schema_version": 1,
            "api": {
                "source_revision": "fixture-revision",
                "source_url": "https://example.invalid/source/jinx-api",
            },
            "wheels": [
                {
                    "filename": wheel.name,
                    "url": f"https://example.invalid/wheels/{wheel.name}",
                    "source_url": "https://example.invalid/source/demo-backend",
                    "source_revision": "fixture-revision",
                    "license": {
                        "spdx_id": "MIT",
                        "url": "https://example.invalid/licenses/mit",
                        "files": ["demo_backend-1.0.0.dist-info/LICENSE.txt"],
                    },
                }
            ],
        }
        if updates:
            manifest["wheels"][0].update(updates)
        path = self.root / "audit.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def _generate_resolver_report(self, output: Path, **kwargs) -> dict:
        return generate_resolver_report(
            wheelhouse=self.wheelhouse,
            audit_manifest=self._audit_manifest(),
            requirements=self.production_requirements,
            output=output,
            allow_development=True,
            **kwargs,
        )

    def _generate_lock(self, output: Path, report: dict | None = None, **kwargs):
        cpython_metadata, resolver_report = self._resolver_inputs(report)
        return generate_lock(
            cpython_archive=self.cpython,
            cpython_metadata=cpython_metadata,
            wheelhouse=self.wheelhouse,
            resolver_report=resolver_report,
            requirements=self.production_requirements,
            api_root=self.api_root,
            scripts_root=self.scripts_root,
            jinx_license_file=self.license,
            builder_file=self.builder,
            output=output,
            allow_development=True,
            **kwargs,
        )

    def _build(self, output: Path, lock: dict | None = None, cpython: Path | None = None):
        return build_bundle(
            self._validated_lock(lock),
            cpython_archive=cpython or self.cpython,
            wheelhouse=self.wheelhouse,
            api_root=self.api_root,
            scripts_root=self.scripts_root,
            license_file=self.license,
            builder_file=self.builder,
            output=output,
        )

    @staticmethod
    def _replace_zip_member(source: Path, destination: Path, member: str, replacement: bytes) -> None:
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(destination, "w") as changed:
            for info in original.infolist():
                changed.writestr(info, replacement if info.filename == member else original.read(info))

    def test_build_is_deterministic_and_matches_managed_runtime_layout(self) -> None:
        (self.api_root / "tests").mkdir()
        (self.api_root / "tests" / "test_main.py").write_text("raise AssertionError\n", encoding="utf-8")
        (self.api_root / ".venv").mkdir()
        (self.api_root / ".venv" / "local.py").write_text("LOCAL = True\n", encoding="utf-8")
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
            self.assertIn("LICENSE", names)
            self.assertNotIn("backend/models/README.md", names)
            self.assertNotIn("api/tests/test_main.py", names)
            self.assertNotIn("backend/api/tests/test_main.py", names)
            self.assertNotIn("backend/api/.venv/local.py", names)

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
            {"Jinx backend source", "CPython embeddable distribution", "demo-backend"},
        )
        self.assertIn("demo_backend-1.0.0.dist-info/LICENSE.txt", "\n".join(
            json.dumps(component) for component in inventory["components"]
        ))

    def test_source_helpers_license_and_builder_must_match_the_lock(self) -> None:
        cases = (
            (self.api_root / "main.py", b"app = object()\n# changed\n"),
            (self.scripts_root / "model_catalog.py", b"CHANGED = True\n"),
            (self.license, b"different license bytes\n"),
            (self.builder, b"BUILDER = 2\n"),
        )
        for index, (path, replacement) in enumerate(cases):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(replacement)
                try:
                    with self.assertRaisesRegex(BackendBundleError, "does not match the lock"):
                        self._build(self.root / f"blocked-input-{index}.zip")
                finally:
                    path.write_bytes(original)

    def test_embedded_release_evidence_is_hash_bound_and_verified(self) -> None:
        result = self._build(self.root / "bundle.zip")
        for index, member in enumerate(("inventory.json", "provenance.json", "sbom.cyclonedx.json")):
            tampered = self.root / f"tampered-{index}.zip"
            self._replace_zip_member(result.output, tampered, member, b'{"tampered":true}\n')
            with self.assertRaisesRegex(BackendBundleError, "evidence hash mismatch"):
                verify_bundle(tampered)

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

    def test_only_certifis_public_ca_bundle_may_use_a_pem_suffix(self) -> None:
        allowed = self.root / "certifi-1.0.0-py3-none-any.whl"
        self._write_wheel(allowed, name="certifi")
        with zipfile.ZipFile(allowed, "a") as archive:
            archive.writestr("certifi/cacert.pem", b"public CA certificates\n")
        archive, members = _zip_members(allowed, "certifi wheel", allow_public_certificate=True)
        archive.close()
        self.assertIn("certifi/cacert.pem", {item.filename for item in members})

        forbidden = self.root / "other-1.0.0-py3-none-any.whl"
        self._write_wheel(forbidden, name="other")
        with zipfile.ZipFile(forbidden, "a") as archive:
            archive.writestr("other/cacert.pem", b"not the public certifi bundle\n")
        with self.assertRaisesRegex(BackendBundleError, "forbidden payload member"):
            _zip_members(forbidden, "other wheel")
        with self.assertRaisesRegex(BackendBundleError, "forbidden payload member"):
            _zip_members(allowed, "wrongly classified certifi wheel")
        self.assertTrue(_is_upstream_wheel_only_path("certifi/tests/test_certify.py"))
        self.assertFalse(_is_upstream_wheel_only_path("other/tests/test_runtime.py"))

    def test_invalid_release_url_requires_development_mode(self) -> None:
        with self.assertRaisesRegex(BackendBundleError, "development-only host"):
            validate_lock(self.lock)
        validate_lock(self.lock, allow_development=True)

    def test_lock_requirements_gate_binds_digest_and_every_production_root(self) -> None:
        lock = self._validated_lock()
        validate_lock_requirements(lock, self.production_requirements)
        original = self.production_requirements.read_text(encoding="utf-8")
        self.production_requirements.write_text(
            "demo-backend==1.0.0\ncryptography==50.0.1\n",
            encoding="utf-8",
        )
        try:
            with self.assertRaisesRegex(
                BackendBundleError,
                r"requirements digest differs.*cryptography==50\.0\.1",
            ):
                validate_lock_requirements(lock, self.production_requirements)
        finally:
            self.production_requirements.write_text(original, encoding="utf-8")

    def test_stable_python_package_versions_may_use_two_release_segments(self) -> None:
        lock = json.loads(json.dumps(self.lock))
        lock["wheels"][0]["filename"] = "demo_backend-3.19-py3-none-any.whl"
        lock["wheels"][0]["version"] = "3.19"
        validate_lock(lock, allow_development=True)

    def test_directory_output_is_supported(self) -> None:
        result = self._build(self.root / "directory")
        self.assertTrue((result.output / "python" / "python.exe").is_file())
        verify_bundle(result.output)

    def test_generate_lock_is_deterministic_and_compatible_with_build(self) -> None:
        first = self._generate_lock(self.root / "first-lock.json")
        second = self._generate_lock(self.root / "second-lock.json")
        self.assertEqual(first.canonical_bytes, second.canonical_bytes)
        self.assertEqual(
            json.loads((self.root / "first-lock.json").read_text(encoding="utf-8")),
            json.loads(self.root.joinpath("second-lock.json").read_text(encoding="utf-8")),
        )
        self.assertEqual(first.wheels[0].filename, self.wheel.name)

    def test_generate_resolver_report_is_deterministic_and_lock_compatible(self) -> None:
        first = self._generate_resolver_report(self.root / "first-report.json")
        self._generate_resolver_report(self.root / "second-report.json")
        self.assertEqual(
            (self.root / "first-report.json").read_bytes(),
            (self.root / "second-report.json").read_bytes(),
        )
        self.assertEqual(first["wheels"][0]["dependencies"], [])
        lock = self._generate_lock(self.root / "generated-lock.json", report=first)
        self.assertEqual(lock.wheels[0].filename, self.wheel.name)

    def test_generate_resolver_report_requires_audited_values_and_record_integrity(self) -> None:
        for field, value in (
            ("source_revision", "unknown"),
            ("url", "https://example.invalid/wheels/not-the-wheel.whl"),
        ):
            with self.assertRaisesRegex(BackendBundleError, "explicit audited|artifact|locked wheel"):
                generate_resolver_report(
                    wheelhouse=self.wheelhouse,
                    audit_manifest=self._audit_manifest(updates={field: value}),
                    requirements=self.production_requirements,
                    output=self.root / f"bad-{field}.json",
                    allow_development=True,
                )
        corrupt = self.root / "corrupt.whl"
        with zipfile.ZipFile(self.wheel) as source, zipfile.ZipFile(corrupt, "w") as target:
            for info in source.infolist():
                data = source.read(info)
                if info.filename == "demo_backend/__init__.py":
                    data = b"VALUE = 2\n"
                target.writestr(info, data)
        self.wheel.unlink()
        corrupt.rename(self.wheel)
        with self.assertRaisesRegex(BackendBundleError, "RECORD digest/size"):
            generate_resolver_report(
                wheelhouse=self.wheelhouse,
                audit_manifest=self._audit_manifest(),
                requirements=self.production_requirements,
                output=self.root / "bad-record.json",
                allow_development=True,
            )

    def test_generate_resolver_report_rejects_unresolved_dependency_marker_and_extra(self) -> None:
        self._write_wheel(self.wheel, requires=("missing>=1",))
        with self.assertRaisesRegex(BackendBundleError, "unresolved dependency"):
            self._generate_resolver_report(self.root / "missing-dependency.json")
        self._write_wheel(self.wheel, requires=("missing>=1; implementation_name != 'PyPy'",))
        with self.assertRaisesRegex(BackendBundleError, "unresolved dependency"):
            self._generate_resolver_report(self.root / "missing-implementation-name-dependency.json")

    def test_generate_resolver_report_rejects_missing_production_wheel(self) -> None:
        original = self.production_requirements.read_text(encoding="utf-8")
        self.production_requirements.write_text(
            "demo-backend==1.0.0\ncryptography==1.0.0\n",
            encoding="utf-8",
        )
        try:
            with self.assertRaisesRegex(BackendBundleError, "production requirement cryptography 1.0.0 is unresolved"):
                self._generate_resolver_report(self.root / "missing-required-wheel.json")
        finally:
            self.production_requirements.write_text(original, encoding="utf-8")

    def test_resolver_supports_stable_pep440_constraints_and_abi3_wheels(self) -> None:
        self.assertTrue(_dependency_specifier_matches("1.0", ">=1.0.0", "demo"))
        self.assertTrue(_dependency_specifier_matches("1.4.9", "~=1.4", "demo"))
        self.assertFalse(_dependency_specifier_matches("2.0", "~=1.4", "demo"))
        self.assertTrue(_dependency_specifier_matches("1.4.5.1", "~=1.4.5", "demo"))
        self.assertFalse(_dependency_specifier_matches("1.5", "~=1.4.5", "demo"))
        self.assertFalse(_dependency_specifier_matches("2.1", "!=2.*", "demo"))
        with self.assertRaisesRegex(BackendBundleError, "requires an audited resolver"):
            _dependency_specifier_matches("1.0rc1", ">=1.0", "demo")

        self.wheel.unlink()
        self.wheel = self.wheelhouse / "demo_backend-1.0.0-cp39-abi3-win_amd64.whl"
        self._write_wheel(self.wheel, platform="win_amd64", python="cp39", abi="abi3")
        report = self._generate_resolver_report(self.root / "abi3-report.json")
        self.assertEqual(report["wheels"][0]["abi_tags"], ["abi3"])
        lock = self._make_lock(wheel=self.wheel)
        lock["wheels"][0].update(python_tags=["cp39"], abi_tags=["abi3"], platform_tags=["win_amd64"])
        self._validated_lock(lock)

    def test_marker_parser_honors_parentheses_aliases_and_boolean_precedence(self) -> None:
        self.assertTrue(
            _marker_selected(
                "demo; implementation_name == 'cpython'",
                owner="demo",
                root_extras={},
            )
        )
        self.assertFalse(
            _marker_selected(
                "demo; implementation_name == 'pypy'",
                owner="demo",
                root_extras={},
            )
        )
        self.assertFalse(
            _marker_selected(
                "brotli; (platform_python_implementation == 'CPython') and extra == 'brotli'",
                owner="httpx",
                root_extras={},
            )
        )
        self.assertTrue(
            _marker_selected(
                "demo; sys_platform == 'win32' or sys_platform == 'linux' and extra == 'missing'",
                owner="demo",
                root_extras={},
            )
        )
        self.assertFalse(
            _marker_selected(
                "demo; (sys_platform == 'win32' or sys_platform == 'linux') and extra == 'missing'",
                owner="demo",
                root_extras={},
            )
        )

    def test_generate_lock_rejects_missing_transitive_extra_and_development_wheels(self) -> None:
        report = self._resolver_inputs()[1]
        value = json.loads(report.read_text(encoding="utf-8"))
        value["wheels"] = []
        with self.assertRaisesRegex(BackendBundleError, "complete production graph"):
            self._generate_lock(self.root / "missing.json", value)
        report = self._resolver_inputs()[1]
        value = json.loads(report.read_text(encoding="utf-8"))
        value["wheels"][0]["dependencies"] = [{"name": "missing", "version": "1.0.0", "requirement": "missing>=1"}]
        self.assertRaisesRegex(BackendBundleError, "dependency", self._generate_lock, self.root / "transitive.json", value)
        value["wheels"][0]["dependencies"] = []
        value["wheels"][0]["name"] = "ruff"
        value["wheels"][0]["filename"] = "ruff-1.0.0-py3-none-any.whl"
        self.assertRaisesRegex(BackendBundleError, "development tooling", self._generate_lock, self.root / "dev.json", value)
        extra_path = self.wheelhouse / "extra_pkg-1.0.0-py3-none-any.whl"
        self._write_wheel(extra_path, name="extra-pkg")
        value = json.loads(self._resolver_inputs()[1].read_text(encoding="utf-8"))
        extra = json.loads(json.dumps(value["wheels"][0]))
        extra.update(
            {
                "filename": extra_path.name,
                "name": "extra-pkg",
                "url": f"https://example.invalid/wheels/{extra_path.name}",
                "sha256": self._digest(extra_path),
                "size_bytes": extra_path.stat().st_size,
                "license": {**extra["license"], "files": ["extra_pkg-1.0.0.dist-info/LICENSE.txt"]},
            }
        )
        value["wheels"].append(extra)
        value["wheels"].sort(key=lambda item: item["filename"])
        with self.assertRaisesRegex(BackendBundleError, "extra/unreachable"):
            self._generate_lock(self.root / "extra.json", value)

    def test_generate_lock_rejects_bad_hash_source_tag_license_and_duplicate_distribution(self) -> None:
        report = self._resolver_inputs()[1]
        base = json.loads(report.read_text(encoding="utf-8"))
        for field, value in (("sha256", "0" * 64), ("url", "https://example.invalid/wheels/other.whl")):
            changed = json.loads(json.dumps(base))
            changed["wheels"][0][field] = value
            with self.assertRaises(BackendBundleError):
                self._generate_lock(self.root / f"bad-{field}.json", changed)
        changed = json.loads(json.dumps(base))
        changed["wheels"][0]["platform_tags"] = ["manylinux_2_17_x86_64"]
        with self.assertRaises(BackendBundleError):
            self._generate_lock(self.root / "bad-tags.json", changed)
        changed = json.loads(json.dumps(base))
        changed["wheels"][0]["license"]["files"] = ["missing.LICENSE"]
        with self.assertRaisesRegex(BackendBundleError, "missing locked license"):
            self._generate_lock(self.root / "bad-license.json", changed)
        changed = json.loads(json.dumps(base))
        changed["wheels"].append(json.loads(json.dumps(changed["wheels"][0])))
        changed["wheels"].sort(key=lambda item: item["filename"])
        with self.assertRaisesRegex(BackendBundleError, "unique filename"):
            self._generate_lock(self.root / "duplicate.json", changed)


if __name__ == "__main__":
    unittest.main()
