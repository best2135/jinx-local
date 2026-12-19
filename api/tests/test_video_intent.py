import unittest

from api.video_intent import route_video_intent


class VideoIntentTests(unittest.TestCase):
    def test_positive_video_generation_intent(self):
        self.assertTrue(route_video_intent("create a video of a moonlit city").generate)
        self.assertTrue(route_video_intent("animate a short clip of this scene").generate)

    def test_explanations_stay_chat(self):
        self.assertFalse(route_video_intent("how does video generation work?").generate)
        self.assertFalse(route_video_intent("explain animation models").generate)

    def test_explicit_mode_wins(self):
        self.assertTrue(route_video_intent("anything", explicit=True).generate)


if __name__ == "__main__":
    unittest.main()
