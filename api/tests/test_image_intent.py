import unittest

from api.image_intent import route_image_intent


class ImageIntentTests(unittest.TestCase):
    def test_positive_image_generation_intent(self):
        self.assertEqual(
            route_image_intent("generate an image of a neon cyberpunk city").route,
            "image_generate",
        )
        self.assertEqual(
            route_image_intent("draw a FastAPI authorization diagram").route,
            "image_generate",
        )

    def test_negative_non_generation_intent(self):
        self.assertEqual(route_image_intent("what is image generation?").route, "chat")
        self.assertEqual(route_image_intent("how do diffusion models work?").route, "chat")
        self.assertEqual(route_image_intent("explain how to design a UI").route, "chat")

    def test_image_edit_intent_requires_an_attachment(self):
        self.assertEqual(
            route_image_intent("redesign this screenshot to improve spacing", has_attachments=True).route,
            "image_edit",
        )
        self.assertEqual(
            route_image_intent("redesign this screenshot to improve spacing").route,
            "chat",
        )

    def test_attachment_without_edit_intent_stays_chat(self):
        self.assertEqual(route_image_intent("what's wrong with this UI?", has_attachments=True).route, "chat")
        self.assertEqual(route_image_intent("what do you think of this design?", has_attachments=True).route, "chat")

    def test_explicit_modes_are_deterministic(self):
        self.assertEqual(route_image_intent("anything", explicit_mode="image_generate").route, "image_generate")
        self.assertEqual(route_image_intent("anything", explicit_mode="image_edit").route, "chat")
        self.assertEqual(
            route_image_intent("anything", has_attachments=True, explicit_mode="image_edit").route,
            "image_edit",
        )


if __name__ == "__main__":
    unittest.main()
