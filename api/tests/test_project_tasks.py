import json
import os
import tempfile
import unittest
from pathlib import Path

from api import project_tasks


class ProjectTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_root = os.environ.get("JINX_WORKSPACE_ROOT")
        os.environ["JINX_WORKSPACE_ROOT"] = self.temp_dir.name
        root = Path(self.temp_dir.name) / "demo"
        root.mkdir()
        (root / "package.json").write_text(json.dumps({"scripts": {"test": "vitest", "build": "next build"}}), encoding="utf-8")
        (root / "Makefile").write_text("test:\n\tpytest\n\nbuild:\n\tmake\n", encoding="utf-8")

    def tearDown(self):
        if self.original_root is None:
            os.environ.pop("JINX_WORKSPACE_ROOT", None)
        else:
            os.environ["JINX_WORKSPACE_ROOT"] = self.original_root
        self.temp_dir.cleanup()

    def test_discovers_commands_without_running_them(self):
        tasks = project_tasks.discover("demo")
        self.assertIn("npm run test", [task["command"] for task in tasks])
        self.assertIn("make build", [task["command"] for task in tasks])


if __name__ == "__main__":
    unittest.main()
