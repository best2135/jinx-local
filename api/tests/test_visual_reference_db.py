"""Persisted-state half of the visual-reference feature — see
test_visual_reference.py for api.visual_reference's pure resolution logic."""
import tempfile
import unittest
from pathlib import Path

from api import db


class VisualReferenceDbTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def create_character(self, user_id: str = "local-user", name: str = "Nyx") -> dict:
        return db.create_character(
            user_id,
            name=name,
            role="A patient guide",
            goal="Help the user",
            backstory="Lives in the local machine.",
            style_instructions="Be concise.",
            model_override=None,
            allow_web_search=False,
            allow_web_fetch=False,
            allowed_mcp_urls=[],
        )

    def test_new_session_has_no_visual_reference(self):
        session_id = db.create_session("local-user")
        self.assertIsNone(db.get_visual_reference(session_id, "local-user"))
        self.assertIsNone(db.get_session(session_id, "local-user")["visual_reference"])

    def test_set_and_get_visual_reference_round_trips(self):
        session_id = db.create_session("local-user")
        reference = {
            "type": "generated_image",
            "generation_id": "gen-1",
            "character_id": None,
            "model": "juggernaut",
            "method": "chat_scene",
            "session_id": session_id,
            "created_at": "2026-01-01T00:00:00Z",
        }
        self.assertTrue(db.set_visual_reference(session_id, "local-user", reference))
        self.assertEqual(db.get_visual_reference(session_id, "local-user"), reference)
        self.assertEqual(db.get_session(session_id, "local-user")["visual_reference"], reference)

    def test_set_visual_reference_is_owner_scoped(self):
        session_id = db.create_session("local-user")
        self.assertFalse(
            db.set_visual_reference(session_id, "someone-else", {"type": "generated_image"})
        )
        self.assertIsNone(db.get_visual_reference(session_id, "someone-else"))
        self.assertIsNone(db.get_visual_reference(session_id, "local-user"))

    def test_a_later_generated_image_overwrites_an_earlier_one(self):
        session_id = db.create_session("local-user")
        db.set_visual_reference(session_id, "local-user", {"type": "generated_image", "generation_id": "gen-1"})
        db.set_visual_reference(session_id, "local-user", {"type": "generated_image", "generation_id": "gen-2"})
        self.assertEqual(db.get_visual_reference(session_id, "local-user")["generation_id"], "gen-2")

    def test_full_branch_inherits_the_latest_generated_image_reference(self):
        character = self.create_character()
        session_id = db.create_session("local-user", character_id=character["id"])
        db.append_turn(session_id, "USER", "Let's begin.")
        db.append_turn(
            session_id, "CHATBOT", "A scene appears.",
            {"kind": "image", "generation_id": "gen-1", "prompt": "a scene", "model": "juggernaut", "source": "chat_scene"},
        )

        branch = db.branch_session(session_id, "local-user")

        reference = db.get_visual_reference(branch["id"], "local-user")
        self.assertEqual(reference["type"], "generated_image")
        self.assertEqual(reference["generation_id"], "gen-1")
        self.assertEqual(reference["model"], "juggernaut")
        self.assertEqual(reference["method"], "chat_scene")
        self.assertEqual(reference["character_id"], character["id"])
        self.assertEqual(reference["session_id"], branch["id"])

    def test_partial_branch_before_any_image_has_no_reference(self):
        session_id = db.create_session("local-user")
        db.append_turn(session_id, "USER", "First message.")
        db.append_turn(session_id, "CHATBOT", "First reply, no image yet.")
        db.append_turn(session_id, "USER", "Second message.")
        db.append_turn(
            session_id, "CHATBOT", "Here's the scene.",
            {"kind": "image", "generation_id": "gen-1", "prompt": "a scene", "model": "juggernaut", "source": "chat_scene"},
        )

        # Cut the branch off before the image-bearing turn (indices are
        # zero-based message positions: 0=USER, 1=CHATBOT no image).
        branch = db.branch_session(session_id, "local-user", message_index=1)

        self.assertIsNone(db.get_visual_reference(branch["id"], "local-user"))

    def test_partial_branch_after_the_image_still_inherits_it(self):
        session_id = db.create_session("local-user")
        db.append_turn(session_id, "USER", "First message.")
        db.append_turn(
            session_id, "CHATBOT", "Here's the scene.",
            {"kind": "image", "generation_id": "gen-1", "prompt": "a scene", "model": "juggernaut", "source": "chat_scene"},
        )
        db.append_turn(session_id, "USER", "Third message.")
        db.append_turn(session_id, "CHATBOT", "Fourth message, a later different image.")

        branch = db.branch_session(session_id, "local-user", message_index=1)

        reference = db.get_visual_reference(branch["id"], "local-user")
        self.assertEqual(reference["generation_id"], "gen-1")

    def test_branch_taken_before_any_image_leaves_reference_unset(self):
        session_id = db.create_session("local-user")
        db.append_turn(session_id, "USER", "Hello")
        db.append_turn(session_id, "CHATBOT", "Hi there, no image at all.")

        branch = db.branch_session(session_id, "local-user")

        self.assertIsNone(db.get_visual_reference(branch["id"], "local-user"))

    def test_user_uploaded_image_attachment_does_not_become_a_branch_reference(self):
        # Only a CHATBOT-authored generated-image attachment counts; a plain
        # USER upload must never be picked up as a visual reference.
        session_id = db.create_session("local-user")
        db.append_turn(
            session_id, "USER", "Here's a photo.",
            {"kind": "input_images", "images": [{"name": "photo.png", "mime_type": "image/png"}]},
        )
        db.append_turn(session_id, "CHATBOT", "Nice photo, no image generated.")

        branch = db.branch_session(session_id, "local-user")

        self.assertIsNone(db.get_visual_reference(branch["id"], "local-user"))


if __name__ == "__main__":
    unittest.main()
