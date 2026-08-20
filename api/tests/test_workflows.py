import unittest

from api import workflows


class WorkflowTests(unittest.TestCase):
    def test_unknown_workflow_is_rejected(self):
        with self.assertRaises(ValueError):
            workflows.normalize_workflow("marketing")

    def test_mode_routes_to_matching_installed_model(self):
        prepared = workflows.prepare(
            "coding",
            base_system_prompt="base",
            fallback_model="general-model",
            installed_models=[
                {"key": "general-model", "installed": True},
                {"key": "deepseek-coder:6.7b", "installed": True},
            ],
        )
        self.assertEqual(prepared["model"], "deepseek-coder:6.7b")
        self.assertIn("senior software engineer", prepared["system_prompt"])

    def test_general_mode_keeps_fallback_when_it_is_installed(self):
        prepared = workflows.prepare(
            "general",
            base_system_prompt="base",
            fallback_model="general-model",
            installed_models=[{"key": "general-model", "installed": True}],
        )
        self.assertEqual(prepared["model"], "general-model")
        self.assertEqual(prepared["system_prompt"], "base")

    def test_roleplay_prefers_open_roleplay_capability(self):
        prepared = workflows.prepare(
            "roleplay",
            base_system_prompt="base",
            fallback_model="llama3.2:1b",
            installed_models=[
                {"key": "llama3.2:1b", "installed": True, "capabilities": ["chat", "education"]},
                {
                    "key": "gemma-3-1b-it-heretic:latest",
                    "installed": True,
                    "capabilities": ["chat", "roleplay", "open-roleplay"],
                },
            ],
        )
        self.assertEqual(prepared["model"], "gemma-3-1b-it-heretic:latest")

    def test_roleplay_prompt_uses_direct_first_person_conversation(self):
        prepared = workflows.prepare(
            "roleplay",
            base_system_prompt="You are Rowan.",
            fallback_model="local-model",
            installed_models=[{"key": "local-model", "installed": True}],
        )
        self.assertIn("first person", prepared["system_prompt"])
        self.assertIn("address the user directly as you", prepared["system_prompt"])
        self.assertIn("never as a character whose speech", prepared["system_prompt"])


if __name__ == "__main__":
    unittest.main()
