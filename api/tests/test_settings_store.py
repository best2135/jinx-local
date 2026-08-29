import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from api import db, model_catalog, settings_store
from api.main import McpServerConfig, SettingsUpdateRequest, update_settings


class SettingsCredentialBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="jinx-settings-store-")
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def test_desktop_settings_never_queries_or_seeds_hf_token(self):
        values = {
            "assistant_name": "Jinx",
            "assistant_tagline": "local",
            "system_prompt": "be useful",
            "chat_model": "qwen",
            "image_model": "sdxl",
            "video_model": "wan",
            "internet_enabled": "false",
            "mcp_servers": "[]",
            "tool_router_model": "qwen3.5:9b",
            "default_character_id": "",
        }
        with patch.dict(os.environ, {settings_store.DESKTOP_RUNTIME_ENV: "1"}, clear=False), patch.object(
            db, "get_settings", return_value=values
        ) as get_settings:
            result = asyncio.run(settings_store.get_assistant_settings())
        self.assertNotIn("hf_token", get_settings.call_args.args[0])
        self.assertEqual(result["hf_token"], "")

        with patch.dict(os.environ, {settings_store.DESKTOP_RUNTIME_ENV: "1"}, clear=False), patch.object(
            db, "seed_setting_defaults"
        ) as seed:
            asyncio.run(settings_store.ensure_defaults())
        self.assertNotIn("hf_token", seed.call_args.args[0])

    def test_desktop_download_credential_uses_only_native_process_injection(self):
        with patch.dict(
            os.environ,
            {
                settings_store.DESKTOP_RUNTIME_ENV: "1",
                settings_store.DESKTOP_HF_TOKEN_ENV: "hf-injected",
            },
            clear=False,
        ), patch.object(db, "get_settings") as get_settings:
            self.assertEqual(settings_store.get_download_hf_token(), "hf-injected")
        get_settings.assert_not_called()

        with patch.dict(os.environ, {settings_store.DESKTOP_RUNTIME_ENV: "1"}, clear=False), patch.object(
            db, "set_settings"
        ) as set_settings:
            with self.assertRaises(settings_store.DesktopCredentialInjectionUnavailable):
                asyncio.run(settings_store.set_hf_token("hf-secret"))
        set_settings.assert_not_called()

        with patch.dict(os.environ, {settings_store.DESKTOP_RUNTIME_ENV: "1"}, clear=False), patch.object(
            db, "get_settings"
        ) as get_settings:
            with self.assertRaises(settings_store.DesktopCredentialInjectionUnavailable):
                asyncio.run(settings_store.get_hf_token())
        get_settings.assert_not_called()

    def test_self_hosted_download_credential_keeps_sqlite_compatibility(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            db, "get_settings", return_value={"hf_token": " hf-local "}
        ) as get_settings:
            self.assertEqual(settings_store.get_download_hf_token(), "hf-local")
        get_settings.assert_called_once_with(["hf_token"])

    def test_mcp_credential_references_are_opaque_and_bounded(self):
        self.assertEqual(
            settings_store.normalize_mcp_servers(
                [{"name": "Docs", "url": "https://example.test/mcp", "credential_ref": "docs-prod"}]
            ),
            [{"name": "Docs", "url": "https://example.test/mcp", "enabled": False, "credential_ref": "docs-prod"}],
        )
        with self.assertRaisesRegex(ValueError, "credential reference"):
            settings_store.normalize_mcp_servers(
                [{"name": "Docs", "url": "https://example.test/mcp", "credential_ref": "../secret"}]
            )

    def test_desktop_settings_route_omits_hf_token_write_and_returns_empty_field(self):
        request = SettingsUpdateRequest(
            name="Jinx",
            tagline="local",
            system_prompt="be useful",
            chat_model="qwen",
            image_model="",
            video_model="",
            internet_enabled=False,
            mcp_servers=[McpServerConfig(name="Docs", url="https://example.test/mcp", credential_ref="docs")],
            tool_router_model="router",
        )
        result_settings = {
            "name": "Jinx",
            "tagline": "local",
            "system_prompt": "be useful",
            "hf_token": "",
            "chat_model": "qwen",
            "image_model": "",
            "video_model": "",
            "internet_enabled": False,
            "mcp_servers": [{"name": "Docs", "url": "https://example.test/mcp", "enabled": True, "credential_ref": "docs"}],
            "tool_router_model": "router",
            "default_character_id": None,
        }
        with patch.dict(os.environ, {settings_store.DESKTOP_RUNTIME_ENV: "1"}, clear=False), patch(
            "api.main.INTERNAL_SECRET", "secret"
        ), patch("api.main.storage.desktop_mode", return_value=True), patch(
            "api.main.settings_store.set_assistant_settings", new_callable=AsyncMock
        ), patch(
            "api.main.settings_store.set_generation_models", new_callable=AsyncMock
        ), patch(
            "api.main.settings_store.set_internet_settings", new_callable=AsyncMock
        ), patch(
            "api.main.settings_store.set_hf_token", new_callable=AsyncMock
        ) as set_hf_token, patch(
            "api.main.settings_store.get_assistant_settings", new_callable=AsyncMock, return_value=result_settings
        ), patch(
            "api.main.models_download.resolve_installed_chat_model", return_value="router"
        ), patch(
            "api.main.models_download.chat_model_supports", return_value=True
        ):
            result = asyncio.run(update_settings(request, "secret"))

        self.assertEqual(result.hf_token, "")
        self.assertEqual(result.mcp_servers[0].credential_ref, "docs")
        set_hf_token.assert_not_called()


class ModelCatalogCredentialBoundaryTests(unittest.TestCase):
    def test_desktop_catalog_fails_closed_without_injection_and_never_reads_sqlite(self):
        entry = {"acquisition": {"mode": "gated-user-authorized"}, "source": {"provider": "huggingface"}}
        with patch.dict(os.environ, {settings_store.DESKTOP_RUNTIME_ENV: "1"}, clear=False), patch.object(
            db, "get_settings"
        ) as get_settings:
            with self.assertRaises(model_catalog.ModelCatalogAuthorizationError):
                model_catalog._token_for_entry(entry)
        get_settings.assert_not_called()

    def test_desktop_catalog_accepts_only_the_injected_process_credential(self):
        entry = {"acquisition": {"mode": "gated-user-authorized"}, "source": {"provider": "huggingface"}}
        with patch.dict(
            os.environ,
            {
                settings_store.DESKTOP_RUNTIME_ENV: "1",
                settings_store.DESKTOP_HF_TOKEN_ENV: "hf-injected",
            },
            clear=False,
        ):
            self.assertEqual(model_catalog._token_for_entry(entry), "hf-injected")


if __name__ == "__main__":
    unittest.main()
