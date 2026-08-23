import asyncio
import tempfile
import unittest
from pathlib import Path

from api import character_store, db


class CharacterPersistenceTests(unittest.TestCase):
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
            allow_web_search=True,
            allow_web_fetch=False,
            allowed_mcp_urls=["http://127.0.0.1:8001/mcp"],
        )

    def test_character_crud_is_owner_scoped_and_archive_is_reversible(self):
        character = self.create_character()

        self.assertIsNone(db.get_character(character["id"], "someone-else"))
        updated = db.update_character(
            character["id"], "local-user", {"name": "Nyx Prime"}
        )
        self.assertEqual(updated["name"], "Nyx Prime")
        self.assertEqual(len(db.list_characters("local-user")), 1)

        archived = db.set_character_archived(character["id"], "local-user", True)
        self.assertIsNotNone(archived["archived_at"])
        self.assertEqual(db.list_characters("local-user"), [])
        self.assertEqual(len(db.list_characters("local-user", True)), 1)

        restored = db.set_character_archived(character["id"], "local-user", False)
        self.assertIsNone(restored["archived_at"])

    def test_character_assignment_locks_after_first_message_and_branches_inherit(self):
        character = self.create_character()
        session_id = db.create_session("local-user", "test-model", character_id=character["id"])

        blank = db.get_session(session_id, "local-user")
        self.assertEqual(blank["character_id"], character["id"])
        self.assertEqual(blank["character_name"], "Nyx")
        self.assertFalse(blank["character_locked"])

        db.append_turn(session_id, "USER", "Hello")
        self.assertTrue(db.get_session(session_id, "local-user")["character_locked"])
        self.assertEqual(
            db.update_session_character(session_id, "local-user", None),
            "locked",
        )

        branch = db.branch_session(session_id, "local-user")
        self.assertEqual(branch["character_id"], character["id"])
        self.assertEqual(branch["character_name"], "Nyx")
        self.assertTrue(branch["character_locked"])

    def test_auto_memory_evicts_only_auto_notes_and_deduplicates(self):
        character = self.create_character()
        for index in range(23):
            content = f"Protected fact {index}"
            db.create_character_note(
                character["id"],
                "local-user",
                note_type="memory",
                title="Manual",
                keywords="",
                content=content,
                normalized_hash=character_store.normalized_note_hash(content),
            )
        auto_content = "Old automatic fact"
        db.create_character_note(
            character["id"],
            "local-user",
            note_type="memory",
            title="Automatic",
            keywords="",
            content=auto_content,
            normalized_hash=character_store.normalized_note_hash(auto_content),
            source_session_id=None,
            auto_generated=True,
        )
        session_id = db.create_session("local-user", character_id=character["id"])

        new_content = "New automatic fact"
        self.assertTrue(
            db.save_auto_character_note(
                character["id"],
                "local-user",
                note_type="memory",
                title="New",
                keywords="",
                content=new_content,
                normalized_hash=character_store.normalized_note_hash(new_content),
                source_session_id=session_id,
            )
        )
        notes = db.list_character_notes(character["id"], "local-user")
        contents = {note["content"] for note in notes}
        self.assertEqual(len(notes), 24)
        self.assertNotIn(auto_content, contents)
        self.assertIn(new_content, contents)
        self.assertFalse(
            db.save_auto_character_note(
                character["id"],
                "local-user",
                note_type="memory",
                title="Duplicate",
                keywords="",
                content=new_content,
                normalized_hash=character_store.normalized_note_hash(new_content),
                source_session_id=session_id,
            )
        )

    def test_browser_context_import_is_idempotent_and_attaches_only_to_empty_chat(self):
        session_id = db.create_session("local-user")
        payload = {
            "assistant_name": "Jinx",
            "persona": "A mischievous local companion.",
            "memories": ["The user likes concise answers."],
            "lore": [
                {
                    "id": "lore-1",
                    "title": "Workshop",
                    "keywords": "workshop",
                    "content": "The workshop is beneath the city.",
                }
            ],
            "active_session_id": session_id,
        }

        first = asyncio.run(character_store.import_browser_context("local-user", **payload))
        second = asyncio.run(character_store.import_browser_context("local-user", **payload))

        self.assertTrue(first["created"])
        self.assertTrue(first["attached"])
        self.assertFalse(second["created"])
        self.assertTrue(second["attached"])
        self.assertEqual(first["character"]["id"], second["character"]["id"])
        self.assertEqual(len(db.list_characters("local-user", True)), 1)
        self.assertEqual(
            len(db.list_character_notes(first["character"]["id"], "local-user")),
            2,
        )

        db.append_turn(session_id, "USER", "Now locked")
        third = asyncio.run(character_store.import_browser_context("local-user", **payload))
        self.assertFalse(third["attached"])


class CharacterValidationTests(unittest.TestCase):
    def test_mcp_urls_are_canonical_and_credentials_are_rejected(self):
        self.assertEqual(
            character_store.canonicalize_mcp_url("HTTP://Example.COM:80/mcp/"),
            "http://example.com/mcp",
        )
        with self.assertRaises(ValueError):
            character_store.canonicalize_mcp_url("https://token@example.com/mcp")


if __name__ == "__main__":
    unittest.main()
