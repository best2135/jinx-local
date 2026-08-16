import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import capabilities, model_registry
from api.capabilities import Capability, installed_models_for
from api.image_models import MODEL_CHOICES as IMAGE_MODEL_CHOICES
from api.video_models import MODEL_CHOICES as VIDEO_MODEL_CHOICES


class RegistryCapabilityTests(unittest.TestCase):
    """Every registered image/video entry must carry at least one *known*
    Capability value — model_registry.py itself only checks the field's
    shape (list, non-empty) to avoid an import cycle with this module, so
    the enum-membership check belongs here instead."""

    def test_every_image_entry_has_a_known_capability(self):
        known = {c.value for c in Capability}
        for key, profile in IMAGE_MODEL_CHOICES.items():
            capabilities_ = profile.get("capabilities") or []
            self.assertTrue(capabilities_, f"{key} has no capabilities")
            self.assertTrue(set(capabilities_) <= known, f"{key} has an unknown capability: {capabilities_}")

    def test_every_video_entry_has_a_known_capability(self):
        known = {c.value for c in Capability}
        for key, profile in VIDEO_MODEL_CHOICES.items():
            capabilities_ = profile.get("capabilities") or []
            self.assertTrue(capabilities_, f"{key} has no capabilities")
            self.assertTrue(set(capabilities_) <= known, f"{key} has an unknown capability: {capabilities_}")


class LoadRegistryValidationTests(unittest.TestCase):
    def test_load_registry_rejects_an_entry_missing_capabilities(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry_dir = Path(tmp)
            (registry_dir / "broken.json").write_text(json.dumps({"x": {"label": "X"}}))
            original_dir = model_registry._REGISTRY_DIR
            model_registry._REGISTRY_DIR = registry_dir
            try:
                with self.assertRaises(ValueError):
                    model_registry.load_registry("broken")
            finally:
                model_registry._REGISTRY_DIR = original_dir

    def test_load_registry_accepts_an_entry_with_capabilities(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry_dir = Path(tmp)
            (registry_dir / "ok.json").write_text(json.dumps({"x": {"label": "X", "capabilities": ["text_to_image"]}}))
            original_dir = model_registry._REGISTRY_DIR
            model_registry._REGISTRY_DIR = registry_dir
            try:
                data = model_registry.load_registry("ok")
            finally:
                model_registry._REGISTRY_DIR = original_dir
            self.assertEqual(data["x"]["capabilities"], ["text_to_image"])


class InstalledModelsForTests(unittest.TestCase):
    @patch("api.capabilities.models_download.list_models")
    def test_filters_by_capability_and_installed_status(self, mock_list_models):
        def fake_list_models(kind):
            if kind == "image":
                return [
                    {"key": "juggernaut", "label": "Juggernaut XL", "installed": True, "capabilities": ["text_to_image"]},
                    {"key": "flux", "label": "Flux.1 Dev", "installed": False, "capabilities": ["text_to_image"]},
                ]
            return [
                {"key": "wan22", "label": "Wan 2.2 T2V", "installed": True, "capabilities": ["text_to_video"]},
                {"key": "wan22_i2v", "label": "Wan 2.2 I2V", "installed": True, "capabilities": ["image_to_video"]},
            ]

        mock_list_models.side_effect = fake_list_models

        results = installed_models_for(Capability.TEXT_TO_IMAGE)

        self.assertEqual(results, [{"kind": "image", "key": "juggernaut", "label": "Juggernaut XL"}])

    @patch("api.capabilities.models_download.list_chat_models")
    @patch("api.capabilities.models_download.list_models", return_value=[])
    def test_chat_capability_includes_installed_ollama_tags(self, _mock_list_models, mock_list_chat_models):
        mock_list_chat_models.return_value = [{"key": "qwen3.5:9b", "label": "qwen3.5:9b"}]

        results = installed_models_for(Capability.CHAT)

        self.assertEqual(results, [{"kind": "chat", "key": "qwen3.5:9b", "label": "qwen3.5:9b"}])

    @patch("api.capabilities.models_download.list_chat_models")
    @patch("api.capabilities.models_download.list_models", return_value=[])
    def test_chat_capability_degrades_gracefully_when_ollama_is_unreachable(self, _mock_list_models, mock_list_chat_models):
        mock_list_chat_models.side_effect = capabilities.models_download.OllamaUnavailableError("down")

        results = installed_models_for(Capability.CHAT)

        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
