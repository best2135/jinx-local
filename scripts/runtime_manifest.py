#!/usr/bin/env python3
"""Create and verify signed Jinx desktop runtime manifests.

The manifest is intentionally a small, dependency-free contract.  A signed
envelope signs the canonical UTF-8 JSON representation of ``payload`` only;
the envelope carries the payload digest as an inexpensive pre-signature check.
The same canonicalization and field validation are used by the publisher and
the future Tauri verifier.

Ed25519 support is provided by an already-installed ``cryptography`` package
when available, or by the system OpenSSL 3 CLI.  This module does not add a
runtime dependency to the application.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

SCHEMA_NAME = "jinx.runtime-manifest"
SCHEMA_VERSION = 1
ENVELOPE_VERSION = 1
SIGNATURE_ALGORITHM = "Ed25519"
COMPONENTS = ("backend", "ollama", "comfyui", "webview2")
CAPABILITIES = ("chat", "image", "video")
CHANNELS = ("stable", "beta")
CAPABILITY_STATUSES = ("supported", "limited", "unavailable")
AUDIT_STATUSES = ("audited", "example-only")
COMPONENT_STRATEGIES = {
    "backend": "jinx-bundle",
    "ollama": "official-standalone",
    "comfyui": "separate-process",
    "webview2": "microsoft-evergreen-bootstrapper",
}
# WebView2's ``downloadBootstrapper`` mode is managed by Microsoft/Tauri at
# install time.  It is deliberately not a Jinx-downloaded artifact, so the
# manifest records the strategy but no staged bytes.
DYNAMIC_COMPONENTS = frozenset({"webview2"})
DYNAMIC_COMPONENT_VERSIONS = {"webview2": "0.0.0"}
MANIFEST_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
KEY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
ARTIFACT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
BUILD_RE = re.compile(r"^\d{5,}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
PATH_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
MAX_ARTIFACT_SIZE = (1 << 63) - 1


class ManifestError(ValueError):
    """Raised when a manifest, envelope, compatibility target, or artifact is unsafe."""


class SigningUnavailable(RuntimeError):
    """Raised when no supported Ed25519 implementation is available."""


@dataclass(frozen=True)
class CompatibilityTarget:
    """Facts supplied by the desktop before it accepts a runtime manifest."""

    os: str = "windows"
    arch: str = "x86_64"
    windows_build: int | None = None
    client_version: str | None = None
    api_version: str | None = None
    gpu_vendor: str | None = "nvidia"
    capabilities: frozenset[str] = frozenset()


@dataclass(frozen=True)
class VerifiedEnvelope:
    """The verified payload and bytes that Tauri should pass to its installer."""

    envelope: dict[str, Any]
    payload: dict[str, Any]
    canonical_payload: bytes


def _duplicate_key_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ManifestError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_json_float(value: str) -> Any:
    raise ManifestError(f"floating-point JSON values are not allowed: {value}")


def _reject_json_constant(value: str) -> Any:
    raise ManifestError(f"non-finite JSON value is not allowed: {value}")


def load_json(path: str | os.PathLike[str]) -> Any:
    """Load strict JSON, rejecting duplicate keys, floats, and trailing data."""

    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"cannot read {source}: {exc}") from exc
    try:
        value = json.loads(
            raw,
            object_pairs_hook=_duplicate_key_object,
            parse_float=_reject_json_float,
            parse_constant=_reject_json_constant,
        )
    except ManifestError:
        raise
    except (json.JSONDecodeError, ValueError, UnicodeError) as exc:
        raise ManifestError(f"invalid JSON in {source}: {exc}") from exc
    return value


def _assert_canonical_value(value: Any, path: str = "payload") -> None:
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return
    if isinstance(value, str):
        if not value.isascii():
            raise ManifestError(f"{path} contains non-ASCII text")
        return
    if isinstance(value, float):
        raise ManifestError(f"{path} contains a floating-point value")
    if isinstance(value, list):
        for index, item in enumerate(value):
            _assert_canonical_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ManifestError(f"{path} contains a non-string object key")
            if not key.isascii():
                raise ManifestError(f"{path} contains a non-ASCII object key")
            _assert_canonical_value(item, f"{path}.{key}")
        return
    raise ManifestError(f"{path} contains unsupported JSON type {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    """Return deterministic compact JSON bytes used as the Ed25519 message.

    Manifest strings are ASCII-only so this representation is straightforward
    to reproduce in Rust with sorted object keys, compact separators, and UTF-8
    output.  Arrays are validated in semantic sort order where order is not
    meaningful by the schema.
    """

    _assert_canonical_value(value)
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as exc:
        raise ManifestError(f"cannot canonicalize JSON: {exc}") from exc
    return encoded.encode("utf-8")


def _expect_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestError(f"{path} must be an object")
    return value


def _expect_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ManifestError(f"{path} must be an array")
    return value


def _expect_string(value: Any, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value:
        raise ManifestError(f"{path} must be a non-empty string")
    if not value.isascii():
        raise ManifestError(f"{path} must contain ASCII text")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise ManifestError(f"{path} has an invalid value")
    return value


def _expect_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ManifestError(f"{path} must be a boolean")
    return value


def _expect_positive_int(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > MAX_ARTIFACT_SIZE:
        raise ManifestError(f"{path} must be a positive integer no larger than {MAX_ARTIFACT_SIZE}")
    return value


def _expect_exact_keys(
    value: Mapping[str, Any],
    path: str,
    *,
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    allowed = required | (optional or set())
    unknown = sorted(set(value) - allowed)
    missing = sorted(required - set(value))
    if unknown:
        raise ManifestError(f"{path} contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise ManifestError(f"{path} is missing field(s): {', '.join(missing)}")


def _expect_sorted_unique_strings(
    value: Any,
    path: str,
    allowed: set[str] | None,
    *,
    pattern: re.Pattern[str] | None = None,
) -> list[str]:
    entries = _expect_list(value, path)
    result = [_expect_string(entry, f"{path}[{index}]", pattern=pattern) for index, entry in enumerate(entries)]
    if allowed is not None and any(entry not in allowed for entry in result):
        invalid = sorted(set(result) - allowed)
        raise ManifestError(f"{path} contains unknown value(s): {', '.join(invalid)}")
    if result != sorted(set(result)):
        raise ManifestError(f"{path} must be sorted and contain no duplicates")
    return result


def _expect_url(value: Any, path: str, *, allow_example: bool) -> str:
    url = _expect_string(value, path)
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ManifestError(f"{path} is malformed: {exc}") from exc
    if parsed.scheme != "https" or not host:
        raise ManifestError(f"{path} must be an HTTPS URL")
    if port is not None:
        raise ManifestError(f"{path} must not contain an explicit port")
    if not parsed.path or parsed.path == "/":
        raise ManifestError(f"{path} must name a remote resource")
    if parsed.username or parsed.password or parsed.fragment:
        raise ManifestError(f"{path} must not contain credentials or a fragment")
    host = host.lower()
    if host.endswith(".invalid") or host in {"example.invalid", "localhost"}:
        if not allow_example:
            raise ManifestError(f"{path} uses a development-only host")
    return url


def _expect_relative_filename(value: Any, path: str) -> str:
    name = _expect_string(value, path)
    if "\\" in name or "/" in name or ":" in name or name in {".", ".."}:
        raise ManifestError(f"{path} must be a single safe filename")
    if PATH_PART_RE.fullmatch(name) is None:
        raise ManifestError(f"{path} must contain only safe filename characters")
    return name


def _expect_version(value: Any, path: str) -> str:
    return _expect_string(value, path, pattern=VERSION_RE)


def _expect_rfc3339_utc(value: Any, path: str) -> str:
    timestamp = _expect_string(value, path, pattern=RFC3339_UTC_RE)
    try:
        parsed = dt.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ManifestError(f"{path} is not a valid UTC timestamp") from exc
    if parsed.year < 2000:
        raise ManifestError(f"{path} is outside the supported release range")
    return timestamp


def _validate_license(value: Any, path: str, *, allow_example: bool) -> None:
    license_data = _expect_object(value, path)
    _expect_exact_keys(license_data, path, required={"spdx_id", "notice_url"})
    _expect_string(license_data["spdx_id"], f"{path}.spdx_id")
    _expect_url(license_data["notice_url"], f"{path}.notice_url", allow_example=allow_example)


def _validate_provenance(value: Any, path: str, *, allow_example: bool) -> None:
    provenance = _expect_object(value, path)
    _expect_exact_keys(
        provenance,
        path,
        required={"source_url", "source_revision", "audit_status", "sbom_url", "notices_url"},
    )
    _expect_url(provenance["source_url"], f"{path}.source_url", allow_example=allow_example)
    _expect_string(provenance["source_revision"], f"{path}.source_revision")
    audit_status = _expect_string(provenance["audit_status"], f"{path}.audit_status")
    if audit_status not in AUDIT_STATUSES:
        raise ManifestError(f"{path}.audit_status is unknown")
    if audit_status == "example-only" and not allow_example:
        raise ManifestError(f"{path} is a development-only placeholder")
    _expect_url(provenance["sbom_url"], f"{path}.sbom_url", allow_example=allow_example)
    _expect_url(provenance["notices_url"], f"{path}.notices_url", allow_example=allow_example)


def _version_parts(value: str) -> tuple[int, int, int, int, str]:
    match = VERSION_RE.fullmatch(value)
    if match is None:
        raise ManifestError(f"invalid version: {value}")
    version_parts = re.split(r"[-+]", value, maxsplit=1)
    core = version_parts[0]
    suffix = version_parts[1] if len(version_parts) == 2 else ""
    numbers = core.split(".")
    numeric = tuple(int(number) for number in numbers)
    numeric = numeric + (0,) * (4 - len(numeric))
    return numeric[0], numeric[1], numeric[2], numeric[3], suffix


def _compare_versions(left: str, right: str) -> int:
    left_parts = _version_parts(left)
    right_parts = _version_parts(right)
    if left_parts[:4] != right_parts[:4]:
        return (left_parts[:4] > right_parts[:4]) - (left_parts[:4] < right_parts[:4])
    left_suffix, right_suffix = left_parts[4], right_parts[4]
    if not left_suffix or not right_suffix:
        return (not left_suffix) - (not right_suffix)
    return (left_suffix > right_suffix) - (left_suffix < right_suffix)


def validate_manifest(payload: Any, *, allow_development: bool = False) -> dict[str, Any]:
    """Validate a manifest payload and return it unchanged.

    Validation is fail-closed: every object has an explicit allow-list, all
    arrays whose order is non-semantic must already be sorted, and model
    weights are prohibited from a runtime manifest.
    """

    manifest = _expect_object(payload, "payload")
    _expect_exact_keys(
        manifest,
        "payload",
        required={
            "schema",
            "schema_version",
            "manifest_id",
            "release",
            "target",
            "compatibility",
            "components",
            "artifacts",
            "bundled_models",
            "rollback",
        },
    )
    if manifest["schema"] != SCHEMA_NAME:
        raise ManifestError("payload.schema is not the supported Jinx manifest schema")
    if manifest["schema_version"] != SCHEMA_VERSION:
        raise ManifestError("payload.schema_version is unsupported")
    _expect_string(manifest["manifest_id"], "payload.manifest_id", pattern=MANIFEST_ID_RE)

    release = _expect_object(manifest["release"], "payload.release")
    _expect_exact_keys(release, "payload.release", required={"app_version", "runtime_version", "channel", "issued_at"})
    _expect_version(release["app_version"], "payload.release.app_version")
    runtime_version = _expect_version(release["runtime_version"], "payload.release.runtime_version")
    channel = _expect_string(release["channel"], "payload.release.channel")
    if channel not in CHANNELS:
        raise ManifestError("payload.release.channel is unknown")
    _expect_rfc3339_utc(release["issued_at"], "payload.release.issued_at")

    target = _expect_object(manifest["target"], "payload.target")
    _expect_exact_keys(target, "payload.target", required={"os", "arch", "min_windows_build", "gpu"})
    if _expect_string(target["os"], "payload.target.os") != "windows":
        raise ManifestError("payload.target.os must be windows")
    if _expect_string(target["arch"], "payload.target.arch") not in {"x86_64", "aarch64"}:
        raise ManifestError("payload.target.arch is unsupported")
    min_build = _expect_string(target["min_windows_build"], "payload.target.min_windows_build", pattern=BUILD_RE)
    if int(min_build) < 22000:
        raise ManifestError("payload.target.min_windows_build predates Windows 11")
    gpu = _expect_object(target["gpu"], "payload.target.gpu")
    _expect_exact_keys(gpu, "payload.target.gpu", required={"vendor", "min_driver"})
    if _expect_string(gpu["vendor"], "payload.target.gpu.vendor") != "nvidia":
        raise ManifestError("payload.target.gpu.vendor must be nvidia")
    _expect_version(gpu["min_driver"], "payload.target.gpu.min_driver")

    compatibility = _expect_object(manifest["compatibility"], "payload.compatibility")
    _expect_exact_keys(
        compatibility,
        "payload.compatibility",
        required={
            "api_version",
            "manifest_version",
            "client_min_version",
            "client_max_version",
            "required_components",
            "required_capabilities",
            "capabilities",
        },
    )
    _expect_version(compatibility["api_version"], "payload.compatibility.api_version")
    if compatibility["manifest_version"] != runtime_version:
        raise ManifestError("payload.compatibility.manifest_version must equal release.runtime_version")
    client_min = _expect_version(compatibility["client_min_version"], "payload.compatibility.client_min_version")
    client_max = _expect_version(compatibility["client_max_version"], "payload.compatibility.client_max_version")
    if _compare_versions(client_min, client_max) > 0:
        raise ManifestError("payload.compatibility client version range is inverted")

    components = _expect_object(manifest["components"], "payload.components")
    if set(components) != set(COMPONENTS):
        raise ManifestError("payload.components must name backend, ollama, comfyui, and webview2 exactly")
    comfyui = _expect_object(components["comfyui"], "payload.components.comfyui")
    _expect_exact_keys(
        comfyui,
        "payload.components.comfyui",
        required={"version", "strategy", "artifact_ids"},
    )
    comfyui_artifact_ids = _expect_list(comfyui["artifact_ids"], "payload.components.comfyui.artifact_ids")
    comfyui_deferred = not comfyui_artifact_ids
    if comfyui_deferred and channel != "beta":
        raise ManifestError("only beta manifests may defer ComfyUI")

    required_components = _expect_sorted_unique_strings(
        compatibility["required_components"],
        "payload.compatibility.required_components",
        set(COMPONENTS),
    )
    expected_components = ["backend", "ollama", "webview2"] if comfyui_deferred else sorted(COMPONENTS)
    if required_components != expected_components:
        if comfyui_deferred:
            raise ManifestError(
                "payload.compatibility.required_components must bind backend, ollama, and webview2 when ComfyUI is deferred"
            )
        raise ManifestError("payload.compatibility.required_components must bind every runtime component")

    required_capabilities = _expect_sorted_unique_strings(
        compatibility["required_capabilities"],
        "payload.compatibility.required_capabilities",
        set(CAPABILITIES),
    )
    capability_data = _expect_object(compatibility["capabilities"], "payload.compatibility.capabilities")
    if set(capability_data) != set(CAPABILITIES):
        raise ManifestError("payload.compatibility.capabilities must name chat, image, and video exactly")
    capability_records: dict[str, tuple[str, list[str]]] = {}
    for capability in CAPABILITIES:
        record = _expect_object(capability_data[capability], f"payload.compatibility.capabilities.{capability}")
        _expect_exact_keys(record, f"payload.compatibility.capabilities.{capability}", required={"status", "requires"})
        status = _expect_string(record["status"], f"payload.compatibility.capabilities.{capability}.status")
        if status not in CAPABILITY_STATUSES:
            raise ManifestError(f"payload.compatibility.capabilities.{capability}.status is unknown")
        requires = _expect_sorted_unique_strings(
            record["requires"],
            f"payload.compatibility.capabilities.{capability}.requires",
            set(COMPONENTS),
        )
        if status == "supported" and not requires:
            raise ManifestError(f"supported capability {capability} must declare required components")
        if capability in required_capabilities and status != "supported":
            raise ManifestError(f"required capability {capability} is not supported by this release")
        capability_records[capability] = (status, requires)

    if comfyui_deferred:
        chat_status, chat_requires = capability_records["chat"]
        if chat_status != "supported":
            raise ManifestError("chat-beta manifests that defer ComfyUI must support Chat")
        if chat_requires != ["backend", "ollama"]:
            raise ManifestError("chat-beta Chat must require exactly backend and ollama")
        for name in ("image", "video"):
            if capability_records[name][0] != "unavailable":
                raise ManifestError(f"chat-beta manifests that defer ComfyUI must mark {name} unavailable")

    component_artifact_ids: dict[str, list[str]] = {}
    for component in COMPONENTS:
        record = _expect_object(components[component], f"payload.components.{component}")
        _expect_exact_keys(record, f"payload.components.{component}", required={"version", "strategy", "artifact_ids"})
        version = _expect_version(record["version"], f"payload.components.{component}.version")
        if record["strategy"] != COMPONENT_STRATEGIES[component]:
            raise ManifestError(f"payload.components.{component}.strategy is not the accepted strategy")
        if component in DYNAMIC_COMPONENTS and version != DYNAMIC_COMPONENT_VERSIONS[component]:
            raise ManifestError(
                f"payload.components.{component}.version must be the dynamic-policy sentinel "
                f"{DYNAMIC_COMPONENT_VERSIONS[component]}"
            )
        artifact_ids = _expect_sorted_unique_strings(
            record["artifact_ids"],
            f"payload.components.{component}.artifact_ids",
            None,
            pattern=ARTIFACT_ID_RE,
        )
        if component not in DYNAMIC_COMPONENTS and not artifact_ids and not (component == "comfyui" and comfyui_deferred):
            raise ManifestError(f"payload.components.{component}.artifact_ids cannot be empty")
        if component in DYNAMIC_COMPONENTS and artifact_ids:
            raise ManifestError(
                f"payload.components.{component}.artifact_ids must be empty for its dynamic strategy"
            )
        component_artifact_ids[component] = artifact_ids
        # Store no derived state; the version is checked against artifacts below.
        _ = version

    artifacts = _expect_list(manifest["artifacts"], "payload.artifacts")
    if not artifacts:
        raise ManifestError("payload.artifacts cannot be empty")
    artifact_ids_seen: set[str] = set()
    download_names_seen: set[str] = set()
    artifacts_by_id: dict[str, dict[str, Any]] = {}
    for index, raw_artifact in enumerate(artifacts):
        path = f"payload.artifacts[{index}]"
        artifact = _expect_object(raw_artifact, path)
        _expect_exact_keys(
            artifact,
            path,
            required={
                "id",
                "component",
                "version",
                "url",
                "download_name",
                "size_bytes",
                "sha256",
                "license",
                "provenance",
            },
        )
        artifact_id = _expect_string(artifact["id"], f"{path}.id", pattern=ARTIFACT_ID_RE)
        if artifact_id in artifact_ids_seen:
            raise ManifestError(f"duplicate artifact id: {artifact_id}")
        artifact_ids_seen.add(artifact_id)
        _expect_string(artifact["component"], f"{path}.component")
        component = artifact["component"]
        if component not in COMPONENTS:
            raise ManifestError(f"{path}.component is unknown")
        if component in DYNAMIC_COMPONENTS:
            raise ManifestError(
                f"{path}.component cannot be {component}; dynamic components must not stage artifacts"
            )
        version = _expect_version(artifact["version"], f"{path}.version")
        _expect_url(artifact["url"], f"{path}.url", allow_example=allow_development)
        download_name = _expect_relative_filename(artifact["download_name"], f"{path}.download_name")
        if download_name in download_names_seen:
            raise ManifestError(f"duplicate artifact download_name: {download_name}")
        download_names_seen.add(download_name)
        _expect_positive_int(artifact["size_bytes"], f"{path}.size_bytes")
        sha256 = _expect_string(artifact["sha256"], f"{path}.sha256", pattern=SHA256_RE)
        _validate_license(artifact["license"], f"{path}.license", allow_example=allow_development)
        _validate_provenance(artifact["provenance"], f"{path}.provenance", allow_example=allow_development)
        artifacts_by_id[artifact_id] = artifact
        if index and artifacts[index - 1]["id"] >= artifact_id:
            raise ManifestError("payload.artifacts must be sorted by id")
        _ = (version, sha256)

    if _expect_list(manifest["bundled_models"], "payload.bundled_models"):
        raise ManifestError("runtime manifests must not bundle model weights")

    for component in COMPONENTS:
        component_data = components[component]
        for artifact_id in component_artifact_ids[component]:
            if artifact_id not in artifacts_by_id:
                raise ManifestError(f"component {component} references unknown artifact {artifact_id}")
            artifact = artifacts_by_id[artifact_id]
            if artifact["component"] != component:
                raise ManifestError(f"artifact {artifact_id} belongs to the wrong component")
            if artifact["version"] != component_data["version"]:
                raise ManifestError(f"artifact {artifact_id} version does not match component {component}")
    referenced = {artifact_id for ids in component_artifact_ids.values() for artifact_id in ids}
    if referenced != artifact_ids_seen:
        unreferenced = sorted(artifact_ids_seen - referenced)
        raise ManifestError(f"unreferenced artifact(s): {', '.join(unreferenced)}")

    rollback = _expect_object(manifest["rollback"], "payload.rollback")
    _expect_exact_keys(
        rollback,
        "payload.rollback",
        required={
            "minimum_previous_manifest_version",
            "database_snapshot_required",
            "retain_previous_runtime",
            "migration_compatibility",
            "preserve_user_data",
        },
    )
    previous = _expect_string(rollback["minimum_previous_manifest_version"], "payload.rollback.minimum_previous_manifest_version")
    if previous != "none":
        _expect_version(previous, "payload.rollback.minimum_previous_manifest_version")
    _expect_bool(rollback["database_snapshot_required"], "payload.rollback.database_snapshot_required")
    if not rollback["database_snapshot_required"]:
        raise ManifestError("payload.rollback.database_snapshot_required must be true")
    _expect_bool(rollback["retain_previous_runtime"], "payload.rollback.retain_previous_runtime")
    if not rollback["retain_previous_runtime"]:
        raise ManifestError("payload.rollback.retain_previous_runtime must be true")
    if rollback["migration_compatibility"] != "immediate-previous":
        raise ManifestError("payload.rollback.migration_compatibility must be immediate-previous")
    if not _expect_bool(rollback["preserve_user_data"], "payload.rollback.preserve_user_data"):
        raise ManifestError("payload.rollback.preserve_user_data must be true")

    # Run the canonical value check after schema validation so malformed nested
    # values get a useful field-specific error first.
    canonical_json(manifest)
    return manifest


def check_compatibility(
    payload: Mapping[str, Any], target: CompatibilityTarget, *, allow_development: bool = False
) -> None:
    """Reject a valid manifest that cannot run on the supplied desktop."""

    validate_manifest(payload, allow_development=allow_development)
    target_data = payload["target"]
    compatibility = payload["compatibility"]
    if target.os != target_data["os"]:
        raise ManifestError(f"manifest targets {target_data['os']}, not {target.os}")
    if target.arch != target_data["arch"]:
        raise ManifestError(f"manifest targets {target_data['arch']}, not {target.arch}")
    if target.windows_build is not None and target.windows_build < int(target_data["min_windows_build"]):
        raise ManifestError("Windows build is below the manifest minimum")
    if target.gpu_vendor is not None and target.gpu_vendor.lower() != target_data["gpu"]["vendor"]:
        raise ManifestError("GPU vendor is incompatible with the manifest")
    if target.client_version is not None:
        _expect_version(target.client_version, "compatibility target.client_version")
        if _compare_versions(target.client_version, compatibility["client_min_version"]) < 0:
            raise ManifestError("desktop client is older than the manifest minimum")
        if _compare_versions(target.client_version, compatibility["client_max_version"]) > 0:
            raise ManifestError("desktop client is newer than the manifest maximum")
    if target.api_version is not None and target.api_version != compatibility["api_version"]:
        raise ManifestError("desktop API version is incompatible with the manifest")
    for capability in target.capabilities:
        if capability not in CAPABILITIES:
            raise ManifestError(f"unknown desktop capability: {capability}")
    required = set(compatibility["required_capabilities"])
    missing = sorted(required - set(target.capabilities))
    if missing:
        raise ManifestError(f"desktop does not provide required capability(s): {', '.join(missing)}")
    for capability in required:
        if compatibility["capabilities"][capability]["status"] != "supported":
            raise ManifestError(f"required capability {capability} is not supported")


def _load_cryptography() -> Any | None:
    try:
        from cryptography.hazmat.primitives import serialization  # type: ignore[import-not-found]
        from cryptography.hazmat.primitives.asymmetric import ed25519  # type: ignore[import-not-found]
    except ImportError:
        return None
    return serialization, ed25519


def _load_private_key_cryptography(path: Path, serialization: Any, ed25519: Any) -> Any:
    raw = path.read_bytes()
    if len(raw) == 32 and not raw.startswith(b"-"):
        return ed25519.Ed25519PrivateKey.from_private_bytes(raw)
    try:
        return serialization.load_pem_private_key(raw, password=None)
    except ValueError:
        return serialization.load_der_private_key(raw, password=None)


def _load_public_key_cryptography(path: Path, serialization: Any, ed25519: Any) -> Any:
    raw = path.read_bytes()
    if len(raw) == 32 and not raw.startswith(b"-"):
        return ed25519.Ed25519PublicKey.from_public_bytes(raw)
    try:
        return serialization.load_pem_public_key(raw)
    except ValueError:
        return serialization.load_der_public_key(raw)


def _openssl_binary() -> str | None:
    return shutil.which("openssl")


def _openssl_error(result: subprocess.CompletedProcess[bytes], action: str) -> ManifestError:
    detail = (result.stderr or b"").decode("utf-8", errors="replace").strip()
    return ManifestError(f"OpenSSL {action} failed{': ' + detail if detail else ''}")


def _openssl_sign(message: bytes, key_path: Path) -> bytes:
    binary = _openssl_binary()
    if binary is None:
        raise SigningUnavailable("Ed25519 signing unavailable: install Python cryptography or OpenSSL 3")
    with tempfile.TemporaryDirectory(prefix="jinx-manifest-") as directory:
        message_path = Path(directory) / "message.bin"
        message_path.write_bytes(message)
        result = subprocess.run(
            [binary, "pkeyutl", "-sign", "-rawin", "-inkey", str(key_path), "-in", str(message_path)],
            capture_output=True,
            check=False,
        )
    if result.returncode != 0:
        raise _openssl_error(result, "sign")
    if len(result.stdout) != 64:
        raise ManifestError("OpenSSL returned an invalid Ed25519 signature length")
    return result.stdout


def _openssl_verify(message: bytes, signature: bytes, key_path: Path) -> bool:
    binary = _openssl_binary()
    if binary is None:
        raise SigningUnavailable("Ed25519 verification unavailable: install Python cryptography or OpenSSL 3")
    with tempfile.TemporaryDirectory(prefix="jinx-manifest-") as directory:
        message_path = Path(directory) / "message.bin"
        signature_path = Path(directory) / "signature.bin"
        message_path.write_bytes(message)
        signature_path.write_bytes(signature)
        result = subprocess.run(
            [
                binary,
                "pkeyutl",
                "-verify",
                "-rawin",
                "-pubin",
                "-inkey",
                str(key_path),
                "-in",
                str(message_path),
                "-sigfile",
                str(signature_path),
            ],
            capture_output=True,
            check=False,
        )
    return result.returncode == 0


def sign_payload(payload: Mapping[str, Any], private_key_path: str | os.PathLike[str]) -> bytes:
    """Sign a validated payload with an Ed25519 private key."""

    message = canonical_json(payload)
    path = Path(private_key_path)
    crypto = _load_cryptography()
    if crypto is not None:
        serialization, ed25519 = crypto
        try:
            key = _load_private_key_cryptography(path, serialization, ed25519)
        except (OSError, ValueError, TypeError) as exc:
            raise ManifestError(f"invalid Ed25519 private key {path}: {exc}") from exc
        if not isinstance(key, ed25519.Ed25519PrivateKey):
            raise ManifestError(f"{path} is not an Ed25519 private key")
        return key.sign(message)
    return _openssl_sign(message, path)


def _decode_signature(value: Any) -> bytes:
    signature_text = _expect_string(value, "envelope.signature")
    if "=" in signature_text or len(signature_text) != 86:
        raise ManifestError("envelope.signature must be an unpadded 64-byte base64url value")
    try:
        decoded = base64.b64decode(signature_text + "==", altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ManifestError("envelope.signature is not valid base64url") from exc
    if len(decoded) != 64:
        raise ManifestError("envelope.signature must decode to 64 bytes")
    return decoded


def verify_signature(payload: Mapping[str, Any], signature: bytes, public_key_path: str | os.PathLike[str]) -> bool:
    """Verify an Ed25519 signature over canonical payload bytes."""

    if len(signature) != 64:
        raise ManifestError("Ed25519 signatures must be 64 bytes")
    message = canonical_json(payload)
    path = Path(public_key_path)
    crypto = _load_cryptography()
    if crypto is not None:
        serialization, ed25519 = crypto
        try:
            key = _load_public_key_cryptography(path, serialization, ed25519)
        except (OSError, ValueError, TypeError) as exc:
            raise ManifestError(f"invalid Ed25519 public key {path}: {exc}") from exc
        if not isinstance(key, ed25519.Ed25519PublicKey):
            raise ManifestError(f"{path} is not an Ed25519 public key")
        try:
            key.verify(signature, message)
        except Exception as exc:  # cryptography raises InvalidSignature, kept optional here
            if exc.__class__.__name__ == "InvalidSignature":
                return False
            raise
        return True
    return _openssl_verify(message, signature, path)


def _validate_envelope(envelope: Any) -> dict[str, Any]:
    data = _expect_object(envelope, "envelope")
    _expect_exact_keys(
        data,
        "envelope",
        required={"envelope_version", "algorithm", "key_id", "payload_sha256", "payload", "signature"},
    )
    if data["envelope_version"] != ENVELOPE_VERSION:
        raise ManifestError("envelope.envelope_version is unsupported")
    if data["algorithm"] != SIGNATURE_ALGORITHM:
        raise ManifestError("envelope.algorithm is unsupported")
    _expect_string(data["key_id"], "envelope.key_id", pattern=KEY_ID_RE)
    _expect_string(data["payload_sha256"], "envelope.payload_sha256", pattern=SHA256_RE)
    _expect_object(data["payload"], "envelope.payload")
    _decode_signature(data["signature"])
    return data


def verify_envelope(
    envelope: Any,
    public_key_path: str | os.PathLike[str],
    *,
    expected_key_id: str,
    target: CompatibilityTarget | None = None,
    allow_development: bool = False,
) -> VerifiedEnvelope:
    """Validate, authenticate, and optionally compatibility-check an envelope."""

    data = _validate_envelope(envelope)
    if not KEY_ID_RE.fullmatch(expected_key_id):
        raise ManifestError("expected key id is invalid")
    if data["key_id"] != expected_key_id:
        raise ManifestError("envelope key id is not trusted")
    payload = validate_manifest(data["payload"], allow_development=allow_development)
    canonical = canonical_json(payload)
    digest = hashlib.sha256(canonical).hexdigest()
    if digest != data["payload_sha256"]:
        raise ManifestError("envelope payload_sha256 does not match canonical payload")
    if not verify_signature(payload, _decode_signature(data["signature"]), public_key_path):
        raise ManifestError("envelope signature verification failed")
    if target is not None:
        check_compatibility(payload, target, allow_development=allow_development)
    return VerifiedEnvelope(envelope=data, payload=payload, canonical_payload=canonical)


def verify_artifact_file(
    payload: Mapping[str, Any],
    artifact_id: str,
    file_path: str | os.PathLike[str],
    *,
    allow_development: bool = False,
) -> None:
    """Verify one downloaded artifact's exact byte size and SHA-256 digest."""

    validate_manifest(payload, allow_development=allow_development)
    artifacts = {artifact["id"]: artifact for artifact in payload["artifacts"]}
    if artifact_id not in artifacts:
        raise ManifestError(f"unknown artifact id: {artifact_id}")
    path = Path(file_path)
    try:
        stat = path.stat()
    except OSError as exc:
        raise ManifestError(f"cannot inspect artifact {path}: {exc}") from exc
    if not path.is_file():
        raise ManifestError(f"artifact path is not a regular file: {path}")
    artifact = artifacts[artifact_id]
    if stat.st_size != artifact["size_bytes"]:
        raise ManifestError(
            f"artifact {artifact_id} size mismatch: expected {artifact['size_bytes']}, got {stat.st_size}"
        )
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ManifestError(f"cannot hash artifact {path}: {exc}") from exc
    actual = digest.hexdigest()
    if actual != artifact["sha256"]:
        raise ManifestError(f"artifact {artifact_id} SHA-256 mismatch")


