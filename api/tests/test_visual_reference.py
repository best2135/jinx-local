"""api/visual_reference.py's pure resolution logic — see test_visual_reference_db.py
for the persisted-state (db.py) half of this feature."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import visual_reference


def _character(user_id: str = "local-user", char_id: str = "char-1", has_avatar: bool = True) -> dict:
    return {
        "id": char_id,
        "user_id": user_id,
        "avatar_updated_at": "2026-01-01T00:00:00Z" if has_avatar else None,
    }


class ResolveReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.avatar_path = Path(self.temp_dir.name) / "avatar.webp"
        self.avatar_path.write_bytes(b"pfp-bytes")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_first_scene_with_no_stored_reference_uses_character_pfp(self):
        with patch("api.visual_reference.character_avatars.get_avatar_path", return_value=self.avatar_path):
            resolved = visual_reference.resolve_reference("local-user", _character(), None)
        self.assertEqual(resolved.image_bytes, b"pfp-bytes")
        self.assertEqual(resolved.status, "using_character_portrait")

    def test_first_scene_with_no_character_generates_without_reference(self):
        resolved = visual_reference.resolve_reference("local-user", None, None)
        self.assertIsNone(resolved.image_bytes)
        self.assertEqual(resolved.status, "generating_without_reference")

    def test_character_without_pfp_generates_without_reference(self):
        resolved = visual_reference.resolve_reference("local-user", _character(has_avatar=False), None)
        self.assertIsNone(resolved.image_bytes)
        self.assertEqual(resolved.status, "generating_without_reference")

    def test_stored_generated_image_reference_takes_priority_over_pfp(self):
        stored = {"type": "generated_image", "generation_id": "gen-1"}
        with (
            patch(
                "api.visual_reference.image_models.get_generation_image_bytes", return_value=b"scene-bytes"
            ) as get_bytes,
            patch("api.visual_reference.character_avatars.get_avatar_path") as get_avatar,
        ):
            resolved = visual_reference.resolve_reference("local-user", _character(), stored)
        self.assertEqual(resolved.image_bytes, b"scene-bytes")
        self.assertEqual(resolved.status, "continuing_from_latest_image")
        get_bytes.assert_called_once_with("gen-1", "local-user")
        # The most recent generated image always wins — the portrait is never
        # even consulted while a valid generated-image reference exists.
        get_avatar.assert_not_called()

    def test_missing_generated_image_falls_back_to_character_pfp(self):
        stored = {"type": "generated_image", "generation_id": "deleted-gen"}
        with (
            patch("api.visual_reference.image_models.get_generation_image_bytes", return_value=None),
            patch("api.visual_reference.character_avatars.get_avatar_path", return_value=self.avatar_path),
        ):
            resolved = visual_reference.resolve_reference("local-user", _character(), stored)
        self.assertEqual(resolved.image_bytes, b"pfp-bytes")
        self.assertEqual(resolved.status, "fallback_missing_reference")

    def test_missing_generated_image_and_no_pfp_falls_back_to_text_to_image(self):
        stored = {"type": "generated_image", "generation_id": "deleted-gen"}
        with patch("api.visual_reference.image_models.get_generation_image_bytes", return_value=None):
            resolved = visual_reference.resolve_reference("local-user", None, stored)
        self.assertIsNone(resolved.image_bytes)
        self.assertEqual(resolved.status, "fallback_missing_reference")

    def test_stored_character_pfp_reference_type_resolves_the_portrait(self):
        stored = {"type": "character_pfp", "character_id": "char-1"}
        with patch("api.visual_reference.character_avatars.get_avatar_path", return_value=self.avatar_path):
            resolved = visual_reference.resolve_reference("local-user", _character(), stored)
        self.assertEqual(resolved.status, "using_character_portrait")
        self.assertEqual(resolved.image_bytes, b"pfp-bytes")

    def test_stored_character_pfp_reference_missing_falls_back_without_reference(self):
        stored = {"type": "character_pfp", "character_id": "char-1"}
        resolved = visual_reference.resolve_reference("local-user", _character(has_avatar=False), stored)
        self.assertIsNone(resolved.image_bytes)
        self.assertEqual(resolved.status, "fallback_missing_reference")

    def test_unrecognized_stored_reference_type_falls_through_to_default_flow(self):
        stored = {"type": "something_unexpected"}
        with patch("api.visual_reference.character_avatars.get_avatar_path", return_value=self.avatar_path):
            resolved = visual_reference.resolve_reference("local-user", _character(), stored)
        self.assertEqual(resolved.status, "using_character_portrait")

    def test_resolution_never_touches_the_network(self):
        stored = {"type": "generated_image", "generation_id": "gen-1"}
        with (
            patch("socket.create_connection") as connection,
            patch(
                "api.visual_reference.image_models.get_generation_image_bytes", return_value=b"scene-bytes"
            ),
        ):
            visual_reference.resolve_reference("local-user", _character(), stored)
        connection.assert_not_called()


class ReferenceAfterSuccessTests(unittest.TestCase):
    def test_always_records_a_generated_image_type_reference(self):
        record = visual_reference.reference_after_success(
            session_id="session-1",
            character_id="char-1",
            generation_id="gen-2",
            model="juggernaut",
            method="chat_scene",
        )
        self.assertEqual(record["type"], "generated_image")
        self.assertEqual(record["generation_id"], "gen-2")
        self.assertEqual(record["character_id"], "char-1")
        self.assertEqual(record["model"], "juggernaut")
        self.assertEqual(record["method"], "chat_scene")
        self.assertEqual(record["session_id"], "session-1")
        self.assertIn("created_at", record)

    def test_character_id_is_optional(self):
        record = visual_reference.reference_after_success(
            session_id="session-1", character_id=None, generation_id="gen-2", model="base", method="chat_direct_generate",
        )
        self.assertIsNone(record["character_id"])


if __name__ == "__main__":
    unittest.main()
