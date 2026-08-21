import os
import unittest
from unittest.mock import patch

from api import language_services


class LanguageServiceTests(unittest.TestCase):
    def test_empty_configuration_is_explicitly_unavailable(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("JINX_LSP_COMMANDS", None)
            self.assertEqual(language_services.available(), [])
            result = language_services.request("demo", "main.py", "python", "diagnostics")
            self.assertEqual(result["available"], False)

    def test_configuration_is_owner_supplied_and_bounded(self):
        with patch.dict(os.environ, {"JINX_LSP_COMMANDS": '{"python":["pyright-langserver","--stdio"],"bad":"shell"}'}, clear=False):
            self.assertEqual(language_services.configured_commands(), {"python": ["pyright-langserver", "--stdio"]})

    def test_invalid_configuration_is_rejected(self):
        with patch.dict(os.environ, {"JINX_LSP_COMMANDS": "not-json"}, clear=False):
            with self.assertRaises(language_services.LanguageServiceError):
                language_services.available()


if __name__ == "__main__":
    unittest.main()
