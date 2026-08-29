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
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

SCHEMA_NAME = "jinx.backend-bundle-lock"
SCHEMA_VERSION = 1
BUNDLE_SCHEMA = "jinx.backend-bundle"
BUNDLE_SCHEMA_VERSION = 1
BUILDER_VERSION = "1"
WINDOWS_PLATFORM = "win_amd64"
PYTHON_VERSION_RE = re.compile(r"^(?P<major>3)\.(?P<minor>\d+)\.(?P<micro>\d+)$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
WHEEL_RE = re.compile(r"\.whl$", re.IGNORECASE)
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SOURCE_REVISION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")
IGNORED_SOURCE_SUFFIXES = frozenset({".md", ".rst", ".adoc", ".map"})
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
    version = _expect_string(value["version"], f"{path}.version", pattern=VERSION_RE)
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
    _expect_exact_keys(api, "lock.api", required={"source_revision", "source_url"})
    api_source_revision = _expect_string(api["source_revision"], "lock.api.source_revision", pattern=SOURCE_REVISION_RE)
    api_source_url = _validate_url(api["source_url"], "lock.api.source_url", allow_development=allow_development)
    canonical_bytes = canonical_json(value)
    return BundleLock(bundle_version, api_source_revision, api_source_url, python, wheels, canonical_bytes)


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


def _is_forbidden_payload_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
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


def _zip_members(
    path: Path, description: str, *, allow_registry: bool = False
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
            if _is_forbidden_payload_path(name) and not is_registry_file:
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
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BackendBundleError(f"{description} METADATA is not UTF-8") from exc
    result: dict[str, list[str]] = {}
    for line in text.splitlines():
        if not line:
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        result.setdefault(key.casefold(), []).append(value.strip())
    return result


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
    recorded = {row[0] for row in rows if row}
    if actual - recorded:
        missing = sorted(actual - recorded)
        raise BackendBundleError(f"{description} RECORD omits member(s): {', '.join(missing[:4])}")
    if any(len(row) not in {1, 3} for row in rows):
        raise BackendBundleError(f"{description} RECORD has malformed rows")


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
    archive, members = _zip_members(wheel_path, f"wheel {spec.filename}")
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
            target = _wheel_target(info.filename, dist_info, site_packages)
            if target is None:
                continue
            if target in occupied:
                raise BackendBundleError(f"wheel installation path collision: {target}")
            occupied.add(target)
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
    for source in sorted(source_root.rglob("*"), key=lambda path: path.as_posix().casefold()):
        relative = source.relative_to(source_root).as_posix()
        if source.is_symlink():
            raise BackendBundleError(f"{label} contains an unsupported symlink: {relative}")
        if not source.is_file():
            continue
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
        "Jinx backend bundle third-party notices",
        "========================================",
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
                "source_files": list(source_files),
                "production_helpers": list(helper_files),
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
            "builder": {"name": "scripts/backend_bundle.py", "version": BUILDER_VERSION},
            "bundle_id": _bundle_id(lock),
            "lock_sha256": hashlib.sha256(lock.canonical_bytes).hexdigest(),
            "api": {"source_url": lock.api_source_url, "source_revision": lock.api_source_revision},
            "cpython": python_record,
            "wheels": wheel_records,
            "payload_sha256": payload_digest,
            "reproducible": True,
        }
        sbom_components = [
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
        _write_json(staging / "bundle.json", bundle)
        _write_json(staging / "inventory.json", inventory)
        _write_json(staging / "provenance.json", provenance)
        _write_json(staging / "sbom.cyclonedx.json", sbom)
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
        lock, Path(cpython_archive), Path(wheelhouse), Path(api_root), Path(scripts_root)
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
        archive, members = _zip_members(bundle_path, "backend bundle ZIP", allow_registry=True)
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
            if _is_forbidden_payload_path(relative) and not is_registry_file:
                raise BackendBundleError(f"bundle contains forbidden payload member {relative!r}")
        files = _expect_list(bundle["files"], "bundle.files")
        records = []
        for index, item in enumerate(files):
            record = _expect_object(item, f"bundle.files[{index}]")
            _expect_exact_keys(record, f"bundle.files[{index}]", required={"path", "size_bytes", "sha256"})
            relative = _safe_relative(record["path"], f"bundle.files[{index}].path")
            if relative in {"bundle.json", "inventory.json", "provenance.json", "sbom.cyclonedx.json"}:
                raise BackendBundleError("bundle.files must not contain self-referential metadata")
            size = record["size_bytes"]
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                raise BackendBundleError(f"bundle.files[{index}].size_bytes must be positive")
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
    validate.add_argument("--development", action="store_true", help="allow .invalid fixture URLs")
    build = subparsers.add_parser("build", help="build a deterministic backend bundle")
    build.add_argument("lock", type=Path)
    build.add_argument("--cpython-archive", required=True, type=Path)
    build.add_argument("--wheelhouse", required=True, type=Path)
    build.add_argument("--api-root", type=Path, default=Path("api"))
    build.add_argument("--scripts-root", type=Path, default=Path("scripts"))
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
            validate_lock(load_json(args.lock), allow_development=args.development)
            print(f"valid backend bundle lock: {args.lock}")
            return 0
        if args.command == "verify":
            bundle = verify_bundle(args.bundle)
            print(f"verified backend bundle: {bundle['bundle_id']}")
            return 0
        lock = validate_lock(load_json(args.lock), allow_development=args.development)
        result = build_bundle(
            lock,
            cpython_archive=args.cpython_archive,
            wheelhouse=args.wheelhouse,
            api_root=args.api_root,
            scripts_root=args.scripts_root,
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
