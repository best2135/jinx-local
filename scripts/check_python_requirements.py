#!/usr/bin/env python3
"""Validate Jinx's desktop/self-hosted/development dependency boundaries.

The checker intentionally uses only the Python standard library so it can run
before either requirements input has been installed. Desktop core and optional
self-hosted requirements must be exact pins. The development input is a
separate, hash-locked file so lint/test tooling cannot accidentally become
part of a runtime image or backend bundle. The self-hosted input is an
aggregate of the core and optional inputs.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PRODUCTION = DEFAULT_ROOT / "api" / "requirements.txt"
DEFAULT_OPTIONAL = DEFAULT_ROOT / "api" / "requirements-optional.txt"
DEFAULT_SELF_HOSTED = DEFAULT_ROOT / "api" / "requirements-self-hosted.txt"
DEFAULT_DEVELOPMENT = DEFAULT_ROOT / "api" / "requirements-dev.txt"

SCHEMA = "jinx.python-dependency-inventory"
SCHEMA_VERSION = 1
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.!+_-]*$")
EXTRAS_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:,[A-Za-z0-9_.-]+)*$")
EXACT_PIN_RE = re.compile(r"^==\s*(?P<version>[^\s,;]+)$")
HASH_TOKEN_RE = re.compile(r"--hash=(?P<algorithm>[A-Za-z0-9-]+):(?P<digest>[^\s]+)")
KNOWN_DEV_PACKAGES = frozenset(
    {
        "bandit",
        "black",
        "build",
        "coverage",
        "flake8",
        "hatch",
        "hypothesis",
        "isort",
        "mypy",
        "nox",
        "pip-tools",
        "pre-commit",
        "pyright",
        "pytest",
        "pytest-cov",
        "ruff",
        "setuptools",
        "tox",
        "twine",
        "virtualenv",
        "wheel",
    }
)
DESKTOP_CORE_PACKAGES = frozenset(
    {
        "fastapi",
        "uvicorn",
        "python-multipart",
        "requests",
        "httpx",
        "python-dotenv",
        "pydantic",
        "pillow",
        "cryptography",
    }
)
OPTIONAL_PACKAGES = frozenset({"ddgs", "mcp", "crewai", "langchain-core", "langgraph", "pywinpty"})


class RequirementsError(ValueError):
    """Raised when a dependency input violates the packaging contract."""


@dataclass(frozen=True)
class Requirement:
    """One logical requirement line after comments/options are removed."""

    name: str
    normalized_name: str
    extras: str | None
    version: str
    marker: str | None
    hashes: tuple[str, ...]
    line: int

    def as_dict(self, scope: str) -> dict[str, object]:
        result: dict[str, object] = {
            "name": self.name,
            "version": self.version,
            "scope": scope,
            "hashes": list(self.hashes),
        }
        if self.extras is not None:
            result["extras"] = self.extras
        if self.marker is not None:
            result["marker"] = self.marker
        return result


@dataclass(frozen=True)
class ParsedRequirements:
    path: Path
    scope: str
    require_hashes: bool
    requirements: tuple[Requirement, ...]


def _strip_comment(value: str) -> str:
    """Strip a pip-style comment when it begins at whitespace."""

    value = value.strip()
    if value.startswith("#"):
        return ""
    return re.split(r"\s+#", value, maxsplit=1)[0].strip()


def _logical_lines(path: Path) -> Iterable[tuple[int, str]]:
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise RequirementsError(f"cannot read {path}: {exc}") from exc

    pending: list[str] = []
    start_line = 0
    for line_number, raw in enumerate(raw_lines, start=1):
        line = _strip_comment(raw)
        if not line and not pending:
            continue
        if not pending:
            start_line = line_number
        continued = line.endswith("\\")
        if continued:
            line = line[:-1].rstrip()
        pending.append(line)
        if continued:
            continue
        logical = " ".join(part for part in pending if part).strip()
        pending.clear()
        if logical:
            yield start_line, logical
    if pending:
        raise RequirementsError(f"{path}:{start_line}: unterminated line continuation")


def _normalise_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_hashes(value: str, path: Path, line: int) -> tuple[str, ...]:
    hashes: list[str] = []
    for match in HASH_TOKEN_RE.finditer(value):
        algorithm = match.group("algorithm").lower()
        digest = match.group("digest")
        if algorithm != "sha256" or SHA256_RE.fullmatch(digest) is None:
            raise RequirementsError(f"{path}:{line}: only lowercase sha256 hashes are allowed")
        hashes.append(digest)
    return tuple(hashes)


def _without_hash_tokens(value: str) -> str:
    return HASH_TOKEN_RE.sub("", value).strip()


def _parse_requirement(value: str, path: Path, line: int) -> Requirement:
    hashes = _parse_hashes(value, path, line)
    without_hashes = _without_hash_tokens(value)
    if "--hash" in without_hashes:
        raise RequirementsError(f"{path}:{line}: malformed hash option")
    try:
        # This catches shell-like quoting errors while keeping the actual
        # requirement parser deliberately small and deterministic.
        tokens = shlex.split(without_hashes, comments=False, posix=True)
    except ValueError as exc:
        raise RequirementsError(f"{path}:{line}: malformed requirement: {exc}") from exc
    without_hashes = " ".join(tokens)

    if ";" in without_hashes:
        requirement_text, marker = without_hashes.split(";", 1)
        marker = marker.strip()
        if not marker:
            raise RequirementsError(f"{path}:{line}: environment marker is empty")
    else:
        requirement_text, marker = without_hashes, None
    requirement_text = requirement_text.strip()
    match = re.fullmatch(
        r"(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[(?P<extras>[^\]]+)\])?(?P<specifier>.*)",
        requirement_text,
    )
    if match is None:
        raise RequirementsError(f"{path}:{line}: invalid requirement syntax")
    name = match.group("name")
    if NAME_RE.fullmatch(name) is None:
        raise RequirementsError(f"{path}:{line}: invalid package name {name!r}")
    extras = match.group("extras")
    if extras is not None and EXTRAS_RE.fullmatch(extras) is None:
        raise RequirementsError(f"{path}:{line}: invalid extras for {name}")
    specifier = match.group("specifier").strip()
    pin = EXACT_PIN_RE.fullmatch(specifier)
    if pin is None:
        raise RequirementsError(f"{path}:{line}: {name} must use one exact == version pin")
    version = pin.group("version")
    if VERSION_RE.fullmatch(version) is None or "*" in version:
        raise RequirementsError(f"{path}:{line}: {name} has an invalid exact version")
    return Requirement(name, _normalise_name(name), extras, version, marker, hashes, line)


def parse_requirements(path: str | Path, *, scope: str) -> ParsedRequirements:
    """Parse one self-contained requirements input and enforce exact pins."""

    source = Path(path)
    if scope not in {"production", "optional", "development"}:
        raise ValueError(f"unsupported requirement scope: {scope}")
    require_hashes = False
    requirements: list[Requirement] = []
    for line, logical in _logical_lines(source):
        if logical == "--require-hashes":
            require_hashes = True
            continue
        if logical.startswith(("-r", "--requirement", "-c", "--constraint", "-e", "--editable")):
            raise RequirementsError(f"{source}:{line}: includes and editable requirements are not allowed")
        if logical.startswith("--"):
            raise RequirementsError(f"{source}:{line}: unsupported pip option")
        requirements.append(_parse_requirement(logical, source, line))
    if not requirements:
        raise RequirementsError(f"{source}: no requirements found")

    names = [item.normalized_name for item in requirements]
    if len(names) != len(set(names)):
        duplicates = sorted({name for name in names if names.count(name) > 1})
        raise RequirementsError(f"{source}: duplicate package(s): {', '.join(duplicates)}")
    if scope == "development":
        if not require_hashes:
            raise RequirementsError(f"{source}: development requirements must enable --require-hashes")
        missing_hashes = [item.name for item in requirements if not item.hashes]
        if missing_hashes:
            raise RequirementsError(f"{source}: missing sha256 hash(es): {', '.join(sorted(missing_hashes))}")
        unknown = sorted(set(item.normalized_name for item in requirements) - KNOWN_DEV_PACKAGES)
        if unknown:
            raise RequirementsError(f"{source}: package(s) are not classified as development-only: {', '.join(unknown)}")
    return ParsedRequirements(source, scope, require_hashes, tuple(requirements))


def parse_aggregate_requirements(
    path: str | Path,
    *,
    included_paths: tuple[str | Path, ...],
) -> ParsedRequirements:
    """Parse a self-hosted input made exclusively from exact local includes."""

    source = Path(path)
    expected = tuple(Path(item).resolve() for item in included_paths)
    includes: list[Path] = []
    for line, logical in _logical_lines(source):
        if logical.startswith(("-r ", "--requirement ")):
            try:
                tokens = shlex.split(logical, comments=False, posix=True)
            except ValueError as exc:
                raise RequirementsError(f"{source}:{line}: malformed requirement include: {exc}") from exc
            if len(tokens) != 2:
                raise RequirementsError(f"{source}:{line}: aggregate includes must name one requirements file")
            target = (source.parent / tokens[1]).resolve()
            if target not in expected:
                raise RequirementsError(f"{source}:{line}: unexpected aggregate include {tokens[1]!r}")
            includes.append(target)
            continue
        raise RequirementsError(f"{source}:{line}: self-hosted aggregate may contain only -r includes")
    if tuple(includes) != expected:
        raise RequirementsError(f"{source}: must include each required requirements input exactly once")

    requirements: list[Requirement] = []
    for target, scope in zip(expected, ("production", "optional"), strict=True):
        requirements.extend(parse_requirements(target, scope=scope).requirements)
    return ParsedRequirements(source, "self-hosted", False, tuple(requirements))


def _sibling_or_default(path: str | Path, default: Path) -> Path | None:
    source = Path(path)
    sibling = source.parent / default.name
    if sibling.exists():
        return sibling
    if source.resolve() == DEFAULT_PRODUCTION.resolve():
        return default
    return None


def _input_dict(parsed: ParsedRequirements) -> dict[str, object]:
    return {
        "path": parsed.path.as_posix(),
        "scope": parsed.scope,
        "require_hashes": parsed.require_hashes,
        "packages": [item.as_dict(parsed.scope) for item in parsed.requirements],
    }


def inspect_requirements(
    production_path: str | Path = DEFAULT_PRODUCTION,
    development_path: str | Path = DEFAULT_DEVELOPMENT,
    optional_path: str | Path | None = None,
    self_hosted_path: str | Path | None = None,
) -> dict[str, object]:
    """Validate dependency inputs and return a deterministic scope inventory."""

    production = parse_requirements(production_path, scope="production")
    development = parse_requirements(development_path, scope="development")
    production_names = {item.normalized_name for item in production.requirements}
    development_names = {item.normalized_name for item in development.requirements}
    overlap = sorted(production_names & development_names)
    if overlap:
        raise RequirementsError(f"production/development overlap: {', '.join(overlap)}")
    leaks = sorted(production_names & KNOWN_DEV_PACKAGES)
    if leaks:
        raise RequirementsError(f"known development package(s) leak into production: {', '.join(leaks)}")
    for item in production.requirements:
        if item.normalized_name == "pywinpty" and (
            not item.marker
            or "sys_platform" not in item.marker
            or "win32" not in item.marker
        ):
            raise RequirementsError("api/requirements.txt: pywinpty must retain its Windows-only environment marker")
    if any(item.normalized_name == "uvicorn" and item.extras for item in production.requirements):
        raise RequirementsError("api/requirements.txt: uvicorn must use the plain package without extras")
    if production_names != DESKTOP_CORE_PACKAGES:
        missing = sorted(DESKTOP_CORE_PACKAGES - production_names)
        extra = sorted(production_names - DESKTOP_CORE_PACKAGES)
        details = []
        if missing:
            details.append(f"missing {', '.join(missing)}")
        if extra:
            details.append(f"unexpected {', '.join(extra)}")
        raise RequirementsError(f"desktop core package set is invalid ({'; '.join(details)})")

    optional_source = Path(optional_path) if optional_path is not None else _sibling_or_default(production_path, DEFAULT_OPTIONAL)
    self_hosted_source = (
        Path(self_hosted_path)
        if self_hosted_path is not None
        else _sibling_or_default(production_path, DEFAULT_SELF_HOSTED)
    )
    optional = None
    self_hosted = None
    if optional_source is not None:
        optional = parse_requirements(optional_source, scope="optional")
        optional_names = {item.normalized_name for item in optional.requirements}
        if optional_names != OPTIONAL_PACKAGES:
            missing = sorted(OPTIONAL_PACKAGES - optional_names)
            extra = sorted(optional_names - OPTIONAL_PACKAGES)
            details = []
            if missing:
                details.append(f"missing {', '.join(missing)}")
            if extra:
                details.append(f"unexpected {', '.join(extra)}")
            raise RequirementsError(f"optional package set is invalid ({'; '.join(details)})")
        overlap = sorted((production_names | development_names) & optional_names)
        if overlap:
            raise RequirementsError(f"optional dependency overlap: {', '.join(overlap)}")
        for item in optional.requirements:
            if item.normalized_name == "pywinpty" and (
                not item.marker
                or "sys_platform" not in item.marker
                or "win32" not in item.marker
            ):
                raise RequirementsError("requirements-optional.txt: pywinpty must retain its Windows-only environment marker")
        if self_hosted_source is None:
            raise RequirementsError("self-hosted aggregate requirements input is missing")
        self_hosted = parse_aggregate_requirements(
            self_hosted_source,
            included_paths=(production.path, optional.path),
        )
        expected = production.requirements + optional.requirements
        actual_keys = [(item.normalized_name, item.version, item.marker, item.extras) for item in self_hosted.requirements]
        expected_keys = [(item.normalized_name, item.version, item.marker, item.extras) for item in expected]
        if actual_keys != expected_keys:
            raise RequirementsError("self-hosted aggregate does not exactly match core plus optional requirements")

    inputs = [_input_dict(production), _input_dict(development)]
    if optional is not None:
        inputs.extend((_input_dict(optional), _input_dict(self_hosted)))
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "inputs": inputs,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--production", type=Path, default=DEFAULT_PRODUCTION)
    parser.add_argument("--optional", type=Path, default=None)
    parser.add_argument("--self-hosted", type=Path, default=None)
    parser.add_argument("--development", type=Path, default=DEFAULT_DEVELOPMENT)
    parser.add_argument("--json", action="store_true", help="print the deterministic scope inventory as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        inventory = inspect_requirements(args.production, args.development, args.optional, args.self_hosted)
    except RequirementsError as exc:
        print(f"python dependency check failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(inventory, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    else:
        packages = inventory["inputs"]
        assert isinstance(packages, list)
        for item in packages:
            assert isinstance(item, dict)
            print(f"{item['scope']}: {len(item['packages'])} pinned package(s) from {item['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
