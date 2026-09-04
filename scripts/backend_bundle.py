#!/usr/bin/env python3
"""Build a deterministic, fail-closed Windows backend runtime bundle.

The desktop runtime owns the extracted directory produced by this module. A
bundle contains an official CPython embeddable ZIP, a complete and explicit
wheelhouse, and only the production API source. It never invokes Python's
installer, resolves dependencies, reads a system interpreter, or downloads an
artifact. The caller supplies every byte and the lock file supplies the
immutable source URL, digest, platform tags, and license evidence.

The module intentionally uses the standard library only so that the publisher
can run before the bundle exists. The validate command checks the lock
contract; build verifies local inputs, stages a runtime, writes deterministic
metadata, and atomically publishes a ZIP (or a new directory); verify
rechecks an already-built bundle without trusting its metadata blindly.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import csv
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

try:
    from scripts.check_python_requirements import RequirementsError, parse_requirements
except ModuleNotFoundError:  # Running this file directly keeps only scripts/ on sys.path.
    from check_python_requirements import RequirementsError, parse_requirements

SCHEMA_NAME = "jinx.backend-bundle-lock"
SCHEMA_VERSION = 1
RESOLVER_SCHEMA_NAME = "jinx.backend-bundle-resolver-report"
RESOLVER_SCHEMA_VERSION = 1
AUDIT_SCHEMA_NAME = "jinx.backend-bundle-audit-input"
AUDIT_SCHEMA_VERSION = 1
CPYTHON_METADATA_SCHEMA_NAME = "jinx.cpython-archive-metadata"
CPYTHON_METADATA_SCHEMA_VERSION = 1
BUNDLE_SCHEMA = "jinx.backend-bundle"
BUNDLE_SCHEMA_VERSION = 1
SIDECAR_INDEX_SCHEMA = "jinx.backend-sidecar-index"
SIDECAR_INDEX_SCHEMA_VERSION = 1
SIDECAR_INDEX_ENVELOPE_VERSION = 1
BUILDER_VERSION = "2"
WINDOWS_PLATFORM = "win_amd64"
PYTHON_VERSION_RE = re.compile(r"^(?P<major>3)\.(?P<minor>\d+)\.(?P<micro>\d+)$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
PACKAGE_VERSION_RE = re.compile(r"^\d+(?:\.\d+)+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
WHEEL_RE = re.compile(r"\.whl$", re.IGNORECASE)
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SOURCE_REVISION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")
KEY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
IGNORED_SOURCE_SUFFIXES = frozenset({".md", ".rst", ".adoc", ".map"})
IGNORED_SOURCE_DIR_PARTS = frozenset({".venv", "__pycache__", "tests", "test", "coverage", "cache", "caches"})
SOURCE_SUFFIXES = frozenset({".py", ".json", ".txt"})
FORBIDDEN_NAME_PARTS = frozenset(
    {
        ".env",
        ".venv",
        ".git",
        "__pycache__",
        "node_modules",
        "tests",
        "test",
        "coverage",
        "cache",
        "caches",
        "data",
        "models",
        "weights",
        "checkpoints",
        "secrets",
        "secret",
        "credentials",
        "credential",
        "passwords",
        "password",
    }
)
FORBIDDEN_SUFFIXES = frozenset(
    {
        ".db",
        ".sqlite",
        ".sqlite3",
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".ckpt",
        ".gguf",
        ".pth",
        ".safetensors",
        ".pt",
    }
)
ALLOWED_PUBLIC_CERTIFICATE_PATHS = frozenset(
    {
        "certifi/cacert.pem",
        "python/lib/site-packages/certifi/cacert.pem",
    }
)
UPSTREAM_WHEEL_ONLY_PATH_PREFIXES = ("certifi/tests/",)
DEV_TOOL_NAMES = frozenset(
    {
        "black",
        "coverage",
        "flake8",
        "mypy",
        "pip",
        "pytest",
        "ruff",
        "setuptools",
        "tox",
        "twine",
        "wheel",
    }
)

DEPENDENCY_NAME_RE = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[^\]]+\])?(?P<specifier>.*)$")


class BackendBundleError(ValueError):
    """Raised when a bundle input is malformed, unsafe, or incomplete."""


@dataclass(frozen=True)
class PythonSpec:
    version: str
    filename: str
    url: str
    sha256: str
    python_tag: str
    license_spdx_id: str
    license_url: str
    license_files: tuple[str, ...]


@dataclass(frozen=True)
class WheelSpec:
    filename: str
    name: str
    version: str
    url: str
    source_url: str
    source_revision: str
    sha256: str
    license_spdx_id: str
    license_url: str
    license_files: tuple[str, ...]
    python_tags: tuple[str, ...]
    abi_tags: tuple[str, ...]
    platform_tags: tuple[str, ...]


@dataclass(frozen=True)
class BundleLock:
    bundle_version: str
    api_source_revision: str
    api_source_url: str
    api_source_sha256: str
    api_requirements_sha256: str
    api_helpers_sha256: str
    jinx_license_sha256: str
    builder_sha256: str
    python: PythonSpec
    wheels: tuple[WheelSpec, ...]
    canonical_bytes: bytes


@dataclass(frozen=True)
class BuildResult:
    output: Path
    metadata_dir: Path
    bundle_id: str
    archive_sha256: str | None
    archive_size_bytes: int | None
    payload_sha256: str


def _duplicate_key_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BackendBundleError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_float(value: str) -> Any:
    raise BackendBundleError(f"floating-point JSON values are not allowed: {value}")


def _reject_constant(value: str) -> Any:
    raise BackendBundleError(f"non-finite JSON values are not allowed: {value}")


def load_json(path: str | os.PathLike[str]) -> Any:
    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise BackendBundleError(f"cannot read JSON file {source}: {exc}") from exc
    try:
        return json.loads(
            raw,
            object_pairs_hook=_duplicate_key_object,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except BackendBundleError:
        raise
    except (json.JSONDecodeError, UnicodeError, ValueError) as exc:
        raise BackendBundleError(f"invalid JSON in {source}: {exc}") from exc


def _canonical_value(value: Any, path: str = "value") -> None:
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return
    if isinstance(value, str):
        if not value.isascii():
            raise BackendBundleError(f"{path} contains non-ASCII text")
        return
    if isinstance(value, float):
        raise BackendBundleError(f"{path} contains a floating-point value")
    if isinstance(value, list):
        for index, item in enumerate(value):
            _canonical_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise BackendBundleError(f"{path} contains an invalid object key")
            _canonical_value(item, f"{path}.{key}")
        return
    raise BackendBundleError(f"{path} contains unsupported JSON type {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    _canonical_value(value)
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _expect_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BackendBundleError(f"{path} must be an object")
    return value


def _expect_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise BackendBundleError(f"{path} must be an array")
    return value


def _expect_string(value: Any, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value or not value.isascii():
        raise BackendBundleError(f"{path} must be a non-empty ASCII string")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise BackendBundleError(f"{path} has an invalid value")
    return value


def _expect_exact_keys(value: Mapping[str, Any], path: str, *, required: set[str], optional: set[str] | None = None) -> None:
    allowed = required | (optional or set())
    unknown = sorted(set(value) - allowed)
    missing = sorted(required - set(value))
    if unknown:
        raise BackendBundleError(f"{path} contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise BackendBundleError(f"{path} is missing field(s): {', '.join(missing)}")


def _expect_sha256(value: Any, path: str) -> str:
    return _expect_string(value, path, pattern=SHA256_RE)


def _safe_relative(value: Any, path: str) -> str:
    result = _expect_string(value, path)
    if (
        "\\" in result
        or ":" in result
        or result.startswith("/")
        or result.endswith("/")
        or any(part in {"", ".", ".."} for part in result.split("/"))
    ):
        raise BackendBundleError(f"{path} must be a safe relative POSIX path")
    return result


def _expect_safe_list(value: Any, path: str) -> tuple[str, ...]:
    entries = _expect_list(value, path)
    result = tuple(_safe_relative(item, f"{path}[{index}]") for index, item in enumerate(entries))
    if not result or result != tuple(sorted(set(result))):
        raise BackendBundleError(f"{path} must be sorted, unique, and non-empty")
    return result


def _safe_filename(value: Any, path: str, *, suffix: str | None = None) -> str:
    result = _expect_string(value, path, pattern=SAFE_NAME_RE)
    if suffix and not result.lower().endswith(suffix.lower()):
        raise BackendBundleError(f"{path} must end with {suffix}")
    return result


def _validate_url(value: Any, path: str, *, allow_development: bool) -> str:
    result = _expect_string(value, path)
    try:
        parsed = urlparse(result)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError as exc:
        raise BackendBundleError(f"{path} is not a valid URL") from exc
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username
        or parsed.password
        or port is not None
        or parsed.fragment
        or parsed.query
        or parsed.path in {"", "/"}
    ):
        raise BackendBundleError(f"{path} must be an HTTPS URL without credentials, port, query, or fragment")
    if host.endswith(".invalid") or host in {"localhost", "example.invalid"}:
        if not allow_development:
            raise BackendBundleError(f"{path} uses a development-only host")
    return result


def _validate_artifact_url(value: Any, path: str, filename: str, *, allow_development: bool) -> str:
    result = _validate_url(value, path, allow_development=allow_development)
    parsed = urlparse(result)
    if unquote(parsed.path.rsplit("/", 1)[-1]) != filename:
        raise BackendBundleError(f"{path} must identify the locked wheel filename")
    return result


def _validate_license(value: Any, path: str, *, allow_development: bool) -> tuple[str, str, tuple[str, ...]]:
    license_data = _expect_object(value, path)
    _expect_exact_keys(license_data, path, required={"spdx_id", "url", "files"})
    spdx_id = _expect_string(license_data["spdx_id"], f"{path}.spdx_id")
    url = _validate_url(license_data["url"], f"{path}.url", allow_development=allow_development)
    files = _expect_safe_list(license_data["files"], f"{path}.files")
    return spdx_id, url, files


def _validate_sorted_tags(value: Any, path: str) -> tuple[str, ...]:
    entries = _expect_list(value, path)
    tags = tuple(_expect_string(item, f"{path}[{index}]") for index, item in enumerate(entries))
    if not tags or tags != tuple(sorted(set(tags))):
        raise BackendBundleError(f"{path} must be sorted, unique, and non-empty")
    return tags


def _validate_python(data: Any, *, allow_development: bool) -> PythonSpec:
    value = _expect_object(data, "lock.python")
    _expect_exact_keys(
        value,
        "lock.python",
        required={"version", "filename", "url", "sha256", "python_tag", "license"},
    )
    version = _expect_string(value["version"], "lock.python.version", pattern=PYTHON_VERSION_RE)
    filename = _safe_filename(value["filename"], "lock.python.filename", suffix=".zip")
    if "-embed-amd64" not in filename.lower():
        raise BackendBundleError("lock.python.filename must identify the CPython amd64 embeddable ZIP")
    url = _validate_url(value["url"], "lock.python.url", allow_development=allow_development)
    parsed = urlparse(url)
    expected_path = f"/ftp/python/{version}/{filename}"
    if parsed.hostname != "www.python.org" and not allow_development:
        raise BackendBundleError("lock.python.url must come from www.python.org")
    if parsed.hostname == "www.python.org" and parsed.path != expected_path:
        raise BackendBundleError("lock.python.url must be the official CPython FTP path for its version")
    sha256 = _expect_sha256(value["sha256"], "lock.python.sha256")
    python_tag = _expect_string(value["python_tag"], "lock.python.python_tag", pattern=re.compile(r"^cp\d{2,3}$"))
    match = PYTHON_VERSION_RE.fullmatch(version)
    assert match is not None
    if python_tag != f"cp{match.group('major')}{match.group('minor')}":
        raise BackendBundleError("lock.python.python_tag does not match lock.python.version")
    license_spdx_id, license_url, license_files = _validate_license(
        value["license"], "lock.python.license", allow_development=allow_development
    )
    if license_spdx_id != "PSF-2.0":
        raise BackendBundleError("lock.python.license.spdx_id must be PSF-2.0")
    return PythonSpec(version, filename, url, sha256, python_tag, license_spdx_id, license_url, license_files)


def _normalise_distribution(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def _parse_wheel_filename(filename: str, spec_name: str, spec_version: str) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    if not WHEEL_RE.search(filename):
        raise BackendBundleError(f"wheel filename is not a .whl file: {filename}")
    parts = filename[:-4].split("-")
    if len(parts) < 5:
        raise BackendBundleError(f"wheel filename has too few segments: {filename}")
    python_tag, abi_tag, platform_tag = parts[-3:]
    prefix = parts[:-3]
    expected_name = _normalise_distribution(spec_name)
    version_matches = []
    for index in range(1, len(prefix)):
        distribution = "-".join(prefix[:index])
        version = prefix[index].replace("_", ".")
        build = prefix[index + 1 :]
        if _normalise_distribution(distribution) == expected_name and version == spec_version and len(build) <= 1:
            version_matches.append(index)
    if len(version_matches) != 1:
        raise BackendBundleError(f"wheel filename does not match {spec_name} {spec_version}: {filename}")
    return (
        tuple(sorted(set(python_tag.split(".")))),
        tuple(sorted(set(abi_tag.split(".")))),
        tuple(sorted(set(platform_tag.split(".")))),
    )


def _validate_wheel(data: Any, index: int, *, allow_development: bool) -> WheelSpec:
    path = f"lock.wheels[{index}]"
    value = _expect_object(data, path)
    _expect_exact_keys(
        value,
        path,
        required={
            "filename",
            "name",
            "version",
            "url",
            "source_url",
            "source_revision",
            "sha256",
            "license",
            "python_tags",
            "abi_tags",
            "platform_tags",
        },
    )
    filename = _safe_filename(value["filename"], f"{path}.filename", suffix=".whl")
    name = _expect_string(value["name"], f"{path}.name")
    version = _expect_string(value["version"], f"{path}.version", pattern=PACKAGE_VERSION_RE)
    python_tags, abi_tags, platform_tags = _parse_wheel_filename(filename, name, version)
    locked_python_tags = _validate_sorted_tags(value["python_tags"], f"{path}.python_tags")
    locked_abi_tags = _validate_sorted_tags(value["abi_tags"], f"{path}.abi_tags")
    locked_platform_tags = _validate_sorted_tags(value["platform_tags"], f"{path}.platform_tags")
    if (python_tags, abi_tags, platform_tags) != (locked_python_tags, locked_abi_tags, locked_platform_tags):
        raise BackendBundleError(f"{path} tags do not match its wheel filename")
    if any(tag not in {"any", WINDOWS_PLATFORM} for tag in platform_tags):
        raise BackendBundleError(f"{path}.platform_tags contains a non-Windows-x64 platform")
    if "any" in platform_tags and any(tag != "none" for tag in abi_tags):
        raise BackendBundleError(f"{path}.abi_tags must be none for a universal wheel")
    if any(tag not in {"none", "abi3", "cp312"} for tag in abi_tags):
        raise BackendBundleError(f"{path}.abi_tags is incompatible with the managed CPython 3.12 runtime")
    if not any(tag in {"py3", "py2.py3", "py312", "cp312"} for tag in python_tags):
        raise BackendBundleError(f"{path}.python_tags is incompatible with the managed CPython 3.12 runtime")
    url = _validate_url(value["url"], f"{path}.url", allow_development=allow_development)
    source_url = _validate_url(value["source_url"], f"{path}.source_url", allow_development=allow_development)
    source_revision = _expect_string(value["source_revision"], f"{path}.source_revision", pattern=SOURCE_REVISION_RE)
    sha256 = _expect_sha256(value["sha256"], f"{path}.sha256")
    license_spdx_id, license_url, license_files = _validate_license(
        value["license"], f"{path}.license", allow_development=allow_development
    )
    if _normalise_distribution(name) in DEV_TOOL_NAMES:
        raise BackendBundleError(f"{path}.name identifies development tooling and cannot enter production")
    return WheelSpec(
        filename,
        name,
        version,
        url,
        source_url,
        source_revision,
        sha256,
        license_spdx_id,
        license_url,
        license_files,
        locked_python_tags,
        locked_abi_tags,
        locked_platform_tags,
    )


def validate_lock(lock: Any, *, allow_development: bool = False) -> BundleLock:
    value = _expect_object(lock, "lock")
    _expect_exact_keys(value, "lock", required={"schema", "schema_version", "bundle_version", "python", "wheels", "api"})
    if value["schema"] != SCHEMA_NAME or value["schema_version"] != SCHEMA_VERSION:
        raise BackendBundleError("lock schema is unsupported")
    bundle_version = _expect_string(value["bundle_version"], "lock.bundle_version", pattern=VERSION_RE)
    python = _validate_python(value["python"], allow_development=allow_development)
    wheel_values = _expect_list(value["wheels"], "lock.wheels")
    if not wheel_values:
        raise BackendBundleError("lock.wheels must contain the complete production wheel set")
    wheels = tuple(_validate_wheel(item, index, allow_development=allow_development) for index, item in enumerate(wheel_values))
    filenames = [wheel.filename for wheel in wheels]
    if filenames != sorted(set(filenames)):
        raise BackendBundleError("lock.wheels must be sorted by unique filename")
    names = [_normalise_distribution(wheel.name) for wheel in wheels]
    if len(names) != len(set(names)):
        raise BackendBundleError("lock.wheels must contain at most one version of each distribution")
    api = _expect_object(value["api"], "lock.api")
    _expect_exact_keys(
        api,
        "lock.api",
        required={
            "source_revision",
            "source_url",
            "source_sha256",
            "requirements_sha256",
            "helpers_sha256",
            "license",
            "builder",
        },
    )
    api_source_revision = _expect_string(api["source_revision"], "lock.api.source_revision", pattern=SOURCE_REVISION_RE)
    api_source_url = _validate_url(api["source_url"], "lock.api.source_url", allow_development=allow_development)
    api_source_sha256 = _expect_sha256(api["source_sha256"], "lock.api.source_sha256")
    api_requirements_sha256 = _expect_sha256(api["requirements_sha256"], "lock.api.requirements_sha256")
    api_helpers_sha256 = _expect_sha256(api["helpers_sha256"], "lock.api.helpers_sha256")
    license_binding = _expect_object(api["license"], "lock.api.license")
    _expect_exact_keys(license_binding, "lock.api.license", required={"path", "spdx_id", "sha256"})
    if license_binding["path"] != "LICENSE" or license_binding["spdx_id"] != "Apache-2.0":
        raise BackendBundleError("lock.api.license must bind the root Apache-2.0 LICENSE")
    jinx_license_sha256 = _expect_sha256(license_binding["sha256"], "lock.api.license.sha256")
    builder_binding = _expect_object(api["builder"], "lock.api.builder")
    _expect_exact_keys(builder_binding, "lock.api.builder", required={"path", "sha256"})
    if builder_binding["path"] != "scripts/backend_bundle.py":
        raise BackendBundleError("lock.api.builder must bind scripts/backend_bundle.py")
    builder_sha256 = _expect_sha256(builder_binding["sha256"], "lock.api.builder.sha256")
    canonical_bytes = canonical_json(value)
    return BundleLock(
        bundle_version,
        api_source_revision,
        api_source_url,
        api_source_sha256,
        api_requirements_sha256,
        api_helpers_sha256,
        jinx_license_sha256,
        builder_sha256,
        python,
        wheels,
        canonical_bytes,
    )


def validate_lock_requirements(lock: BundleLock, requirements: str | os.PathLike[str]) -> None:
    """Verify that a lock is bound to the current production requirements.

    Lock generation is intentionally separate from this gate: a lock may be
    structurally valid while still describing an older requirements input or
    omitting a newly-added root wheel.  Release assembly must fail closed in
    either case instead of silently publishing an incomplete Windows runtime.
    """

    requirements_path = Path(requirements)
    try:
        parsed = parse_requirements(requirements_path, scope="production")
    except RequirementsError as exc:
        raise BackendBundleError(f"production requirements are invalid: {exc}") from exc
    _requirements_size, requirements_digest = sha256_file(requirements_path)
    locked_versions = {_normalise_distribution(wheel.name): wheel.version for wheel in lock.wheels}
    missing = [
        f"{item.name}=={item.version}"
        for item in parsed.requirements
        if locked_versions.get(item.normalized_name) != item.version
    ]
    problems: list[str] = []
    if requirements_digest != lock.api_requirements_sha256:
        problems.append(
            "requirements digest differs "
            f"(lock {lock.api_requirements_sha256}, checkout {requirements_digest})"
        )
    if missing:
        problems.append(f"missing or mismatched locked wheel(s): {', '.join(sorted(missing))}")
    if problems:
        raise BackendBundleError("backend lock is stale for production requirements: " + "; ".join(problems))


def _validate_sidecar_index_payload(value: Any, *, allow_development: bool = False) -> dict[str, Any]:
    """Validate the signed metadata that binds published backend sidecars."""

    payload = _expect_object(value, "sidecar_index")
    _expect_exact_keys(
        payload,
        "sidecar_index",
        required={"schema", "schema_version", "bundle", "lock_sha256", "source_revision", "sidecars"},
    )
    if payload["schema"] != SIDECAR_INDEX_SCHEMA or payload["schema_version"] != SIDECAR_INDEX_SCHEMA_VERSION:
        raise BackendBundleError("sidecar index schema is unsupported")
    bundle = _expect_object(payload["bundle"], "sidecar_index.bundle")
    _expect_exact_keys(bundle, "sidecar_index.bundle", required={"filename", "size_bytes", "sha256"})
    _safe_filename(bundle["filename"], "sidecar_index.bundle.filename")
    if isinstance(bundle["size_bytes"], bool) or not isinstance(bundle["size_bytes"], int) or bundle["size_bytes"] <= 0:
        raise BackendBundleError("sidecar_index.bundle.size_bytes must be positive")
    _expect_sha256(bundle["sha256"], "sidecar_index.bundle.sha256")
    _expect_sha256(payload["lock_sha256"], "sidecar_index.lock_sha256")
    _expect_string(payload["source_revision"], "sidecar_index.source_revision", pattern=SOURCE_REVISION_RE)
    sidecars = _expect_list(payload["sidecars"], "sidecar_index.sidecars")
    if not sidecars:
        raise BackendBundleError("sidecar_index.sidecars must not be empty")
    sidecar_ids: list[str] = []
    sidecar_names: list[str] = []
    for index, item in enumerate(sidecars):
        path = f"sidecar_index.sidecars[{index}]"
        record = _expect_object(item, path)
        _expect_exact_keys(record, path, required={"id", "source_name", "filename", "url", "size_bytes", "sha256"})
        sidecar_ids.append(_expect_string(record["id"], f"{path}.id", pattern=re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")))
        sidecar_names.append(_safe_filename(record["filename"], f"{path}.filename"))
        _safe_relative(record["source_name"], f"{path}.source_name")
        _validate_url(record["url"], f"{path}.url", allow_development=allow_development)
        if isinstance(record["size_bytes"], bool) or not isinstance(record["size_bytes"], int) or record["size_bytes"] <= 0:
            raise BackendBundleError(f"{path}.size_bytes must be positive")
        _expect_sha256(record["sha256"], f"{path}.sha256")
    if sidecar_ids != sorted(set(sidecar_ids)):
        raise BackendBundleError("sidecar_index.sidecars must be sorted by unique id")
    if len(sidecar_names) != len(set(sidecar_names)) or bundle["filename"] in sidecar_names:
        raise BackendBundleError("sidecar_index filenames must be unique and distinct from the bundle")
    return payload


def _sidecar_signature(value: Any, path: str) -> bytes:
    signature = _expect_string(value, path)
    if "=" in signature or len(signature) != 86:
        raise BackendBundleError(f"{path} must be an unpadded 64-byte base64url value")
    try:
        decoded = base64.b64decode(signature + "==", altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as exc:
        raise BackendBundleError(f"{path} is not valid base64url") from exc
    if len(decoded) != 64:
        raise BackendBundleError(f"{path} must decode to 64 bytes")
    return decoded


def _runtime_manifest_signing() -> tuple[Any, Any]:
    try:
        from scripts.runtime_manifest import sign_payload, verify_signature
    except ModuleNotFoundError:  # Running this file directly keeps only scripts/ on sys.path.
        from runtime_manifest import sign_payload, verify_signature
    return sign_payload, verify_signature


def make_sidecar_index_envelope(
    payload: Mapping[str, Any],
    *,
    private_key: str | os.PathLike[str],
    key_id: str,
) -> dict[str, Any]:
    """Sign a validated sidecar index with the protected runtime key."""

    validated = _validate_sidecar_index_payload(payload)
    if KEY_ID_RE.fullmatch(key_id) is None:
        raise BackendBundleError("sidecar index key ID is malformed")
    sign_payload, _verify_signature = _runtime_manifest_signing()
    try:
        signature = sign_payload(validated, private_key)
    except Exception as exc:  # Runtime backends provide their own actionable signing error.
        raise BackendBundleError(f"could not sign backend sidecar index: {exc}") from exc
    return {
        "envelope_version": SIDECAR_INDEX_ENVELOPE_VERSION,
        "algorithm": "Ed25519",
        "key_id": key_id,
        "payload_sha256": hashlib.sha256(canonical_json(validated)).hexdigest(),
        "payload": validated,
        "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
    }


def verify_sidecar_index_envelope(
    envelope: Any,
    *,
    public_key: str | os.PathLike[str],
    key_id: str,
    assets: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Verify a sidecar index signature and optionally every published file."""

    value = _expect_object(envelope, "sidecar_index_envelope")
    _expect_exact_keys(
        value,
        "sidecar_index_envelope",
        required={"envelope_version", "algorithm", "key_id", "payload_sha256", "payload", "signature"},
    )
    if value["envelope_version"] != SIDECAR_INDEX_ENVELOPE_VERSION or value["algorithm"] != "Ed25519":
        raise BackendBundleError("sidecar index envelope is unsupported")
    envelope_key_id = _expect_string(value["key_id"], "sidecar_index_envelope.key_id")
    if KEY_ID_RE.fullmatch(envelope_key_id) is None or envelope_key_id != key_id:
        raise BackendBundleError("sidecar index envelope key ID is not trusted")
    payload = _validate_sidecar_index_payload(value["payload"])
    canonical = canonical_json(payload)
    if hashlib.sha256(canonical).hexdigest() != value["payload_sha256"]:
        raise BackendBundleError("sidecar index payload_sha256 does not match canonical payload")
    signature = _sidecar_signature(value["signature"], "sidecar_index_envelope.signature")
    _sign_payload, verify_signature = _runtime_manifest_signing()
    try:
        verified = verify_signature(payload, signature, public_key)
    except Exception as exc:  # Runtime backends provide their own actionable verification error.
        raise BackendBundleError(f"could not verify backend sidecar index: {exc}") from exc
    if not verified:
        raise BackendBundleError("backend sidecar index signature verification failed")
    if assets is not None:
        assets_path = Path(assets)
        if not assets_path.is_dir() or assets_path.is_symlink():
            raise BackendBundleError(f"sidecar asset directory must be a real directory: {assets_path}")
        for item in payload["sidecars"]:
            path = assets_path / item["filename"]
            size, digest = sha256_file(path)
            if size != item["size_bytes"] or digest != item["sha256"]:
                raise BackendBundleError(f"published sidecar does not match signed digest: {item['filename']}")
    return payload


