import unittest
from pathlib import Path
from unittest.mock import patch

from api.terminal_sessions import TerminalManager, TerminalSessionError, parse_message, resize


class _FakePty:
    def __init__(self):
        self.sizes = []

    def resize(self, rows, cols):
        self.sizes.append((rows, cols))


class TerminalSessionTests(unittest.TestCase):
    def test_token_is_one_time_and_bound_to_workspace(self):
        manager = TerminalManager()
        issued = manager.issue("workspace-a", "local", Path("."))
        self.assertIsNone(manager.accept("workspace-b", issued["terminal_id"], issued["token"]))
        fake_pty = _FakePty()
        fake_pty.alive = lambda: False
        fake_pty.close = lambda: None
        with patch("api.terminal_sessions._spawn", return_value=fake_pty):
            session = manager.accept("workspace-a", issued["terminal_id"], issued["token"])
        self.assertIsNotNone(session)
        self.assertIsNone(manager.accept("workspace-a", issued["terminal_id"], issued["token"]))
        manager.close(issued["terminal_id"])

    def test_messages_are_json_objects(self):
        self.assertEqual(parse_message('{"type":"resize","cols":120}')["cols"], 120)
        with self.assertRaises(TerminalSessionError):
            parse_message("not json")

    def test_resize_is_clamped(self):
        fake = type("Session", (), {"pty": _FakePty()})()
        resize(fake, {"rows": 9999, "cols": 1})
        self.assertEqual(fake.pty.sizes[-1], (200, 20))


if __name__ == "__main__":
    unittest.main()