def _parse_artifact_mapping(values: Sequence[str]) -> dict[str, Path]:
    mappings: dict[str, Path] = {}
    for raw in values:
        artifact_id, separator, file_path = raw.partition("=")
        if not separator or not artifact_id or not file_path:
            raise ManifestError("--artifact must use ARTIFACT_ID=FILE_PATH")
        if artifact_id in mappings:
            raise ManifestError(f"duplicate --artifact mapping: {artifact_id}")
        mappings[artifact_id] = Path(file_path)
    return mappings


def _write_canonical_json(path: str | os.PathLike[str], value: Any) -> None:
    destination = Path(path)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(canonical_json(value) + b"\n")
    except OSError as exc:
        raise ManifestError(f"cannot write {destination}: {exc}") from exc


def _target_from_args(args: argparse.Namespace) -> CompatibilityTarget | None:
    if not any(
        value is not None
        for value in (args.target_os, args.target_arch, args.windows_build, args.client_version, args.api_version)
    ) and not args.capability:
        return None
    return CompatibilityTarget(
        os=args.target_os or "windows",
        arch=args.target_arch or "x86_64",
        windows_build=args.windows_build,
        client_version=args.client_version,
        api_version=args.api_version,
        capabilities=frozenset(args.capability),
    )


def _add_target_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--target-os", choices=("windows",), help="desktop operating system")
    parser.add_argument("--target-arch", choices=("x86_64", "aarch64"), help="desktop architecture")
    parser.add_argument("--windows-build", type=int, help="desktop Windows build number")
    parser.add_argument("--client-version", help="desktop client semver")
    parser.add_argument("--api-version", help="desktop API semver")
    parser.add_argument("--capability", action="append", default=[], help="capability supplied by the desktop")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser("validate", help="validate an unsigned manifest payload")
    validate_parser.add_argument("manifest", type=Path)
    validate_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    sign_parser = subparsers.add_parser("sign", help="validate and sign a manifest payload")
    sign_parser.add_argument("manifest", type=Path)
    sign_parser.add_argument("--private-key", required=True, type=Path)
    sign_parser.add_argument("--key-id", required=True)
    sign_parser.add_argument("--output", required=True, type=Path)
    sign_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    verify_parser = subparsers.add_parser("verify", help="verify an envelope and optional downloaded artifacts")
    verify_parser.add_argument("envelope", type=Path)
    verify_parser.add_argument("--public-key", required=True, type=Path)
    verify_parser.add_argument("--key-id", required=True, help="trusted key id")
    verify_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")
    verify_parser.add_argument("--artifact-root", type=Path, help="directory containing files named by download_name")
    verify_parser.add_argument(
        "--artifact",
        action="append",
        default=[],
        metavar="ARTIFACT_ID=FILE_PATH",
        help="explicit artifact file mapping; repeat for every artifact",
    )
    _add_target_options(verify_parser)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "validate":
            validate_manifest(load_json(args.manifest), allow_development=args.development)
            print(f"valid manifest: {args.manifest}")
            return 0
        if args.command == "sign":
            payload = validate_manifest(load_json(args.manifest), allow_development=args.development)
            if not KEY_ID_RE.fullmatch(args.key_id):
                raise ManifestError("--key-id has an invalid value")
            signature = sign_payload(payload, args.private_key)
            envelope = {
                "envelope_version": ENVELOPE_VERSION,
                "algorithm": SIGNATURE_ALGORITHM,
                "key_id": args.key_id,
                "payload_sha256": hashlib.sha256(canonical_json(payload)).hexdigest(),
                "payload": payload,
                "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
            }
            _write_canonical_json(args.output, envelope)
            print(f"signed envelope: {args.output}")
            return 0
        if args.command == "verify":
            target = _target_from_args(args)
            verified = verify_envelope(
                load_json(args.envelope),
                args.public_key,
                expected_key_id=args.key_id,
                target=target,
                allow_development=args.development,
            )
            mappings = _parse_artifact_mapping(args.artifact)
            if args.artifact_root is not None and mappings:
                raise ManifestError("use --artifact-root or --artifact, not both")
            if args.artifact_root is not None:
                mappings = {
                    artifact["id"]: args.artifact_root / artifact["download_name"]
                    for artifact in verified.payload["artifacts"]
                }
            if mappings:
                expected = {artifact["id"] for artifact in verified.payload["artifacts"]}
                if set(mappings) != expected:
                    raise ManifestError("artifact verification must cover every manifest artifact")
                for artifact_id, file_path in mappings.items():
                    verify_artifact_file(
                        verified.payload,
                        artifact_id,
                        file_path,
                        allow_development=args.development,
                    )
            print(f"verified envelope: {args.envelope}")
            return 0
    except SigningUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except (ManifestError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
