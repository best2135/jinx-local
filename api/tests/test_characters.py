import asyncio
import tempfile
import unittest
from pathlib import Path

from api import character_store, db, settings_store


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

    def test_auto_memory_skips_when_all_24_notes_are_protected(self):
        character = self.create_character()
        for index in range(24):
            content = f"Manual memory {index}"
            db.create_character_note(
                character["id"],
                "local-user",
                note_type="memory",
                title="Manual",
                keywords="",
                content=content,
                normalized_hash=character_store.normalized_note_hash(content),
            )
        session_id = db.create_session("local-user", character_id=character["id"])

        self.assertFalse(
            db.save_auto_character_note(
                character["id"],
                "local-user",
                note_type="memory",
                title="Automatic",
                keywords="",
                content="A new automatic memory",
                normalized_hash=character_store.normalized_note_hash(
                    "A new automatic memory"
                ),
                source_session_id=session_id,
            )
        )
        self.assertEqual(
            len(db.list_character_notes(character["id"], "local-user")), 24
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

    def test_archiving_clears_default_but_existing_chat_keeps_character(self):
        character = self.create_character()
        session_id = db.create_session("local-user", character_id=character["id"])
        asyncio.run(settings_store.set_default_character_id(character["id"]))

        archived = asyncio.run(
            character_store.set_archived(character["id"], "local-user", True)
        )

        self.assertIsNotNone(archived["archived_at"])
        self.assertIsNone(asyncio.run(settings_store.get_default_character_id()))
        session = db.get_session(session_id, "local-user")
        self.assertEqual(session["character_id"], character["id"])
        self.assertEqual(session["character_name"], "Nyx")

    def test_note_foreign_keys_null_source_session_and_cascade_on_eventual_delete(self):
        character = self.create_character()
        source_session_id = db.create_session(
            "local-user", character_id=character["id"]
        )
        historical_session_id = db.create_session(
            "local-user", character_id=character["id"]
        )
        content = "The lantern room is always unlocked."
        note = db.create_character_note(
            character["id"],
            "local-user",
            note_type="lore",
            title="Lantern room",
            keywords="lantern",
            content=content,
            normalized_hash=character_store.normalized_note_hash(content),
            source_session_id=source_session_id,
            auto_generated=True,
        )

        self.assertTrue(db.delete_session(source_session_id, "local-user"))
        notes = db.list_character_notes(character["id"], "local-user")
        self.assertIsNone(notes[0]["source_session_id"])

        # Hard deletion is intentionally not exposed in v1, but the schema is
        # ready for an eventual delete path and cannot leave orphaned notes.
        with db._connect() as conn:
            conn.execute("DELETE FROM characters WHERE id = ?", (character["id"],))
            remaining = conn.execute(
                "SELECT COUNT(*) FROM character_notes WHERE id = ?", (note["id"],)
            ).fetchone()[0]
        self.assertEqual(remaining, 0)
        self.assertIsNone(
            db.get_session(historical_session_id, "local-user")["character_id"]
        )

    def test_character_migrations_upgrade_an_existing_database_without_losing_sessions(self):
        db._DB_FILE.unlink()
        with db._connect() as conn:
            conn.executescript(db._SCHEMA)
            for version, migration in db._MIGRATIONS[:9]:
                migration(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, db._now()),
                )
                conn.execute(f"PRAGMA user_version = {version}")
            now = db._now()
            conn.execute(
                "INSERT INTO chat_sessions "
                "(id, user_id, title, model, workflow, internet_enabled, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("legacy-session", "local-user", "Legacy", "local-model", "general", None, now, now),
            )

        db.init_db()

        with db._connect() as conn:
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(chat_sessions)")
            }
            character_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(characters)")
            }
            versions = [
                row["version"]
                for row in conn.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ]
        self.assertIn("character_id", columns)
        self.assertIn("scene_summary", columns)
        self.assertIn("visual_reference_json", columns)
        self.assertIn("avatar_updated_at", character_columns)
        self.assertEqual(versions, list(range(1, 14)))
        self.assertEqual(
            db.get_session("legacy-session", "local-user")["title"], "Legacy"
        )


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
