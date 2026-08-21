import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import code_assistant


class CodeAssistantTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_root = os.environ.get("JINX_WORKSPACE_ROOT")
        os.environ["JINX_WORKSPACE_ROOT"] = self.temp_dir.name
        self.project = Path(self.temp_dir.name) / "demo"
        self.project.mkdir()
        (self.project / "main.py").write_text("print('hello')\n", encoding="utf-8")

    def tearDown(self):
        if self.original_root is None:
            os.environ.pop("JINX_WORKSPACE_ROOT", None)
        else:
            os.environ["JINX_WORKSPACE_ROOT"] = self.original_root
        self.temp_dir.cleanup()

    def test_assistant_returns_bounded_hash_guarded_edit(self):
        model_reply = '{"answer":"Use a clearer greeting.","edits":[{"path":"main.py","content":"print(\\"hello\\")\\n","rationale":"Use consistent quoting."}]}'
        with patch("api.code_assistant._call_local", return_value=model_reply) as call:
            result = code_assistant.run_assistant(
                workspace_path="demo",
                action="fix",
                user_prompt="Make the greeting consistent",
                active_file="main.py",
                model="qwen3.5:9b",
            )
        self.assertEqual(result["answer"], "Use a clearer greeting.")
        self.assertEqual(result["files_considered"], ["main.py"])
        self.assertEqual(len(result["edits"]), 1)
        self.assertEqual(result["edits"][0]["path"], "main.py")
        self.assertEqual(len(result["edits"][0]["original_sha256"]), 64)
        call.assert_called_once()

    def test_assistant_rejects_unscoped_or_traversal_edits(self):
        model_reply = '{"answer":"No change.","edits":[{"path":"../secret.txt","content":"leak","rationale":"bad"},{"path":"other.py","content":"print(1)","rationale":"unselected"}]}'
        with patch("api.code_assistant._call_local", return_value=model_reply):
            result = code_assistant.run_assistant(
                workspace_path="demo",
                action="refactor",
                user_prompt="Refactor this",
                active_file="main.py",
                model="qwen3.5:9b",
            )
        self.assertEqual(result["edits"], [])

    def test_empty_prompt_is_rejected_before_model_call(self):
        with self.assertRaises(code_assistant.CodeAssistantError):
            code_assistant.run_assistant(workspace_path="demo", action="ask", user_prompt=" ", model="qwen3.5:9b")

    def test_context_paths_are_workspace_relative(self):
        with self.assertRaises(code_assistant.CodeAssistantError):
            code_assistant.run_assistant(
                workspace_path="demo",
                action="explain",
                user_prompt="Explain this",
                active_file="../outside.py",
                model="qwen3.5:9b",
            )

    def test_plan_returns_steps_and_safe_command_suggestions(self):
        model_reply = '{"answer":"Use the existing test runner.","steps":["Inspect the failing test"],"commands":[{"command":"python -m pytest tests/test_main.py","purpose":"run the focused test"},{"command":"rm -rf .","purpose":"unsafe"}]}'
        with patch("api.code_assistant._call_local", return_value=model_reply):
            result = code_assistant.run_assistant(
                workspace_path="demo",
                action="plan",
                user_prompt="Plan the fix",
                active_file="main.py",
                model="qwen3.5:9b",
            )
        self.assertEqual(result["steps"], ["Inspect the failing test"])
        self.assertEqual([item["command"] for item in result["commands"]], ["python -m pytest tests/test_main.py"])

    def test_oversized_context_is_explanation_only(self):
        large = "x" * (code_assistant.MAX_CONTEXT_FILE_CHARS + 1)
        (self.project / "large.txt").write_text(large, encoding="utf-8")
        model_reply = '{"answer":"The file is large.","edits":[{"path":"large.txt","content":"replacement","rationale":"bad truncating edit"}]}'
        with patch("api.code_assistant._call_local", return_value=model_reply):
            result = code_assistant.run_assistant(
                workspace_path="demo",
                action="fix",
                user_prompt="Fix the large file",
                active_file="large.txt",
                model="qwen3.5:9b",
            )
        self.assertEqual(result["edits"], [])


if __name__ == "__main__":
    unittest.main()
