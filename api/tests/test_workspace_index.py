import os
import tempfile
import time
import unittest
from pathlib import Path

from api import db, workspace_index, workspaces


class WorkspaceIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_root = os.environ.get("JINX_WORKSPACE_ROOT")
        os.environ["JINX_WORKSPACE_ROOT"] = self.temp_dir.name
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()
        self.project = Path(self.temp_dir.name) / "demo"
        self.project.mkdir()
        (self.project / "main.py").write_text(
            "class Greeter:\n    def greet(self):\n        return 'hello'\n",
            encoding="utf-8",
        )
        (self.project / "consumer.py").write_text("from main import Greeter\nprint(Greeter())\n", encoding="utf-8")
        self.workspace = workspaces.open_for_user("local", "demo")

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        if self.original_root is None:
            os.environ.pop("JINX_WORKSPACE_ROOT", None)
        else:
            os.environ["JINX_WORKSPACE_ROOT"] = self.original_root
        self.temp_dir.cleanup()

    def test_index_extracts_symbols_and_searches_references(self):
        status = workspace_index.index_workspace(self.workspace["id"], "local")
        self.assertEqual(status["status"], "ready")
        self.assertEqual(status["indexed_files"], 2)
        results = workspace_index.search_workspace(self.workspace["id"], "local", "Greeter", "symbols")
        self.assertEqual(results[0]["path"], "main.py")
        references = workspace_index.search_workspace(self.workspace["id"], "local", "Greeter", "references")
        self.assertTrue(any(item["path"] == "consumer.py" for item in references))

    def test_manager_does_not_duplicate_running_work(self):
        original = workspace_index.index_workspace

        def slow(*args, **kwargs):
            time.sleep(0.05)
            return original(*args, **kwargs)

        workspace_index.index_workspace = slow
        try:
            first = workspace_index.index_manager.start(self.workspace["id"], "local")
            second = workspace_index.index_manager.start(self.workspace["id"], "local")
            self.assertIn(first["status"], {"queued", "running"})
            self.assertIn(second["status"], {"queued", "running"})
        finally:
            workspace_index.index_workspace = original
        for _ in range(50):
            if workspace_index.index_manager.status(self.workspace["id"], "local")["status"] == "ready":
                break
            time.sleep(0.01)
        self.assertEqual(workspace_index.index_manager.status(self.workspace["id"], "local")["status"], "ready")

    def test_rebuild_removes_deleted_files_and_preserves_unchanged_symbols(self):
        first = workspace_index.index_workspace(self.workspace["id"], "local")
        self.assertEqual(first["symbol_count"], 2)
        stored = db.get_workspace_index_file(self.workspace["id"], "main.py")
        self.assertIsNotNone(stored)
        (self.project / "consumer.py").unlink()
        second = workspace_index.index_workspace(self.workspace["id"], "local")
        self.assertEqual(second["indexed_files"], 1)
        self.assertEqual(db.get_workspace_index_file(self.workspace["id"], "consumer.py"), None)
        self.assertEqual(db.get_workspace_index_file(self.workspace["id"], "main.py")["sha256"], stored["sha256"])


if __name__ == "__main__":
    unittest.main()
