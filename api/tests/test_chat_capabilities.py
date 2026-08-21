import unittest

from api.chat_capabilities import infer_chat_capabilities


class ChatCapabilityTests(unittest.TestCase):
    def test_heretic_tag_is_open_roleplay_capable(self):
        capabilities = infer_chat_capabilities("gemma-3-1b-it-heretic:latest")
        self.assertEqual(capabilities[0], "chat")
        self.assertIn("roleplay", capabilities)
        self.assertIn("open-roleplay", capabilities)

    def test_general_llama_tag_does_not_claim_open_roleplay(self):
        capabilities = infer_chat_capabilities("llama3.2:1b")
        self.assertIn("education", capabilities)
        self.assertNotIn("open-roleplay", capabilities)


if __name__ == "__main__":
    unittest.main()
