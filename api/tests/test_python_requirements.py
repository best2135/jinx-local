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
        self.assertEqual(
            [item["scope"] for item in inputs],
            ["production", "development", "optional", "self-hosted"],
        )
        self.assertEqual(
            [item["name"] for item in inputs[0]["packages"]],
            [
                "fastapi",
                "uvicorn",
                "python-multipart",
                "requests",
                "httpx",
                "python-dotenv",
                "pydantic",
                "pillow",
                "cryptography",
            ],
        )
        self.assertTrue(inputs[1]["require_hashes"])
        self.assertEqual([item["name"] for item in inputs[1]["packages"]], ["ruff"])
        self.assertEqual(
            [item["name"] for item in inputs[2]["packages"]],
            ["ddgs", "mcp", "crewai", "langchain-core", "langgraph", "pywinpty"],
        )

    def test_optional_dependencies_do_not_enter_desktop_core(self) -> None:
        inventory = inspect_requirements(PRODUCTION, DEVELOPMENT)
        core = {item["name"] for item in inventory["inputs"][0]["packages"]}
        optional = {item["name"] for item in inventory["inputs"][2]["packages"]}
        self.assertFalse(core & optional)

    def test_cryptography_is_an_exact_desktop_core_pin(self) -> None:
        inventory = inspect_requirements(PRODUCTION, DEVELOPMENT)
        cryptography = next(
            item for item in inventory["inputs"][0]["packages"] if item["name"] == "cryptography"
        )
        self.assertEqual(cryptography["version"], "50.0.1")
        self.assertEqual(cryptography["hashes"], [])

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

    def test_self_hosted_aggregate_rejects_optional_leak_into_core(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            production = root / "requirements.txt"
            optional = root / "requirements-optional.txt"
            self_hosted = root / "requirements-self-hosted.txt"
            development = root / "requirements-dev.txt"
            production.write_text(
                "\n".join(
                    [
                        "fastapi==0.141.1",
                        "uvicorn==0.52.0",
                        "python-multipart==0.0.32",
                        "requests==2.34.2",
                        "httpx==0.28.1",
                        "python-dotenv==1.2.2",
                        "pydantic==2.12.5",
                        "pillow==12.3.0",
                        "cryptography==50.0.1",
                        "ddgs==9.15.0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            optional.write_text("mcp==1.28.1\n", encoding="utf-8")
            self_hosted.write_text("-r requirements.txt\n-r requirements-optional.txt\n", encoding="utf-8")
            development.write_text(
                "--require-hashes\nruff==0.9.10 --hash=sha256:" + "0" * 64 + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RequirementsError, "desktop core package set"):
                inspect_requirements(production, development, optional, self_hosted)


if __name__ == "__main__":
    unittest.main()
