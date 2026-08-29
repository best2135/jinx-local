#!/usr/bin/env python3
"""Validate the signed desktop bootstrap pins supplied to a release build.

The Tauri shell reads these values at compile time.  This gate intentionally
requires the release URL, trust key ID, exact envelope digest, and contract
identity for both the runtime manifest and the model catalog.  It never
downloads or signs anything and it does not provide fallback production
values.  Missing or development-only inputs therefore stop a release before
the installer is built.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class BootstrapPreflightError(ValueError):
    """Raised when a release bootstrap pin is missing or unsafe."""


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
KEY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")

RUNTIME_KEY_ID = "release-2026"
CATALOG_KEY_ID = "catalog-2026"


def _duplicate_key_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise BootstrapPreflightError(f"duplicate JSON key: {key!r}")
        value[key] = item
    return value


def _reject_float(value: str) -> Any:
    raise BootstrapPreflightError(f"floating-point JSON values are not allowed: {value}")


def _load_envelope(path: Path) -> tuple[bytes, Mapping[str, Any]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BootstrapPreflightError(f"cannot read bootstrap envelope {path}: {exc}") from exc
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_duplicate_key_object,
            parse_float=_reject_float,
            parse_constant=_reject_float,
        )
    except BootstrapPreflightError:
        raise
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise BootstrapPreflightError(f"bootstrap envelope {path} is invalid JSON: {exc}") from exc
    if not isinstance(value, Mapping):
        raise BootstrapPreflightError(f"bootstrap envelope {path} must be an object")
    return raw, value


def _reject_development(value: str, name: str) -> None:
    lower = value.lower()
    if (
        "development" in lower
        or "placeholder" in lower
        or "example.invalid" in lower
        or lower.startswith("dev-")
    ):
        raise BootstrapPreflightError(f"{name} contains development-only trust material")


def _required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name)
    if value is None or not value.strip():
        raise BootstrapPreflightError(f"{name} is required for a production desktop build")
    if value != value.strip() or not value.isascii():
        raise BootstrapPreflightError(f"{name} contains invalid text")
    _reject_development(value, name)
    return value


def _validate_url(value: str, name: str) -> str:
    parsed = urlparse(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise BootstrapPreflightError(f"{name} must be a secure HTTPS resource URL") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or port is not None
        or parsed.path in ("", "/")
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.hostname.lower() in {"localhost", "example.invalid"}
        or parsed.hostname.lower().endswith(".invalid")
    ):
        raise BootstrapPreflightError(f"{name} must be a secure HTTPS resource URL")
    return value


def _validate_digest(value: str, name: str) -> str:
    if SHA256_RE.fullmatch(value) is None:
        raise BootstrapPreflightError(f"{name} must be a lowercase SHA-256 digest")
    return value


def _validate_id(value: str, name: str) -> str:
    if ID_RE.fullmatch(value) is None:
        raise BootstrapPreflightError(f"{name} is invalid")
    return value


def _validate_key_id(value: str, name: str, expected: str) -> str:
    if KEY_ID_RE.fullmatch(value) is None:
        raise BootstrapPreflightError(f"{name} is invalid")
    if value != expected:
        raise BootstrapPreflightError(
            f"{name} must be the embedded trust key ID {expected!r}; rotate the app trust map explicitly"
        )
    return value


def _validate_version(value: str, name: str) -> str:
    if VERSION_RE.fullmatch(value) is None:
        raise BootstrapPreflightError(f"{name} is invalid")
    return value


def _envelope_identity(path: Path, *, catalog: bool) -> dict[str, str]:
    if any(part.lower() == "development" for part in path.parts):
        raise BootstrapPreflightError(f"development fixture cannot authorize a release: {path}")
    raw, envelope = _load_envelope(path)
    payload = envelope.get("payload")
    if not isinstance(payload, Mapping):
        raise BootstrapPreflightError(f"bootstrap envelope {path} payload must be an object")
    key_id = envelope.get("key_id")
    if not isinstance(key_id, str):
        raise BootstrapPreflightError(f"bootstrap envelope {path} key_id is missing")
    if catalog:
        artifact_id = payload.get("catalog_id")
        version = payload.get("catalog_version")
    else:
        artifact_id = payload.get("manifest_id")
        release = payload.get("release")
        version = release.get("runtime_version") if isinstance(release, Mapping) else None
    if not isinstance(artifact_id, str) or not isinstance(version, str):
        raise BootstrapPreflightError(f"bootstrap envelope {path} identity is incomplete")
    return {
        "key_id": key_id,
        "id": artifact_id,
        "version": version,
        "envelope_sha256": hashlib.sha256(raw).hexdigest(),
    }


def inspect_bootstrap_environment(
    environment: Mapping[str, str] | None = None,
    *,
    runtime_envelope: str | Path | None = None,
    catalog_envelope: str | Path | None = None,
) -> dict[str, dict[str, str]]:
    """Validate compile-time production pins and optionally bind them to files."""

    values = os.environ if environment is None else environment
    runtime = {
        "url": _validate_url(
            _required(values, "JINX_RUNTIME_MANIFEST_BOOTSTRAP_URL"),
            "JINX_RUNTIME_MANIFEST_BOOTSTRAP_URL",
        ),
        "envelope_sha256": _validate_digest(
            _required(values, "JINX_RUNTIME_MANIFEST_BOOTSTRAP_SHA256"),
            "JINX_RUNTIME_MANIFEST_BOOTSTRAP_SHA256",
        ),
        "manifest_id": _validate_id(
            _required(values, "JINX_RUNTIME_MANIFEST_BOOTSTRAP_ID"),
            "JINX_RUNTIME_MANIFEST_BOOTSTRAP_ID",
        ),
        "runtime_version": _validate_version(
            _required(values, "JINX_RUNTIME_MANIFEST_BOOTSTRAP_VERSION"),
            "JINX_RUNTIME_MANIFEST_BOOTSTRAP_VERSION",
        ),
        "key_id": _validate_key_id(
            _required(values, "JINX_RUNTIME_MANIFEST_BOOTSTRAP_KEY_ID"),
            "JINX_RUNTIME_MANIFEST_BOOTSTRAP_KEY_ID",
            RUNTIME_KEY_ID,
        ),
    }
    catalog = {
        "url": _validate_url(
            _required(values, "JINX_MODEL_CATALOG_BOOTSTRAP_URL"),
            "JINX_MODEL_CATALOG_BOOTSTRAP_URL",
        ),
        "envelope_sha256": _validate_digest(
            _required(values, "JINX_MODEL_CATALOG_BOOTSTRAP_SHA256"),
            "JINX_MODEL_CATALOG_BOOTSTRAP_SHA256",
        ),
        "catalog_id": _validate_id(
            _required(values, "JINX_MODEL_CATALOG_BOOTSTRAP_ID"),
            "JINX_MODEL_CATALOG_BOOTSTRAP_ID",
        ),
        "catalog_version": _validate_version(
            _required(values, "JINX_MODEL_CATALOG_BOOTSTRAP_VERSION"),
            "JINX_MODEL_CATALOG_BOOTSTRAP_VERSION",
        ),
        "key_id": _validate_key_id(
            _required(values, "JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID"),
            "JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID",
            CATALOG_KEY_ID,
        ),
    }

    for label, configured, path, is_catalog in (
        ("runtime", runtime, runtime_envelope, False),
        ("catalog", catalog, catalog_envelope, True),
    ):
        if path is None:
            continue
        identity = _envelope_identity(Path(path), catalog=is_catalog)
        expected = {
            "key_id": configured["key_id"],
            "id": configured["catalog_id"] if is_catalog else configured["manifest_id"],
            "version": configured["catalog_version"] if is_catalog else configured["runtime_version"],
            "envelope_sha256": configured["envelope_sha256"],
        }
        if identity != expected:
            raise BootstrapPreflightError(
                f"{label} bootstrap pins do not match the selected signed envelope {path}"
            )
    return {"runtime": runtime, "catalog": catalog}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-envelope", type=Path, help="optional exact signed runtime envelope to bind")
    parser.add_argument("--catalog-envelope", type=Path, help="optional exact signed catalog envelope to bind")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        pins = inspect_bootstrap_environment(
            runtime_envelope=args.runtime_envelope,
            catalog_envelope=args.catalog_envelope,
        )
    except BootstrapPreflightError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(pins, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
