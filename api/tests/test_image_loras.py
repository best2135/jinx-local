import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import db, image_loras, image_models


class ImageLoraLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()
        self.installed = {"characters/hero.safetensors": Path(self.temp_dir.name) / "hero.safetensors"}
        self.files_patcher = patch("api.image_loras._installed_files", return_value=self.installed)
        self.files_patcher.start()

    def tearDown(self):
        self.files_patcher.stop()
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def _configured(self, family: str = "illustrious", triggers=None) -> dict:
        item = image_loras.list_loras(image_models.MODEL_CHOICES)[0]
        return image_loras.update_lora(
            item["id"],
            label="Hero",
            family=family,
            trigger_words=triggers or ["hero_token"],
            default_strength=0.8,
            model_choices=image_models.MODEL_CHOICES,
        )

    def test_resolves_compatible_stack_and_rejects_wrong_family(self):
        item = self._configured()
        stack = image_loras.resolve_stack(
            "wai_nsfw_illustrious",
            [{"id": item["id"], "strength": 0.65}],
            image_models.MODEL_CHOICES,
        )

        self.assertEqual(stack[0].file_name, "characters/hero.safetensors")
        self.assertEqual(stack[0].strength_model, 0.65)
        with self.assertRaisesRegex(ValueError, "not sdxl"):
            image_loras.resolve_stack(
                "base", [{"id": item["id"]}], image_models.MODEL_CHOICES
            )

    def test_graph_order_triggers_and_provenance_use_logical_ids(self):
        first = self._configured(triggers=["hero_token"])
        self.installed["styles/ink.safetensors"] = Path(self.temp_dir.name) / "ink.safetensors"
        items = image_loras.list_loras(image_models.MODEL_CHOICES)
        second = next(item for item in items if item["id"] != first["id"])
        second = image_loras.update_lora(
            second["id"],
            label="Ink",
            family="illustrious",
            trigger_words=["ink_style"],
            default_strength=0.5,
            model_choices=image_models.MODEL_CHOICES,
        )
        stack = image_loras.resolve_stack(
            "wai_nsfw_illustrious",
            [{"id": first["id"], "strength": 0.7}, {"id": second["id"], "strength": 0.4}],
            image_models.MODEL_CHOICES,
        )
        graph, params = image_models._workflow(
            "portrait", 123, "wai_nsfw_illustrious", lora_stack=stack
        )

        self.assertEqual(graph["20"]["inputs"]["lora_name"], "characters/hero.safetensors")
        self.assertEqual(graph["21"]["inputs"]["model"], ["20", 0])
        self.assertEqual(graph["3"]["inputs"]["model"], ["21", 0])
        self.assertEqual(
            image_loras.restore_trigger_words("portrait", stack),
            "portrait, hero_token, ink_style",
        )
        self.assertEqual([item["id"] for item in params["lora_plan"]["stack"]], [first["id"], second["id"]])
        self.assertNotIn("file_name", params["lora_plan"]["stack"][0])

    def test_regional_loras_build_area_conditioning_and_combine(self):
        first = self._configured(triggers=["sakura_triggers"])
        self.installed["characters/ino.safetensors"] = Path(self.temp_dir.name) / "ino.safetensors"
        items = image_loras.list_loras(image_models.MODEL_CHOICES)
        second = next(item for item in items if item["id"] != first["id"])
        second = image_loras.update_lora(
            second["id"],
            label="Ino",
            family="illustrious",
            trigger_words=["ino_triggers"],
            default_strength=0.75,
            model_choices=image_models.MODEL_CHOICES,
        )
        stack = image_loras.resolve_stack(
            "wai_nsfw_illustrious",
            [
                {"id": first["id"], "strength": 0.8, "region": "left"},
                {"id": second["id"], "strength": 0.75, "region": "right"},
            ],
            image_models.MODEL_CHOICES,
        )
        self.assertEqual(stack[0].region, "left")
        self.assertEqual(stack[1].region, "right")

        # Global prompt does not get polluted with regional triggers
        self.assertEqual(image_loras.restore_trigger_words("2girls", stack), "2girls")

        graph, params = image_models._workflow(
            "2girls", 456, "wai_nsfw_illustrious", lora_stack=stack
        )

        # Regional conditioning nodes present
        area_nodes = [n for n in graph.values() if n.get("class_type") == "ConditioningSetAreaPercentage"]
        combine_nodes = [n for n in graph.values() if n.get("class_type") == "ConditioningCombine"]
        self.assertEqual(len(area_nodes), 2)
        self.assertEqual(len(combine_nodes), 2)
        self.assertEqual(area_nodes[0]["inputs"]["x"], 0.0)
        self.assertEqual(area_nodes[1]["inputs"]["x"], 0.45)
        self.assertEqual(params["lora_plan"]["stack"][0]["region"], "left")
        self.assertEqual(params["lora_plan"]["stack"][1]["region"], "right")

    def test_character_defaults_are_family_keyed_and_returned_with_character(self):
        item = self._configured()
        character = db.create_character(
            "local",
            name="Hero",
            role="Companion",
            goal="Stay consistent",
            backstory="",
            style_instructions="",
            model_override=None,
            allow_web_search=False,
            allow_web_fetch=False,
            allowed_mcp_urls=[],
            lora_defaults={"illustrious": [{"id": item["id"], "strength": 0.8}]},
        )

        self.assertEqual(character["lora_defaults"]["illustrious"][0]["id"], item["id"])
        stored = db.get_character(character["id"], "local")
        self.assertEqual(stored["lora_defaults"], character["lora_defaults"])


if __name__ == "__main__":
    unittest.main()