def sign_sidecar_index(
    payload_path: str | os.PathLike[str],
    *,
    private_key: str | os.PathLike[str],
    key_id: str,
    output: str | os.PathLike[str],
) -> dict[str, Any]:
    envelope = make_sidecar_index_envelope(
        load_json(payload_path),
        private_key=private_key,
        key_id=key_id,
    )
    _write_json(Path(output), envelope)
    return envelope


def verify_sidecar_index(
    envelope_path: str | os.PathLike[str],
    *,
    public_key: str | os.PathLike[str],
    key_id: str,
    assets: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    return verify_sidecar_index_envelope(
        load_json(envelope_path),
        public_key=public_key,
        key_id=key_id,
        assets=assets,
    )


def _ensure_regular_file(path: Path, description: str) -> None:
    try:
        metadata = path.stat()
        symlink = path.is_symlink()
    except OSError as exc:
        raise BackendBundleError(f"cannot inspect {description} {path}: {exc}") from exc
    if symlink or not stat.S_ISREG(metadata.st_mode):
        raise BackendBundleError(f"{description} must be a regular file: {path}")


def sha256_file(path: Path) -> tuple[int, str]:
    _ensure_regular_file(path, "input")
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        raise BackendBundleError(f"cannot hash {path}: {exc}") from exc
    return size, digest.hexdigest()


def _assert_archive_name(name: str, path: str, *, directory: bool = False) -> str:
    if directory:
        name = name.rstrip("/")
    if not name or name.endswith("/") or "\\" in name or "\x00" in name:
        raise BackendBundleError(f"{path} contains an unsafe archive member")
    if any(part in {"", ".", ".."} for part in name.split("/")):
        raise BackendBundleError(f"{path} contains an unsafe archive member {name!r}")
    pure = PurePosixPath(name)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts) or ":" in name:
        raise BackendBundleError(f"{path} contains an unsafe archive member {name!r}")
    if not name.isascii():
        raise BackendBundleError(f"{path} contains non-ASCII archive member {name!r}")
    return name


