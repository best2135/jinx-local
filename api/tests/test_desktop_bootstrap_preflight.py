import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.desktop_bootstrap_preflight import (
    BootstrapPreflightError,
    inspect_bootstrap_environment,
)


def _environment(**overrides: str) -> dict[str, str]:
    values = {
        "JINX_RUNTIME_MANIFEST_PUBLIC_KEY": "01" * 32,
        "JINX_RUNTIME_MANIFEST_KEY_ID": "release-2026",
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_URL": "https://cdn.jinx.ai/runtime/envelope.json",
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_SHA256": "a" * 64,
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_ID": "jinx-runtime-2026",
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_VERSION": "2026.8.0",
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_KEY_ID": "release-2026",
        "JINX_MODEL_CATALOG_PUBLIC_KEY": "02" * 32,
        "JINX_MODEL_CATALOG_KEY_ID": "catalog-2026",
        "JINX_MODEL_CATALOG_BOOTSTRAP_URL": "https://cdn.jinx.ai/catalog/envelope.json",
        "JINX_MODEL_CATALOG_BOOTSTRAP_SHA256": "b" * 64,
        "JINX_MODEL_CATALOG_BOOTSTRAP_ID": "jinx-catalog-2026",
        "JINX_MODEL_CATALOG_BOOTSTRAP_VERSION": "2026.8.0",
        "JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID": "catalog-2026",
        "JINX_UPDATE_PUBLIC_KEY": "03" * 32,
        "JINX_UPDATE_KEY_ID": "updates-2026",
    }
    values.update(overrides)
    return values


class DesktopBootstrapPreflightTests(unittest.TestCase):
    def test_missing_production_pins_fail_closed(self):
        with self.assertRaisesRegex(BootstrapPreflightError, "RUNTIME_MANIFEST_KEY_ID"):
            inspect_bootstrap_environment({})

    def test_missing_or_zero_release_keys_fail_closed(self):
        with self.assertRaisesRegex(BootstrapPreflightError, "PUBLIC_KEY"):
            inspect_bootstrap_environment(
                _environment(JINX_RUNTIME_MANIFEST_PUBLIC_KEY="")
            )
        with self.assertRaisesRegex(BootstrapPreflightError, "all-zero"):
            inspect_bootstrap_environment(
                _environment(JINX_MODEL_CATALOG_PUBLIC_KEY="00" * 32)
            )
        with self.assertRaisesRegex(BootstrapPreflightError, "32-byte"):
            inspect_bootstrap_environment(
                _environment(JINX_UPDATE_PUBLIC_KEY="04" * 31)
            )

    def test_trust_key_ids_must_bind_to_bootstrap_ids(self):
        with self.assertRaisesRegex(BootstrapPreflightError, "embedded trust key ID"):
            inspect_bootstrap_environment(
                _environment(JINX_RUNTIME_MANIFEST_BOOTSTRAP_KEY_ID="rotated-2026")
            )
        with self.assertRaisesRegex(BootstrapPreflightError, "development-only"):
            inspect_bootstrap_environment(
                _environment(JINX_UPDATE_KEY_ID="dev-updates-2026")
            )

    def test_development_url_or_key_cannot_authorize_a_release(self):
        with self.assertRaisesRegex(BootstrapPreflightError, "development-only"):
            inspect_bootstrap_environment(
                _environment(
                    JINX_RUNTIME_MANIFEST_BOOTSTRAP_URL="https://example.invalid/development/envelope.json"
                )
            )
        with self.assertRaisesRegex(BootstrapPreflightError, "development-only"):
            inspect_bootstrap_environment(
                _environment(JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID="dev-catalog-2026")
            )

    def test_pins_bind_to_the_exact_selected_envelopes(self):
        with tempfile.TemporaryDirectory(prefix="jinx-bootstrap-preflight-") as directory:
            root = Path(directory)
            runtime = {
                "key_id": "release-2026",
                "payload": {
                    "manifest_id": "jinx-runtime-2026",
                    "release": {"runtime_version": "2026.8.0"},
                },
            }
            catalog = {
                "key_id": "catalog-2026",
                "payload": {
                    "catalog_id": "jinx-catalog-2026",
                    "catalog_version": "2026.8.0",
                },
            }
            runtime_path = root / "runtime-envelope.json"
            catalog_path = root / "catalog-envelope.json"
            runtime_path.write_bytes(json.dumps(runtime, separators=(",", ":")).encode())
            catalog_path.write_bytes(json.dumps(catalog, separators=(",", ":")).encode())
            pins = _environment(
                JINX_RUNTIME_MANIFEST_BOOTSTRAP_SHA256=hashlib.sha256(runtime_path.read_bytes()).hexdigest(),
                JINX_MODEL_CATALOG_BOOTSTRAP_SHA256=hashlib.sha256(catalog_path.read_bytes()).hexdigest(),
            )
            result = inspect_bootstrap_environment(
                pins,
                runtime_envelope=runtime_path,
                catalog_envelope=catalog_path,
            )
            self.assertEqual(result["runtime"]["manifest_id"], "jinx-runtime-2026")
            self.assertEqual(result["catalog"]["catalog_version"], "2026.8.0")

            pins["JINX_MODEL_CATALOG_BOOTSTRAP_SHA256"] = "c" * 64
            with self.assertRaisesRegex(BootstrapPreflightError, "do not match"):
                inspect_bootstrap_environment(
                    pins,
                    runtime_envelope=runtime_path,
                    catalog_envelope=catalog_path,
                )

    def test_development_fixture_path_is_rejected_even_with_production_shaped_values(self):
        fixture = Path("runtime-manifests/development/envelope.json")
        with self.assertRaisesRegex(BootstrapPreflightError, "development fixture"):
            inspect_bootstrap_environment(_environment(), runtime_envelope=fixture)

    def test_development_public_key_fixture_is_not_a_release_key(self):
        fixture = Path("runtime-manifests/development/public-key.pub")
        with self.assertRaisesRegex(BootstrapPreflightError, "development-only"):
            inspect_bootstrap_environment(
                _environment(
                    JINX_RUNTIME_MANIFEST_PUBLIC_KEY=fixture.read_text(encoding="ascii")
                    .strip()
                )
            )


if __name__ == "__main__":
    unittest.main()
