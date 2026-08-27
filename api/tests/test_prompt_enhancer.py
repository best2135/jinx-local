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
        self.assertEqual(mock_call.call_args.kwargs["keep_alive"], 0)

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_unlisted_model_key_uses_the_default_enhancer_model(self, mock_call):
        prompt_enhancer.enhance_prompt("a cat", "image", "juggernaut")

        model = mock_call.call_args[0][3]
        self.assertEqual(model, prompt_enhancer._ENHANCER_MODEL)

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_nsfw_model_key_uses_the_uncensored_enhancer_model(self, mock_call):
        prompt_enhancer.enhance_prompt("a cat", "image", "wai_nsfw_illustrious")

        model = mock_call.call_args[0][3]
        self.assertEqual(model, prompt_enhancer._MODEL_OVERRIDES["wai_nsfw_illustrious"])
        self.assertEqual(model, prompt_enhancer._ENHANCER_MODEL)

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
    def test_nsfw_system_prompt_swap_also_applies_to_video_kind(self, mock_call):
        # image_to_video ("quick animate") passes the *source image's*
        # model_key here even though the actual generation uses a wan22_*
        # i2v model — an NSFW-sourced image must still route to the
        # uncensored enhancer + video_nsfw prompt for its video rewrite.
        prompt_enhancer.enhance_prompt("a cat", "video", "wai_nsfw_illustrious")

        model = mock_call.call_args[0][3]
        system_prompt = mock_call.call_args[0][2]
        self.assertEqual(model, prompt_enhancer._MODEL_OVERRIDES["wai_nsfw_illustrious"])
        self.assertEqual(system_prompt, prompt_enhancer._SYSTEM_PROMPTS["video_nsfw"])

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_nsfw_system_prompt_swap_falls_back_when_no_nsfw_variant_exists(self, mock_call):
        # A hypothetical overridden model_key for a kind with no "{kind}_nsfw"
        # entry must still fall back to that kind's default system prompt,
        # not raise a KeyError.
        fake_prompts = {**prompt_enhancer._SYSTEM_PROMPTS, "widget": "widget system prompt"}
        with (
            patch.dict(prompt_enhancer._MODEL_OVERRIDES, {"some_model": "some-uncensored-model"}),
            patch.dict(prompt_enhancer._SYSTEM_PROMPTS, fake_prompts, clear=True),
        ):
            prompt_enhancer.enhance_prompt("a cat", "widget", "some_model")

        system_prompt = mock_call.call_args[0][2]
        self.assertEqual(system_prompt, "widget system prompt")

    @patch("api.prompt_enhancer._call_local", side_effect=RuntimeError("ollama unreachable"))
    def test_ollama_failure_falls_back_to_the_raw_prompt(self, mock_call):
        self.assertEqual(prompt_enhancer.enhance_prompt("a cat", "video"), "a cat")

    @patch("api.prompt_enhancer._call_local", return_value="   ")
    def test_blank_reply_falls_back_to_the_raw_prompt(self, mock_call):
        self.assertEqual(prompt_enhancer.enhance_prompt("a cat", "image"), "a cat")

    def test_both_kinds_have_a_system_prompt(self):
        self.assertIn("image", prompt_enhancer._SYSTEM_PROMPTS)
        self.assertIn("video", prompt_enhancer._SYSTEM_PROMPTS)

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_image_scene_kind_uses_its_own_stricter_system_prompt(self, mock_call):
        # A chat-visuals-authored <image_prompt> directive is already a
        # complete, context-accurate scene description — it must not be run
        # through the generic "image" prompt, which explicitly invites
        # filling in implicit detail (the source of the "random scene" bug).
        prompt_enhancer.enhance_prompt("a cat", "image_scene", "juggernaut")

        system_prompt = mock_call.call_args[0][2]
        self.assertEqual(system_prompt, prompt_enhancer._SYSTEM_PROMPTS["image_scene"])
        self.assertNotEqual(system_prompt, prompt_enhancer._SYSTEM_PROMPTS["image"])

    @patch("api.prompt_enhancer._call_local", return_value="enhanced")
    def test_image_scene_kind_also_gets_the_nsfw_swap(self, mock_call):
        prompt_enhancer.enhance_prompt("a cat", "image_scene", "wai_nsfw_illustrious")

        system_prompt = mock_call.call_args[0][2]
        self.assertEqual(system_prompt, prompt_enhancer._SYSTEM_PROMPTS["image_scene_nsfw"])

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
