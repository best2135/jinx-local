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

    def test_general_chat_activates_character_guidance_from_context(self):
        prepared = workflows.prepare(
            "general",
            base_system_prompt="base",
            fallback_model="general-model",
            user_message="hi",
            context="Persona\nYou are Rowan, a curious innkeeper.",
        )
        self.assertTrue(prepared["roleplay_active"])
        self.assertEqual(prepared["turn_mode"], "greeting")
        self.assertIn("active character's voice", prepared["system_prompt"])

    def test_explicit_coding_workflow_wins_over_character_context(self):
        prepared = workflows.prepare(
            "coding",
            base_system_prompt="base",
            fallback_model="general-model",
            user_message="Explain this function.",
            context="Persona\nYou are Rowan, a curious innkeeper.",
        )
        self.assertFalse(prepared["roleplay_active"])
        self.assertIn("senior software engineer", prepared["system_prompt"])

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
        self.assertIn("Match the user's energy", prepared["system_prompt"])
        self.assertIn("do not be artificially terse", prepared["system_prompt"])

    def test_roleplay_greeting_is_warm_without_starting_a_story(self):
        prepared = workflows.prepare(
            "roleplay",
            base_system_prompt="base",
            fallback_model="local-model",
            user_message="hi",
        )
        self.assertEqual(prepared["turn_mode"], "greeting")
        self.assertFalse(prepared["scene_active"])
        self.assertIn("warm, curious", prepared["system_prompt"])
        self.assertIn("Do not start a story", prepared["system_prompt"])
        self.assertNotIn("one or two short sentences", prepared["system_prompt"])

    def test_roleplay_action_follow_up_keeps_scene_active(self):
        prepared = workflows.prepare(
            "roleplay",
            base_system_prompt="base",
            fallback_model="local-model",
            user_message="I open the heavy door.",
            history=[
                {"role": "USER", "message": "Pretend we are in an old castle."},
                {"role": "CHATBOT", "message": "The torches flicker along the stone wall."},
            ],
        )
        self.assertEqual(prepared["turn_mode"], "scene")
        self.assertTrue(prepared["scene_active"])
        self.assertIn("active scene", prepared["system_prompt"])
        self.assertIn("specific present-tense actions", prepared["system_prompt"])

    def test_roleplay_greeting_inside_scene_does_not_reset_to_greeting(self):
        prepared = workflows.prepare(
            "roleplay",
            base_system_prompt="base",
            fallback_model="local-model",
            user_message="hi",
            history=[{"role": "USER", "message": "We are in the castle courtyard."}],
        )
        self.assertEqual(prepared["turn_mode"], "scene")
        self.assertTrue(prepared["scene_active"])

    def test_roleplay_greeting_uses_conversation_branch_without_lore_dump(self):
        prepared = workflows.prepare(
            "roleplay",
            base_system_prompt="base",
            fallback_model="local-model",
            user_message="hi",
            context=(
                "Persona\nYou are Rowan.\n\n"
                "Lorebook\n"
                "- Castle [castle]: ancient stone keep\n"
                "- Space station [space]: orbital station"
            ),
        )
        self.assertEqual(prepared["turn_mode"], "greeting")
        self.assertIn("Do not start a story", prepared["system_prompt"])
        self.assertIn("You are Rowan.", prepared["selected_context"])
        self.assertNotIn("ancient stone keep", prepared["selected_context"])

    def test_context_selection_retrieves_matching_lore(self):
        prepared = workflows.prepare(
            "roleplay",
            base_system_prompt="base",
            fallback_model="local-model",
            user_message="Tell me about the castle.",
            context=(
                "Persona\nYou are Rowan.\n\n"
                "Lorebook\n"
                "- Castle [castle]: ancient stone keep\n"
                "- Space station [space]: orbital station"
            ),
        )
        self.assertEqual(prepared["turn_mode"], "conversation")
        self.assertIn("ancient stone keep", prepared["selected_context"])
        self.assertNotIn("orbital station", prepared["selected_context"])


if __name__ == "__main__":
    unittest.main()
