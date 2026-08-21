import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import git_service


class GitServiceTests(unittest.TestCase):
    def test_status_parses_branch_and_changes(self):
        output = "## main...origin/main [ahead 2, behind 1]\n M src/main.py\n?? notes.md\n"
        with patch("api.git_service._run", return_value=output):
            result = git_service._status(Path(tempfile.gettempdir()))
        self.assertEqual(result["branch"], "main")
        self.assertEqual(result["ahead"], 2)
        self.assertEqual(result["behind"], 1)
        self.assertFalse(result["clean"])
        self.assertEqual(result["changes"][1]["path"], "notes.md")

    def test_snapshot_uses_fixed_read_only_commands(self):
        calls = []

        def fake_run(_, args):
            calls.append(args)
            if args[0] == "status":
                return "## main\n"
            if args[0] == "log":
                return "abc\t2026-01-01T00:00:00Z\tJinx\tInitial\n"
            return "diff --git a/a b/a\n"

        with patch("api.git_service._run", side_effect=fake_run):
            result = git_service.snapshot(Path(tempfile.gettempdir()))
        self.assertTrue(result["clean"])
        self.assertEqual(result["commits"][0]["subject"], "Initial")
        self.assertNotIn("push", [part for call in calls for part in call])


if __name__ == "__main__":
    unittest.main()
