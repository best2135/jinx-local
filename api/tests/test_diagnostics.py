import asyncio
import io
import unittest
import zipfile
from unittest.mock import patch

from fastapi import HTTPException

from api import diagnostics
from api.main import diagnostics_route, diagnostics_support_bundle_route


class DiagnosticsPrivacyTests(unittest.TestCase):
    def test_recent_failure_detail_is_bounded_and_sanitized(self):
        with patch(
            "api.diagnostics._failure_rows",
            return_value=[
                {
                    "id": "job-1",
                    "kind": "image",
                    "status": "error",
                    "error": (
                        "prompt=PRIVATE_PROMPT token=PRIVATE_TOKEN "
                        "path=/home/user/private/file.safetensors"
                    ),
                    "updated_at": "2026-08-29T00:00:00Z",
                }
            ],
        ):
            failures = diagnostics.get_recent_failures()

        self.assertEqual(len(failures), 1)
        self.assertNotIn("PRIVATE_PROMPT", failures[0].message)
        self.assertNotIn("PRIVATE_TOKEN", failures[0].message)
        self.assertNotIn("/home/user", failures[0].message)
        self.assertIn("<redacted>", failures[0].message)
        self.assertLessEqual(len(failures[0].message), diagnostics.MAX_FAILURE_MESSAGE_LENGTH)

    def test_credential_manager_targets_are_not_exported(self):
        safe = diagnostics._safe_text(
            r"credential target Jinx\Credentials\v1\hfdefault secret=PRIVATE_SECRET",
            fallback="fallback",
        )
        self.assertNotIn(r"Jinx\Credentials\v1\hfdefault", safe)
        self.assertNotIn("PRIVATE_SECRET", safe)

    def test_support_bundle_contains_only_reviewable_metadata(self):
        snapshot = {
            "gpu": [],
            "containers": [
                {"name": "api", "status": "healthy"},
                {"name": "ollama", "status": "healthy"},
                {"name": "comfyui", "status": "down"},
            ],
        }
        with patch(
            "api.diagnostics._failure_rows",
            return_value=[
                {
                    "id": "job-2",
                    "kind": "video",
                    "status": "interrupted",
                    "error": "prompt=PRIVATE_PROMPT secret=PRIVATE_SECRET",
                    "updated_at": "2026-08-29T00:00:00Z",
                }
            ],
        ):
            payload, filename = diagnostics.build_support_bundle(snapshot)

        self.assertTrue(filename.startswith("jinx-support-"))
        self.assertTrue(filename.endswith(".zip"))
        with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
            self.assertEqual(set(bundle.namelist()), {"manifest.json", "diagnostics.json"})
            text = "\n".join(bundle.read(name).decode("utf-8") for name in bundle.namelist())

        self.assertNotIn("PRIVATE_PROMPT", text)
        self.assertNotIn("PRIVATE_SECRET", text)
        self.assertNotIn("jinx.db", text)
        self.assertNotIn(".safetensors", text)
        self.assertIn("credentials and tokens", text)
        self.assertIn("bounded, sanitized terminal job summaries", text)


class DiagnosticsRouteTests(unittest.TestCase):
    def test_diagnostics_route_requires_internal_secret(self):
        with patch("api.main.INTERNAL_SECRET", "expected-secret"):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(diagnostics_route("wrong-secret"))

        self.assertEqual(raised.exception.status_code, 401)

    def test_diagnostics_route_returns_typed_snapshot(self):
        snapshot = {
            "gpu": [],
            "containers": [
                {"name": "api", "status": "healthy"},
                {"name": "ollama", "status": "healthy"},
                {"name": "comfyui", "status": "down"},
            ],
        }
        with patch("api.main.INTERNAL_SECRET", "expected-secret"), patch(
            "api.main.diagnostics.get_diagnostics", return_value=diagnostics.get_diagnostics(snapshot)
        ):
            result = asyncio.run(diagnostics_route("expected-secret"))

        self.assertEqual(result.contract_version, 1)
        self.assertEqual(result.handshake.capabilities["chat"].status, "supported")
        self.assertEqual(result.handshake.capabilities["image"].status, "unavailable")
        self.assertEqual(result.health.services[-1].status, "unavailable")
        self.assertTrue(any(action.status == "unavailable" for action in result.actions))

    def test_support_bundle_route_requires_internal_secret(self):
        with patch("api.main.INTERNAL_SECRET", "expected-secret"):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(diagnostics_support_bundle_route("wrong-secret"))

        self.assertEqual(raised.exception.status_code, 401)

    def test_support_bundle_route_returns_download_headers(self):
        with patch("api.main.INTERNAL_SECRET", "expected-secret"), patch(
            "api.main.diagnostics.build_support_bundle", return_value=(b"zip-bytes", "jinx-support-test.zip")
        ):
            response = asyncio.run(diagnostics_support_bundle_route("expected-secret"))

        self.assertEqual(response.media_type, "application/zip")
        self.assertEqual(response.headers["content-length"], "9")
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="jinx-support-test.zip"')


if __name__ == "__main__":
    unittest.main()
