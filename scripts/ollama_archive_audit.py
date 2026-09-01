#!/usr/bin/env python3
"""Audit an operator-supplied official Ollama Windows standalone ZIP.

This checker never downloads or extracts an archive.  It binds the bytes that
were supplied by the operator to an expected version, SHA-256, size, and
source URL, then hashes every regular ZIP member.  License and notice files
must be present in the archive; their presence is evidence only and is never
turned into an inferred redistribution permission.

The output is standard-library JSON with sorted keys and stable member order,
so it can be retained as release-compliance evidence or compared in CI.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

SCHEMA_NAME = "jinx.ollama-archive-audit"
SCHEMA_VERSION = 1
ARCHIVE_KIND = "official-standalone-zip"
CHUNK_SIZE = 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
WINDOWS_RESERVED_NAMES = {
    "aux",
    "clock$",
    "con",
    "nul",
    "prn",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
}


class OllamaArchiveAuditError(ValueError):
    """Raised when an archive or its required provenance is incomplete."""


def _duplicate_key_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise OllamaArchiveAuditError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_float(value: str) -> Any:
    raise OllamaArchiveAuditError(f"floating-point JSON values are not allowed: {value}")


def _reject_constant(value: str) -> Any:
    raise OllamaArchiveAuditError(f"non-finite JSON values are not allowed: {value}")


def load_json(path: str | Path) -> Any:
    """Load strict JSON evidence, rejecting duplicate keys and floats."""

    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
        return json.loads(
            raw,
            object_pairs_hook=_duplicate_key_object,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except OllamaArchiveAuditError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise OllamaArchiveAuditError(f"cannot read valid JSON from {source}: {exc}") from exc


def _canonical_value(value: Any, path: str = "value") -> None:
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return
    if isinstance(value, str):
        if not value.isascii():
            raise OllamaArchiveAuditError(f"{path} contains non-ASCII text")
        return
    if isinstance(value, float):
        raise OllamaArchiveAuditError(f"{path} contains a floating-point value")
    if isinstance(value, list):
        for index, item in enumerate(value):
            _canonical_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise OllamaArchiveAuditError(f"{path} contains a non-ASCII object key")
            _canonical_value(item, f"{path}.{key}")
        return
    raise OllamaArchiveAuditError(f"{path} contains unsupported JSON type {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    """Return the canonical compact JSON representation used by the audit."""

    _canonical_value(value)
    try:
        return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True).encode(
            "ascii"
        )
    except (TypeError, ValueError) as exc:
        raise OllamaArchiveAuditError(f"cannot canonicalize audit evidence: {exc}") from exc


def _expect_string(value: Any, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value or not value.isascii():
        raise OllamaArchiveAuditError(f"{path} must be a non-empty ASCII string")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise OllamaArchiveAuditError(f"{path} has an invalid value")
    return value


def _expect_sha256(value: Any, path: str) -> str:
    return _expect_string(value, path, pattern=SHA256_RE)


def _expect_positive_integer(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise OllamaArchiveAuditError(f"{path} must be a positive integer")
    return value


def _validate_source_url(value: str, version: str) -> str:
    source_url = _expect_string(value, "source_url")
    try:
        parsed = urlparse(source_url)
        port = parsed.port
    except ValueError as exc:
        raise OllamaArchiveAuditError(f"source_url is malformed: {exc}") from exc
    host = (parsed.hostname or "").casefold()
    official_github = parsed.path == f"/ollama/ollama/releases/download/v{version}/ollama-windows-amd64.zip"
    official_github = host == "github.com" and official_github
    official_ollama = (
        host in {"ollama.com", "www.ollama.com"}
        and parsed.path.startswith("/download/")
        and parsed.path.rsplit("/", 1)[-1].casefold() == "ollama-windows-amd64.zip"
    )
    if (
        parsed.scheme != "https"
        or not host
        or port is not None
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path in {"", "/"}
        or not (official_github or official_ollama)
    ):
        raise OllamaArchiveAuditError(
            "source_url must be an HTTPS URL for the official Ollama download or Ollama GitHub release"
        )
    return source_url


def _safe_member_name(name: str) -> str:
    if not name or not name.isascii() or "\\" in name or "\x00" in name:
        raise OllamaArchiveAuditError(f"unsafe archive member name: {name!r}")
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in name):
        raise OllamaArchiveAuditError(f"unsafe archive member name: {name!r}")
    if name.endswith("/"):
        # Directory entries are safe metadata but are not auditable payload
        # entries.  They are ignored after their path has been validated.
        name = name.rstrip("/")
    if not name or name.startswith("/") or ":" in name:
        raise OllamaArchiveAuditError(f"unsafe archive member name: {name!r}")
    parts = name.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise OllamaArchiveAuditError(f"unsafe archive member name: {name!r}")
    pure = PurePosixPath(name)
    if pure.is_absolute() or any(part in {".", ".."} for part in pure.parts):
        raise OllamaArchiveAuditError(f"unsafe archive member name: {name!r}")
    for part in parts:
        if part.endswith((".", " ")):
            raise OllamaArchiveAuditError(f"archive member is not safe on Windows: {name!r}")
        if part.casefold().split(".", 1)[0] in WINDOWS_RESERVED_NAMES:
            raise OllamaArchiveAuditError(f"archive member uses a reserved Windows name: {name!r}")
    return name


def _member_kind(path: str) -> str | None:
    """Classify evidence by an explicit, conservative filename convention."""

    parts = path.casefold().split("/")
    basename = parts[-1]
    stem = basename.rsplit(".", 1)[0]
    license_names = {"license", "licence", "copying"}
    notice_names = {"notice", "notices"}
    if stem in license_names or "licenses" in parts[:-1] or "license" in parts[:-1]:
        return "license"
    if stem in notice_names or stem.startswith(("third-party-notice", "third_party_notice", "thirdpartynotice")):
        return "notice"
    return None


def _hash_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    try:
        with archive.open(info, mode="r") as stream:
            for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                size += len(chunk)
                digest.update(chunk)
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
        raise OllamaArchiveAuditError(f"cannot read archive member {info.filename!r}: {exc}") from exc
    if size != info.file_size:
        raise OllamaArchiveAuditError(
            f"archive member {info.filename!r} size changed while reading ({size} != {info.file_size})"
        )
    return size, digest.hexdigest()


def _hash_archive(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                size += len(chunk)
                digest.update(chunk)
    except OSError as exc:
        raise OllamaArchiveAuditError(f"cannot hash archive {path}: {exc}") from exc
    return size, digest.hexdigest()


def audit_archive(
    archive_path: str | Path,
    *,
    expected_version: str,
    expected_archive_sha256: str,
    expected_archive_size: int,
    source_url: str,
    require_notice_files: bool = True,
) -> dict[str, Any]:
    """Return canonicalizable audit evidence, or fail closed with an error.

    The default requires license and third-party notice members in the ZIP.
    The Ollama standalone Windows archive is an upstream artifact that does
    not carry those files, so the runtime publisher may opt into the explicit
    ``require_notice_files=False`` mode only when it supplies separately
    verified license evidence.  This keeps the historical archive-audit CLI
    strict while making the actual upstream standalone layout representable.
    """

    path = Path(archive_path)
    version = _expect_string(expected_version, "expected_version", pattern=VERSION_RE)
    expected_sha = _expect_sha256(expected_archive_sha256, "expected_archive_sha256")
    expected_size = _expect_positive_integer(expected_archive_size, "expected_archive_size")
    source = _validate_source_url(source_url, version)
    if path.is_symlink() or not path.is_file():
        raise OllamaArchiveAuditError(f"archive must be a regular file: {path}")

    actual_size, actual_sha = _hash_archive(path)
    if actual_size != expected_size:
        raise OllamaArchiveAuditError(f"archive size does not match expected size ({actual_size} != {expected_size})")
    if actual_sha != expected_sha:
        raise OllamaArchiveAuditError(f"archive SHA-256 does not match expected digest ({actual_sha} != {expected_sha})")

    inventory: list[dict[str, Any]] = []
    seen_casefold: set[str] = set()
    file_paths: set[str] = set()
    directory_paths: set[str] = set()
    license_files: list[dict[str, Any]] = []
    notice_files: list[dict[str, Any]] = []
    try:
        archive = zipfile.ZipFile(path, mode="r")
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise OllamaArchiveAuditError(f"archive is not a readable ZIP: {path}") from exc
    with archive:
        for info in archive.infolist():
            name = _safe_member_name(info.filename)
            if info.flag_bits & 0x1:
                raise OllamaArchiveAuditError(f"archive contains an encrypted member: {name!r}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise OllamaArchiveAuditError(f"archive contains a symbolic-link member: {name!r}")
            if mode not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise OllamaArchiveAuditError(f"archive contains a non-regular member: {name!r}")
            if mode == stat.S_IFDIR and not info.is_dir():
                raise OllamaArchiveAuditError(f"archive contains a directory with a file entry: {name!r}")
            folded = name.casefold()
            parts = folded.split("/")
            ancestors = {"/".join(parts[:index]) for index in range(1, len(parts))}
            if ancestors & file_paths:
                raise OllamaArchiveAuditError(f"archive member is nested below a file: {name!r}")
            if info.is_dir():
                if folded in file_paths:
                    raise OllamaArchiveAuditError(f"archive path is both a file and directory: {name!r}")
                directory_paths.add(folded)
                continue
            if folded in seen_casefold:
                raise OllamaArchiveAuditError(f"archive contains duplicate member: {name!r}")
            if folded in directory_paths:
                raise OllamaArchiveAuditError(f"archive path is both a file and directory: {name!r}")
            seen_casefold.add(folded)
            file_paths.add(folded)
            directory_paths.update(ancestors)
            size, digest = _hash_member(archive, info)
            entry = {"path": name, "sha256": digest, "size_bytes": size}
            inventory.append(entry)
            kind = _member_kind(name)
            if kind == "license":
                if size == 0:
                    raise OllamaArchiveAuditError(f"license evidence is empty: {name!r}")
                license_files.append(entry)
            elif kind == "notice":
                if size == 0:
                    raise OllamaArchiveAuditError(f"notice evidence is empty: {name!r}")
                notice_files.append(entry)

    inventory.sort(key=lambda entry: entry["path"])
    if not any(entry["path"].casefold() == "ollama.exe" for entry in inventory):
        raise OllamaArchiveAuditError("archive is missing required ollama.exe")
    if require_notice_files and not license_files:
        raise OllamaArchiveAuditError("archive has no identifiable license file")
    if require_notice_files and not notice_files:
        raise OllamaArchiveAuditError("archive has no identifiable notice file")
    license_files.sort(key=lambda entry: entry["path"])
    notice_files.sort(key=lambda entry: entry["path"])

    return {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "archive": {
            "kind": ARCHIVE_KIND,
            "source_url": source,
            "version": version,
            "version_source": "operator-supplied",
            "sha256": actual_sha,
            "size_bytes": actual_size,
        },
        "inventory": inventory,
        "required_files": {"ollama_exe": "ollama.exe"},
        "notice_evidence": {
            "status": "presence-only-unreviewed" if license_files and notice_files else "not-present-in-archive",
            "license_files": license_files,
            "notice_files": notice_files,
            "rights_inference": "none",
        },
    }


def _write_output(path: Path, evidence: dict[str, Any]) -> None:
    if path.exists() or path.is_symlink():
        raise OllamaArchiveAuditError(f"refusing to overwrite existing output: {path}")
    created = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            created = True
            stream.write(canonical_json(evidence) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        if created and path.exists():
            try:
                path.unlink()
            except OSError:
                pass
        raise OllamaArchiveAuditError(f"cannot write audit evidence {path}: {exc}") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", help="operator-supplied Ollama Windows standalone ZIP")
    parser.add_argument("--archive", dest="archive_option", help="archive path (alternative to the positional path)")
    parser.add_argument("--version", required=True, dest="expected_version")
    parser.add_argument("--archive-sha256", required=True, dest="expected_archive_sha256")
    parser.add_argument("--archive-size", required=True, type=int, dest="expected_archive_size")
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--output", type=Path, help="write canonical JSON evidence to a new file")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    archive = args.archive_option or args.archive
    if not archive or (args.archive_option and args.archive):
        _parser().error("provide exactly one archive path")
    try:
        evidence = audit_archive(
            archive,
            expected_version=args.expected_version,
            expected_archive_sha256=args.expected_archive_sha256,
            expected_archive_size=args.expected_archive_size,
            source_url=args.source_url,
        )
        rendered = canonical_json(evidence) + b"\n"
        if args.output:
            _write_output(args.output, evidence)
        else:
            sys.stdout.buffer.write(rendered)
    except OllamaArchiveAuditError as exc:
        print(f"ollama archive audit failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
