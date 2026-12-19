import unittest

from api import chat_visuals


class SceneGenerationPromptTests(unittest.TestCase):
    def test_includes_recent_history_and_stays_bounded(self):
        history = [
            {"role": "USER", "message": "We enter the tavern."},
            {"role": "CHATBOT", "message": "The fire crackles warmly."},
        ]
        prompt = chat_visuals.scene_generation_prompt(history)
        self.assertIn("tavern", prompt)
        self.assertIn("fire crackles", prompt)
        self.assertLessEqual(len(prompt), chat_visuals.IMAGE_PROMPT_MAX_LENGTH)

    def test_falls_back_to_bare_character_fields_without_character_context(self):
        character = {"name": "Mara", "role": "Guide", "backstory": "Local guide", "style_instructions": ""}
        prompt = chat_visuals.scene_generation_prompt([], character)
        self.assertIn("Mara", prompt)
        self.assertIn("Guide", prompt)

    def test_uses_the_richer_character_context_when_provided(self):
        # api.character_store.compile_character_context's output (profile +
        # durable memory + relevant lore) — the caller resolves this async,
        # so it's threaded through as an opaque precompiled string here.
        character = {"name": "Mara", "role": "Guide", "backstory": "", "style_instructions": ""}
        context = "Character name: Mara\n\nDurable memory:\n- Mara fears open water."
        prompt = chat_visuals.scene_generation_prompt([], character, character_context=context)
        self.assertIn("fears open water", prompt)

    def test_includes_current_scene_state_when_provided(self):
        prompt = chat_visuals.scene_generation_prompt(
            [], None, scene_summary="They are sheltering from the rain under a tavern awning."
        )
        self.assertIn("sheltering from the rain", prompt)

    def test_scene_state_and_recent_history_both_survive_together(self):
        history = [{"role": "USER", "message": "We keep walking."}]
        prompt = chat_visuals.scene_generation_prompt(
            history, None, scene_summary="It is raining heavily."
        )
        self.assertIn("raining heavily", prompt)
        self.assertIn("keep walking", prompt)

    def test_stays_bounded_with_a_long_character_context_and_scene_summary(self):
        prompt = chat_visuals.scene_generation_prompt(
            [{"role": "USER", "message": "x" * 500}],
            {"name": "Mara"},
            character_context="profile " * 400,
            scene_summary="scene " * 400,
        )
        self.assertLessEqual(len(prompt), chat_visuals.IMAGE_PROMPT_MAX_LENGTH)


class ExtractImagePromptTests(unittest.TestCase):
    def test_extracts_and_strips_the_directive(self):
        visible, prompt = chat_visuals.extract_image_prompt(
            "Here we go.\n<image_prompt>a lantern-lit room</image_prompt>"
        )
        self.assertEqual(visible, "Here we go.")
        self.assertEqual(prompt, "a lantern-lit room")

    def test_no_directive_returns_none(self):
        visible, prompt = chat_visuals.extract_image_prompt("Just talking.")
        self.assertEqual(visible, "Just talking.")
        self.assertIsNone(prompt)

    def test_only_the_last_directive_is_used(self):
        _visible, prompt = chat_visuals.extract_image_prompt(
            "<image_prompt>first</image_prompt> then <image_prompt>second</image_prompt>"
        )
        self.assertEqual(prompt, "second")

    def test_directive_is_truncated_to_the_max_length(self):
        long_directive = "a " * 2000
        _visible, prompt = chat_visuals.extract_image_prompt(f"<image_prompt>{long_directive}</image_prompt>")
        self.assertLessEqual(len(prompt), chat_visuals.IMAGE_PROMPT_MAX_LENGTH)


if __name__ == "__main__":
    unittest.main()
