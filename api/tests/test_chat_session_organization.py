import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from api import db


class ChatSessionOrganizationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()

    def create_chat(
        self,
        *,
        user_id: str = "local-user",
        model: str = "test-model",
        title: str | None = None,
        message: str | None = None,
    ) -> str:
        session_id = db.create_session(user_id, model)
        if title is not None:
            self.assertTrue(db.update_session_metadata(session_id, user_id, title=title))
        if message is not None:
            db.append_turn(session_id, "USER", message)
        return session_id

    def test_old_schema_migrates_pinned_column_and_index(self):
        old_db = Path(self.temp_dir.name) / "old-schema.db"
        db._DB_FILE = old_db
        with closing(sqlite3.connect(old_db)) as conn, conn:
            conn.execute(
                "CREATE TABLE chat_sessions ("
                "id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, "
                "model TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO chat_sessions VALUES (?, ?, ?, ?, ?, ?)",
                ("legacy", "local-user", "Legacy chat", None, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
            )

        db.init_db()

        with closing(sqlite3.connect(old_db)) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_sessions)")}
            pinned = conn.execute("SELECT pinned FROM chat_sessions WHERE id = 'legacy'").fetchone()[0]
            indexes = {row[1] for row in conn.execute("PRAGMA index_list(chat_sessions)")}
        self.assertIn("pinned", columns)
        self.assertEqual(pinned, 0)
        self.assertIn("idx_sessions_user_pinned_updated", indexes)

    def test_empty_query_lists_every_owned_session_with_default_shape(self):
        first = self.create_chat(title="First")
        second = self.create_chat(title="Second")
        self.create_chat(user_id="someone-else", title="Private")

        sessions = db.list_sessions("local-user", "fallback", "   ")

        self.assertEqual({item["id"] for item in sessions}, {first, second})
        self.assertTrue(all(item["pinned"] is False for item in sessions))
        self.assertTrue(all(item["snippet"] is None for item in sessions))

    def test_search_matches_title_and_message_case_insensitively(self):
        title_match = self.create_chat(title="Release Planning")
        message_match = self.create_chat(title="Untitled notes", message="The launch checklist is ready.")
        self.create_chat(title="Groceries", message="Buy tea")

        title_results = db.list_sessions("local-user", "fallback", "release")
        message_results = db.list_sessions("local-user", "fallback", "LAUNCH")

        self.assertEqual([item["id"] for item in title_results], [title_match])
        self.assertIsNone(title_results[0]["snippet"])
        self.assertEqual([item["id"] for item in message_results], [message_match])
        self.assertIn("launch checklist", message_results[0]["snippet"].lower())

    def test_search_treats_sql_wildcards_as_literal_characters(self):
        percent = self.create_chat(title="Percent", message="This is 100% local.")
        underscore = self.create_chat(title="Underscore", message="Use model_name exactly.")
        self.create_chat(title="Plain", message="No wildcard characters here")

        self.assertEqual([item["id"] for item in db.list_sessions("local-user", None, "%")], [percent])
        self.assertEqual([item["id"] for item in db.list_sessions("local-user", None, "_")], [underscore])

    def test_search_and_snippets_never_cross_user_boundary(self):
        owned = self.create_chat(title="Mine", message="needle in my own chat")
        self.create_chat(user_id="someone-else", title="needle secret", message="needle private details")

        results = db.list_sessions("local-user", "fallback", "needle")

        self.assertEqual([item["id"] for item in results], [owned])
        self.assertNotIn("private", results[0]["snippet"])

    def test_message_snippet_is_bounded_and_centered_on_match(self):
        session_id = self.create_chat(message=f"{'before ' * 80}NEEDLE{' after' * 80}")

        result = db.list_sessions("local-user", "fallback", "needle")[0]

        self.assertEqual(result["id"], session_id)
        self.assertLessEqual(len(result["snippet"]), 182)
        self.assertIn("needle", result["snippet"].lower())
        self.assertTrue(result["snippet"].startswith("…"))
        self.assertTrue(result["snippet"].endswith("…"))

    def test_pin_is_persistent_idempotent_and_sorts_first(self):
        unpinned = self.create_chat(title="Unpinned")
        pinned = self.create_chat(title="Pinned")
        original_updated_at = db.get_session(pinned, "local-user", "fallback")["updated_at"]

        self.assertTrue(db.update_session_metadata(pinned, "local-user", pinned=True))
        self.assertTrue(db.update_session_metadata(pinned, "local-user", pinned=True))
        sessions = db.list_sessions("local-user", "fallback")

        self.assertEqual(sessions[0]["id"], pinned)
        self.assertTrue(sessions[0]["pinned"])
        self.assertEqual(sessions[0]["updated_at"], original_updated_at)
        self.assertEqual(sessions[1]["id"], unpinned)

    def test_rename_is_owned_validated_and_survives_first_message(self):
        session_id = self.create_chat()
        original_updated_at = db.get_session(session_id, "local-user", "fallback")["updated_at"]

        self.assertFalse(db.update_session_metadata(session_id, "someone-else", title="Stolen"))
        with self.assertRaises(ValueError):
            db.update_session_metadata(session_id, "local-user", title="   ")
        with self.assertRaises(ValueError):
            db.update_session_metadata(session_id, "local-user", title="x" * 121)

        self.assertTrue(db.update_session_metadata(session_id, "local-user", title="My research"))
        renamed = db.get_session(session_id, "local-user", "fallback")
        self.assertEqual(renamed["updated_at"], original_updated_at)
        db.append_turn(session_id, "USER", "This would normally become the automatic title")

        session = db.get_session(session_id, "local-user", "fallback")
        self.assertEqual(session["title"], "My research")

    def test_delete_session_with_linked_generation_detaches_instead_of_failing(self):
        session_id = self.create_chat(title="Roleplay scene")
        gen_id = db.record_generation(
            "local-user", "image", "test-model", "a scene", "scene.png", session_id=session_id,
        )

        self.assertTrue(db.delete_session(session_id, "local-user"))

        generation = db.get_generation(gen_id, "local-user")
        self.assertIsNotNone(generation)
        self.assertIsNone(generation["session_id"])
        self.assertIsNone(db.get_session(session_id, "local-user", "fallback"))

    def test_branch_starts_unpinned(self):
        source_id = self.create_chat(title="Pinned source", message="First turn")
        db.update_session_metadata(source_id, "local-user", pinned=True)

        branch = db.branch_session(source_id, "local-user", "test-model")

        self.assertIsNotNone(branch)
        self.assertFalse(branch["pinned"])

    def test_generation_controls_are_validated_persisted_and_inherited(self):
        source_id = self.create_chat(title="Tuned chat", message="First turn")

        self.assertTrue(
            db.update_session_metadata(
                source_id,
                "local-user",
                temperature=1.2,
                max_output_tokens=800,
            )
        )
        source = db.get_session(source_id, "local-user", "fallback")
        self.assertEqual(source["temperature"], 1.2)
        self.assertEqual(source["max_output_tokens"], 800)
        with self.assertRaises(ValueError):
            db.update_session_metadata(source_id, "local-user", temperature=2.1)
        with self.assertRaises(ValueError):
            db.update_session_metadata(source_id, "local-user", max_output_tokens=32)

        branch = db.branch_session(source_id, "local-user", "test-model")
        self.assertEqual(branch["temperature"], 1.2)
        self.assertEqual(branch["max_output_tokens"], 800)

    def test_internet_access_inherits_until_chat_override_is_saved(self):
        session_id = self.create_chat()

        session = db.get_session(session_id, "local-user")
        self.assertIsNone(session["internet_enabled"])

        self.assertTrue(
            db.update_session_metadata(
                session_id,
                "local-user",
                internet_enabled=True,
                update_internet=True,
            )
        )
        self.assertIs(db.get_session(session_id, "local-user")["internet_enabled"], True)

        branch = db.branch_session(session_id, "local-user")
        self.assertIs(branch["internet_enabled"], True)
        stored = db.get_session(branch["id"], "local-user", "fallback")
        self.assertFalse(stored["pinned"])


if __name__ == "__main__":
    unittest.main()
