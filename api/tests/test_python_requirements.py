from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.check_python_requirements import RequirementsError, inspect_requirements

ROOT = Path(__file__).resolve().parents[2]
PRODUCTION = ROOT / "api" / "requirements.txt"
DEVELOPMENT = ROOT / "api" / "requirements-dev.txt"


class PythonRequirementsTests(unittest.TestCase):
    def test_repository_inputs_are_separate_pinned_scopes(self) -> None:
        inventory = inspect_requirements(PRODUCTION, DEVELOPMENT)
        self.assertEqual(inventory["schema"], "jinx.python-dependency-inventory")
        inputs = inventory["inputs"]
        self.assertIsInstance(inputs, list)
        self.assertEqual([item["scope"] for item in inputs], ["production", "development"])
        self.assertTrue(inputs[1]["require_hashes"])
        self.assertEqual([item["name"] for item in inputs[1]["packages"]], ["ruff"])

    def test_inventory_is_json_serializable_and_scope_is_explicit(self) -> None:
        inventory = inspect_requirements(PRODUCTION, DEVELOPMENT)
        encoded = json.dumps(inventory, sort_keys=True)
        self.assertIn('"scope": "production"', encoded)
        self.assertIn('"scope": "development"', encoded)

    def test_unpinned_production_dependency_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            production = root / "requirements.txt"
            development = root / "requirements-dev.txt"
            production.write_text("fastapi>=0.1\n", encoding="utf-8")
            development.write_text(
                "--require-hashes\nruff==0.9.10 --hash=sha256:" + "0" * 64 + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RequirementsError, "exact == version pin"):
                inspect_requirements(production, development)

    def test_known_development_package_cannot_enter_production(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            production = root / "requirements.txt"
            development = root / "requirements-dev.txt"
            production.write_text("ruff==0.9.10\n", encoding="utf-8")
            development.write_text(
                "--require-hashes\npytest==8.0.0 --hash=sha256:" + "0" * 64 + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RequirementsError, "known development package"):
                inspect_requirements(production, development)

    def test_development_input_requires_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            production = root / "requirements.txt"
            development = root / "requirements-dev.txt"
            production.write_text("fastapi==0.141.1\n", encoding="utf-8")
            development.write_text("ruff==0.9.10\n", encoding="utf-8")
            with self.assertRaisesRegex(RequirementsError, "--require-hashes"):
                inspect_requirements(production, development)

    def test_windows_only_runtime_dependency_keeps_its_marker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            production = root / "requirements.txt"
            development = root / "requirements-dev.txt"
            production.write_text("pywinpty==2.0.15\n", encoding="utf-8")
            development.write_text(
                "--require-hashes\nruff==0.9.10 --hash=sha256:" + "0" * 64 + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RequirementsError, "Windows-only"):
                inspect_requirements(production, development)


if __name__ == "__main__":
    unittest.main()
