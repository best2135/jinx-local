import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image

from api import character_avatars, db


class CharacterAvatarTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        self.original_avatar_dir = character_avatars._AVATAR_DIR
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        character_avatars._AVATAR_DIR = Path(self.temp_dir.name) / "avatars"
        db.init_db()
        self.character = db.create_character(
            "local-user",
            name="Nyx",
            role="Guide",
            goal="Help",
            backstory="Lives locally.",
            style_instructions="",
            model_override=None,
            allow_web_search=False,
            allow_web_fetch=False,
            allowed_mcp_urls=[],
        )

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        character_avatars._AVATAR_DIR = self.original_avatar_dir
        self.temp_dir.cleanup()

    @staticmethod
    def image_bytes() -> bytes:
        buffer = BytesIO()
        Image.new("RGB", (900, 600), (120, 30, 200)).save(buffer, format="PNG")
        return buffer.getvalue()

    def test_avatar_is_reencoded_bounded_and_owner_scoped(self):
        updated = character_avatars.save_avatar(
            self.character["id"],
            "local-user",
            self.image_bytes(),
            "image/png",
        )

        self.assertIsNotNone(updated["avatar_updated_at"])
        path = character_avatars.get_avatar_path(self.character["id"], "local-user")
        self.assertIsNotNone(path)
        with Image.open(path) as avatar:
            self.assertEqual(avatar.format, "WEBP")
            self.assertEqual(avatar.size, (512, 512))
        self.assertIsNone(
            character_avatars.get_avatar_path(self.character["id"], "someone-else")
        )
        self.assertIsNone(
            character_avatars.save_avatar(
                self.character["id"],
                "someone-else",
                self.image_bytes(),
                "image/png",
            )
        )

    def test_avatar_delete_clears_presence_marker(self):
        character_avatars.save_avatar(
            self.character["id"], "local-user", self.image_bytes(), "image/png"
        )
        updated = character_avatars.delete_avatar(self.character["id"], "local-user")

        self.assertIsNone(updated["avatar_updated_at"])
        self.assertIsNone(
            character_avatars.get_avatar_path(self.character["id"], "local-user")
        )

    def test_invalid_or_oversized_avatar_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "could not be read"):
            character_avatars.save_avatar(
                self.character["id"], "local-user", b"not an image", "image/png"
            )
        with self.assertRaisesRegex(ValueError, "5 MB"):
            character_avatars.save_avatar(
                self.character["id"],
                "local-user",
                b"x" * (character_avatars.MAX_AVATAR_BYTES + 1),
                "image/png",
            )


if __name__ == "__main__":
    unittest.main()
