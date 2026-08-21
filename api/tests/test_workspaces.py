import os
import tempfile
import unittest
from pathlib import Path

from api import db, workspace_fs, workspaces


class WorkspaceFoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name) / "mounted"
        self.root.mkdir()
        self.original_root = os.environ.get("JINX_WORKSPACE_ROOT")
        os.environ["JINX_WORKSPACE_ROOT"] = str(self.root)
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()
        (self.root / "demo").mkdir()
        (self.root / "demo" / "src").mkdir()
        (self.root / "demo" / "src" / "main.py").write_text("print('hello')\n", encoding="utf-8")
        (self.root / "demo" / "node_modules").mkdir()
        (self.root / "demo" / "node_modules" / "secret.js").write_text("needle", encoding="utf-8")

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        if self.original_root is None:
            os.environ.pop("JINX_WORKSPACE_ROOT", None)
        else:
            os.environ["JINX_WORKSPACE_ROOT"] = self.original_root
        self.temp_dir.cleanup()

    def test_open_persists_only_relative_mount_path(self):
        workspace = workspaces.open_for_user("local", "demo")

        self.assertEqual(workspace["relative_path"], "demo")
        self.assertTrue(workspace["active"])
        self.assertEqual(db.get_workspace(workspace["id"], "local")["relative_path"], "demo")
        self.assertNotIn(str(self.root), workspace["relative_path"])

    def test_traversal_and_absolute_paths_are_rejected(self):
        for value in ("../outside", "src/../../outside", "/tmp/outside", "C:/outside"):
            with self.subTest(value=value):
                with self.assertRaises(workspace_fs.WorkspacePathError):
                    workspace_fs.normalize_relative_path(value)

    def test_lazy_tree_ignores_generated_directories_and_reads_files(self):
        tree = workspace_fs.list_directory("demo", "")
        self.assertEqual([entry["name"] for entry in tree["entries"]], ["src"])

        file = workspace_fs.read_file("demo", "src/main.py")
        self.assertEqual(file["language"], "python")
        self.assertIn("hello", file["content"])

    def test_save_uses_hash_guard_and_atomic_text_write(self):
        original = workspace_fs.read_file("demo", "src/main.py")
        saved = workspace_fs.write_file("demo", "src/main.py", "print('updated')\n", original["sha256"])
        self.assertIn("updated", saved["content"])
        with self.assertRaises(workspace_fs.WorkspaceConflict):
            workspace_fs.write_file("demo", "src/main.py", "print('stale')\n", original["sha256"])

    def test_search_is_scoped_and_does_not_scan_ignored_directories(self):
        results = workspace_fs.search_files("demo", "needle")
        self.assertEqual(results, [])
        (self.root / "demo" / "src" / "notes.md").write_text("Needle in the project", encoding="utf-8")
        results = workspace_fs.search_files("demo", "needle")
        self.assertEqual([result["path"] for result in results], ["src/notes.md"])

    def test_entry_mutations_stay_inside_workspace(self):
        created = workspace_fs.create_entry("demo", "src", "new.py", "file")
        self.assertEqual(created["path"], "src/new.py")
        renamed = workspace_fs.rename_entry("demo", "src/new.py", "renamed.py")
        self.assertEqual(renamed["path"], "src/renamed.py")
        workspace_fs.delete_entry("demo", "src/renamed.py")
        self.assertFalse((self.root / "demo" / "src" / "renamed.py").exists())
        with self.assertRaises(workspace_fs.WorkspacePathError):
            workspace_fs.delete_entry("demo", "../demo")


if __name__ == "__main__":
    unittest.main()