def _is_forbidden_payload_path(path: str, *, allow_public_certificate: bool = False) -> bool:
    normalized = path.replace("\\", "/")
    if allow_public_certificate and normalized.casefold() in ALLOWED_PUBLIC_CERTIFICATE_PATHS:
        return False
    parts = [part.casefold() for part in normalized.split("/")]
    name = parts[-1]
    stem, suffix = os.path.splitext(name)
    if any(part in FORBIDDEN_NAME_PARTS for part in parts):
        return True
    if suffix in FORBIDDEN_SUFFIXES or suffix in {".pyc", ".pyo"}:
        return True
    if name.startswith(".env") or name.endswith((".pem", ".key")):
        return True
    if any(token in stem for token in ("nvidia-driver", "cuda-toolkit", "cudatoolkit", "full-cuda", "nvcc")):
        return True
    return False


def _is_upstream_wheel_only_path(path: str) -> bool:
    normalized = path.replace("\\", "/").casefold()
    return normalized.startswith(UPSTREAM_WHEEL_ONLY_PATH_PREFIXES)


def _zip_members(
    path: Path,
    description: str,
    *,
    allow_registry: bool = False,
    allow_upstream_wheel_only: bool = False,
    allow_public_certificate: bool = False,
) -> tuple[zipfile.ZipFile, tuple[zipfile.ZipInfo, ...]]:
    _ensure_regular_file(path, description)
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise BackendBundleError(f"{description} is not a readable ZIP: {path}") from exc
    seen: set[str] = set()
    seen_casefold: set[str] = set()
    members: list[zipfile.ZipInfo] = []
    try:
        for info in archive.infolist():
            name = _assert_archive_name(info.filename, description, directory=info.is_dir())
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise BackendBundleError(f"{description} contains a symbolic-link member {name!r}")
            if info.is_dir():
                continue
            if name.casefold() in seen_casefold:
                raise BackendBundleError(f"{description} contains duplicate archive member {name!r}")
            seen.add(name)
            seen_casefold.add(name.casefold())
            is_registry_file = (
                allow_registry
                and name.casefold().startswith("backend/api/models/")
                and name.casefold().endswith(".json")
            )
            is_upstream_wheel_only = allow_upstream_wheel_only and _is_upstream_wheel_only_path(name)
            if (
                _is_forbidden_payload_path(name, allow_public_certificate=allow_public_certificate)
                and not is_registry_file
                and not is_upstream_wheel_only
            ):
                raise BackendBundleError(f"{description} contains forbidden payload member {name!r}")
            members.append(info)
    except BackendBundleError:
        archive.close()
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        archive.close()
        raise BackendBundleError(f"cannot inspect {description} {path}: {exc}") from exc
    return archive, tuple(sorted(members, key=lambda item: item.filename))


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, description: str) -> bytes:
    try:
        return archive.read(info)
    except (OSError, KeyError, RuntimeError, zipfile.BadZipFile) as exc:
        raise BackendBundleError(f"cannot read {description} member {info.filename!r}: {exc}") from exc


def _write_bytes(root: Path, relative: str, data: bytes) -> None:
    destination = root.joinpath(*relative.split("/"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)


def _copy_archive_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, destination_root: Path, relative: str) -> None:
    _write_bytes(destination_root, relative, _read_member(archive, info, "archive"))


def _python_archive_to_staging(spec: PythonSpec, archive_path: Path, destination: Path) -> dict[str, Any]:
    size, digest = sha256_file(archive_path)
    if digest != spec.sha256:
        raise BackendBundleError("CPython embeddable ZIP SHA-256 does not match the lock")
    archive, members = _zip_members(archive_path, "CPython embeddable ZIP")
    try:
        names = {item.filename for item in members}
        match = PYTHON_VERSION_RE.fullmatch(spec.version)
        assert match is not None
        python_prefix = f"python{match.group('major')}{match.group('minor')}"
        for required in ("python.exe", f"{python_prefix}.dll", f"{python_prefix}.zip"):
            if required not in names:
                raise BackendBundleError(f"CPython embeddable ZIP is missing {required}")
        pth_members = [item for item in members if item.filename.lower().endswith("._pth")]
        if len(pth_members) != 1:
            raise BackendBundleError("CPython embeddable ZIP must contain exactly one isolated _pth file")
        license_members = {item.filename: item for item in members}
        for license_file in spec.license_files:
            if license_file not in license_members:
                raise BackendBundleError(f"CPython license file is absent from the ZIP: {license_file}")
        for info in members:
            relative = f"python/{info.filename}"
            if info is pth_members[0]:
                continue
            _copy_archive_member(archive, info, destination, relative)
        pth_name = pth_members[0].filename
        pth_content = f"{python_prefix}.zip\n.\nLib/site-packages\n../backend\nimport site\n".encode("ascii")
        _write_bytes(destination, f"python/{pth_name}", pth_content)
        for license_file in spec.license_files:
            _write_bytes(destination, f"notices/cpython/{license_file}", _read_member(archive, license_members[license_file], "CPython ZIP"))
    finally:
        archive.close()
    return {
        "filename": spec.filename,
        "url": spec.url,
        "sha256": digest,
        "size_bytes": size,
        "version": spec.version,
        "distribution": "embeddable-zip",
        "python_executable": "python/python.exe",
        "python_path_file": f"python/{pth_name}",
        "license": {"spdx_id": spec.license_spdx_id, "url": spec.license_url},
    }


def _metadata_headers(raw: bytes, description: str) -> dict[str, list[str]]:
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackendBundleError(f"{description} METADATA cannot be parsed") from exc
    if message.defects:
        raise BackendBundleError(f"{description} METADATA contains malformed headers")
    result: dict[str, list[str]] = {}
    for key, value in message.items():
        result.setdefault(key.casefold(), []).append(str(value).strip())
    return result


def _metadata_requirements(raw: bytes, description: str) -> tuple[str, ...]:
    """Return the wheel's declared dependencies without resolving anything."""

    return tuple(_metadata_headers(raw, description).get("requires-dist", []))


def _requirement_name(value: str, description: str) -> str:
    requirement = value.split(";", 1)[0].strip()
    match = DEPENDENCY_NAME_RE.fullmatch(requirement)
    if match is None:
        raise BackendBundleError(f"{description} has an invalid Requires-Dist entry: {value!r}")
    return _normalise_distribution(match.group("name"))


def _marker_selected(value: str, *, owner: str, root_extras: Mapping[str, tuple[str, ...]]) -> bool:
    """Evaluate the small, explicit marker subset needed by the Windows lock.

    A resolver report remains authoritative for version selection, but marker
    selection is checked here so a Linux-only dependency cannot silently enter
    a Windows lock. Unknown marker syntax is rejected rather than guessed.
    """

    if ";" not in value:
        return True
    marker = value.split(";", 1)[1].strip()
    if not marker:
        raise BackendBundleError(f"invalid empty dependency marker: {value!r}")
    token_pattern = re.compile(
        r"\s*(?:(?P<paren>[()])|(?P<op>==|!=|<=|>=|<|>)|"
        r"(?P<string>'[^']*'|\"[^\"]*\")|(?P<identifier>[A-Za-z_][A-Za-z0-9_]*))"
    )
    tokens: list[tuple[str, str]] = []
    position = 0
    while position < len(marker):
        match = token_pattern.match(marker, position)
        if match is None:
            raise BackendBundleError(f"unsupported dependency marker (refusing to guess): {marker!r}")
        kind = next(key for key, token in match.groupdict().items() if token is not None)
        token = match.group(kind)
        if kind == "identifier" and token.casefold() in {"and", "or"}:
            kind, token = "boolean", token.casefold()
        tokens.append((kind, token))
        position = match.end()

    cursor = 0

    def comparison() -> bool:
        nonlocal cursor
        if cursor + 2 >= len(tokens):
            raise BackendBundleError(f"unsupported dependency marker (refusing to guess): {marker!r}")
        key_kind, key = tokens[cursor]
        op_kind, op = tokens[cursor + 1]
        value_kind, quoted = tokens[cursor + 2]
        if key_kind != "identifier" or op_kind != "op" or value_kind != "string":
            raise BackendBundleError(f"unsupported dependency marker (refusing to guess): {marker!r}")
        cursor += 3
        expected = quoted[1:-1]
        if key == "extra":
            actual_values = root_extras.get(owner, ())
            if op == "==":
                return expected in actual_values
            if op == "!=":
                return expected not in actual_values
            raise BackendBundleError(f"unsupported dependency marker comparison: {marker!r}")
        actual = {
            "sys_platform": "win32",
            "platform_system": "Windows",
            "platform_machine": "AMD64",
            "python_implementation": "CPython",
            "platform_python_implementation": "CPython",
            # PEP 508 exposes the implementation name separately from the
            # human-readable implementation aliases above.  cffi uses this
            # marker for its pycparser dependency on CPython wheels.
            "implementation_name": "cpython",
            "python_version": "3.12",
            "python_full_version": "3.12.8",
        }.get(key)
        if actual is None:
            raise BackendBundleError(f"unsupported dependency marker variable: {key}")
        if key in {"python_version", "python_full_version"} and op in {"<", "<=", ">", ">="}:
            actual_parts = tuple(int(part) if part.isdigit() else part for part in actual.split("."))
            expected_parts = tuple(int(part) if part.isdigit() else part for part in expected.split("."))
            return {"<": actual_parts < expected_parts, "<=": actual_parts <= expected_parts, ">": actual_parts > expected_parts, ">=": actual_parts >= expected_parts}[op]
        if op == "==":
            return actual == expected
        if op == "!=":
            return actual != expected
        raise BackendBundleError(f"unsupported dependency marker comparison: {marker!r}")

    def atom() -> bool:
        nonlocal cursor
        if cursor < len(tokens) and tokens[cursor] == ("paren", "("):
            cursor += 1
            result = expression()
            if cursor >= len(tokens) or tokens[cursor] != ("paren", ")"):
                raise BackendBundleError(f"unsupported dependency marker (refusing to guess): {marker!r}")
            cursor += 1
            return result
        return comparison()

    def conjunction() -> bool:
        nonlocal cursor
        results = [atom()]
        while cursor < len(tokens) and tokens[cursor] == ("boolean", "and"):
            cursor += 1
            results.append(atom())
        return all(results)

    def expression() -> bool:
        nonlocal cursor
        results = [conjunction()]
        while cursor < len(tokens) and tokens[cursor] == ("boolean", "or"):
            cursor += 1
            results.append(conjunction())
        return any(results)

    selected = expression()
    if cursor != len(tokens):
        raise BackendBundleError(f"unsupported dependency marker (refusing to guess): {marker!r}")
    return selected


def _root_extras(requirements_path: Path) -> dict[str, tuple[str, ...]]:
    """Read selected extras only to evaluate wheel metadata markers."""

    try:
        lines = requirements_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise BackendBundleError(f"cannot read production requirements {requirements_path}: {exc}") from exc
    result: dict[str, tuple[str, ...]] = {}
    pattern = re.compile(r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)\[(?P<extras>[^\]]+)\]")
    for line in lines:
        line = line.split("#", 1)[0].strip()
        match = pattern.match(line)
        if match:
            result[_normalise_distribution(match.group("name"))] = tuple(
                sorted(_normalise_distribution(item) for item in match.group("extras").split(","))
            )
    return result


def _validate_cpython_metadata(data: Any, archive_path: Path, *, allow_development: bool) -> PythonSpec:
    value = _expect_object(data, "cpython metadata")
    _expect_exact_keys(
        value,
        "cpython metadata",
        required={"schema", "schema_version", "version", "filename", "url", "sha256", "size_bytes", "python_tag", "license"},
    )
    if value["schema"] != CPYTHON_METADATA_SCHEMA_NAME or value["schema_version"] != CPYTHON_METADATA_SCHEMA_VERSION:
        raise BackendBundleError("CPython metadata schema is unsupported")
    size_bytes = value["size_bytes"]
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes <= 0:
        raise BackendBundleError("cpython metadata.size_bytes must be positive")
    spec = _validate_python(
        {key: value[key] for key in ("version", "filename", "url", "sha256", "python_tag", "license")},
        allow_development=allow_development,
    )
    if archive_path.name != spec.filename:
        raise BackendBundleError("CPython archive filename does not match authoritative metadata")
    actual_size, actual_digest = sha256_file(archive_path)
    if actual_size != size_bytes:
        raise BackendBundleError("CPython embeddable ZIP size does not match authoritative metadata")
    if actual_digest != spec.sha256:
        raise BackendBundleError("CPython embeddable ZIP SHA-256 does not match authoritative metadata")
    return spec


def _inspect_cpython_archive(spec: PythonSpec, archive_path: Path) -> None:
    archive, members = _zip_members(archive_path, "CPython embeddable ZIP")
    try:
        names = {item.filename for item in members}
        match = PYTHON_VERSION_RE.fullmatch(spec.version)
        assert match is not None
        python_prefix = f"python{match.group('major')}{match.group('minor')}"
        required = ("python.exe", f"{python_prefix}.dll", f"{python_prefix}.zip")
        missing = [name for name in required if name not in names]
        if missing:
            raise BackendBundleError(f"CPython embeddable ZIP is missing {', '.join(missing)}")
        if len([name for name in names if name.lower().endswith("._pth")]) != 1:
            raise BackendBundleError("CPython embeddable ZIP must contain exactly one isolated _pth file")
        for license_file in spec.license_files:
            if license_file not in names:
                raise BackendBundleError(f"CPython license file is absent from the ZIP: {license_file}")
    finally:
        archive.close()


