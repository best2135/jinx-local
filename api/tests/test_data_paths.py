from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import data_paths


class DataPathsTests(unittest.TestCase):
    def test_desktop_data_root_is_explicit_and_outside_the_runtime(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jinx-data-root-") as directory:
            configured = Path(directory) / "durable-data"
            with patch.dict(os.environ, {data_paths.DATA_DIR_ENV: str(configured)}):
                self.assertEqual(data_paths.root(), configured)

    def test_self_hosted_default_remains_api_data(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(data_paths.DATA_DIR_ENV, None)
            self.assertEqual(data_paths.root(), Path(data_paths.__file__).resolve().parent / "data")


if __name__ == "__main__":
    unittest.main()
