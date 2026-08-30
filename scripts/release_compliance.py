#!/usr/bin/env python3
"""Build a deterministic, fail-closed compliance bundle for a desktop release.

The input is an exact inventory prepared by the release builder.  It is not a
package scanner: a release must provide the version, bytes, license, source,
build, notice, and redistribution evidence for every production artifact.  A
verified runtime-manifest envelope is required for the release gate and binds
the inventory to staged runtime artifacts; the Microsoft-managed dynamic
WebView2 strategy intentionally has no manifest artifact bytes to bind.

The implementation intentionally uses the standard library only.  Runtime
manifest signature verification is delegated to ``scripts/runtime_manifest``;
that module uses an already-installed ``cryptography`` package or OpenSSL 3.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:  # Works when imported from the repository root.
    from scripts.runtime_manifest import (
        ManifestError,
        verify_envelope,
    )
    from scripts.runtime_manifest import (
        load_json as load_manifest_json,
    )
except ModuleNotFoundError:  # Works when invoked as ``python scripts/...``.
    from runtime_manifest import (  # type: ignore[no-redef]
        ManifestError,
        verify_envelope,
    )
    from runtime_manifest import (
        load_json as load_manifest_json,
    )


SCHEMA_NAME = "jinx.release-compliance-inventory"
SCHEMA_VERSION = 1
REPORT_SCHEMA = "jinx.release-compliance-report"
SBOM_SCHEMA = "jinx.release-sbom"
SOURCE_OFFER_SCHEMA = "jinx.release-source-offer"
PROVENANCE_SCHEMA = "jinx.release-provenance"

CHANNELS = {"stable", "beta"}
COMPONENT_KINDS = {
    "application",
    "installer",
    "npm-package",
    "python-wheel",
    "rust-crate",
    "runtime-binary",
    "runtime-library",
    "source-archive",
    "model-weight",
}
DISTRIBUTIONS = {
    "installer",
    "staged-runtime",
    "external-runtime",
    "host-prerequisite",
    "metadata-only",
}
AUDIT_STATUSES = {"audited", "placeholder", "unknown"}
SOURCE_OFFER_STATUSES = {"available", "not-applicable", "missing", "placeholder"}
NOTICE_STATUSES = {"included", "not-applicable", "missing", "placeholder"}
EVIDENCE_STATUSES = {"verified", "conditional", "missing", "placeholder"}
FFMPEG_FEATURES = {"enable-gpl", "enable-nonfree", "enable-libx264", "enable-libx265"}
WEBVIEW2_STRATEGIES = {"evergreen-bootstrapper", "fixed-version", "standalone"}
WEBVIEW2_DYNAMIC_VERSION = "0.0.0"
WEBVIEW2_MANIFEST_STRATEGY = "microsoft-evergreen-bootstrapper"
WEBVIEW2_INVENTORY_STRATEGY = "evergreen-bootstrapper"
# Metadata-only components do not have an artifact to hash.  Keeping an
# explicit sentinel in the strict inventory shape avoids making a missing
# digest look like a verified binary digest while preserving deterministic
# output for consumers that expect the field to exist.
NO_ARTIFACT_SHA256 = "0" * 64
NVIDIA_SCOPES = {"runtime-dll-only", "driver", "full-toolkit"}
REDISTRIBUTION = {"allowed", "notice-required", "conditional", "forbidden"}
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,127}$")
KEY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_SIZE = (1 << 63) - 1
WEIGHT_SUFFIXES = {".ckpt", ".gguf", ".pt", ".pth", ".safetensors", ".bin"}


class ComplianceError(ValueError):
    """Raised when inventory or release evidence is malformed or unsafe."""


@dataclass(frozen=True)
class RuntimeVerification:
    """The only runtime-manifest state accepted by the release evaluator."""

    envelope: Mapping[str, Any]
    payload: Mapping[str, Any]
    envelope_sha256: str
    payload_sha256: str
    key_id: str


@dataclass(frozen=True)
class ComplianceResult:
    """Deterministic compliance findings and the inputs used to make them."""

    inventory: dict[str, Any]
    runtime: RuntimeVerification | None
    blockers: tuple[dict[str, str], ...]
    component_status: tuple[dict[str, Any], ...]

    @property
    def passed(self) -> bool:
        return not self.blockers


def _duplicate_key_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ComplianceError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_float(value: str) -> Any:
    raise ComplianceError(f"floating-point JSON values are not allowed: {value}")


def _reject_constant(value: str) -> Any:
    raise ComplianceError(f"non-finite JSON value is not allowed: {value}")


def load_json(path: str | Path) -> Any:
    """Load strict JSON for inventories and reject duplicate keys/floats."""

    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise ComplianceError(f"cannot read {source}: {exc}") from exc
    try:
        return json.loads(
            raw,
            object_pairs_hook=_duplicate_key_object,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except ComplianceError:
        raise
    except (json.JSONDecodeError, UnicodeError, ValueError) as exc:
        raise ComplianceError(f"invalid JSON in {source}: {exc}") from exc


def _canonical_value(value: Any, path: str = "value") -> None:
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return
    if isinstance(value, str):
        if not value.isascii():
            raise ComplianceError(f"{path} contains non-ASCII text")
        return
    if isinstance(value, float):
        raise ComplianceError(f"{path} contains a floating-point value")
    if isinstance(value, list):
        for index, item in enumerate(value):
            _canonical_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise ComplianceError(f"{path} contains an invalid object key")
            _canonical_value(item, f"{path}.{key}")
        return
    raise ComplianceError(f"{path} contains unsupported JSON type {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    """Return compact, sorted, ASCII JSON bytes for deterministic outputs."""

    _canonical_value(value)
    try:
        return json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ComplianceError(f"cannot canonicalize JSON: {exc}") from exc


def _expect_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ComplianceError(f"{path} must be an object")
    return value


def _expect_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ComplianceError(f"{path} must be an array")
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
        raise ComplianceError(f"{path} contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise ComplianceError(f"{path} is missing field(s): {', '.join(missing)}")


def _expect_string(value: Any, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value:
        raise ComplianceError(f"{path} must be a non-empty string")
    if not value.isascii():
        raise ComplianceError(f"{path} must contain ASCII text")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise ComplianceError(f"{path} has an invalid value")
    return value


def _expect_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ComplianceError(f"{path} must be a boolean")
    return value


def _expect_positive_int(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > MAX_SIZE:
        raise ComplianceError(f"{path} must be a positive integer no larger than {MAX_SIZE}")
    return value


def _expect_sha(value: Any, path: str) -> str:
    return _expect_string(value, path, pattern=SHA256_RE)


def _expect_version(value: Any, path: str) -> str:
    return _expect_string(value, path, pattern=VERSION_RE)


def _expect_url(value: Any, path: str, *, allow_development: bool) -> str:
    url = _expect_string(value, path)
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ComplianceError(f"{path} is malformed: {exc}") from exc
    if parsed.scheme != "https" or not host:
        raise ComplianceError(f"{path} must be an HTTPS URL")
    if port is not None or parsed.username or parsed.password or parsed.fragment:
        raise ComplianceError(f"{path} must not contain a port, credentials, or fragment")
    if parsed.path in {"", "/"}:
        raise ComplianceError(f"{path} must name a remote resource")
    if host.lower().endswith(".invalid") or host.lower() in {"example.invalid", "localhost"}:
        if not allow_development:
            raise ComplianceError(f"{path} uses a development-only host")
    return url


def _expect_relative_path(value: Any, path: str) -> str:
    name = _expect_string(value, path)
    candidate = Path(name)
    if candidate.is_absolute() or "\\" in name or ":" in name or any(part in {"", ".", ".."} for part in candidate.parts):
        raise ComplianceError(f"{path} must be a safe relative path")
    return name


def _expect_sorted_strings(value: Any, path: str) -> list[str]:
    entries = [_expect_string(item, f"{path}[{index}]") for index, item in enumerate(_expect_list(value, path))]
    if entries != sorted(set(entries)):
        raise ComplianceError(f"{path} must be sorted and contain no duplicates")
    return entries


def _expect_enum(value: Any, path: str, allowed: set[str]) -> str:
    result = _expect_string(value, path)
    if result not in allowed:
        raise ComplianceError(f"{path} contains an unknown value: {result}")
    return result


def _validate_source_offer(value: Any, path: str, *, allow_development: bool) -> None:
    data = _expect_object(value, path)
    _expect_exact_keys(data, path, required={"status", "url", "notes"})
    _expect_enum(data["status"], f"{path}.status", SOURCE_OFFER_STATUSES)
    _expect_url(data["url"], f"{path}.url", allow_development=allow_development)
    _expect_string(data["notes"], f"{path}.notes")


def _validate_notice(value: Any, path: str) -> None:
    data = _expect_object(value, path)
    _expect_exact_keys(data, path, required={"status", "path", "sha256"})
    _expect_enum(data["status"], f"{path}.status", NOTICE_STATUSES)
    _expect_relative_path(data["path"], f"{path}.path")
    _expect_sha(data["sha256"], f"{path}.sha256")


def _validate_redistribution_evidence(value: Any, path: str, *, allow_development: bool) -> None:
    data = _expect_object(value, path)
    _expect_exact_keys(data, path, required={"status", "url", "notes"})
    _expect_enum(data["status"], f"{path}.status", EVIDENCE_STATUSES)
    _expect_url(data["url"], f"{path}.url", allow_development=allow_development)
    _expect_string(data["notes"], f"{path}.notes")


def _validate_build(value: Any, path: str) -> None:
    data = _expect_object(value, path)
    _expect_exact_keys(data, path, required={"configuration", "toolchain", "flags", "reproducible", "ffmpeg_buildconf"})
    _expect_string(data["configuration"], f"{path}.configuration")
    _expect_string(data["toolchain"], f"{path}.toolchain")
    _expect_sorted_strings(data["flags"], f"{path}.flags")
    _expect_bool(data["reproducible"], f"{path}.reproducible")
    if data["ffmpeg_buildconf"] is not None:
        _expect_string(data["ffmpeg_buildconf"], f"{path}.ffmpeg_buildconf")


def _validate_component(value: Any, path: str, *, allow_development: bool) -> dict[str, Any]:
    component = _expect_object(value, path)
    _expect_exact_keys(
        component,
        path,
        required={
            "id",
            "name",
            "kind",
            "version",
            "sha256",
            "size_bytes",
            "hash_verified",
            "size_verified",
            "license_id",
            "license_url",
            "source_url",
            "source_revision",
            "source_offer",
            "notice",
            "redistribution",
            "redistribution_evidence",
            "build",
            "artifact_path",
            "distribution",
            "production",
            "audit_status",
            "manifest_artifact_id",
        },
    )
    _expect_string(component["id"], f"{path}.id", pattern=ID_RE)
    _expect_string(component["name"], f"{path}.name")
    _expect_enum(component["kind"], f"{path}.kind", COMPONENT_KINDS)
    _expect_version(component["version"], f"{path}.version")
    distribution = _expect_enum(component["distribution"], f"{path}.distribution", DISTRIBUTIONS)
    digest = _expect_sha(component["sha256"], f"{path}.sha256")
    if distribution == "metadata-only":
        size_bytes = component["size_bytes"]
        if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes != 0:
            raise ComplianceError(f"{path}.size_bytes must be 0 for a metadata-only component")
        if digest != NO_ARTIFACT_SHA256:
            raise ComplianceError(f"{path}.sha256 must be the no-artifact sentinel for a metadata-only component")
    else:
        _expect_positive_int(component["size_bytes"], f"{path}.size_bytes")
        if digest == NO_ARTIFACT_SHA256:
            raise ComplianceError(f"{path}.sha256 must identify distributed artifact bytes")
    _expect_bool(component["hash_verified"], f"{path}.hash_verified")
    _expect_bool(component["size_verified"], f"{path}.size_verified")
    if distribution == "metadata-only" and (component["hash_verified"] or component["size_verified"]):
        raise ComplianceError(
            f"{path}.hash_verified and {path}.size_verified must be false for a metadata-only component"
        )
    _expect_string(component["license_id"], f"{path}.license_id")
    _expect_url(component["license_url"], f"{path}.license_url", allow_development=allow_development)
    _expect_url(component["source_url"], f"{path}.source_url", allow_development=allow_development)
    _expect_string(component["source_revision"], f"{path}.source_revision")
    _validate_source_offer(component["source_offer"], f"{path}.source_offer", allow_development=allow_development)
    _validate_notice(component["notice"], f"{path}.notice")
    _expect_enum(component["redistribution"], f"{path}.redistribution", REDISTRIBUTION)
    _validate_redistribution_evidence(
        component["redistribution_evidence"],
        f"{path}.redistribution_evidence",
        allow_development=allow_development,
    )
    _validate_build(component["build"], f"{path}.build")
    _expect_relative_path(component["artifact_path"], f"{path}.artifact_path")
    _expect_bool(component["production"], f"{path}.production")
    _expect_enum(component["audit_status"], f"{path}.audit_status", AUDIT_STATUSES)
    artifact_id = component["manifest_artifact_id"]
    if artifact_id is not None:
        _expect_string(artifact_id, f"{path}.manifest_artifact_id", pattern=ID_RE)
    return component


def _validate_controls(value: Any, component_ids: set[str], *, allow_development: bool) -> dict[str, Any]:
    controls = _expect_object(value, "inventory.controls")
    _expect_exact_keys(
        controls,
        "inventory.controls",
        required={"comfyui", "ffmpeg", "ollama", "cpython", "webview2", "pytorch", "nvidia", "installer"},
    )

    comfyui = _expect_object(controls["comfyui"], "inventory.controls.comfyui")
    _expect_exact_keys(
        comfyui,
        "inventory.controls.comfyui",
        required={"component_id", "gpl_source_status", "gpl_source_path", "source_url", "source_revision", "notice_path"},
    )
    _expect_string(comfyui["component_id"], "inventory.controls.comfyui.component_id", pattern=ID_RE)
    _expect_enum(comfyui["gpl_source_status"], "inventory.controls.comfyui.gpl_source_status", {"included", "missing", "placeholder"})
    _expect_relative_path(comfyui["gpl_source_path"], "inventory.controls.comfyui.gpl_source_path")
    _expect_url(comfyui["source_url"], "inventory.controls.comfyui.source_url", allow_development=allow_development)
    _expect_string(comfyui["source_revision"], "inventory.controls.comfyui.source_revision")
    _expect_relative_path(comfyui["notice_path"], "inventory.controls.comfyui.notice_path")

    ffmpeg = _expect_object(controls["ffmpeg"], "inventory.controls.ffmpeg")
    _expect_exact_keys(
        ffmpeg,
        "inventory.controls.ffmpeg",
        required={
            "pyav_component_id",
            "ffmpeg_component_id",
            "buildconf",
            "enabled_features",
            "source_offer_status",
            "source_offer_url",
        },
    )
    for key in ("pyav_component_id", "ffmpeg_component_id"):
        _expect_string(ffmpeg[key], f"inventory.controls.ffmpeg.{key}", pattern=ID_RE)
    _expect_string(ffmpeg["buildconf"], "inventory.controls.ffmpeg.buildconf")
    features = _expect_sorted_strings(ffmpeg["enabled_features"], "inventory.controls.ffmpeg.enabled_features")
    if any(feature not in FFMPEG_FEATURES for feature in features):
        raise ComplianceError("inventory.controls.ffmpeg.enabled_features contains an unknown feature")
    _expect_enum(ffmpeg["source_offer_status"], "inventory.controls.ffmpeg.source_offer_status", SOURCE_OFFER_STATUSES)
    _expect_url(ffmpeg["source_offer_url"], "inventory.controls.ffmpeg.source_offer_url", allow_development=allow_development)

    ollama = _expect_object(controls["ollama"], "inventory.controls.ollama")
    _expect_exact_keys(ollama, "inventory.controls.ollama", required={"component_id", "archive_kind", "notice_status", "notice_path"})
    _expect_string(ollama["component_id"], "inventory.controls.ollama.component_id", pattern=ID_RE)
    _expect_enum(ollama["archive_kind"], "inventory.controls.ollama.archive_kind", {"standalone-zip", "installer-exe"})
    _expect_enum(ollama["notice_status"], "inventory.controls.ollama.notice_status", NOTICE_STATUSES)
    _expect_relative_path(ollama["notice_path"], "inventory.controls.ollama.notice_path")

    cpython = _expect_object(controls["cpython"], "inventory.controls.cpython")
    _expect_exact_keys(cpython, "inventory.controls.cpython", required={"component_id", "distribution", "notice_status", "notice_path"})
    _expect_string(cpython["component_id"], "inventory.controls.cpython.component_id", pattern=ID_RE)
    _expect_enum(cpython["distribution"], "inventory.controls.cpython.distribution", {"embeddable-zip", "installer"})
    _expect_enum(cpython["notice_status"], "inventory.controls.cpython.notice_status", NOTICE_STATUSES)
    _expect_relative_path(cpython["notice_path"], "inventory.controls.cpython.notice_path")

    webview2 = _expect_object(controls["webview2"], "inventory.controls.webview2")
    _expect_exact_keys(webview2, "inventory.controls.webview2", required={"component_id", "strategy", "eula_url", "redistribution_status"})
    _expect_string(webview2["component_id"], "inventory.controls.webview2.component_id", pattern=ID_RE)
    _expect_enum(webview2["strategy"], "inventory.controls.webview2.strategy", WEBVIEW2_STRATEGIES)
    _expect_url(webview2["eula_url"], "inventory.controls.webview2.eula_url", allow_development=allow_development)
    _expect_enum(webview2["redistribution_status"], "inventory.controls.webview2.redistribution_status", EVIDENCE_STATUSES)

    pytorch = _expect_object(controls["pytorch"], "inventory.controls.pytorch")
    _expect_exact_keys(pytorch, "inventory.controls.pytorch", required={"component_id", "wheel_license_ids", "notice_status", "notice_path"})
    _expect_string(pytorch["component_id"], "inventory.controls.pytorch.component_id", pattern=ID_RE)
    _expect_sorted_strings(pytorch["wheel_license_ids"], "inventory.controls.pytorch.wheel_license_ids")
    _expect_enum(pytorch["notice_status"], "inventory.controls.pytorch.notice_status", NOTICE_STATUSES)
    _expect_relative_path(pytorch["notice_path"], "inventory.controls.pytorch.notice_path")

    nvidia = _expect_object(controls["nvidia"], "inventory.controls.nvidia")
    _expect_exact_keys(nvidia, "inventory.controls.nvidia", required={"component_id", "distribution_scope", "runtime_dll_allowlist", "host_driver_required"})
    _expect_string(nvidia["component_id"], "inventory.controls.nvidia.component_id", pattern=ID_RE)
    _expect_enum(nvidia["distribution_scope"], "inventory.controls.nvidia.distribution_scope", NVIDIA_SCOPES)
    _expect_sorted_strings(nvidia["runtime_dll_allowlist"], "inventory.controls.nvidia.runtime_dll_allowlist")
    _expect_bool(nvidia["host_driver_required"], "inventory.controls.nvidia.host_driver_required")

    installer = _expect_object(controls["installer"], "inventory.controls.installer")
    _expect_exact_keys(installer, "inventory.controls.installer", required={"model_weights_present", "weight_paths"})
    _expect_bool(installer["model_weights_present"], "inventory.controls.installer.model_weights_present")
    _expect_sorted_strings(installer["weight_paths"], "inventory.controls.installer.weight_paths")

    references = {
        comfyui["component_id"],
        ffmpeg["pyav_component_id"],
        ffmpeg["ffmpeg_component_id"],
        ollama["component_id"],
        cpython["component_id"],
        webview2["component_id"],
        pytorch["component_id"],
        nvidia["component_id"],
    }
    unknown = sorted(references - component_ids)
    if unknown:
        raise ComplianceError(f"inventory.controls references unknown component(s): {', '.join(unknown)}")
    return controls


def validate_inventory(value: Any, *, allow_development: bool = False) -> dict[str, Any]:
    """Validate an inventory and return it unchanged.

    Validation checks shape and safety.  Audit status, evidence state, and
    cross-artifact consistency are evaluated by :func:`audit_inventory` so a
    development inventory can produce a useful blocked report.
    """

    inventory = _expect_object(value, "inventory")
    _expect_exact_keys(
        inventory,
        "inventory",
        required={"schema", "schema_version", "release", "runtime_manifest", "installer", "components", "controls"},
    )
    if inventory["schema"] != SCHEMA_NAME:
        raise ComplianceError("inventory.schema is not the supported compliance schema")
    if inventory["schema_version"] != SCHEMA_VERSION:
        raise ComplianceError("inventory.schema_version is unsupported")

    release = _expect_object(inventory["release"], "inventory.release")
    _expect_exact_keys(release, "inventory.release", required={"app_version", "runtime_version", "channel", "issued_at", "build_id"})
    _expect_version(release["app_version"], "inventory.release.app_version")
    _expect_version(release["runtime_version"], "inventory.release.runtime_version")
    _expect_enum(release["channel"], "inventory.release.channel", CHANNELS)
    timestamp = _expect_string(release["issued_at"], "inventory.release.issued_at")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", timestamp):
        raise ComplianceError("inventory.release.issued_at must be an RFC3339 UTC timestamp")
    try:
        issued_at = dt.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ComplianceError("inventory.release.issued_at is not a valid UTC timestamp") from exc
    if issued_at.year < 2000:
        raise ComplianceError("inventory.release.issued_at is outside the supported release range")
    _expect_string(release["build_id"], "inventory.release.build_id")

    runtime = _expect_object(inventory["runtime_manifest"], "inventory.runtime_manifest")
    _expect_exact_keys(
        runtime,
        "inventory.runtime_manifest",
        required={"manifest_id", "envelope_sha256", "payload_sha256", "key_id", "signature_verified"},
    )
    _expect_string(runtime["manifest_id"], "inventory.runtime_manifest.manifest_id", pattern=ID_RE)
    _expect_sha(runtime["envelope_sha256"], "inventory.runtime_manifest.envelope_sha256")
    _expect_sha(runtime["payload_sha256"], "inventory.runtime_manifest.payload_sha256")
    _expect_string(runtime["key_id"], "inventory.runtime_manifest.key_id", pattern=KEY_ID_RE)
    _expect_bool(runtime["signature_verified"], "inventory.runtime_manifest.signature_verified")

    installer = _expect_object(inventory["installer"], "inventory.installer")
    _expect_exact_keys(installer, "inventory.installer", required={"artifact_ids", "includes_models"})
    installer_ids = _expect_sorted_strings(installer["artifact_ids"], "inventory.installer.artifact_ids")
    if not installer_ids:
        raise ComplianceError("inventory.installer.artifact_ids cannot be empty")
    _expect_bool(installer["includes_models"], "inventory.installer.includes_models")

    raw_components = _expect_list(inventory["components"], "inventory.components")
    if not raw_components:
        raise ComplianceError("inventory.components cannot be empty")
    components = [_validate_component(item, f"inventory.components[{index}]", allow_development=allow_development) for index, item in enumerate(raw_components)]
    ids = [item["id"] for item in components]
    if ids != sorted(set(ids)):
        raise ComplianceError("inventory.components must be sorted by unique id")
    component_ids = set(ids)
    missing_installer = sorted(set(installer_ids) - component_ids)
    if missing_installer:
        raise ComplianceError(f"inventory.installer references unknown component(s): {', '.join(missing_installer)}")
    for component in components:
        listed = component["id"] in installer_ids
        if (component["distribution"] == "installer") != listed:
            raise ComplianceError(f"installer membership disagrees for component {component['id']}")
        is_runtime = component["distribution"] in {"staged-runtime", "external-runtime"}
        if is_runtime and component["manifest_artifact_id"] is None:
            raise ComplianceError(f"runtime component {component['id']} must bind a manifest artifact")
        if not is_runtime and component["manifest_artifact_id"] is not None:
            raise ComplianceError(f"non-runtime component {component['id']} cannot bind a manifest artifact")

    _validate_controls(inventory["controls"], component_ids, allow_development=allow_development)
    webview2_control = inventory["controls"]["webview2"]
    if webview2_control["strategy"] != WEBVIEW2_INVENTORY_STRATEGY:
        raise ComplianceError(
            "inventory.controls.webview2.strategy must be evergreen-bootstrapper for the supported dynamic strategy"
        )
    webview2_component_id = webview2_control["component_id"]
    webview2_component = next(
        component for component in components if component["id"] == webview2_component_id
    )
    if (
        webview2_component["kind"] != "runtime-binary"
        or webview2_component["version"] != WEBVIEW2_DYNAMIC_VERSION
        or webview2_component["distribution"] != "metadata-only"
        or webview2_component["manifest_artifact_id"] is not None
        or not webview2_component["production"]
    ):
        raise ComplianceError(
            "inventory.controls.webview2 must reference a production metadata-only component for WebView2 "
            "without a runtime artifact"
        )
    canonical_json(inventory)
    return inventory


def verify_runtime_manifest_file(
    envelope_path: str | Path,
    public_key_path: str | Path,
    *,
    expected_key_id: str,
    allow_development: bool = False,
) -> RuntimeVerification:
    """Verify a signed runtime manifest and return its bound digests."""

    path = Path(envelope_path)
    try:
        envelope = load_manifest_json(path)
        verified = verify_envelope(
            envelope,
            public_key_path,
            expected_key_id=expected_key_id,
            allow_development=allow_development,
        )
        raw = path.read_bytes()
    except (ManifestError, OSError, ValueError) as exc:
        raise ComplianceError(f"runtime manifest verification failed: {exc}") from exc
    return RuntimeVerification(
        envelope=verified.envelope,
        payload=verified.payload,
        envelope_sha256=hashlib.sha256(raw).hexdigest(),
        payload_sha256=verified.envelope["payload_sha256"],
        key_id=verified.envelope["key_id"],
    )


def _block(
    blockers: list[dict[str, str]],
    code: str,
    message: str,
    *,
    component_id: str | None = None,
) -> None:
    item: dict[str, str] = {"code": code, "message": message}
    if component_id is not None:
        item["component_id"] = component_id
    if item not in blockers:
        blockers.append(item)


def _component_map(inventory: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {component["id"]: component for component in inventory["components"]}


def _runtime_blockers(
    inventory: Mapping[str, Any],
    runtime: RuntimeVerification | None,
    blockers: list[dict[str, str]],
) -> None:
    expected = inventory["runtime_manifest"]
    if runtime is None:
        _block(blockers, "runtime-manifest-not-verified", "A cryptographically verified runtime manifest is required")
        return
    if not expected["signature_verified"]:
        _block(blockers, "runtime-manifest-inventory-unverified", "Inventory does not record a verified runtime-manifest signature")
    for field, actual in (
        ("manifest_id", runtime.payload.get("manifest_id")),
        ("envelope_sha256", runtime.envelope_sha256),
        ("payload_sha256", runtime.payload_sha256),
        ("key_id", runtime.key_id),
    ):
        if expected[field] != actual:
            _block(
                blockers,
                "runtime-manifest-binding",
                f"runtime_manifest.{field} does not match the verified envelope",
            )
    runtime_components = runtime.payload.get("components")
    runtime_webview = (
        runtime_components.get("webview2")
        if isinstance(runtime_components, Mapping)
        else None
    )
    if not isinstance(runtime_webview, Mapping) or (
        runtime_webview.get("strategy") != WEBVIEW2_MANIFEST_STRATEGY
        or runtime_webview.get("version") != WEBVIEW2_DYNAMIC_VERSION
        or runtime_webview.get("artifact_ids") != []
    ):
        _block(
            blockers,
            "runtime-manifest-webview-binding",
            "runtime manifest WebView2 must use the dynamic Evergreen strategy without staged artifact bytes",
            component_id=inventory["controls"]["webview2"]["component_id"],
        )
    elif inventory["controls"]["webview2"]["strategy"] != WEBVIEW2_INVENTORY_STRATEGY:
        _block(
            blockers,
            "runtime-manifest-webview-binding",
            "inventory WebView2 strategy does not match the verified runtime manifest",
            component_id=inventory["controls"]["webview2"]["component_id"],
        )
    release = runtime.payload.get("release", {})
    inventory_release = inventory["release"]
    for field in ("app_version", "runtime_version", "channel"):
        if release.get(field) != inventory_release[field]:
            _block(blockers, "runtime-manifest-release-binding", f"runtime manifest release.{field} disagrees with inventory")
    components = _component_map(inventory)
    artifacts = {artifact["id"]: artifact for artifact in runtime.payload.get("artifacts", [])}
    bound_ids: set[str] = set()
    for component in inventory["components"]:
        artifact_id = component["manifest_artifact_id"]
        if artifact_id is None:
            continue
        bound_ids.add(artifact_id)
        artifact = artifacts.get(artifact_id)
        if artifact is None:
            _block(blockers, "runtime-manifest-artifact-binding", f"manifest artifact {artifact_id} is missing", component_id=component["id"])
            continue
        checks = {
            "version": artifact.get("version"),
            "sha256": artifact.get("sha256"),
            "size_bytes": artifact.get("size_bytes"),
        }
        for field, actual in checks.items():
            if component[field] != actual:
                _block(blockers, "runtime-manifest-artifact-binding", f"{field} disagrees with manifest artifact {artifact_id}", component_id=component["id"])
        provenance = artifact.get("provenance", {})
        license_data = artifact.get("license", {})
        if component["source_url"] != provenance.get("source_url") or component["source_revision"] != provenance.get("source_revision"):
            _block(blockers, "runtime-manifest-provenance-binding", f"source provenance disagrees with manifest artifact {artifact_id}", component_id=component["id"])
        if component["license_id"] != license_data.get("spdx_id"):
            _block(blockers, "runtime-manifest-license-binding", f"license disagrees with manifest artifact {artifact_id}", component_id=component["id"])
        if artifact.get("provenance", {}).get("audit_status") != "audited":
            _block(blockers, "runtime-manifest-artifact-unaudited", f"manifest artifact {artifact_id} is not audited", component_id=component["id"])
    manifest_ids = set(artifacts)
    if bound_ids != manifest_ids:
        missing = sorted(manifest_ids - bound_ids)
        extra = sorted(bound_ids - manifest_ids)
        if missing:
            _block(blockers, "runtime-manifest-artifact-omitted", f"inventory omits manifest artifact(s): {', '.join(missing)}")
        if extra:
            _block(blockers, "runtime-manifest-artifact-binding", f"inventory binds unknown artifact(s): {', '.join(extra)}")
    if runtime.payload.get("bundled_models"):
        _block(blockers, "model-weights-in-runtime-manifest", "runtime manifest contains bundled model weights")
    _ = components  # Keeps the map construction explicit for future cross-checks.


def _verify_local_file(
    root: Path,
    relative_path: str,
    expected_size: int,
    expected_sha: str,
    blockers: list[dict[str, str]],
    *,
    component_id: str,
    label: str,
) -> None:
    root_path = root.resolve()
    path = (root / relative_path).resolve()
    try:
        path.relative_to(root_path)
    except ValueError:
        _block(blockers, f"{label}-unsafe-path", f"{label} path escapes its evidence root", component_id=component_id)
        return
    try:
        stat = path.stat()
        if not path.is_file():
            raise OSError("not a regular file")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        _block(blockers, f"{label}-missing", f"{label} evidence is not readable: {exc}", component_id=component_id)
        return
    if stat.st_size != expected_size:
        _block(blockers, f"{label}-size-mismatch", f"{label} size does not match inventory", component_id=component_id)
    if digest != expected_sha:
        _block(blockers, f"{label}-hash-mismatch", f"{label} SHA-256 does not match inventory", component_id=component_id)


def _audit_components(
    inventory: Mapping[str, Any],
    blockers: list[dict[str, str]],
    *,
    artifact_root: Path | None,
    evidence_root: Path | None,
) -> None:
    installer = inventory["installer"]
    for component in inventory["components"]:
        component_id = component["id"]
        distributed = component["distribution"] != "metadata-only"
        if component["production"] and component["name"].lower() == "ruff":
            _block(blockers, "ruff-production-leak", "Ruff is development-only and cannot be in a production bundle", component_id=component_id)
        if distributed:
            if component["audit_status"] != "audited":
                _block(blockers, "component-unaudited", "component audit status is not audited", component_id=component_id)
            if not component["hash_verified"]:
                _block(blockers, "component-hash-unverified", "component hash was not verified against built bytes", component_id=component_id)
            if not component["size_verified"]:
                _block(blockers, "component-size-unverified", "component size was not verified against built bytes", component_id=component_id)
            if component["source_offer"]["status"] not in {"available", "not-applicable"}:
                _block(blockers, "component-source-offer-missing", "component source offer is missing or a placeholder", component_id=component_id)
            if component["notice"]["status"] != "included":
                _block(blockers, "component-notice-missing", "component notice is missing or a placeholder", component_id=component_id)
            if component["redistribution_evidence"]["status"] not in {"verified", "conditional"}:
                _block(blockers, "component-redistribution-evidence-missing", "redistribution evidence is missing or a placeholder", component_id=component_id)
            if component["redistribution"] == "forbidden":
                _block(blockers, "component-redistribution-forbidden", "component is marked non-redistributable", component_id=component_id)
            if not component["build"]["reproducible"]:
                _block(blockers, "component-build-not-reproducible", "component build is not marked reproducible", component_id=component_id)
        path_lower = component["artifact_path"].lower()
        if component["kind"] == "model-weight" or any(path_lower.endswith(suffix) for suffix in WEIGHT_SUFFIXES):
            if component["distribution"] == "installer" or component["production"]:
                _block(blockers, "model-weight-in-installer", "model weights cannot be distributed by the desktop installer", component_id=component_id)
        if artifact_root is not None and distributed:
            _verify_local_file(
                artifact_root,
                component["artifact_path"],
                component["size_bytes"],
                component["sha256"],
                blockers,
                component_id=component_id,
                label="component-artifact",
            )
        if evidence_root is not None and distributed and component["notice"]["status"] == "included":
            notice = component["notice"]
            root_path = evidence_root.resolve()
            path = (evidence_root / notice["path"]).resolve()
            try:
                path.relative_to(root_path)
            except ValueError:
                _block(blockers, "notice-evidence-unsafe-path", "notice evidence path escapes its root", component_id=component_id)
                continue
            try:
                actual = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError as exc:
                _block(blockers, "notice-evidence-missing", f"notice evidence is not readable: {exc}", component_id=component_id)
            else:
                if actual != notice["sha256"]:
                    _block(blockers, "notice-evidence-hash-mismatch", "notice evidence SHA-256 does not match inventory", component_id=component_id)
    if installer["includes_models"]:
        _block(blockers, "model-weight-in-installer", "installer metadata says model weights are included")


def _audit_controls(
    inventory: Mapping[str, Any],
    blockers: list[dict[str, str]],
    *,
    evidence_root: Path | None,
) -> None:
    components = _component_map(inventory)
    controls = inventory["controls"]

    comfyui_control = controls["comfyui"]
    comfyui = components[comfyui_control["component_id"]]
    if not comfyui["license_id"].startswith("GPL-3.0"):
        _block(blockers, "comfyui-gpl-license", "ComfyUI must retain its GPL-3.0 license", component_id=comfyui["id"])
    if comfyui_control["gpl_source_status"] != "included":
        _block(blockers, "comfyui-gpl-source-bundle", "ComfyUI GPL corresponding-source bundle is missing or a placeholder", component_id=comfyui["id"])
    if comfyui_control["source_url"] != comfyui["source_url"] or comfyui_control["source_revision"] != comfyui["source_revision"]:
        _block(blockers, "comfyui-source-binding", "ComfyUI source bundle is not bound to the exact component revision", component_id=comfyui["id"])
    if comfyui["notice"]["status"] != "included":
        _block(blockers, "comfyui-gpl-notice", "ComfyUI GPL notice must be included", component_id=comfyui["id"])
    if comfyui_control["notice_path"] != comfyui["notice"]["path"]:
        _block(blockers, "comfyui-notice-binding", "ComfyUI notice path is not bound to the component notice evidence", component_id=comfyui["id"])
    if evidence_root is not None and comfyui_control["gpl_source_status"] == "included":
        root_path = evidence_root.resolve()
        source_path = (evidence_root / comfyui_control["gpl_source_path"]).resolve()
        try:
            source_path.relative_to(root_path)
            if not source_path.is_file():
                raise OSError("not a regular file")
        except OSError as exc:
            _block(blockers, "comfyui-gpl-source-bundle-missing", f"ComfyUI source bundle is not readable: {exc}", component_id=comfyui["id"])
        except ValueError:
            _block(blockers, "comfyui-gpl-source-bundle-unsafe-path", "ComfyUI source bundle path escapes its root", component_id=comfyui["id"])

    ffmpeg_control = controls["ffmpeg"]
    pyav = components[ffmpeg_control["pyav_component_id"]]
    ffmpeg = components[ffmpeg_control["ffmpeg_component_id"]]
    buildconf = ffmpeg_control["buildconf"].lower()
    expected_buildconf = ffmpeg_control["buildconf"]
    for item in (pyav, ffmpeg):
        if item["build"]["ffmpeg_buildconf"] != expected_buildconf:
            _block(blockers, "ffmpeg-buildconf-binding", "PyAV/FFmpeg build configuration is missing or does not match the audited buildconf", component_id=item["id"])
    features = {feature.lower() for feature in ffmpeg_control["enabled_features"]}
    nonfree = "enable-nonfree" in features or "--enable-nonfree" in buildconf
    gpl = bool(features & {"enable-gpl", "enable-libx264", "enable-libx265"}) or any(
        f"--{feature}" in buildconf for feature in {"enable-gpl", "enable-libx264", "enable-libx265"}
    )
    if nonfree:
        _block(blockers, "ffmpeg-nonfree", "FFmpeg build enables --enable-nonfree and cannot be redistributed", component_id=ffmpeg["id"])
    if gpl and (
        ffmpeg_control["source_offer_status"] != "available"
        or ffmpeg["source_offer"]["status"] != "available"
        or ffmpeg_control["source_offer_url"] != ffmpeg["source_offer"]["url"]
        or ffmpeg["notice"]["status"] != "included"
    ):
        _block(blockers, "ffmpeg-gpl-source", "GPL FFmpeg features require an exact corresponding-source offer and notice", component_id=ffmpeg["id"])

    ollama_control = controls["ollama"]
    ollama = components[ollama_control["component_id"]]
    if ollama_control["archive_kind"] != "standalone-zip":
        _block(blockers, "ollama-standalone-archive", "Ollama must use the official standalone ZIP", component_id=ollama["id"])
    if ollama["license_id"] != "MIT":
        _block(blockers, "ollama-license", "Ollama standalone binary must retain its MIT notice", component_id=ollama["id"])
    if ollama_control["notice_status"] != "included" or ollama["notice"]["status"] != "included" or ollama["source_offer"]["status"] != "available":
        _block(blockers, "ollama-notices", "Ollama standalone binary notices or source offer are missing", component_id=ollama["id"])
    if ollama_control["notice_path"] != ollama["notice"]["path"]:
        _block(blockers, "ollama-notice-binding", "Ollama notice path is not bound to the component notice evidence", component_id=ollama["id"])

    cpython_control = controls["cpython"]
    cpython = components[cpython_control["component_id"]]
    if cpython_control["distribution"] != "embeddable-zip":
        _block(blockers, "cpython-distribution", "CPython must use the embeddable ZIP distribution", component_id=cpython["id"])
    if "PSF-2.0" not in cpython["license_id"]:
        _block(blockers, "cpython-license", "CPython must retain the PSF-2.0 license", component_id=cpython["id"])
    if cpython_control["notice_status"] != "included" or cpython["notice"]["status"] != "included" or cpython["source_offer"]["status"] != "available":
        _block(blockers, "cpython-notices", "CPython PSF notices or source offer are missing", component_id=cpython["id"])
    if cpython_control["notice_path"] != cpython["notice"]["path"]:
        _block(blockers, "cpython-notice-binding", "CPython notice path is not bound to the component notice evidence", component_id=cpython["id"])

    webview2_control = controls["webview2"]
    webview2 = components[webview2_control["component_id"]]
    if webview2_control["redistribution_status"] not in {"verified", "conditional"}:
        _block(blockers, "webview2-eula", "WebView2 runtime strategy lacks verified EULA/redistribution evidence", component_id=webview2["id"])
    if (
        webview2["audit_status"] != "audited"
        or webview2["notice"]["status"] != "included"
        or webview2["redistribution_evidence"]["status"] not in {"verified", "conditional"}
    ):
        _block(
            blockers,
            "webview2-evidence",
            "WebView2 dynamic strategy evidence is incomplete",
            component_id=webview2["id"],
        )

    pytorch_control = controls["pytorch"]
    pytorch = components[pytorch_control["component_id"]]
    wheel_licenses = set(pytorch_control["wheel_license_ids"])
    if not wheel_licenses or not any(license_id.startswith(("BSD-", "Apache-", "MIT")) for license_id in wheel_licenses):
        _block(blockers, "pytorch-wheel-license", "PyTorch wheel license inventory is missing or inconsistent", component_id=pytorch["id"])
    if pytorch_control["notice_status"] != "included" or pytorch["notice"]["status"] != "included" or pytorch["source_offer"]["status"] != "available":
        _block(blockers, "pytorch-wheel-notices", "PyTorch wheel third-party notices or source offer are missing", component_id=pytorch["id"])
    if pytorch_control["notice_path"] != pytorch["notice"]["path"]:
        _block(blockers, "pytorch-notice-binding", "PyTorch notice path is not bound to the component notice evidence", component_id=pytorch["id"])

    nvidia_control = controls["nvidia"]
    nvidia = components[nvidia_control["component_id"]]
    if nvidia_control["distribution_scope"] != "runtime-dll-only":
        _block(blockers, "nvidia-forbidden-distribution", "Only an audited NVIDIA runtime-DLL allowlist may ship; never a driver or full toolkit", component_id=nvidia["id"])
    if not nvidia_control["host_driver_required"]:
        _block(blockers, "nvidia-driver-bundled", "The host NVIDIA driver must remain an external prerequisite", component_id=nvidia["id"])
    allowlist = nvidia_control["runtime_dll_allowlist"]
    if not allowlist or any(any(term in name.lower() for term in ("driver", "toolkit", "nvcuda")) for name in allowlist):
        _block(blockers, "nvidia-runtime-allowlist", "NVIDIA runtime DLL allowlist is empty or includes driver/toolkit content", component_id=nvidia["id"])

    installer_control = controls["installer"]
    if installer_control["model_weights_present"] or installer_control["weight_paths"]:
        _block(blockers, "model-weight-in-installer", "installer controls must declare no model weights", component_id=None)


def audit_inventory(
    inventory: Mapping[str, Any],
    runtime: RuntimeVerification | None = None,
    *,
    allow_development: bool = False,
    artifact_root: str | Path | None = None,
    evidence_root: str | Path | None = None,
) -> ComplianceResult:
    """Evaluate an inventory and return deterministic blockers/statuses."""

    validated = validate_inventory(inventory, allow_development=allow_development)
    blockers: list[dict[str, str]] = []
    _runtime_blockers(validated, runtime, blockers)
    _audit_components(
        validated,
        blockers,
        artifact_root=Path(artifact_root) if artifact_root is not None else None,
        evidence_root=Path(evidence_root) if evidence_root is not None else None,
    )
    _audit_controls(validated, blockers, evidence_root=Path(evidence_root) if evidence_root is not None else None)
    blockers.sort(key=lambda item: (item.get("code", ""), item.get("component_id", ""), item["message"]))
    status: list[dict[str, Any]] = []
    for component in validated["components"]:
        component_blockers = [item for item in blockers if item.get("component_id") == component["id"]]
        status.append({"id": component["id"], "status": "blocked" if component_blockers else "pass", "blocker_codes": [item["code"] for item in component_blockers]})
    return ComplianceResult(validated, runtime, tuple(blockers), tuple(status))


def _inventory_digest(inventory: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(inventory)).hexdigest()


def build_sbom(result: ComplianceResult) -> dict[str, Any]:
    """Create a CycloneDX-shaped SBOM with deterministic metadata."""

    inventory = result.inventory
    digest = _inventory_digest(inventory)
    serial = f"urn:uuid:{uuid.UUID(hex=digest[:32])}"
    type_map = {
        "installer": "application",
        "application": "application",
        "runtime-binary": "application",
        "source-archive": "framework",
        "model-weight": "data",
    }
    components: list[dict[str, Any]] = []
    for item in inventory["components"]:
        properties = [
            {"name": "jinx:artifact-path", "value": item["artifact_path"]},
            {"name": "jinx:distribution", "value": item["distribution"]},
            {"name": "jinx:source-url", "value": item["source_url"]},
            {"name": "jinx:source-revision", "value": item["source_revision"]},
            {"name": "jinx:redistribution", "value": item["redistribution"]},
            {"name": "jinx:audit-status", "value": item["audit_status"]},
        ]
        sbom_component = {
            "bom-ref": item["id"],
            "type": type_map.get(item["kind"], "library"),
            "name": item["name"],
            "version": item["version"],
            "licenses": [{"license": {"id": item["license_id"]}}],
            "properties": properties,
        }
        if item["distribution"] == "metadata-only":
            sbom_component["properties"].append({"name": "jinx:artifact-bytes", "value": "none"})
        else:
            sbom_component["hashes"] = [{"alg": "SHA-256", "content": item["sha256"]}]
        components.append(sbom_component)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": serial,
        "version": 1,
        "metadata": {
            "timestamp": inventory["release"]["issued_at"],
            "component": {
                "bom-ref": "jinx",
                "type": "application",
                "name": "Jinx",
                "version": inventory["release"]["app_version"],
            },
            "properties": [
                {"name": "jinx:schema", "value": SBOM_SCHEMA},
                {"name": "jinx:inventory-sha256", "value": digest},
                {"name": "jinx:runtime-manifest-sha256", "value": inventory["runtime_manifest"]["envelope_sha256"]},
                {"name": "jinx:compliance-outcome", "value": "pass" if result.passed else "blocked"},
            ],
        },
        "components": components,
    }


def build_notices(result: ComplianceResult) -> str:
    inventory = result.inventory
    lines = [
        "Jinx THIRD-PARTY-NOTICES",
        f"Release: {inventory['release']['app_version']} ({inventory['release']['build_id']})",
        f"Compliance outcome: {'PASS' if result.passed else 'BLOCKED'}",
        "",
        "This index is generated from the exact release inventory. The referenced",
        "notice files and source offers must be shipped or published as recorded.",
        "",
    ]
    for item in inventory["components"]:
        if item["distribution"] == "metadata-only":
            detail = (
                "Microsoft-managed dynamic Evergreen"
                if item["id"] == "webview2-runtime"
                else "no Jinx-staged artifact"
            )
            artifact_line = f"- Artifact bytes: none (metadata-only; {detail})"
        else:
            artifact_line = f"- Artifact SHA-256: {item['sha256']}"
        lines.extend(
            [
                f"## {item['name']} {item['version']}",
                f"- Component: {item['id']}",
                f"- License: {item['license_id']} ({item['license_url']})",
                f"- Redistribution: {item['redistribution']}",
                f"- Notice evidence: {item['notice']['status']} ({item['notice']['path']})",
                f"- Source: {item['source_url']} @ {item['source_revision']}",
                f"- Source offer: {item['source_offer']['status']} ({item['source_offer']['url']})",
                artifact_line,
                "",
            ]
        )
    if result.blockers:
        lines.append("## Release blockers")
        for blocker in result.blockers:
            suffix = f" [{blocker['component_id']}]" if "component_id" in blocker else ""
            lines.append(f"- {blocker['code']}{suffix}: {blocker['message']}")
        lines.append("")
    return "\n".join(lines)


def build_source_offer_report(result: ComplianceResult) -> dict[str, Any]:
    inventory = result.inventory
    return {
        "schema": SOURCE_OFFER_SCHEMA,
        "schema_version": 1,
        "release": inventory["release"],
        "runtime_manifest": inventory["runtime_manifest"],
        "outcome": "pass" if result.passed else "blocked",
        "components": [
            {
                "id": item["id"],
                "name": item["name"],
                "version": item["version"],
                "source_url": item["source_url"],
                "source_revision": item["source_revision"],
                "offer_status": item["source_offer"]["status"],
                "offer_url": item["source_offer"]["url"],
                "offer_notes": item["source_offer"]["notes"],
                "notice": item["notice"],
                "redistribution": item["redistribution"],
            }
            for item in inventory["components"]
        ],
        "blockers": list(result.blockers),
    }


def build_provenance_report(result: ComplianceResult) -> dict[str, Any]:
    inventory = result.inventory
    return {
        "schema": PROVENANCE_SCHEMA,
        "schema_version": 1,
        "release": inventory["release"],
        "runtime_manifest": inventory["runtime_manifest"],
        "outcome": "pass" if result.passed else "blocked",
        "components": [
            {
                "id": item["id"],
                "name": item["name"],
                "version": item["version"],
                "artifact_path": item["artifact_path"],
                "size_bytes": item["size_bytes"],
                "sha256": None if item["distribution"] == "metadata-only" else item["sha256"],
                "artifact_bytes": "none" if item["distribution"] == "metadata-only" else "verified",
                "hash_verified": item["hash_verified"],
                "size_verified": item["size_verified"],
                "build": item["build"],
                "audit_status": item["audit_status"],
                "distribution": item["distribution"],
            }
            for item in inventory["components"]
        ],
        "blockers": list(result.blockers),
    }


def build_report(result: ComplianceResult) -> dict[str, Any]:
    inventory = result.inventory
    return {
        "schema": REPORT_SCHEMA,
        "schema_version": 1,
        "release": inventory["release"],
        "runtime_manifest": inventory["runtime_manifest"],
        "inventory_sha256": _inventory_digest(inventory),
        "outcome": "pass" if result.passed else "blocked",
        "blocker_count": len(result.blockers),
        "blockers": list(result.blockers),
        "component_status": list(result.component_status),
        "outputs": {
            "sbom": "sbom.cyclonedx.json",
            "third_party_notices": "THIRD-PARTY-NOTICES.txt",
            "source_offer": "source-offer.json",
            "provenance": "provenance.json",
        },
    }


def _write_json(path: Path, value: Any) -> None:
    path.write_bytes(canonical_json(value) + b"\n")


def generate_bundle(
    inventory: Mapping[str, Any],
    output_dir: str | Path,
    runtime: RuntimeVerification,
    *,
    allow_development: bool = False,
    artifact_root: str | Path | None = None,
    evidence_root: str | Path | None = None,
) -> ComplianceResult:
    """Evaluate and write all compliance outputs, even when blocked."""

    result = audit_inventory(
        inventory,
        runtime,
        allow_development=allow_development,
        artifact_root=artifact_root,
        evidence_root=evidence_root,
    )
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    _write_json(destination / "sbom.cyclonedx.json", build_sbom(result))
    (destination / "THIRD-PARTY-NOTICES.txt").write_text(build_notices(result), encoding="utf-8")
    _write_json(destination / "source-offer.json", build_source_offer_report(result))
    _write_json(destination / "provenance.json", build_provenance_report(result))
    _write_json(destination / "report.json", build_report(result))
    return result


def _runtime_from_args(args: argparse.Namespace, *, required: bool) -> RuntimeVerification | None:
    values = (args.runtime_manifest, args.public_key, args.key_id)
    if not any(values):
        if required:
            raise ComplianceError("--runtime-manifest, --public-key, and --key-id are required")
        return None
    if not all(values):
        raise ComplianceError("--runtime-manifest, --public-key, and --key-id must be supplied together")
    return verify_runtime_manifest_file(
        args.runtime_manifest,
        args.public_key,
        expected_key_id=args.key_id,
        allow_development=args.development,
    )


def _add_runtime_options(parser: argparse.ArgumentParser, *, required: bool = False) -> None:
    parser.add_argument("--runtime-manifest", type=Path, required=False, help="signed runtime-manifest envelope")
    parser.add_argument("--public-key", type=Path, required=False, help="trusted Ed25519 public key")
    parser.add_argument("--key-id", help="trusted runtime-manifest key ID")
    parser.add_argument("--artifact-root", type=Path, help="root containing built component artifacts")
    parser.add_argument("--evidence-root", type=Path, help="root containing notice/source evidence")
    parser.add_argument("--development", action="store_true", help="allow example-only URLs and runtime fixture data")
    _ = required  # Kept in the signature for command-specific help generation.


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser("validate", help="validate inventory shape and exact field types")
    validate_parser.add_argument("inventory", type=Path)
    _add_runtime_options(validate_parser)

    report_parser = subparsers.add_parser("report", aliases=["check"], help="emit a deterministic compliance report to stdout")
    report_parser.add_argument("inventory", type=Path)
    _add_runtime_options(report_parser)

    generate_parser = subparsers.add_parser("generate", help="write the compliance bundle and gate the release")
    generate_parser.add_argument("inventory", type=Path)
    generate_parser.add_argument("--output-dir", type=Path, required=True)
    _add_runtime_options(generate_parser, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        inventory = validate_inventory(load_json(args.inventory), allow_development=args.development)
        if args.command == "validate":
            runtime = _runtime_from_args(args, required=False)
            if runtime is None:
                print(f"valid inventory: {args.inventory}")
                return 0
            result = audit_inventory(
                inventory,
                runtime,
                allow_development=args.development,
                artifact_root=args.artifact_root,
                evidence_root=args.evidence_root,
            )
            print(canonical_json(build_report(result)).decode("ascii"))
            return 0 if result.passed else 1
        if args.command in {"report", "check"}:
            runtime = _runtime_from_args(args, required=False)
            result = audit_inventory(
                inventory,
                runtime,
                allow_development=args.development,
                artifact_root=args.artifact_root,
                evidence_root=args.evidence_root,
            )
            print(canonical_json(build_report(result)).decode("ascii"))
            return 0 if result.passed else 1
        runtime = _runtime_from_args(args, required=True)
        assert runtime is not None
        result = generate_bundle(
            inventory,
            args.output_dir,
            runtime,
            allow_development=args.development,
            artifact_root=args.artifact_root,
            evidence_root=args.evidence_root,
        )
        print(canonical_json(build_report(result)).decode("ascii"))
        return 0 if result.passed else 1
    except (ComplianceError, ManifestError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