def _resolver_wheel_entry(value: Any, index: int, *, allow_development: bool) -> tuple[WheelSpec, int, tuple[dict[str, str], ...]]:
    path = f"resolver.wheels[{index}]"
    item = _expect_object(value, path)
    _expect_exact_keys(
        item,
        path,
        required={
            "filename", "name", "version", "url", "source_url", "source_revision", "sha256", "size_bytes",
            "license", "python_tags", "abi_tags", "platform_tags", "dependencies",
        },
    )
    size_bytes = item["size_bytes"]
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes <= 0:
        raise BackendBundleError(f"{path}.size_bytes must be positive")
    wheel_data = {key: item[key] for key in item if key not in {"size_bytes", "dependencies"}}
    wheel = _validate_wheel(wheel_data, index, allow_development=allow_development)
    _validate_artifact_url(item["url"], f"{path}.url", wheel.filename, allow_development=allow_development)
    deps: list[dict[str, str]] = []
    for dep_index, dependency in enumerate(_expect_list(item["dependencies"], f"{path}.dependencies")):
        dep_path = f"{path}.dependencies[{dep_index}]"
        dep_value = _expect_object(dependency, dep_path)
        _expect_exact_keys(dep_value, dep_path, required={"name", "version", "requirement"})
        name = _expect_string(dep_value["name"], f"{dep_path}.name")
        version = _expect_string(dep_value["version"], f"{dep_path}.version", pattern=PACKAGE_VERSION_RE)
        requirement = _expect_string(dep_value["requirement"], f"{dep_path}.requirement")
        if _normalise_distribution(name) != _requirement_name(requirement, dep_path):
            raise BackendBundleError(f"{dep_path} name does not match requirement")
        deps.append({"name": name, "version": version, "requirement": requirement})
    if deps != sorted(deps, key=lambda item: (_normalise_distribution(item["name"]), item["version"], item["requirement"])):
        raise BackendBundleError(f"{path}.dependencies must be sorted")
    if len({(_normalise_distribution(item["name"]), item["version"]) for item in deps}) != len(deps):
        raise BackendBundleError(f"{path}.dependencies contains duplicate distributions")
    return wheel, size_bytes, tuple(deps)


_AMBIGUOUS_AUDIT_VALUES = frozenset(
    {
        "",
        "ambiguous",
        "auto",
        "default",
        "generated",
        "head",
        "inferred",
        "latest",
        "main",
        "master",
        "mixed",
        "n/a",
        "none",
        "tip",
        "trunk",
        "unknown",
        "unspecified",
    }
)


