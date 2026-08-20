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


if __name__ == "__main__":
    unittest.main()
