#!/usr/bin/env python3
"""Validate and stage the pinned Ollama Windows standalone runtime.

The desktop runtime manager consumes the exact upstream ZIP named by this
lock.  This module deliberately does not download anything: a Windows CI
publisher (or an operator) supplies the archive, the release checksum file,
and the source license evidence.  All three inputs are copied into a private
staging directory and verified there before the directory is atomically
promoted.  That makes the CI runner the authoritative place to perform the
large archive transfer while keeping local checks small and deterministic.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlparse

try:
    from scripts.ollama_archive_audit import (
        OllamaArchiveAuditError,
        audit_archive,
        canonical_json,
        load_json,
    )
except ModuleNotFoundError:  # Direct ``python scripts/ollama_runtime.py`` execution.
    from ollama_archive_audit import (  # type: ignore[no-redef]
        OllamaArchiveAuditError,
        audit_archive,
        canonical_json,
        load_json,
    )


SCHEMA_NAME = "jinx.ollama-runtime-lock"
SCHEMA_VERSION = 1
EVIDENCE_SCHEMA_NAME = "jinx.ollama-runtime-evidence"
EVIDENCE_SCHEMA_VERSION = 1
COMPONENT = "ollama"
ARTIFACT_ID = "ollama-standalone"
ARCHIVE_KIND = "official-standalone-zip"
ARCHIVE_FILENAME = "ollama-windows-amd64.zip"
OLLAMA_REPOSITORY = "https://github.com/ollama/ollama"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_REVISION_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_MEMBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+/-]*$")
MAX_INTEGER = (1 << 63) - 1
LICENSE_TEXT_MARKERS = (
    b"MIT License",
    b"Copyright (c) Ollama",
    b"Permission is hereby granted",
)


class OllamaRuntimeError(ValueError):
    """Raised when a runtime lock, input, or staged artifact is unsafe."""


def _expect_object(value: object, path: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise OllamaRuntimeError(f"{path} must be an object")
    return value


def _expect_list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise OllamaRuntimeError(f"{path} must be an array")
    return value


def _expect_string(value: object, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value or not value.isascii():
        raise OllamaRuntimeError(f"{path} must be a non-empty ASCII string")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise OllamaRuntimeError(f"{path} has an invalid value")
    return value


def _expect_exact_keys(value: Mapping[str, object], path: str, required: set[str]) -> None:
    unknown = sorted(set(value) - required)
    missing = sorted(required - set(value))
    if unknown:
        raise OllamaRuntimeError(f"{path} contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise OllamaRuntimeError(f"{path} is missing field(s): {', '.join(missing)}")


def _expect_sha256(value: object, path: str) -> str:
    return _expect_string(value, path, pattern=SHA256_RE)


def _expect_positive_int(value: object, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > MAX_INTEGER:
        raise OllamaRuntimeError(f"{path} must be a positive integer no larger than {MAX_INTEGER}")
    return value


def _expect_url(value: object, path: str) -> str:
    text = _expect_string(value, path)
    try:
        parsed = urlparse(text)
        port = parsed.port
    except ValueError as exc:
        raise OllamaRuntimeError(f"{path} is malformed: {exc}") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or port is not None
        or parsed.username
        or parsed.password
        or parsed.params
        or parsed.query
        or parsed.fragment
        or parsed.path in {"", "/"}
    ):
        raise OllamaRuntimeError(f"{path} must be an HTTPS URL without credentials, port, query, or fragment")
    return text


def _safe_member(value: object, path: str) -> str:
    name = _expect_string(value, path)
    if (
        SAFE_MEMBER_RE.fullmatch(name) is None
        or name.startswith("/")
        or name.endswith("/")
        or any(part in {"", ".", ".."} for part in name.split("/"))
        or "\\" in name
        or ":" in name
    ):
        raise OllamaRuntimeError(f"{path} must be a safe relative archive member")
    return name


def _expect_sorted_members(value: object, path: str) -> list[str]:
    members = [_safe_member(item, f"{path}[{index}]") for index, item in enumerate(_expect_list(value, path))]
    folded = [member.casefold() for member in members]
    if not members or len(folded) != len(set(folded)) or members != sorted(members, key=lambda member: (member.casefold(), member)):
        raise OllamaRuntimeError(f"{path} must be sorted, unique, and non-empty")
    return members


def _validate_artifact(value: object, version: str) -> dict[str, object]:
    artifact = _expect_object(value, "lock.artifact")
    _expect_exact_keys(
        artifact,
        "lock.artifact",
        {"id", "kind", "filename", "version", "url", "sha256", "size_bytes"},
    )
    if _expect_string(artifact["id"], "lock.artifact.id") != ARTIFACT_ID:
        raise OllamaRuntimeError("lock.artifact.id must be ollama-standalone")
    if _expect_string(artifact["kind"], "lock.artifact.kind") != ARCHIVE_KIND:
        raise OllamaRuntimeError("lock.artifact.kind must be official-standalone-zip")
    if _expect_string(artifact["filename"], "lock.artifact.filename") != ARCHIVE_FILENAME:
        raise OllamaRuntimeError(f"lock.artifact.filename must be {ARCHIVE_FILENAME}")
    if _expect_string(artifact["version"], "lock.artifact.version", pattern=VERSION_RE) != version:
        raise OllamaRuntimeError("lock.artifact.version must equal lock.runtime_version")
    url = _expect_url(artifact["url"], "lock.artifact.url")
    parsed = urlparse(url)
    expected_path = f"/ollama/ollama/releases/download/v{version}/{ARCHIVE_FILENAME}"
    if parsed.hostname.casefold() != "github.com" or parsed.path != expected_path:
        raise OllamaRuntimeError("lock.artifact.url must be the pinned official Ollama GitHub release archive")
    _expect_sha256(artifact["sha256"], "lock.artifact.sha256")
    _expect_positive_int(artifact["size_bytes"], "lock.artifact.size_bytes")
    return artifact


def _validate_source(value: object, version: str) -> dict[str, object]:
    source = _expect_object(value, "lock.source")
    _expect_exact_keys(
        source,
        "lock.source",
        {
            "repository",
            "revision",
            "url",
            "release_url",
            "checksum_url",
            "checksum_sha256",
            "checksum_size_bytes",
        },
    )
    if _expect_string(source["repository"], "lock.source.repository") != OLLAMA_REPOSITORY:
        raise OllamaRuntimeError("lock.source.repository must be the official Ollama repository")
    revision = _expect_string(source["revision"], "lock.source.revision", pattern=SOURCE_REVISION_RE)
    source_url = _expect_url(source["url"], "lock.source.url")
    release_url = _expect_url(source["release_url"], "lock.source.release_url")
    checksum_url = _expect_url(source["checksum_url"], "lock.source.checksum_url")
    if source_url != f"{OLLAMA_REPOSITORY}/tree/{revision}":
        raise OllamaRuntimeError("lock.source.url must identify the immutable Ollama source revision")
    if release_url != f"{OLLAMA_REPOSITORY}/releases/tag/v{version}":
        raise OllamaRuntimeError("lock.source.release_url must identify the locked Ollama release")
    if checksum_url != f"{OLLAMA_REPOSITORY}/releases/download/v{version}/sha256sum.txt":
        raise OllamaRuntimeError("lock.source.checksum_url must identify the locked release checksum file")
    _expect_sha256(source["checksum_sha256"], "lock.source.checksum_sha256")
    _expect_positive_int(source["checksum_size_bytes"], "lock.source.checksum_size_bytes")
    return source


def _validate_license(value: object, revision: str) -> dict[str, object]:
    license_data = _expect_object(value, "lock.license")
    _expect_exact_keys(
        license_data,
        "lock.license",
        {"spdx_id", "url", "sha256", "evidence_filename", "archive_paths", "notice_status", "rights_inference"},
    )
    if _expect_string(license_data["spdx_id"], "lock.license.spdx_id") != "MIT":
        raise OllamaRuntimeError("lock.license.spdx_id must be MIT")
    license_url = _expect_url(license_data["url"], "lock.license.url")
    expected_url = f"https://raw.githubusercontent.com/ollama/ollama/{revision}/LICENSE"
    if license_url != expected_url:
        raise OllamaRuntimeError("lock.license.url must identify the license at the locked source revision")
    _expect_sha256(license_data["sha256"], "lock.license.sha256")
    evidence_filename = _expect_string(license_data["evidence_filename"], "lock.license.evidence_filename")
    if evidence_filename not in {"LICENSE", "LICENSE.txt"}:
        raise OllamaRuntimeError("lock.license.evidence_filename must be LICENSE or LICENSE.txt")
    archive_paths = _expect_list(license_data["archive_paths"], "lock.license.archive_paths")
    if archive_paths:
        _expect_sorted_members(archive_paths, "lock.license.archive_paths")
    notice_status = _expect_string(license_data["notice_status"], "lock.license.notice_status")
    if notice_status not in {"present-in-archive", "not-present-in-archive"}:
        raise OllamaRuntimeError("lock.license.notice_status is unsupported")
    if _expect_string(license_data["rights_inference"], "lock.license.rights_inference") != "none":
        raise OllamaRuntimeError("lock.license.rights_inference must be none")
    return license_data


def _validate_archive(value: object) -> dict[str, object]:
    archive = _expect_object(value, "lock.archive")
    _expect_exact_keys(archive, "lock.archive", {"members"})
    members = _expect_sorted_members(archive["members"], "lock.archive.members")
    if "ollama.exe" not in {member.casefold() for member in members}:
        raise OllamaRuntimeError("lock.archive.members must include ollama.exe")
    return {"members": members}


def validate_lock(lock: object) -> dict[str, object]:
    """Validate an Ollama runtime lock and return it unchanged."""

    value = _expect_object(lock, "lock")
    _expect_exact_keys(
        value,
        "lock",
        {"schema", "schema_version", "component", "runtime_version", "target", "artifact", "source", "license", "archive"},
    )
    if value["schema"] != SCHEMA_NAME or value["schema_version"] != SCHEMA_VERSION:
        raise OllamaRuntimeError("lock schema is unsupported")
    if _expect_string(value["component"], "lock.component") != COMPONENT:
        raise OllamaRuntimeError("lock.component must be ollama")
    version = _expect_string(value["runtime_version"], "lock.runtime_version", pattern=VERSION_RE)
    target = _expect_object(value["target"], "lock.target")
    _expect_exact_keys(target, "lock.target", {"os", "arch"})
    if _expect_string(target["os"], "lock.target.os") != "windows":
        raise OllamaRuntimeError("lock.target.os must be windows")
    if _expect_string(target["arch"], "lock.target.arch") != "x86_64":
        raise OllamaRuntimeError("lock.target.arch must be x86_64")
    _validate_artifact(value["artifact"], version)
    source = _validate_source(value["source"], version)
    _validate_license(value["license"], str(source["revision"]))
    _validate_archive(value["archive"])
    return value


def _regular_file(path: str | os.PathLike[str], label: str) -> Path:
    candidate = Path(path)
    if candidate.is_symlink() or not candidate.is_file():
        raise OllamaRuntimeError(f"{label} must be a regular file: {candidate}")
    return candidate


def _hash_file(path: Path, label: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(chunk)
                digest.update(chunk)
    except OSError as exc:
        raise OllamaRuntimeError(f"cannot read {label} {path}: {exc}") from exc
    return size, digest.hexdigest()


def _verify_checksum_file(lock: Mapping[str, object], path: Path) -> dict[str, object]:
    source = _expect_object(lock["source"], "lock.source")
    artifact = _expect_object(lock["artifact"], "lock.artifact")
    size, digest = _hash_file(path, "release checksum file")
    if size != source["checksum_size_bytes"] or digest != source["checksum_sha256"]:
        raise OllamaRuntimeError("release checksum file does not match its pinned size or SHA-256")
    try:
        lines = path.read_bytes().decode("ascii").splitlines()
    except (OSError, UnicodeError) as exc:
        raise OllamaRuntimeError(f"release checksum file is not ASCII text: {path}") from exc
    target_name = str(artifact["filename"])
    matches: list[str] = []
    seen_names: set[str] = set()
    for line in lines:
        parts = line.split()
        if len(parts) != 2 or SHA256_RE.fullmatch(parts[0]) is None:
            raise OllamaRuntimeError("release checksum file contains a malformed line")
        name = parts[1].removeprefix("./")
        if not name or name in seen_names:
            raise OllamaRuntimeError("release checksum file contains a duplicate or empty filename")
        seen_names.add(name)
        if name == target_name:
            matches.append(parts[0])
    if len(matches) != 1 or matches[0] != artifact["sha256"]:
        raise OllamaRuntimeError("release checksum file does not bind the locked Ollama archive digest")
    return {"url": source["checksum_url"], "sha256": digest, "size_bytes": size, "matched_filename": target_name}


def _verify_license_file(lock: Mapping[str, object], path: Path) -> dict[str, object]:
    license_data = _expect_object(lock["license"], "lock.license")
    expected_name = str(license_data["evidence_filename"])
    if path.name != expected_name:
        raise OllamaRuntimeError(f"license evidence filename must be {expected_name}")
    size, digest = _hash_file(path, "license evidence")
    if digest != license_data["sha256"] or size <= 0:
        raise OllamaRuntimeError("license evidence does not match its pinned SHA-256")
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise OllamaRuntimeError(f"cannot read license evidence {path}: {exc}") from exc
    if any(marker not in content for marker in LICENSE_TEXT_MARKERS):
        raise OllamaRuntimeError("license evidence does not contain the expected Ollama MIT notice")
    return {
        "url": license_data["url"],
        "spdx_id": license_data["spdx_id"],
        "sha256": digest,
        "size_bytes": size,
        "filename": expected_name,
    }


def _verify_archive(lock: Mapping[str, object], path: Path) -> tuple[dict[str, object], dict[str, object]]:
    artifact = _expect_object(lock["artifact"], "lock.artifact")
    if path.name != str(artifact["filename"]):
        raise OllamaRuntimeError(f"Ollama archive filename must be {artifact['filename']}")
    version, source_url = str(artifact["version"]), str(artifact["url"])
    size, digest = _hash_file(path, "Ollama archive")
    if size != artifact["size_bytes"]:
        raise OllamaRuntimeError(f"Ollama archive size mismatch: expected {artifact['size_bytes']}, got {size}")
    if digest != artifact["sha256"]:
        raise OllamaRuntimeError(f"Ollama archive SHA-256 mismatch: expected {artifact['sha256']}, got {digest}")
    try:
        audit = audit_archive(
            path,
            expected_version=version,
            expected_archive_sha256=str(artifact["sha256"]),
            expected_archive_size=int(artifact["size_bytes"]),
            source_url=source_url,
            require_notice_files=False,
        )
    except OllamaArchiveAuditError as exc:
        raise OllamaRuntimeError(f"Ollama archive structural audit failed: {exc}") from exc
    archive_data = _expect_object(lock["archive"], "lock.archive")
    expected_members = {str(member).casefold() for member in _expect_list(archive_data["members"], "lock.archive.members")}
    actual_members = {str(entry["path"]).casefold() for entry in _expect_list(audit["inventory"], "archive audit inventory")}
    if actual_members != expected_members:
        missing = sorted(expected_members - actual_members)
        extra = sorted(actual_members - expected_members)
        raise OllamaRuntimeError(f"Ollama archive member set differs from lock (missing={missing}, extra={extra})")
    license_data = _expect_object(lock["license"], "lock.license")
    archive_notice = _expect_object(audit["notice_evidence"], "archive audit notice evidence")
    expected_notice_status = str(license_data["notice_status"])
    actual_notice_status = str(archive_notice["status"])
    archive_paths = {
        str(entry["path"]).casefold() for entry in _expect_list(license_data["archive_paths"], "lock.license.archive_paths")
    }
    actual_license_paths = {
        str(entry["path"]).casefold() for entry in _expect_list(archive_notice["license_files"], "archive audit license files")
    }
    if actual_license_paths != archive_paths:
        raise OllamaRuntimeError("archive license members differ from lock")
    if expected_notice_status == "not-present-in-archive":
        if actual_notice_status != "not-present-in-archive" or archive_paths or archive_notice["notice_files"]:
            raise OllamaRuntimeError("archive unexpectedly contains license or notice members")
    elif actual_notice_status != "presence-only-unreviewed":
        raise OllamaRuntimeError("archive is missing the license or notice members required by the lock")
    return {"sha256": digest, "size_bytes": size, "members": audit["inventory"]}, audit


def verify_runtime(
    lock: object,
    archive_path: str | os.PathLike[str],
    checksum_path: str | os.PathLike[str],
    license_path: str | os.PathLike[str],
) -> dict[str, object]:
    """Verify all supplied bytes against a lock and return deterministic evidence."""

    validated = validate_lock(lock)
    archive = _regular_file(archive_path, "Ollama archive")
    checksum = _regular_file(checksum_path, "release checksum file")
    license_file = _regular_file(license_path, "license evidence")
    artifact_data, archive_audit = _verify_archive(validated, archive)
    checksum_data = _verify_checksum_file(validated, checksum)
    license_data = _verify_license_file(validated, license_file)
    return {
        "schema": EVIDENCE_SCHEMA_NAME,
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "component": COMPONENT,
        "target": validated["target"],
        "runtime_version": validated["runtime_version"],
        "artifact": {
            **_expect_object(validated["artifact"], "lock.artifact"),
            "verified_sha256": artifact_data["sha256"],
            "verified_size_bytes": artifact_data["size_bytes"],
        },
        "source": validated["source"],
        "license": {
            **_expect_object(validated["license"], "lock.license"),
            "verified": license_data,
        },
        "checksum": checksum_data,
        "archive": {
            "notice_status": _expect_object(validated["license"], "lock.license")["notice_status"],
            "audit": archive_audit,
        },
        "verification": {
            "status": "verified",
            "rights_inference": "none",
            "downloaded_by": "caller",
        },
    }


def _copy_input(source: Path, destination: Path, label: str) -> None:
    try:
        with source.open("rb") as source_stream, destination.open("xb") as destination_stream:
            shutil.copyfileobj(source_stream, destination_stream, length=1024 * 1024)
            destination_stream.flush()
            os.fsync(destination_stream.fileno())
    except OSError as exc:
        raise OllamaRuntimeError(f"cannot stage {label}: {exc}") from exc


def _write_new(path: Path, value: object, label: str) -> None:
    try:
        with path.open("xb") as stream:
            stream.write(canonical_json(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise OllamaRuntimeError(f"cannot write {label}: {exc}") from exc


def stage_runtime(
    lock: object,
    archive_path: str | os.PathLike[str],
    checksum_path: str | os.PathLike[str],
    license_path: str | os.PathLike[str],
    destination: str | os.PathLike[str],
) -> dict[str, object]:
    """Verify and atomically stage an Ollama archive with its evidence."""

    validated = validate_lock(lock)
    destination_path = Path(destination)
    if destination_path.exists() or destination_path.is_symlink():
        raise OllamaRuntimeError(f"refusing to overwrite existing staging directory: {destination_path}")
    parent = destination_path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=f".{destination_path.name}.", dir=parent))
    except OSError as exc:
        raise OllamaRuntimeError(f"cannot create staging directory near {destination_path}: {exc}") from exc
    try:
        artifact = _expect_object(validated["artifact"], "lock.artifact")
        license_data = _expect_object(validated["license"], "lock.license")
        staged_archive = temporary / str(artifact["filename"])
        staged_checksum = temporary / "sha256sum.txt"
        staged_license = temporary / str(license_data["evidence_filename"])
        _copy_input(_regular_file(archive_path, "Ollama archive"), staged_archive, "Ollama archive")
        _copy_input(_regular_file(checksum_path, "release checksum file"), staged_checksum, "release checksum file")
        _copy_input(_regular_file(license_path, "license evidence"), staged_license, "license evidence")
        evidence = verify_runtime(validated, staged_archive, staged_checksum, staged_license)
        _write_new(temporary / "runtime.json", validated, "staged runtime lock")
        _write_new(temporary / "audit.json", evidence, "staged runtime audit")
        try:
            os.replace(temporary, destination_path)
        except OSError as exc:
            raise OllamaRuntimeError(f"cannot atomically promote staged Ollama runtime: {exc}") from exc
        return evidence
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def _write_output(path: Path, value: object) -> None:
    if path.exists() or path.is_symlink():
        raise OllamaRuntimeError(f"refusing to overwrite existing output: {path}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(canonical_json(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise OllamaRuntimeError(f"cannot write output {path}: {exc}") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser("validate", help="validate a checked-in Ollama runtime lock")
    validate_parser.add_argument("lock", type=Path)

    for command, description in (
        ("verify", "verify supplied Ollama bytes without staging them"),
        ("stage", "verify and atomically stage supplied Ollama bytes"),
    ):
        command_parser = subparsers.add_parser(command, help=description)
        command_parser.add_argument("lock", type=Path)
        command_parser.add_argument("--archive", required=True, type=Path)
        command_parser.add_argument("--checksum", required=True, type=Path)
        command_parser.add_argument("--license", required=True, type=Path)
        if command == "verify":
            command_parser.add_argument("--output", type=Path)
        else:
            command_parser.add_argument("--output-dir", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        lock = load_json(args.lock)
        if args.command == "validate":
            validate_lock(lock)
            sys.stdout.buffer.write(canonical_json(lock) + b"\n")
        elif args.command == "verify":
            evidence = verify_runtime(lock, args.archive, args.checksum, args.license)
            if args.output:
                _write_output(args.output, evidence)
            else:
                sys.stdout.buffer.write(canonical_json(evidence) + b"\n")
        else:
            evidence = stage_runtime(lock, args.archive, args.checksum, args.license, args.output_dir)
            sys.stdout.buffer.write(canonical_json(evidence) + b"\n")
    except (OllamaRuntimeError, OllamaArchiveAuditError) as exc:
        print(f"ollama runtime check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
