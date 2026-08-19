import unittest
from unittest.mock import patch

from api import prompt_enhancer


class EnhancePromptTests(unittest.TestCase):
    def test_blank_prompt_is_returned_unchanged_without_calling_ollama(self):
        with patch("api.prompt_enhancer._call_local") as mock_call:
            self.assertEqual(prompt_enhancer.enhance_prompt("   ", "image"), "")
            mock_call.assert_not_called()

    @patch("api.prompt_enhancer._call_local", return_value="a fluffy orange cat, soft studio lighting, 85mm")
    def test_successful_call_returns_the_rewritten_prompt(self, mock_call):
        result = prompt_enhancer.enhance_prompt("a cat", "image")

        self.assertEqual(result, "a fluffy orange cat, soft studio lighting, 85mm")
        args, _ = mock_call.call_args
        history, latest_message, system_prompt, model = args
        self.assertEqual(history, [])
        self.assertEqual(latest_message, "a cat")
        self.assertIn("image", system_prompt)
        self.assertEqual(model, prompt_enhancer._ENHANCER_MODEL)

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_unlisted_model_key_uses_the_default_enhancer_model(self, mock_call):
        prompt_enhancer.enhance_prompt("a cat", "image", "juggernaut")

        model = mock_call.call_args[0][3]
        self.assertEqual(model, prompt_enhancer._ENHANCER_MODEL)

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_nsfw_model_key_uses_the_override_model(self, mock_call):
        prompt_enhancer.enhance_prompt("a cat", "image", "wai_nsfw_illustrious")

        model = mock_call.call_args[0][3]
        self.assertEqual(model, prompt_enhancer._MODEL_OVERRIDES["wai_nsfw_illustrious"])
        self.assertNotEqual(model, prompt_enhancer._ENHANCER_MODEL)

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_nsfw_model_key_uses_the_explicit_system_prompt(self, mock_call):
        # Swapping the model alone isn't enough — the default "image" system
        # prompt only asks for a generically "artistic" rewrite, so even the
        # uncensored model would stay tasteful without this.
        prompt_enhancer.enhance_prompt("a cat", "image", "wai_nsfw_illustrious")

        system_prompt = mock_call.call_args[0][2]
        self.assertEqual(system_prompt, prompt_enhancer._SYSTEM_PROMPTS["image_nsfw"])

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_non_overridden_model_key_uses_the_default_system_prompt(self, mock_call):
        prompt_enhancer.enhance_prompt("a cat", "image", "juggernaut")

        system_prompt = mock_call.call_args[0][2]
        self.assertEqual(system_prompt, prompt_enhancer._SYSTEM_PROMPTS["image"])

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_nsfw_system_prompt_swap_is_scoped_to_image_kind(self, mock_call):
        # The image_nsfw swap is keyed on kind == "image"; a "video" call
        # must keep the default "video" system prompt even if model_key
        # happens to match a _MODEL_OVERRIDES entry.
        prompt_enhancer.enhance_prompt("a cat", "video", "wai_nsfw_illustrious")

        system_prompt = mock_call.call_args[0][2]
        self.assertEqual(system_prompt, prompt_enhancer._SYSTEM_PROMPTS["video"])

    @patch("api.prompt_enhancer._call_local", side_effect=RuntimeError("ollama unreachable"))
    def test_ollama_failure_falls_back_to_the_raw_prompt(self, mock_call):
        self.assertEqual(prompt_enhancer.enhance_prompt("a cat", "video"), "a cat")

    @patch("api.prompt_enhancer._call_local", return_value="   ")
    def test_blank_reply_falls_back_to_the_raw_prompt(self, mock_call):
        self.assertEqual(prompt_enhancer.enhance_prompt("a cat", "image"), "a cat")

    def test_both_kinds_have_a_system_prompt(self):
        self.assertIn("image", prompt_enhancer._SYSTEM_PROMPTS)
        self.assertIn("video", prompt_enhancer._SYSTEM_PROMPTS)

    def test_every_system_prompt_instructs_preserving_named_characters(self):
        # A named character/person must survive the rewrite verbatim instead
        # of being genericized (e.g. "Mikasa Ackerman" -> "a woman") — every
        # prompt kind (including image_nsfw) needs this instruction.
        for kind, text in prompt_enhancer._SYSTEM_PROMPTS.items():
            with self.subTest(kind=kind):
                self.assertIn("names a specific character or person", text)
                self.assertIn("generic description", text)


if __name__ == "__main__":
    unittest.main()
