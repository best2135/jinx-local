import asyncio
import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from api import desktop_handshake
from api.main import desktop_handshake_route


class DesktopHandshakeRouteTests(unittest.TestCase):
    def test_returns_versioned_health_and_capability_contract(self):
        snapshot = {
            "gpu": [],
            "containers": [
                {"name": "api", "status": "healthy"},
                {"name": "ollama", "status": "healthy"},
                {"name": "comfyui", "status": "down"},
            ],
        }
        with patch("api.main.INTERNAL_SECRET", "expected-secret"), patch(
            "api.main.system_health.get_health_snapshot", return_value=snapshot
        ):
            response = asyncio.run(desktop_handshake_route("expected-secret"))

        self.assertEqual(response.contract_version, 1)
        self.assertEqual(response.api_version, desktop_handshake.API_VERSION)
        self.assertEqual(response.runtime_manifest_version, desktop_handshake.RUNTIME_MANIFEST_VERSION)
        self.assertEqual(response.components["api"].status, "healthy")
        self.assertEqual(response.components["ollama"].status, "healthy")
        self.assertEqual(response.components["comfyui"].status, "unavailable")
        self.assertEqual(response.capabilities["chat"].status, "supported")
        self.assertEqual(response.capabilities["image"].status, "unavailable")
        self.assertEqual(response.capabilities["video"].status, "unavailable")

    def test_preserves_internal_secret_authentication(self):
        with patch("api.main.INTERNAL_SECRET", "expected-secret"):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(desktop_handshake_route("wrong-secret"))

        self.assertEqual(raised.exception.status_code, 401)

    def test_api_version_cannot_be_overridden_by_launch_environment(self):
        with patch.dict(os.environ, {"JINX_API_VERSION": "attacker-controlled"}):
            response = desktop_handshake.get_handshake({"containers": []})

        self.assertEqual(response.api_version, "0.1.0")
        self.assertEqual(response.api_version, desktop_handshake.API_VERSION)


if __name__ == "__main__":
    unittest.main()