def _audited_string(value: Any, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    result = _expect_string(value, path, pattern=pattern)
    if result.casefold() in _AMBIGUOUS_AUDIT_VALUES or result.casefold().startswith(("unknown ", "inferred ")):
        raise BackendBundleError(f"{path} must be an explicit audited value")
    return result


def _audited_license(value: Any, path: str, *, allow_development: bool) -> dict[str, Any]:
    spdx_id, url, files = _validate_license(value, path, allow_development=allow_development)
    if spdx_id.casefold() in _AMBIGUOUS_AUDIT_VALUES or spdx_id.casefold().startswith("licenseref-"):
        raise BackendBundleError(f"{path}.spdx_id must be an explicit SPDX identifier")
    return {"spdx_id": spdx_id, "url": url, "files": list(files)}


def _load_audit_manifest(path: Path, *, allow_development: bool) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    value = _expect_object(load_json(path), "audit manifest")
    _expect_exact_keys(value, "audit manifest", required={"schema", "schema_version", "api", "wheels"})
    if value["schema"] != AUDIT_SCHEMA_NAME or value["schema_version"] != AUDIT_SCHEMA_VERSION:
        raise BackendBundleError("audit manifest schema is unsupported")
    api = _expect_object(value["api"], "audit.api")
    _expect_exact_keys(api, "audit.api", required={"source_url", "source_revision"})
    api_record = {
        "source_url": _validate_url(api["source_url"], "audit.api.source_url", allow_development=allow_development),
        "source_revision": _audited_string(api["source_revision"], "audit.api.source_revision", pattern=SOURCE_REVISION_RE),
    }
    records: dict[str, dict[str, Any]] = {}
    wheel_values = _expect_list(value["wheels"], "audit.wheels")
    for index, item in enumerate(wheel_values):
        path_prefix = f"audit.wheels[{index}]"
        wheel = _expect_object(item, path_prefix)
        _expect_exact_keys(wheel, path_prefix, required={"filename", "url", "source_url", "source_revision", "license"})
        filename = _safe_filename(wheel["filename"], f"{path_prefix}.filename", suffix=".whl")
        if filename in records or filename.casefold() in {item.casefold() for item in records}:
            raise BackendBundleError(f"audit.wheels contains duplicate filename {filename}")
        records[filename] = {
            "filename": filename,
            "url": _validate_url(wheel["url"], f"{path_prefix}.url", allow_development=allow_development),
            "source_url": _validate_url(wheel["source_url"], f"{path_prefix}.source_url", allow_development=allow_development),
            "source_revision": _audited_string(
                wheel["source_revision"], f"{path_prefix}.source_revision", pattern=SOURCE_REVISION_RE
            ),
            "license": _audited_license(wheel["license"], f"{path_prefix}.license", allow_development=allow_development),
        }
        _validate_artifact_url(records[filename]["url"], f"{path_prefix}.url", filename, allow_development=allow_development)
    return api_record, records


def _numeric_release(value: str, description: str) -> tuple[int, ...]:
    """Parse the stable numeric PEP 440 subset without guessing ordering."""

    if re.fullmatch(r"\d+(?:\.\d+)*", value) is None:
        raise BackendBundleError(
            f"{description} uses a non-numeric version that requires an audited resolver: {value!r}"
        )
    return tuple(int(part) for part in value.split("."))


def _normalized_release(value: tuple[int, ...]) -> tuple[int, ...]:
    result = list(value)
    while len(result) > 1 and result[-1] == 0:
        result.pop()
    return tuple(result)


def _release_has_prefix(actual: tuple[int, ...], prefix: tuple[int, ...]) -> bool:
    padded = actual + (0,) * max(0, len(prefix) - len(actual))
    return padded[: len(prefix)] == prefix


def _dependency_specifier_matches(version: str, specifier: str, description: str) -> bool:
    specifier = specifier.strip()
    if not specifier:
        return True
    actual_release = _numeric_release(version, description)
    actual = _normalized_release(actual_release)
    for clause in specifier.split(","):
        match = re.fullmatch(r"(===|==|!=|<=|>=|<|>|~=)\s*([A-Za-z0-9][A-Za-z0-9.!+_-]*\*?)", clause.strip())
        if match is None:
            raise BackendBundleError(f"{description} has an unsupported dependency specifier: {specifier!r}")
        operator, expected_text = match.groups()
        if expected_text.endswith("*"):
            if operator not in {"==", "!="}:
                raise BackendBundleError(f"{description} has an unsupported wildcard dependency specifier")
            prefix = _numeric_release(expected_text[:-1].rstrip("."), description)
            matches = _release_has_prefix(actual_release, prefix)
            if operator == "==" and not matches:
                return False
            if operator == "!=" and matches:
                return False
            continue
        expected_release = _numeric_release(expected_text, description)
        expected = _normalized_release(expected_release)
        if operator in {"===", "=="} and actual != expected:
            return False
        if operator == "!=" and actual == expected:
            return False
        if operator == "<" and not actual < expected:
            return False
        if operator == "<=" and not actual <= expected:
            return False
        if operator == ">" and not actual > expected:
            return False
        if operator == ">=" and not actual >= expected:
            return False
        if operator == "~=":
            if len(expected_release) < 2:
                raise BackendBundleError(f"{description} has an invalid compatible-release specifier")
            if actual < expected or not _release_has_prefix(actual_release, expected_release[:-1]):
                return False
    return True


def _parse_dependency(value: str, description: str) -> tuple[str, str]:
    requirement = value.split(";", 1)[0].strip()
    match = DEPENDENCY_NAME_RE.fullmatch(requirement)
    if match is None:
        raise BackendBundleError(f"{description} has an invalid Requires-Dist entry: {value!r}")
    extras = requirement[len(match.group("name")) :]
    if extras.startswith("["):
        closing = extras.find("]")
        if closing < 0:
            raise BackendBundleError(f"{description} has malformed dependency extras: {value!r}")
        extras = extras[closing + 1 :]
    return _normalise_distribution(match.group("name")), extras.strip()


def _inspect_resolver_wheel(path: Path, audit: Mapping[str, Any]) -> dict[str, Any]:
    size_bytes, sha256 = sha256_file(path)
    archive, members = _zip_members(
        path,
        f"wheel {path.name}",
        allow_upstream_wheel_only=True,
        allow_public_certificate=path.name.split("-", 1)[0].replace("_", "-").casefold() == "certifi",
    )
    try:
        dist_info, metadata_info, wheel_info, record_info = _wheel_dist_info(members)
        metadata = _metadata_headers(_read_member(archive, metadata_info, f"wheel {path.name}"), f"wheel {path.name}")
        if len(metadata.get("name", [])) != 1 or len(metadata.get("version", [])) != 1:
            raise BackendBundleError(f"wheel {path.name} METADATA must contain exactly one Name and Version")
        name, version = metadata["name"][0], metadata["version"][0]
        if PACKAGE_VERSION_RE.fullmatch(version) is None:
            raise BackendBundleError(f"wheel {path.name} has an invalid METADATA version")
        python_tags, abi_tags, platform_tags = _parse_wheel_filename(path.name, name, version)
        wheel_metadata = _metadata_headers(_read_member(archive, wheel_info, f"wheel {path.name}"), f"wheel {path.name}")
        actual_tags = tuple(sorted(set(wheel_metadata.get("tag", []))))
        expected_tags = tuple(
            sorted(f"{python}-{abi}-{platform}" for python in python_tags for abi in abi_tags for platform in platform_tags)
        )
        if not actual_tags or actual_tags != expected_tags:
            raise BackendBundleError(f"wheel {path.name} WHEEL tags do not match its filename")
        if any(tag not in {"any", WINDOWS_PLATFORM} for tag in platform_tags):
            raise BackendBundleError(f"wheel {path.name} is not a Windows-compatible wheel")
        if "any" in platform_tags and any(tag != "none" for tag in abi_tags):
            raise BackendBundleError(f"wheel {path.name} universal wheels must use the none ABI")
        compatible_tag = False
        for python_tag in python_tags:
            for abi_tag in abi_tags:
                if abi_tag == "none" and python_tag in {"py3", "py2.py3", "py312", "cp312"}:
                    compatible_tag = True
                if abi_tag == "cp312" and python_tag == "cp312":
                    compatible_tag = True
                abi3_match = re.fullmatch(r"cp3(?P<minor>\d+)", python_tag)
                if abi_tag == "abi3" and abi3_match is not None and int(abi3_match.group("minor")) <= 12:
                    compatible_tag = True
        if not compatible_tag:
            raise BackendBundleError(f"wheel {path.name} is incompatible with the managed CPython 3.12 runtime")
        _validate_wheel_record(
            archive,
            _read_member(archive, record_info, f"wheel {path.name}"),
            members,
            f"wheel {path.name}",
        )
        member_names = {item.filename for item in members}
        for license_file in audit["license"]["files"]:
            if license_file not in member_names:
                raise BackendBundleError(f"wheel {path.name} is missing audited license file {license_file}")
        return {
            **audit,
            "filename": path.name,
            "name": name,
            "version": version,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "python_tags": list(python_tags),
            "abi_tags": list(abi_tags),
            "platform_tags": list(platform_tags),
            "metadata_requirements": _metadata_requirements(
                _read_member(archive, metadata_info, f"wheel {path.name}"), f"wheel {path.name}"
            ),
        }
    finally:
        archive.close()


def generate_resolver_report(
    *,
    wheelhouse: str | os.PathLike[str],
    audit_manifest: str | os.PathLike[str],
    output: str | os.PathLike[str],
    requirements: str | os.PathLike[str] = "api/requirements.txt",
    allow_development: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Generate a deterministic report from a complete, already-resolved wheelhouse."""

    requirements_path = Path(requirements)
    try:
        parsed_requirements = parse_requirements(requirements_path, scope="production")
    except RequirementsError as exc:
        raise BackendBundleError(f"production requirements are invalid: {exc}") from exc
    _requirements_size, requirements_digest = sha256_file(requirements_path)
    api, audited_wheels = _load_audit_manifest(Path(audit_manifest), allow_development=allow_development)
    wheelhouse_path = Path(wheelhouse)
    if not wheelhouse_path.is_dir() or wheelhouse_path.is_symlink():
        raise BackendBundleError(f"wheelhouse must be a real directory: {wheelhouse_path}")
    entries = sorted(wheelhouse_path.iterdir(), key=lambda item: item.name)
    if any(item.is_symlink() or not item.is_file() for item in entries):
        raise BackendBundleError("wheelhouse must contain only regular wheel files")
    if any(not WHEEL_RE.search(item.name) for item in entries):
        raise BackendBundleError("wheelhouse must contain only .whl files")
    filenames = [item.name for item in entries]
    if len({filename.casefold() for filename in filenames}) != len(filenames):
        raise BackendBundleError("wheelhouse contains duplicate filenames")
    if filenames != sorted(audited_wheels) or set(filenames) != set(audited_wheels):
        raise BackendBundleError("wheelhouse inventory does not exactly match audit manifest")
    inspected = [_inspect_resolver_wheel(item, audited_wheels[item.name]) for item in entries]
    names = [_normalise_distribution(item["name"]) for item in inspected]
    if len(names) != len(set(names)):
        raise BackendBundleError("wheelhouse contains duplicate distributions")
    nodes = {name: item for name, item in zip(names, inspected, strict=True)}
    root_extras = _root_extras(requirements_path)
    for item, owner in zip(inspected, names, strict=True):
        dependencies: list[dict[str, str]] = []
        seen_dependencies: set[tuple[str, str]] = set()
        for requirement in item["metadata_requirements"]:
            if not _marker_selected(requirement, owner=owner, root_extras=root_extras):
                continue
            dependency_name, specifier = _parse_dependency(requirement, f"wheel {item['filename']}")
            candidate = nodes.get(dependency_name)
            if candidate is None or not _dependency_specifier_matches(candidate["version"], specifier, requirement):
                raise BackendBundleError(f"wheel {item['filename']} has an unresolved dependency {requirement!r}")
            key = (dependency_name, requirement)
            if key in seen_dependencies:
                raise BackendBundleError(f"wheel {item['filename']} declares a duplicate dependency {requirement!r}")
            seen_dependencies.add(key)
            dependencies.append({"name": candidate["name"], "version": candidate["version"], "requirement": requirement})
        item["dependencies"] = sorted(
            dependencies, key=lambda dep: (_normalise_distribution(dep["name"]), dep["version"], dep["requirement"])
        )
    roots = {
        item.normalized_name: item.version
        for item in parsed_requirements.requirements
        if _marker_selected(item.marker or "", owner=item.normalized_name, root_extras=root_extras)
    }
    for name, version in roots.items():
        if name not in nodes or nodes[name]["version"] != version:
            raise BackendBundleError(f"production requirement {name} {version} is unresolved in wheelhouse")
    reachable: set[str] = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        pending.extend(_normalise_distribution(dep["name"]) for dep in nodes[name]["dependencies"])
    if reachable != set(nodes):
        extras = sorted(set(nodes) - reachable)
        raise BackendBundleError(f"wheelhouse contains extra/unreachable distribution(s): {', '.join(extras)}")
    report = {
        "schema": RESOLVER_SCHEMA_NAME,
        "schema_version": RESOLVER_SCHEMA_VERSION,
        "target": {"python_version": "3.12.8", "python_tag": "cp312", "os": "windows", "arch": "x86_64"},
        "requirements": {"path": "api/requirements.txt", "scope": "production", "sha256": requirements_digest},
        "api": api,
        "wheels": [
            {
                key: item[key]
                for key in (
                    "filename", "name", "version", "url", "source_url", "source_revision", "sha256", "size_bytes",
                    "license", "python_tags", "abi_tags", "platform_tags", "dependencies",
                )
            }
            for item in inspected
        ],
    }
    canonical = canonical_json(report)
    output_path = Path(output)
    if output_path.exists() and not force:
        raise BackendBundleError(f"refusing to overwrite existing resolver report: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(f".{output_path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(canonical + b"\n")
        os.replace(temporary, output_path)
    except OSError as exc:
        if temporary.exists():
            temporary.unlink()
        raise BackendBundleError(f"cannot publish generated resolver report {output_path}: {exc}") from exc
    return report


def generate_lock(
    *,
    cpython_archive: str | os.PathLike[str],
    cpython_metadata: str | os.PathLike[str],
    wheelhouse: str | os.PathLike[str],
    resolver_report: str | os.PathLike[str],
    output: str | os.PathLike[str],
    requirements: str | os.PathLike[str] = "api/requirements.txt",
    api_root: str | os.PathLike[str] = "api",
    scripts_root: str | os.PathLike[str] = "scripts",
    jinx_license_file: str | os.PathLike[str] = "LICENSE",
    builder_file: str | os.PathLike[str] = __file__,
    allow_development: bool = False,
    force: bool = False,
) -> BundleLock:
    """Generate an existing-shape lock from fully supplied, audited inputs."""

    requirements_path = Path(requirements)
    try:
        parsed_requirements = parse_requirements(requirements_path, scope="production")
    except RequirementsError as exc:
        raise BackendBundleError(f"production requirements are invalid: {exc}") from exc
    _requirements_size, requirements_digest = sha256_file(requirements_path)
    resolver = _expect_object(load_json(resolver_report), "resolver report")
    _expect_exact_keys(resolver, "resolver report", required={"schema", "schema_version", "target", "requirements", "api", "wheels"})
    if resolver["schema"] != RESOLVER_SCHEMA_NAME or resolver["schema_version"] != RESOLVER_SCHEMA_VERSION:
        raise BackendBundleError("resolver report schema is unsupported")
    target = _expect_object(resolver["target"], "resolver.target")
    _expect_exact_keys(target, "resolver.target", required={"python_version", "python_tag", "os", "arch"})
    if target != {"python_version": "3.12.8", "python_tag": "cp312", "os": "windows", "arch": "x86_64"}:
        raise BackendBundleError("resolver report target must be Windows x86_64 CPython 3.12")
    requirement_binding = _expect_object(resolver["requirements"], "resolver.requirements")
    _expect_exact_keys(requirement_binding, "resolver.requirements", required={"path", "scope", "sha256"})
    if requirement_binding != {"path": "api/requirements.txt", "scope": "production", "sha256": requirements_digest}:
        raise BackendBundleError("resolver report is not bound to the exact production requirements input")
    api = _expect_object(resolver["api"], "resolver.api")
    _expect_exact_keys(api, "resolver.api", required={"source_revision", "source_url"})
    api_source_revision = _expect_string(api["source_revision"], "resolver.api.source_revision", pattern=SOURCE_REVISION_RE)
    api_source_url = _validate_url(api["source_url"], "resolver.api.source_url", allow_development=allow_development)
    python = _validate_cpython_metadata(load_json(cpython_metadata), Path(cpython_archive), allow_development=allow_development)
    _inspect_cpython_archive(python, Path(cpython_archive))
    entries = _expect_list(resolver["wheels"], "resolver.wheels")
    if not entries:
        raise BackendBundleError("resolver.wheels must contain the complete production graph")
    parsed_wheels: list[tuple[WheelSpec, int, tuple[dict[str, str], ...]]] = [
        _resolver_wheel_entry(item, index, allow_development=allow_development) for index, item in enumerate(entries)
    ]
    specs = [item[0] for item in parsed_wheels]
    if [item.filename for item in specs] != sorted(set(item.filename for item in specs)):
        raise BackendBundleError("resolver.wheels must be sorted by unique filename")
    names = [_normalise_distribution(item.name) for item in specs]
    if len(names) != len(set(names)):
        raise BackendBundleError("resolver.wheels must contain one version per distribution")
    wheelhouse_path = Path(wheelhouse)
    if not wheelhouse_path.is_dir() or wheelhouse_path.is_symlink():
        raise BackendBundleError(f"wheelhouse must be a real directory: {wheelhouse_path}")
    wheelhouse_entries = list(wheelhouse_path.iterdir())
    if any(path.is_symlink() for path in wheelhouse_entries):
        raise BackendBundleError("wheelhouse must not contain symlinks")
    if any(not path.is_file() for path in wheelhouse_entries):
        raise BackendBundleError("wheelhouse must contain only regular wheel files")
    wheel_paths = sorted(wheelhouse_entries, key=lambda path: path.name)
    if [path.name for path in wheel_paths] != [item.filename for item in specs]:
        raise BackendBundleError("wheelhouse inventory does not exactly match resolver report")
    root_extras = _root_extras(requirements_path)
    nodes = {name: spec.version for name, spec in zip(names, specs, strict=True)}
    edges: dict[str, tuple[dict[str, str], ...]] = {}
    for wheel_index, ((spec, size_bytes, dependencies), wheel_path) in enumerate(zip(parsed_wheels, wheel_paths, strict=True)):
        actual_size, actual_digest = sha256_file(wheel_path)
        if actual_size != size_bytes or actual_digest != spec.sha256:
            raise BackendBundleError(f"wheel {spec.filename} hash/size does not match resolver report")
        archive, members = _zip_members(
            wheel_path,
            f"wheel {spec.filename}",
            allow_upstream_wheel_only=True,
            allow_public_certificate=_normalise_distribution(spec.name) == "certifi",
        )
        try:
            _dist_info, metadata_info, wheel_info, _record_info = _wheel_dist_info(members)
            metadata_raw = _read_member(archive, metadata_info, f"wheel {spec.filename}")
            metadata = _metadata_headers(metadata_raw, f"wheel {spec.filename}")
            if _normalise_distribution(metadata.get("name", [""])[0]) != names[wheel_index] or metadata.get("version", [""])[0] != spec.version:
                raise BackendBundleError(f"wheel {spec.filename} metadata does not match resolver report")
            requires = _metadata_requirements(metadata_raw, f"wheel {spec.filename}")
            dependency_requirements = {item["requirement"]: item for item in dependencies}
            expected_dependencies: list[dict[str, str]] = []
            for requirement in requires:
                if _marker_selected(requirement, owner=names[wheel_index], root_extras=root_extras):
                    if requirement not in dependency_requirements:
                        raise BackendBundleError(f"wheel {spec.filename} resolver graph omits {requirement!r}")
                    expected_dependencies.append(dependency_requirements[requirement])
            if set(dependency_requirements) - set(requires):
                raise BackendBundleError(f"wheel {spec.filename} resolver graph contains an undeclared dependency")
            if sorted(expected_dependencies, key=lambda item: (_normalise_distribution(item["name"]), item["version"], item["requirement"])) != list(dependencies):
                raise BackendBundleError(f"wheel {spec.filename} resolver dependency graph does not match METADATA")
            edges[names[wheel_index]] = tuple(dependencies)
            wheel_metadata = _metadata_headers(_read_member(archive, wheel_info, f"wheel {spec.filename}"), f"wheel {spec.filename}")
            actual_tags = tuple(sorted(set(wheel_metadata.get("tag", []))))
            expected_tags = tuple(sorted(f"{python_tag}-{abi_tag}-{platform_tag}" for python_tag in spec.python_tags for abi_tag in spec.abi_tags for platform_tag in spec.platform_tags))
            if actual_tags != expected_tags:
                raise BackendBundleError(f"wheel {spec.filename} WHEEL tags do not match resolver report")
            member_names = {item.filename for item in members}
            for license_file in spec.license_files:
                if license_file not in member_names:
                    raise BackendBundleError(f"wheel {spec.filename} is missing locked license file {license_file}")
        finally:
            archive.close()
    for _owner, dependencies in edges.items():
        for dependency in dependencies:
            dep_name = _normalise_distribution(dependency["name"])
            if dep_name not in nodes or nodes[dep_name] != dependency["version"]:
                raise BackendBundleError(f"resolver graph references missing or mismatched distribution {dependency['name']}")
    roots = {item.normalized_name: item.version for item in parsed_requirements.requirements if _marker_selected(item.marker or "", owner=item.normalized_name, root_extras=root_extras)}
    for name, version in roots.items():
        if nodes.get(name) != version:
            raise BackendBundleError(f"production requirement {name} {version} is missing from resolver graph")
    reachable: set[str] = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        pending.extend(_normalise_distribution(item["name"]) for item in edges.get(name, ()))
    if reachable != set(nodes):
        extras = sorted(set(nodes) - reachable)
        raise BackendBundleError(f"resolver graph contains extra/unreachable distribution(s): {', '.join(extras)}")
    input_bindings = _source_input_bindings(
        Path(api_root),
        Path(scripts_root),
        Path(jinx_license_file),
        Path(builder_file),
    )
    if input_bindings["requirements_sha256"] != requirements_digest:
        raise BackendBundleError("API source binding does not match the exact production requirements input")
    lock_data = {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "bundle_version": "0.1.0",
        "python": {
            "version": python.version,
            "filename": python.filename,
            "url": python.url,
            "sha256": python.sha256,
            "python_tag": python.python_tag,
            "license": {"spdx_id": python.license_spdx_id, "url": python.license_url, "files": list(python.license_files)},
        },
        "wheels": [
            {
                "filename": spec.filename,
                "name": spec.name,
                "version": spec.version,
                "url": spec.url,
                "source_url": spec.source_url,
                "source_revision": spec.source_revision,
                "sha256": spec.sha256,
                "license": {"spdx_id": spec.license_spdx_id, "url": spec.license_url, "files": list(spec.license_files)},
                "python_tags": list(spec.python_tags),
                "abi_tags": list(spec.abi_tags),
                "platform_tags": list(spec.platform_tags),
            }
            for spec in specs
        ],
        "api": {
            "source_revision": api_source_revision,
            "source_url": api_source_url,
            **input_bindings,
        },
    }
    lock = validate_lock(lock_data, allow_development=allow_development)
    output_path = Path(output)
    if output_path.exists() and not force:
        raise BackendBundleError(f"refusing to overwrite existing lock: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(f".{output_path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(lock.canonical_bytes + b"\n")
        os.replace(temporary, output_path)
    except OSError as exc:
        if temporary.exists():
            temporary.unlink()
        raise BackendBundleError(f"cannot publish generated lock {output_path}: {exc}") from exc
    return lock


def _wheel_dist_info(members: Sequence[zipfile.ZipInfo]) -> tuple[str, zipfile.ZipInfo, zipfile.ZipInfo, zipfile.ZipInfo]:
    metadata = [item for item in members if item.filename.endswith(".dist-info/METADATA")]
    wheel = [item for item in members if item.filename.endswith(".dist-info/WHEEL")]
    records = [item for item in members if item.filename.endswith(".dist-info/RECORD")]
    if len(metadata) != 1 or len(wheel) != 1 or len(records) != 1:
        raise BackendBundleError("wheel must contain exactly one dist-info METADATA, WHEEL, and RECORD")
    dist_info = metadata[0].filename.split("/", 1)[0]
    return dist_info, metadata[0], wheel[0], records[0]


def _validate_record(raw: bytes, members: Sequence[zipfile.ZipInfo], description: str) -> None:
    try:
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise BackendBundleError(f"{description} RECORD is invalid") from exc
    actual = {item.filename for item in members}
    recorded: set[str] = set()
    record_name = next((item.filename for item in members if item.filename.endswith(".dist-info/RECORD")), "")
    if not record_name:
        raise BackendBundleError(f"{description} RECORD is missing")
    for row in rows:
        if len(row) != 3 or not row[0] or row[0] in recorded:
            raise BackendBundleError(f"{description} RECORD has malformed rows")
        name, digest, size = row
        if name not in actual:
            raise BackendBundleError(f"{description} RECORD references missing member {name!r}")
        if name == record_name:
            if digest or size:
                raise BackendBundleError(f"{description} RECORD row must have an empty digest and size")
        else:
            encoded_digest = digest.removeprefix("sha256=")
            if not digest.startswith("sha256=") or re.fullmatch(r"[A-Za-z0-9_-]{43}", encoded_digest) is None:
                raise BackendBundleError(f"{description} RECORD has a non-SHA-256 digest for {name!r}")
            try:
                expected_size = int(size)
            except ValueError as exc:
                raise BackendBundleError(f"{description} RECORD has an invalid size for {name!r}") from exc
            if expected_size < 0:
                raise BackendBundleError(f"{description} RECORD has a negative size for {name!r}")
        recorded.add(name)
    if actual - recorded:
        missing = sorted(actual - recorded)
        raise BackendBundleError(f"{description} RECORD omits member(s): {', '.join(missing[:4])}")


def _validate_wheel_record(
    archive: zipfile.ZipFile,
    raw: bytes,
    members: Sequence[zipfile.ZipInfo],
    description: str,
) -> None:
    """Validate RECORD structure and every recorded member digest/size."""

    _validate_record(raw, members, description)
    try:
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise BackendBundleError(f"{description} RECORD is invalid") from exc
    record_name = next(item.filename for item in members if item.filename.endswith(".dist-info/RECORD"))
    member_by_name = {item.filename: item for item in members}
    for name, digest, size in rows:
        if name == record_name:
            continue
        data = _read_member(archive, member_by_name[name], description)
        actual_digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
        if actual_digest != digest[7:] or len(data) != int(size):
            raise BackendBundleError(f"{description} RECORD digest/size does not match member {name!r}")


def _wheel_target(name: str, dist_info: str, site_packages: str) -> str | None:
    data_prefix = f"{dist_info[:-10]}.data/"
    if name.startswith(data_prefix):
        remainder = name.split(".data/", 1)[1]
        category, separator, path = remainder.partition("/")
        if not separator or category not in {"purelib", "platlib"}:
            if category == "scripts":
                return f"python/Scripts/{path}" if path else None
            if category in {"data", "headers"}:
                raise BackendBundleError(f"wheel .data/{category} files are not allowed in the backend bundle")
            raise BackendBundleError(f"wheel contains an unsupported .data category: {category}")
        return f"{site_packages}/{path}" if path else None
    return f"{site_packages}/{name}"


def _wheel_to_staging(spec: WheelSpec, wheel_path: Path, destination: Path, occupied: set[str]) -> dict[str, Any]:
    size, digest = sha256_file(wheel_path)
    if digest != spec.sha256:
        raise BackendBundleError(f"wheel {spec.filename} SHA-256 does not match the lock")
    archive, members = _zip_members(
        wheel_path,
        f"wheel {spec.filename}",
        allow_upstream_wheel_only=True,
        allow_public_certificate=_normalise_distribution(spec.name) == "certifi",
    )
    try:
        dist_info, metadata_info, wheel_info, record_info = _wheel_dist_info(members)
        metadata = _metadata_headers(_read_member(archive, metadata_info, f"wheel {spec.filename}"), f"wheel {spec.filename}")
        actual_name = metadata.get("name", [""])[0]
        actual_version = metadata.get("version", [""])[0]
        if _normalise_distribution(actual_name) != _normalise_distribution(spec.name) or actual_version != spec.version:
            raise BackendBundleError(f"wheel {spec.filename} metadata does not match the lock")
        wheel_metadata = _metadata_headers(_read_member(archive, wheel_info, f"wheel {spec.filename}"), f"wheel {spec.filename}")
        actual_tags = tuple(sorted(set(wheel_metadata.get("tag", []))))
        expected_tags = tuple(
            sorted(f"{python}-{abi}-{platform}" for python in spec.python_tags for abi in spec.abi_tags for platform in spec.platform_tags)
        )
        if actual_tags != expected_tags:
            raise BackendBundleError(f"wheel {spec.filename} WHEEL tags do not match the lock")
        _validate_record(_read_member(archive, record_info, f"wheel {spec.filename}"), members, f"wheel {spec.filename}")
        member_by_name = {item.filename: item for item in members}
        for license_file in spec.license_files:
            if license_file not in member_by_name:
                raise BackendBundleError(f"wheel {spec.filename} is missing locked license file {license_file}")
        site_packages = "python/Lib/site-packages"
        for info in members:
            if _is_upstream_wheel_only_path(info.filename):
                continue
            target = _wheel_target(info.filename, dist_info, site_packages)
            if target is None:
                continue
            if target in occupied:
                raise BackendBundleError(f"wheel installation path collision: {target}")
            occupied.add(target)
            if info is record_info:
                record_rows = csv.reader(io.StringIO(_read_member(archive, info, f"wheel {spec.filename}").decode("utf-8")))
                filtered = io.StringIO()
                writer = csv.writer(filtered, lineterminator="\n")
                for row in record_rows:
                    if row and _is_upstream_wheel_only_path(row[0]):
                        continue
                    writer.writerow(row)
                _write_bytes(destination, target, filtered.getvalue().encode("utf-8"))
            else:
                _copy_archive_member(archive, info, destination, target)
        notice_root = f"notices/wheels/{_normalise_distribution(spec.name)}-{spec.version}"
        for license_file in spec.license_files:
            _write_bytes(
                destination,
                f"{notice_root}/{license_file}",
                _read_member(archive, member_by_name[license_file], f"wheel {spec.filename}"),
            )
    finally:
        archive.close()
    return {
        "filename": spec.filename,
        "name": spec.name,
        "version": spec.version,
        "url": spec.url,
        "source_url": spec.source_url,
        "source_revision": spec.source_revision,
        "sha256": digest,
        "size_bytes": size,
        "tags": {
            "python": list(spec.python_tags),
            "abi": list(spec.abi_tags),
            "platform": list(spec.platform_tags),
        },
        "license": {"spdx_id": spec.license_spdx_id, "url": spec.license_url},
    }


def _collect_source_files(source_root: Path, destination: Path, *, label: str) -> tuple[str, ...]:
    if not source_root.is_dir() or source_root.is_symlink():
        raise BackendBundleError(f"{label} must be a real directory: {source_root}")
    staged: list[str] = []
    for current, directory_names, filenames in os.walk(source_root, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_directories: list[str] = []
        for name in sorted(directory_names, key=str.casefold):
            directory = current_path / name
            relative = directory.relative_to(source_root).as_posix()
            if directory.is_symlink():
                raise BackendBundleError(f"{label} contains an unsupported symlink: {relative}")
            if name.casefold() in IGNORED_SOURCE_DIR_PARTS:
                continue
            kept_directories.append(name)
        directory_names[:] = kept_directories
        for filename in sorted(filenames, key=str.casefold):
            source = current_path / filename
            relative = source.relative_to(source_root).as_posix()
            if source.is_symlink():
                raise BackendBundleError(f"{label} contains an unsupported symlink: {relative}")
            if not source.is_file():
                raise BackendBundleError(f"{label} contains an unsupported file type: {relative}")
            is_registry_file = relative.casefold().startswith("models/") and source.suffix.casefold() == ".json"
            if source.suffix.casefold() in IGNORED_SOURCE_SUFFIXES:
                if any(part.casefold() in FORBIDDEN_NAME_PARTS - {"models"} for part in relative.split("/")):
                    raise BackendBundleError(f"{label} contains forbidden user/dev data: {relative}")
                continue
            if _is_forbidden_payload_path(relative) and not is_registry_file:
                raise BackendBundleError(f"{label} contains forbidden user/dev data: {relative}")
            if source.suffix.casefold() not in SOURCE_SUFFIXES:
                raise BackendBundleError(f"{label} contains an unsupported source file type: {relative}")
            target = f"backend/api/{relative}"
            _ensure_regular_file(source, f"{label} source")
            _write_bytes(destination, target, source.read_bytes())
            staged.append(target)
    if not staged:
        raise BackendBundleError(f"{label} contains no production source files")
    return tuple(staged)


def _collect_scripts(scripts_root: Path, destination: Path) -> tuple[str, ...]:
    if not scripts_root.is_dir() or scripts_root.is_symlink():
        raise BackendBundleError(f"scripts root must be a real directory: {scripts_root}")
    required = ("model_catalog.py", "runtime_manifest.py")
    staged: list[str] = []
    for filename in required:
        source = scripts_root / filename
        _ensure_regular_file(source, "production helper")
        target = f"backend/scripts/{filename}"
        _write_bytes(destination, target, source.read_bytes())
        staged.append(target)
    return tuple(staged)


def _collect_jinx_license(license_file: Path, destination: Path) -> str:
    _ensure_regular_file(license_file, "Jinx license")
    if license_file.name != "LICENSE":
        raise BackendBundleError("Jinx license input must be the root LICENSE file")
    data = license_file.read_bytes()
    if not data:
        raise BackendBundleError("Jinx license input is empty")
    _write_bytes(destination, "LICENSE", data)
    return "LICENSE"


def _records_for_paths(root: Path, paths: Iterable[str]) -> tuple[dict[str, Any], ...]:
    records: list[dict[str, Any]] = []
    for relative in sorted(set(paths)):
        target = root.joinpath(*relative.split("/"))
        size, digest = sha256_file(target)
        records.append({"path": relative, "size_bytes": size, "sha256": digest})
    return tuple(records)


def _input_bindings(
    staging: Path,
    source_files: Sequence[str],
    helper_files: Sequence[str],
    license_path: str,
    builder_file: Path,
) -> dict[str, Any]:
    source_records = _records_for_paths(staging, source_files)
    helper_records = _records_for_paths(staging, helper_files)
    requirements = next(
        (item for item in source_records if item["path"] == "backend/api/requirements.txt"),
        None,
    )
    if requirements is None:
        raise BackendBundleError("API source is missing its production requirements input")
    license_record = _records_for_paths(staging, (license_path,))[0]
    _ensure_regular_file(builder_file, "backend bundle builder")
    _builder_size, builder_digest = sha256_file(builder_file)
    return {
        "source_sha256": hashlib.sha256(canonical_json(list(source_records))).hexdigest(),
        "requirements_sha256": requirements["sha256"],
        "helpers_sha256": hashlib.sha256(canonical_json(list(helper_records))).hexdigest(),
        "license": {
            "path": license_path,
            "spdx_id": "Apache-2.0",
            "sha256": license_record["sha256"],
        },
        "builder": {"path": "scripts/backend_bundle.py", "sha256": builder_digest},
    }


def _source_input_bindings(
    api_root: Path,
    scripts_root: Path,
    license_file: Path,
    builder_file: Path,
) -> dict[str, Any]:
    staging = Path(tempfile.mkdtemp(prefix=".jinx-backend-source-bindings-"))
    try:
        source_files = _collect_source_files(api_root, staging, label="API source")
        helper_files = _collect_scripts(scripts_root, staging)
        license_path = _collect_jinx_license(license_file, staging)
        return _input_bindings(staging, source_files, helper_files, license_path, builder_file)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _write_entrypoint(destination: Path) -> str:
    relative = "backend/entrypoint.py"
    source = "\n".join(
        [
            '"""Jinx production FastAPI entrypoint for the managed Windows runtime."""',
            "",
            "from __future__ import annotations",
            "",
            "import os",
            "",
            "from uvicorn import run",
            "",
            "",
            "def main() -> None:",
            "    run(",
            '        "api.main:app",',
            '        host=os.environ.get("JINX_API_HOST", "127.0.0.1"),',
            '        port=int(os.environ.get("JINX_API_PORT", "8000")),',
            "    )",
            "",
            "",
            'if __name__ == "__main__":',
            "    main()",
            "",
        ]
    ).encode("utf-8")
    _write_bytes(destination, relative, source)
    return relative


def _iter_staged_files(root: Path) -> tuple[Path, ...]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if path.is_symlink():
            raise BackendBundleError(f"staged bundle contains a symlink: {path.relative_to(root)}")
        if path.is_file():
            files.append(path)
    return tuple(sorted(files, key=lambda path: path.relative_to(root).as_posix()))


def _file_inventory(root: Path, *, exclude: Iterable[str] = ()) -> tuple[dict[str, Any], ...]:
    excluded = set(exclude)
    records: list[dict[str, Any]] = []
    for path in _iter_staged_files(root):
        relative = path.relative_to(root).as_posix()
        if relative in excluded:
            continue
        size, digest = sha256_file(path)
        records.append({"path": relative, "size_bytes": size, "sha256": digest})
    return tuple(records)


def _notice_index(python: Mapping[str, Any], wheels: Sequence[Mapping[str, Any]]) -> str:
    lines = [
        "Jinx backend bundle notices",
        "===========================",
        "",
        "Jinx backend source - Apache-2.0",
        "The Jinx license is preserved at LICENSE.",
        "",
        f"CPython {python['version']} - {python['license']['spdx_id']}",
        f"Source: {python['url']}",
        "Notice files are preserved under notices/cpython/.",
        "",
    ]
    for wheel in wheels:
        lines.extend(
            [
                f"{wheel['name']} {wheel['version']} - {wheel['license']['spdx_id']}",
                f"Source: {wheel['source_url']}",
                f"Artifact: {wheel['url']}",
                f"Notice files are preserved under notices/wheels/{_normalise_distribution(wheel['name'])}-{wheel['version']}/.",
                "",
            ]
        )
    return "\n".join(lines)


def _bundle_id(lock: BundleLock) -> str:
    return f"jinx-backend-{lock.bundle_version}-windows-x86_64"


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_json(value) + b"\n")


def _build_staging(
    lock: BundleLock,
    cpython_archive: Path,
    wheelhouse: Path,
    api_root: Path,
    scripts_root: Path,
    license_file: Path,
    builder_file: Path,
) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
    staging = Path(tempfile.mkdtemp(prefix=f".{_bundle_id(lock)}-stage-"))
    try:
        python_record = _python_archive_to_staging(lock.python, cpython_archive, staging)
        if not wheelhouse.is_dir() or wheelhouse.is_symlink():
            raise BackendBundleError(f"wheelhouse must be a real directory: {wheelhouse}")
        entries = list(wheelhouse.iterdir())
        if any(path.is_symlink() for path in entries):
            raise BackendBundleError("wheelhouse must not contain symlinks")
        wheel_paths = sorted((path for path in entries if path.is_file()), key=lambda path: path.name)
        expected = [wheel.filename for wheel in lock.wheels]
        actual = [path.name for path in wheel_paths]
        if actual != expected:
            missing = sorted(set(expected) - set(actual))
            extras = sorted(set(actual) - set(expected))
            detail = []
            if missing:
                detail.append(f"missing: {', '.join(missing)}")
            if extras:
                detail.append(f"unexpected: {', '.join(extras)}")
            raise BackendBundleError("wheelhouse inventory mismatch (" + "; ".join(detail) + ")")
        occupied: set[str] = set()
        wheel_records = []
        for spec, wheel_path in zip(lock.wheels, wheel_paths, strict=True):
            wheel_records.append(_wheel_to_staging(spec, wheel_path, staging, occupied))
        source_files = _collect_source_files(api_root, staging, label="API source")
        helper_files = _collect_scripts(scripts_root, staging)
        license_path = _collect_jinx_license(license_file, staging)
        input_bindings = _input_bindings(staging, source_files, helper_files, license_path, builder_file)
        expected_bindings = {
            "source_sha256": lock.api_source_sha256,
            "requirements_sha256": lock.api_requirements_sha256,
            "helpers_sha256": lock.api_helpers_sha256,
            "license": {
                "path": "LICENSE",
                "spdx_id": "Apache-2.0",
                "sha256": lock.jinx_license_sha256,
            },
            "builder": {"path": "scripts/backend_bundle.py", "sha256": lock.builder_sha256},
        }
        if input_bindings != expected_bindings:
            raise BackendBundleError("API, helper, license, or builder input does not match the lock")
        entrypoint = _write_entrypoint(staging)
        notice_text = _notice_index(python_record, wheel_records)
        _write_bytes(staging, "THIRD-PARTY-NOTICES.txt", notice_text.encode("utf-8"))
        payload_files = _file_inventory(
            staging,
            exclude={"bundle.json", "inventory.json", "provenance.json", "sbom.cyclonedx.json"},
        )
        payload_digest = hashlib.sha256(canonical_json(list(payload_files))).hexdigest()
        bundle = {
            "schema": BUNDLE_SCHEMA,
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "bundle_id": _bundle_id(lock),
            "bundle_version": lock.bundle_version,
            "dependency_scope": "production",
            "target": {"os": "windows", "arch": "x86_64", "python": lock.python.version},
            "runtime": {
                "python_executable": "python/python.exe",
                "python_path_file": python_record["python_path_file"],
                "working_directory": "backend",
                "module": "api.main:app",
                "entrypoint": entrypoint,
            },
            "api": {
                "source_revision": lock.api_source_revision,
                "source_url": lock.api_source_url,
                "source_files": sorted(source_files),
                "production_helpers": sorted(helper_files),
                **input_bindings,
            },
            "cpython": python_record,
            "wheels": wheel_records,
            "payload_sha256": payload_digest,
            "files": list(payload_files),
            "exclusions": [
                "system Python and pip",
                "development tooling",
                "tests, caches, secrets, and user data",
                "model weights, NVIDIA driver, and CUDA Toolkit",
            ],
        }
        inventory = {
            "schema": "jinx.backend-bundle-inventory",
            "schema_version": 1,
            "bundle_id": _bundle_id(lock),
            "bundle_version": lock.bundle_version,
            "dependency_scope": "production",
            "target": {"os": "windows", "arch": "x86_64", "python": lock.python.version},
            "artifact": {
                "component": "backend",
                "distribution": "staged-runtime",
                "scope": "production",
                "requirements_input": "api/requirements.txt",
                "manifest_artifact_id": "backend-bundle",
            },
            "components": [
                {
                    "id": "jinx-backend-source",
                    "kind": "application-source",
                    "name": "Jinx backend source",
                    "version": lock.bundle_version,
                    "sha256": lock.api_source_sha256,
                    "size_bytes": sum(item["size_bytes"] for item in _records_for_paths(staging, source_files)),
                    "license_id": "Apache-2.0",
                    "license_url": "https://www.apache.org/licenses/LICENSE-2.0",
                    "license_files": ["LICENSE"],
                    "source_url": lock.api_source_url,
                    "source_revision": lock.api_source_revision,
                    "artifact_path": "backend/api",
                    "scope": "production",
                    "production": True,
                },
                {
                    "id": "cpython-embeddable",
                    "kind": "runtime-binary",
                    "name": "CPython embeddable distribution",
                    "version": lock.python.version,
                    "sha256": lock.python.sha256,
                    "size_bytes": python_record["size_bytes"],
                    "license_id": lock.python.license_spdx_id,
                    "license_url": lock.python.license_url,
                    "license_files": list(lock.python.license_files),
                    "source_url": lock.python.url,
                    "source_revision": lock.python.version,
                    "artifact_path": lock.python.filename,
                    "scope": "production",
                    "production": True,
                },
                *[
                    {
                        "id": f"python-wheel-{_normalise_distribution(item['name'])}",
                        "kind": "python-wheel",
                        "name": item["name"],
                        "version": item["version"],
                        "sha256": item["sha256"],
                        "size_bytes": item["size_bytes"],
                        "license_id": item["license"]["spdx_id"],
                        "license_url": item["license"]["url"],
                        "license_files": [
                            f"notices/wheels/{_normalise_distribution(item['name'])}-{item['version']}/{path}"
                            for path in next(
                                spec.license_files
                                for spec in lock.wheels
                                if spec.name == item["name"] and spec.version == item["version"]
                            )
                        ],
                        "source_url": item["source_url"],
                        "source_revision": item["source_revision"],
                        "artifact_path": f"python/Lib/site-packages/{_normalise_distribution(item['name'])}.dist-info",
                        "scope": "production",
                        "production": True,
                    }
                    for item in wheel_records
                ],
            ],
            "files": list(payload_files),
            "payload_sha256": payload_digest,
            "archive_sha256": None,
        }
        provenance = {
            "schema": "jinx.backend-bundle-provenance",
            "schema_version": 1,
            "builder": {
                "name": "scripts/backend_bundle.py",
                "version": BUILDER_VERSION,
                "sha256": lock.builder_sha256,
            },
            "bundle_id": _bundle_id(lock),
            "lock_sha256": hashlib.sha256(lock.canonical_bytes).hexdigest(),
            "api": {
                "source_url": lock.api_source_url,
                "source_revision": lock.api_source_revision,
                "source_files": sorted(source_files),
                "production_helpers": sorted(helper_files),
                **input_bindings,
            },
            "cpython": python_record,
            "wheels": wheel_records,
            "payload_sha256": payload_digest,
            "reproducible": True,
        }
        sbom_components = [
            {
                "type": "application",
                "bom-ref": "jinx-backend-source",
                "name": "Jinx backend source",
                "version": lock.bundle_version,
                "hashes": [{"alg": "SHA-256", "content": lock.api_source_sha256}],
                "licenses": [{"license": {"id": "Apache-2.0"}}],
                "externalReferences": [
                    {"type": "vcs", "url": lock.api_source_url, "comment": lock.api_source_revision}
                ],
            },
            {
                "type": "application",
                "bom-ref": "cpython-embeddable",
                "name": "CPython embeddable distribution",
                "version": lock.python.version,
                "hashes": [{"alg": "SHA-256", "content": lock.python.sha256}],
                "licenses": [{"license": {"id": lock.python.license_spdx_id}}],
                "externalReferences": [{"type": "distribution", "url": lock.python.url}],
            }
        ]
        for item in wheel_records:
            sbom_components.append(
                {
                    "type": "library",
                    "bom-ref": f"python-wheel-{_normalise_distribution(item['name'])}",
                    "name": item["name"],
                    "version": item["version"],
                    "hashes": [{"alg": "SHA-256", "content": item["sha256"]}],
                    "licenses": [{"license": {"id": item["license"]["spdx_id"]}}],
                    "externalReferences": [
                        {"type": "distribution", "url": item["url"]},
                        {"type": "vcs", "url": item["source_url"], "comment": item["source_revision"]},
                    ],
                }
            )
        sbom = {
            "bomFormat": "CycloneDX",
            "specVersion": "1.5",
            "serialNumber": f"urn:jinx:{_bundle_id(lock)}",
            "version": 1,
            "metadata": {
                "component": {
                    "type": "application",
                    "name": "Jinx backend bundle",
                    "version": lock.bundle_version,
                }
            },
            "components": sorted(sbom_components, key=lambda item: item["bom-ref"]),
        }
        _write_json(staging / "inventory.json", inventory)
        _write_json(staging / "provenance.json", provenance)
        _write_json(staging / "sbom.cyclonedx.json", sbom)
        evidence_files = _records_for_paths(
            staging,
            ("inventory.json", "provenance.json", "sbom.cyclonedx.json"),
        )
        bundle["evidence"] = list(evidence_files)
        _write_json(staging / "bundle.json", bundle)
        return staging, bundle, inventory, provenance | {"sbom": sbom}
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _zip_directory(source: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.parent / f".{output.name}.{os.getpid()}.tmp"
    if temporary.exists():
        temporary.unlink()
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in _iter_staged_files(source):
                relative = path.relative_to(source).as_posix()
                info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, path.read_bytes())
        os.replace(temporary, output)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise


def _publish_directory(source: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink():
        raise BackendBundleError(f"refusing to overwrite existing output directory: {output}")
    temporary = Path(tempfile.mkdtemp(prefix=f".{output.name}-", dir=output.parent))
    try:
        shutil.copytree(source, temporary, dirs_exist_ok=True)
        os.replace(temporary, output)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def _sidecar_inventory(inventory: Mapping[str, Any], output: Path, archive_sha256: str | None) -> dict[str, Any]:
    result = json.loads(json.dumps(inventory))
    result["archive_sha256"] = archive_sha256
    if archive_sha256 is not None:
        size, _ = sha256_file(output)
        result["archive_size_bytes"] = size
    else:
        result["archive_size_bytes"] = None
    return result


def _write_sidecars(
    metadata_dir: Path,
    bundle: Mapping[str, Any],
    inventory: Mapping[str, Any],
    provenance: Mapping[str, Any],
) -> None:
    if metadata_dir.exists() or metadata_dir.is_symlink():
        raise BackendBundleError(f"refusing to overwrite existing metadata directory: {metadata_dir}")
    metadata_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{metadata_dir.name}-", dir=metadata_dir.parent))
    try:
        _write_json(temporary / "bundle.json", bundle)
        _write_json(temporary / "inventory.json", inventory)
        _write_json(temporary / "provenance.json", provenance)
        _write_json(temporary / "sbom.cyclonedx.json", load_json_from_mapping(provenance["sbom"]))
        (temporary / "THIRD-PARTY-NOTICES.txt").write_text(
            "See the bundle's THIRD-PARTY-NOTICES.txt; sidecars contain metadata only.\n", encoding="utf-8"
        )
        os.replace(temporary, metadata_dir)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def load_json_from_mapping(value: Any) -> Any:
    """Return a JSON-compatible mapping without reading from the filesystem."""

    _canonical_value(value)
    return value


def build_bundle(
    lock: BundleLock,
    *,
    cpython_archive: str | os.PathLike[str],
    wheelhouse: str | os.PathLike[str],
    api_root: str | os.PathLike[str],
    scripts_root: str | os.PathLike[str],
    license_file: str | os.PathLike[str] = "LICENSE",
    builder_file: str | os.PathLike[str] = __file__,
    output: str | os.PathLike[str],
    metadata_dir: str | os.PathLike[str] | None = None,
    force: bool = False,
) -> BuildResult:
    output_path = Path(output)
    existing_output = output_path.exists() or output_path.is_symlink()
    if existing_output and not force:
        raise BackendBundleError(f"output already exists; pass force explicitly to replace it: {output_path}")
    metadata_path = Path(metadata_dir) if metadata_dir is not None else output_path.with_name(f"{output_path.name}.metadata")
    existing_metadata = metadata_path.exists() or metadata_path.is_symlink()
    if existing_metadata and not force:
        raise BackendBundleError(f"metadata directory already exists; pass force explicitly to replace it: {metadata_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    staging, bundle, inventory, provenance_with_sbom = _build_staging(
        lock,
        Path(cpython_archive),
        Path(wheelhouse),
        Path(api_root),
        Path(scripts_root),
        Path(license_file),
        Path(builder_file),
    )
    try:
        if existing_output and output_path.suffix.casefold() != ".zip":
            if output_path.is_dir() and not output_path.is_symlink():
                shutil.rmtree(output_path)
            else:
                output_path.unlink()
        if output_path.suffix.casefold() == ".zip":
            _zip_directory(staging, output_path)
            archive_size, archive_sha256 = sha256_file(output_path)
        else:
            _publish_directory(staging, output_path)
            archive_size, archive_sha256 = None, None
        verify_bundle(output_path)
        if existing_metadata and force:
            if metadata_path.is_dir() and not metadata_path.is_symlink():
                shutil.rmtree(metadata_path)
            else:
                metadata_path.unlink()
        sidecar_inventory = _sidecar_inventory(inventory, output_path, archive_sha256)
        sidecar_provenance = json.loads(json.dumps(provenance_with_sbom))
        sidecar_provenance["artifact"] = {
            "path": output_path.name,
            "sha256": archive_sha256,
            "size_bytes": archive_size,
        }
        _write_sidecars(metadata_path, bundle, sidecar_inventory, sidecar_provenance)
        return BuildResult(
            output=output_path,
            metadata_dir=metadata_path,
            bundle_id=bundle["bundle_id"],
            archive_sha256=archive_sha256,
            archive_size_bytes=archive_size,
            payload_sha256=bundle["payload_sha256"],
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def verify_bundle(path: str | os.PathLike[str]) -> dict[str, Any]:
    bundle_path = Path(path)
    temporary: Path | None = None
    if bundle_path.is_file() and bundle_path.suffix.casefold() == ".zip":
        archive, members = _zip_members(
            bundle_path,
            "backend bundle ZIP",
            allow_registry=True,
            allow_public_certificate=True,
        )
        temporary = Path(tempfile.mkdtemp(prefix="jinx-backend-verify-"))
        try:
            for info in members:
                _write_bytes(temporary, info.filename, _read_member(archive, info, "backend bundle ZIP"))
        finally:
            archive.close()
        root = temporary
    elif bundle_path.is_dir() and not bundle_path.is_symlink():
        root = bundle_path
    else:
        raise BackendBundleError("bundle must be a real directory or .zip file")
    try:
        bundle = _expect_object(load_json(root / "bundle.json"), "bundle")
        _expect_exact_keys(
            bundle,
            "bundle",
            required={
                "schema",
                "schema_version",
                "bundle_id",
                "bundle_version",
                "dependency_scope",
                "target",
                "runtime",
                "api",
                "cpython",
                "wheels",
                "payload_sha256",
                "files",
                "evidence",
                "exclusions",
            },
        )
        if bundle["schema"] != BUNDLE_SCHEMA or bundle["schema_version"] != BUNDLE_SCHEMA_VERSION:
            raise BackendBundleError("bundle schema is unsupported")
        if bundle["dependency_scope"] != "production":
            raise BackendBundleError("backend bundle dependency scope must be production")
        for path in _iter_staged_files(root):
            relative = path.relative_to(root).as_posix()
            is_registry_file = relative.casefold().startswith("backend/api/models/") and relative.casefold().endswith(".json")
            is_certifi_ca = relative.casefold() == "python/lib/site-packages/certifi/cacert.pem"
            if (
                _is_forbidden_payload_path(relative, allow_public_certificate=is_certifi_ca)
                and not is_registry_file
            ):
                raise BackendBundleError(f"bundle contains forbidden payload member {relative!r}")
        evidence = _expect_list(bundle["evidence"], "bundle.evidence")
        evidence_records = []
        expected_evidence_paths = ["inventory.json", "provenance.json", "sbom.cyclonedx.json"]
        for index, item in enumerate(evidence):
            record = _expect_object(item, f"bundle.evidence[{index}]")
            _expect_exact_keys(record, f"bundle.evidence[{index}]", required={"path", "size_bytes", "sha256"})
            relative = _safe_relative(record["path"], f"bundle.evidence[{index}].path")
            size = record["size_bytes"]
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                raise BackendBundleError(f"bundle.evidence[{index}].size_bytes must be positive")
            digest = _expect_sha256(record["sha256"], f"bundle.evidence[{index}].sha256")
            target = root.joinpath(*relative.split("/"))
            actual_size, actual_digest = sha256_file(target)
            if actual_size != size or actual_digest != digest:
                raise BackendBundleError(f"bundle evidence hash mismatch: {relative}")
            evidence_records.append({"path": relative, "size_bytes": size, "sha256": digest})
        if [item["path"] for item in evidence_records] != expected_evidence_paths:
            raise BackendBundleError("bundle evidence inventory must bind the three release evidence files")
        inventory = _expect_object(load_json(root / "inventory.json"), "inventory")
        provenance = _expect_object(load_json(root / "provenance.json"), "provenance")
        sbom = _expect_object(load_json(root / "sbom.cyclonedx.json"), "SBOM")
        if (
            inventory.get("schema") != "jinx.backend-bundle-inventory"
            or inventory.get("bundle_id") != bundle["bundle_id"]
            or inventory.get("payload_sha256") != bundle["payload_sha256"]
        ):
            raise BackendBundleError("bundle inventory is inconsistent with bundle.json")
        if (
            provenance.get("schema") != "jinx.backend-bundle-provenance"
            or provenance.get("bundle_id") != bundle["bundle_id"]
            or provenance.get("payload_sha256") != bundle["payload_sha256"]
        ):
            raise BackendBundleError("bundle provenance is inconsistent with bundle.json")
        if sbom.get("bomFormat") != "CycloneDX" or sbom.get("specVersion") != "1.5":
            raise BackendBundleError("bundle SBOM is unsupported")
        files = _expect_list(bundle["files"], "bundle.files")
        records = []
        for index, item in enumerate(files):
            record = _expect_object(item, f"bundle.files[{index}]")
            _expect_exact_keys(record, f"bundle.files[{index}]", required={"path", "size_bytes", "sha256"})
            relative = _safe_relative(record["path"], f"bundle.files[{index}].path")
            if relative in {"bundle.json", "inventory.json", "provenance.json", "sbom.cyclonedx.json"}:
                raise BackendBundleError("bundle.files must not contain self-referential metadata")
            size = record["size_bytes"]
            if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                raise BackendBundleError(f"bundle.files[{index}].size_bytes must be non-negative")
            digest = _expect_sha256(record["sha256"], f"bundle.files[{index}].sha256")
            target = root.joinpath(*relative.split("/"))
            _ensure_regular_file(target, "bundle member")
            actual_size, actual_digest = sha256_file(target)
            if actual_size != size or actual_digest != digest:
                raise BackendBundleError(f"bundle member hash mismatch: {relative}")
            records.append({"path": relative, "size_bytes": size, "sha256": digest})
        if records != sorted(records, key=lambda item: item["path"]):
            raise BackendBundleError("bundle.files must be sorted")
        actual_records = _file_inventory(
            root, exclude={"bundle.json", "inventory.json", "provenance.json", "sbom.cyclonedx.json"}
        )
        if records != list(actual_records):
            raise BackendBundleError("bundle file inventory does not match its directory")
        payload_digest = hashlib.sha256(canonical_json(records)).hexdigest()
        if bundle["payload_sha256"] != payload_digest:
            raise BackendBundleError("bundle payload SHA-256 does not match its file inventory")
        api_binding = _expect_object(bundle["api"], "bundle.api")
        _expect_exact_keys(
            api_binding,
            "bundle.api",
            required={
                "source_revision",
                "source_url",
                "source_files",
                "production_helpers",
                "source_sha256",
                "requirements_sha256",
                "helpers_sha256",
                "license",
                "builder",
            },
        )
        source_paths = _expect_list(api_binding["source_files"], "bundle.api.source_files")
        helper_paths = _expect_list(api_binding["production_helpers"], "bundle.api.production_helpers")
        record_by_path = {item["path"]: item for item in records}
        if any(not isinstance(path, str) or not path.startswith("backend/api/") for path in source_paths) or source_paths != sorted(
            source_paths
        ):
            raise BackendBundleError("bundle API source file list is invalid")
        if helper_paths != ["backend/scripts/model_catalog.py", "backend/scripts/runtime_manifest.py"]:
            raise BackendBundleError("bundle production helper list is invalid")
        if any(path not in record_by_path for path in [*source_paths, *helper_paths, "LICENSE"]):
            raise BackendBundleError("bundle source binding references a missing payload file")
        source_records = [record_by_path[path] for path in source_paths]
        helper_records = [record_by_path[path] for path in helper_paths]
        if api_binding["source_sha256"] != hashlib.sha256(canonical_json(source_records)).hexdigest():
            raise BackendBundleError("bundle API source digest does not match its files")
        requirements_record = record_by_path.get("backend/api/requirements.txt")
        if requirements_record is None or api_binding["requirements_sha256"] != requirements_record["sha256"]:
            raise BackendBundleError("bundle requirements digest does not match API source")
        if api_binding["helpers_sha256"] != hashlib.sha256(canonical_json(helper_records)).hexdigest():
            raise BackendBundleError("bundle helper digest does not match its files")
        license_binding = _expect_object(api_binding["license"], "bundle.api.license")
        if license_binding != {
            "path": "LICENSE",
            "spdx_id": "Apache-2.0",
            "sha256": record_by_path["LICENSE"]["sha256"],
        }:
            raise BackendBundleError("bundle Jinx license binding is invalid")
        builder_binding = _expect_object(api_binding["builder"], "bundle.api.builder")
        _expect_exact_keys(builder_binding, "bundle.api.builder", required={"path", "sha256"})
        if builder_binding.get("path") != "scripts/backend_bundle.py":
            raise BackendBundleError("bundle builder path is invalid")
        _expect_sha256(builder_binding.get("sha256"), "bundle.api.builder.sha256")
        if provenance.get("api") != api_binding:
            raise BackendBundleError("bundle provenance API binding does not match bundle.json")
        provenance_builder = _expect_object(provenance.get("builder"), "provenance.builder")
        if provenance_builder.get("sha256") != builder_binding["sha256"]:
            raise BackendBundleError("bundle provenance builder digest does not match bundle.json")
        runtime = _expect_object(bundle["runtime"], "bundle.runtime")
        for field, expected in {
            "python_executable": "python/python.exe",
            "working_directory": "backend",
            "module": "api.main:app",
            "entrypoint": "backend/entrypoint.py",
        }.items():
            if runtime.get(field) != expected:
                raise BackendBundleError(f"bundle.runtime.{field} has an unexpected value")
        _ensure_regular_file(root / "python/python.exe", "managed Python executable")
        _ensure_regular_file(root / "backend/entrypoint.py", "production entrypoint")
        pth_file = root.joinpath(*str(runtime.get("python_path_file", "")).split("/"))
        _ensure_regular_file(pth_file, "isolated Python path file")
        pth_content = pth_file.read_text(encoding="ascii")
        expected_pth = "python312.zip\n.\nLib/site-packages\n../backend\nimport site\n"
        if pth_content != expected_pth:
            raise BackendBundleError("managed Python _pth file is not isolated to the bundle")
        return bundle
    finally:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate", help="validate a backend bundle lock")
    validate.add_argument("lock", type=Path)
    validate.add_argument(
        "--requirements",
        type=Path,
        help="also require the lock to bind this production requirements input",
    )
    validate.add_argument("--development", action="store_true", help="allow .invalid fixture URLs")
    sign_sidecars = subparsers.add_parser("sign-sidecar-index", help="sign the canonical backend sidecar index")
    sign_sidecars.add_argument("payload", type=Path)
    sign_sidecars.add_argument("--private-key", required=True, type=Path)
    sign_sidecars.add_argument("--key-id", required=True)
    sign_sidecars.add_argument("--output", required=True, type=Path)
    verify_sidecars = subparsers.add_parser("verify-sidecar-index", help="verify a signed backend sidecar index")
    verify_sidecars.add_argument("envelope", type=Path)
    verify_sidecars.add_argument("--public-key", required=True, type=Path)
    verify_sidecars.add_argument("--key-id", required=True)
    verify_sidecars.add_argument("--assets", type=Path, help="also verify sidecar bytes under this directory")
    generate = subparsers.add_parser("generate-lock", aliases=("generate", "lock"), help="generate a production lock from audited local inputs")
    generate.add_argument("--cpython-archive", required=True, type=Path)
    generate.add_argument("--cpython-metadata", required=True, type=Path)
    generate.add_argument("--wheelhouse", required=True, type=Path)
    generate.add_argument("--resolver-report", required=True, type=Path)
    generate.add_argument("--requirements", type=Path, default=Path("api/requirements.txt"))
    generate.add_argument("--api-root", type=Path, default=Path("api"))
    generate.add_argument("--scripts-root", type=Path, default=Path("scripts"))
    generate.add_argument("--license-file", type=Path, default=Path("LICENSE"))
    generate.add_argument("--builder-file", type=Path, default=Path(__file__))
    generate.add_argument("--output", required=True, type=Path)
    generate.add_argument("--development", action="store_true", help="allow .invalid fixture URLs")
    generate.add_argument("--force", action="store_true")
    report = subparsers.add_parser(
        "generate-resolver-report",
        aliases=("resolver-report",),
        help="generate a fail-closed resolver report from a complete wheelhouse",
    )
    report.add_argument("--wheelhouse", required=True, type=Path)
    report.add_argument("--audit-manifest", "--provenance", dest="audit_manifest", required=True, type=Path)
    report.add_argument("--requirements", type=Path, default=Path("api/requirements.txt"))
    report.add_argument("--output", required=True, type=Path)
    report.add_argument("--development", action="store_true", help="allow .invalid fixture URLs")
    report.add_argument("--force", action="store_true")
    build = subparsers.add_parser("build", help="build a deterministic backend bundle")
    build.add_argument("lock", type=Path)
    build.add_argument("--cpython-archive", required=True, type=Path)
    build.add_argument("--wheelhouse", required=True, type=Path)
    build.add_argument("--api-root", type=Path, default=Path("api"))
    build.add_argument("--scripts-root", type=Path, default=Path("scripts"))
    build.add_argument("--license-file", type=Path, default=Path("LICENSE"))
    build.add_argument("--builder-file", type=Path, default=Path(__file__))
    build.add_argument("--output", required=True, type=Path)
    build.add_argument("--metadata-dir", type=Path)
    build.add_argument("--force", action="store_true")
    build.add_argument("--development", action="store_true", help="allow .invalid fixture URLs")
    verify = subparsers.add_parser("verify", help="verify a built backend bundle")
    verify.add_argument("bundle", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "validate":
            lock = validate_lock(load_json(args.lock), allow_development=args.development)
            if args.requirements is not None:
                validate_lock_requirements(lock, args.requirements)
            print(f"valid backend bundle lock: {args.lock}")
            return 0
        if args.command == "sign-sidecar-index":
            sign_sidecar_index(
                args.payload,
                private_key=args.private_key,
                key_id=args.key_id,
                output=args.output,
            )
            print(f"signed backend sidecar index: {args.output}")
            return 0
        if args.command == "verify-sidecar-index":
            verify_sidecar_index(
                args.envelope,
                public_key=args.public_key,
                key_id=args.key_id,
                assets=args.assets,
            )
            print(f"verified backend sidecar index: {args.envelope}")
            return 0
        if args.command == "verify":
            bundle = verify_bundle(args.bundle)
            print(f"verified backend bundle: {bundle['bundle_id']}")
            return 0
        if args.command in {"generate-lock", "generate", "lock"}:
            lock = generate_lock(
                cpython_archive=args.cpython_archive,
                cpython_metadata=args.cpython_metadata,
                wheelhouse=args.wheelhouse,
                resolver_report=args.resolver_report,
                requirements=args.requirements,
                api_root=args.api_root,
                scripts_root=args.scripts_root,
                jinx_license_file=args.license_file,
                builder_file=args.builder_file,
                output=args.output,
                allow_development=args.development,
                force=args.force,
            )
            print(f"generated backend lock: {args.output} ({len(lock.wheels)} production wheel(s))")
            return 0
        if args.command in {"generate-resolver-report", "resolver-report"}:
            report = generate_resolver_report(
                wheelhouse=args.wheelhouse,
                audit_manifest=args.audit_manifest,
                requirements=args.requirements,
                output=args.output,
                allow_development=args.development,
                force=args.force,
            )
            print(f"generated resolver report: {args.output} ({len(report['wheels'])} production wheel(s))")
            return 0
        lock = validate_lock(load_json(args.lock), allow_development=args.development)
        result = build_bundle(
            lock,
            cpython_archive=args.cpython_archive,
            wheelhouse=args.wheelhouse,
            api_root=args.api_root,
            scripts_root=args.scripts_root,
            license_file=args.license_file,
            builder_file=args.builder_file,
            output=args.output,
            metadata_dir=args.metadata_dir,
            force=args.force,
        )
        print(f"built {result.bundle_id}: {result.output}")
        print(f"metadata: {result.metadata_dir}")
        if result.archive_sha256:
            print(f"archive sha256: {result.archive_sha256}")
        return 0
    except BackendBundleError as exc:
        print(f"backend bundle blocked: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
