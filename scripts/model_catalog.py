#!/usr/bin/env python3
"""Publish and verify signed Jinx Model Library catalogs.

Catalogs contain metadata only. They never contain model weights and never
grant rights to redistribute or use a model. The catalog is independently
signed from a runtime manifest, but it shares its canonical JSON and Ed25519
implementation with the runtime-manifest publisher.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import copy
import datetime as dt
import hashlib
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

try:
    from scripts.runtime_manifest import (
        KEY_ID_RE,
        ManifestError,
        SigningUnavailable,
        canonical_json,
        load_json,
        sign_payload,
        verify_signature,
    )
except ModuleNotFoundError:  # Direct ``python scripts/model_catalog.py`` execution.
    from runtime_manifest import (
        KEY_ID_RE,
        ManifestError,
        SigningUnavailable,
        canonical_json,
        load_json,
        sign_payload,
        verify_signature,
    )


SCHEMA_NAME = "jinx.model-catalog"
SCHEMA_VERSION = 1
ENVELOPE_VERSION = 1
SIGNATURE_ALGORITHM = "Ed25519"
KINDS = ("chat", "image", "video", "lora")
ACQUISITION_MODES = ("direct", "gated-user-authorized", "browser-manual", "blocked")
MIRROR_POLICIES = ("forbidden", "upstream-only", "allowed-after-audit")
STATUSES = ("downloadable", "terms-required", "import-only", "unavailable")
CAPABILITIES = ("chat", "image_to_image", "text_to_image", "text_to_video", "image_to_video", "upscale")
COMMERCIAL_USE = ("allowed", "restricted", "unknown")
REDISTRIBUTION = ("allowed", "upstream-terms", "not-granted", "unknown")
PROVENANCE_STATUSES = ("audited", "example-only")
PROVIDERS = ("civitai", "github", "huggingface", "ollama", "other")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{1,63}$")
CATALOG_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
BLOCKED_REASONS = {
    "missing_source",
    "missing_revision",
    "missing_version",
    "missing_files",
    "missing_file_url",
    "missing_hash",
    "missing_size",
    "missing_license",
    "missing_license_url",
    "missing_attribution",
    "missing_rights",
    "missing_provider_identity",
    "inconsistent_status",
}


class CatalogError(ManifestError):
    """Raised when a catalog or catalog envelope is unsafe."""


@dataclass(frozen=True)
class CatalogEntryReport:
    key: str
    kind: str
    status: str
    downloadable: bool
    requires_user_acceptance: bool
    blocked_reasons: tuple[str, ...]


@dataclass(frozen=True)
class CatalogReport:
    catalog_id: str
    entries: tuple[CatalogEntryReport, ...]

    @property
    def blocked(self) -> tuple[CatalogEntryReport, ...]:
        return tuple(entry for entry in self.entries if entry.status == "unavailable")


@dataclass(frozen=True)
class VerifiedCatalog:
    envelope: dict[str, object]
    payload: dict[str, object]
    canonical_payload: bytes
    report: CatalogReport


def _expect_object(value: object, path: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise CatalogError(f"{path} must be an object")
    return value


def _expect_list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise CatalogError(f"{path} must be an array")
    return value


def _expect_string(value: object, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value:
        raise CatalogError(f"{path} must be a non-empty string")
    if not value.isascii():
        raise CatalogError(f"{path} must contain ASCII text")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise CatalogError(f"{path} has an invalid value")
    return value


def _expect_nullable_string(value: object, path: str, *, pattern: re.Pattern[str] | None = None) -> str | None:
    if value is None:
        return None
    return _expect_string(value, path, pattern=pattern)


def _expect_bool(value: object, path: str) -> bool:
    if not isinstance(value, bool):
        raise CatalogError(f"{path} must be a boolean")
    return value


def _expect_nonnegative_int(value: object, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CatalogError(f"{path} must be a non-negative integer")
    return value


def _expect_nullable_nonnegative_int(value: object, path: str) -> int | None:
    if value is None:
        return None
    return _expect_nonnegative_int(value, path)


def _expect_exact_keys(
    value: Mapping[str, object],
    path: str,
    *,
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    allowed = required | (optional or set())
    unknown = sorted(set(value) - allowed)
    missing = sorted(required - set(value))
    if unknown:
        raise CatalogError(f"{path} contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise CatalogError(f"{path} is missing field(s): {', '.join(missing)}")


def _expect_enum(value: object, path: str, allowed: Sequence[str]) -> str:
    text = _expect_string(value, path)
    if text not in allowed:
        raise CatalogError(f"{path} has an unknown value")
    return text


def _expect_sorted_unique_strings(value: object, path: str, allowed: set[str] | None = None) -> list[str]:
    entries = _expect_list(value, path)
    result = [_expect_string(item, f"{path}[{index}]") for index, item in enumerate(entries)]
    if allowed is not None:
        invalid = sorted(set(result) - allowed)
        if invalid:
            raise CatalogError(f"{path} contains unknown value(s): {', '.join(invalid)}")
    if result != sorted(set(result)):
        raise CatalogError(f"{path} must be sorted and contain no duplicates")
    return result


def _expect_url(value: object, path: str, *, allow_example: bool, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    url = _expect_string(value, path)
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise CatalogError(f"{path} is malformed: {exc}") from exc
    if parsed.scheme != "https" or not host:
        raise CatalogError(f"{path} must be an HTTPS URL")
    if port is not None or parsed.username or parsed.password or parsed.fragment:
        raise CatalogError(f"{path} must not contain a port, credentials, or a fragment")
    if not parsed.path or parsed.path == "/":
        raise CatalogError(f"{path} must name a remote resource")
    host = host.lower()
    if (host.endswith(".invalid") or host in {"example.invalid", "localhost"}) and not allow_example:
        raise CatalogError(f"{path} uses a development-only host")
    return url


def _expect_version(value: object, path: str, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    return _expect_string(value, path, pattern=VERSION_RE)


def _expect_timestamp(value: object, path: str) -> str:
    timestamp = _expect_string(value, path, pattern=RFC3339_UTC_RE)
    try:
        parsed = dt.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise CatalogError(f"{path} is not a valid UTC timestamp") from exc
    if parsed.year < 2000:
        raise CatalogError(f"{path} is outside the supported release range")
    return timestamp


def _expect_safe_name(value: object, path: str) -> str:
    return _expect_string(value, path, pattern=SAFE_NAME_RE)


def _expect_subfolder(value: object, path: str) -> str:
    folder = _expect_string(value, path)
    if "\\" in folder or folder.startswith("/") or folder.endswith("/") or ".." in folder.split("/"):
        raise CatalogError(f"{path} must be a safe relative folder")
    for part in folder.split("/"):
        if SAFE_NAME_RE.fullmatch(part) is None:
            raise CatalogError(f"{path} contains an unsafe folder segment")
    return folder


def _validate_source(value: object, path: str, *, allow_example: bool) -> None:
    if value is None:
        return
    source = _expect_object(value, path)
    _expect_exact_keys(source, path, required={"provider", "url", "revision"})
    _expect_enum(source["provider"], f"{path}.provider", PROVIDERS)
    _expect_url(source["url"], f"{path}.url", allow_example=allow_example, nullable=True)
    _expect_nullable_string(source["revision"], f"{path}.revision")


def _validate_files(value: object, path: str, *, allow_example: bool) -> None:
    files = _expect_list(value, path)
    seen: set[str] = set()
    for index, raw_file in enumerate(files):
        file_path = f"{path}[{index}]"
        model_file = _expect_object(raw_file, file_path)
        _expect_exact_keys(
            model_file,
            file_path,
            required={"id", "url", "filename", "subfolder", "sha256", "size_bytes"},
        )
        file_id = _expect_string(model_file["id"], f"{file_path}.id", pattern=KEY_RE)
        if file_id in seen:
            raise CatalogError(f"duplicate model file id: {file_id}")
        seen.add(file_id)
        _expect_url(model_file["url"], f"{file_path}.url", allow_example=allow_example, nullable=True)
        _expect_safe_name(model_file["filename"], f"{file_path}.filename")
        _expect_subfolder(model_file["subfolder"], f"{file_path}.subfolder")
        sha256 = _expect_nullable_string(model_file["sha256"], f"{file_path}.sha256", pattern=SHA256_RE)
        _expect_nullable_nonnegative_int(model_file["size_bytes"], f"{file_path}.size_bytes")
        if index and files[index - 1]["id"] >= file_id:
            raise CatalogError(f"{path} must be sorted by id")
        _ = sha256


def _validate_provider_identity(value: object, path: str, *, allow_example: bool) -> None:
    """Validate provider-owned content identity without making it a file source."""

    if value is None:
        return
    identity = _expect_object(value, path)
    _expect_exact_keys(identity, path, required={"provider", "model", "manifest_sha256", "size_bytes", "layers"})
    if _expect_enum(identity["provider"], f"{path}.provider", ("ollama",)) != "ollama":
        raise CatalogError(f"{path}.provider must be ollama")
    _expect_string(identity["model"], f"{path}.model")
    _expect_string(identity["manifest_sha256"], f"{path}.manifest_sha256", pattern=SHA256_RE)
    _expect_nonnegative_int(identity["size_bytes"], f"{path}.size_bytes")
    layers = _expect_list(identity["layers"], f"{path}.layers")
    if not layers:
        raise CatalogError(f"{path}.layers cannot be empty")
    seen: set[str] = set()
    for index, raw_layer in enumerate(layers):
        layer_path = f"{path}.layers[{index}]"
        layer = _expect_object(raw_layer, layer_path)
        _expect_exact_keys(layer, layer_path, required={"id", "sha256", "size_bytes"})
        layer_id = _expect_string(layer["id"], f"{layer_path}.id", pattern=KEY_RE)
        if layer_id in seen:
            raise CatalogError(f"duplicate provider layer id: {layer_id}")
        seen.add(layer_id)
        _expect_string(layer["sha256"], f"{layer_path}.sha256", pattern=SHA256_RE)
        _expect_nonnegative_int(layer["size_bytes"], f"{layer_path}.size_bytes")
        if index and layers[index - 1]["id"] >= layer_id:
            raise CatalogError(f"{path}.layers must be sorted by id")
    _ = allow_example


def _validate_license(value: object, path: str, *, allow_example: bool) -> None:
    if value is None:
        return
    license_data = _expect_object(value, path)
    _expect_exact_keys(license_data, path, required={"identifier", "url", "acceptance_required"})
    _expect_nullable_string(license_data["identifier"], f"{path}.identifier")
    _expect_url(license_data["url"], f"{path}.url", allow_example=allow_example, nullable=True)
    _expect_bool(license_data["acceptance_required"], f"{path}.acceptance_required")


def _validate_rights(value: object, path: str, *, allow_example: bool) -> None:
    if value is None:
        return
    rights = _expect_object(value, path)
    _expect_exact_keys(rights, path, required={"commercial_use", "redistribution", "terms_url"})
    _expect_enum(rights["commercial_use"], f"{path}.commercial_use", COMMERCIAL_USE)
    _expect_enum(rights["redistribution"], f"{path}.redistribution", REDISTRIBUTION)
    _expect_url(rights["terms_url"], f"{path}.terms_url", allow_example=allow_example)


def _validate_acquisition(value: object, path: str) -> None:
    acquisition = _expect_object(value, path)
    _expect_exact_keys(acquisition, path, required={"mode", "requires_user_acceptance", "mirror_policy"})
    mode = _expect_enum(acquisition["mode"], f"{path}.mode", ACQUISITION_MODES)
    requires_acceptance = _expect_bool(acquisition["requires_user_acceptance"], f"{path}.requires_user_acceptance")
    mirror_policy = _expect_enum(acquisition["mirror_policy"], f"{path}.mirror_policy", MIRROR_POLICIES)
    if mode in {"gated-user-authorized", "browser-manual"} and mirror_policy != "forbidden":
        raise CatalogError(f"{path}: gated/manual model sources can never be mirrored")
    if mode == "blocked" and mirror_policy != "forbidden":
        raise CatalogError(f"{path}: blocked model sources can never be mirrored")
    if mode == "gated-user-authorized" and not requires_acceptance:
        raise CatalogError(f"{path}: gated acquisition requires user acceptance")
    if mode == "browser-manual" and not requires_acceptance:
        raise CatalogError(f"{path}: browser-manual acquisition requires user acceptance")
    if mode == "direct" and requires_acceptance:
        raise CatalogError(f"{path}: direct acquisition cannot skip its explicit terms state")


def _validate_entry(raw_entry: object, index: int, *, allow_example: bool) -> dict[str, object]:
    path = f"payload.entries[{index}]"
    entry = _expect_object(raw_entry, path)
    _expect_exact_keys(
        entry,
        path,
        required={
            "key",
            "kind",
            "label",
            "version",
            "source",
            "files",
            "license",
            "rights",
            "attribution",
            "acquisition",
            "capabilities",
            "hardware",
            "storage",
            "update",
            "status",
            "blocked_reasons",
            "provenance",
        },
        optional={"provider_identity"},
    )
    _expect_string(entry["key"], f"{path}.key", pattern=KEY_RE)
    _expect_enum(entry["kind"], f"{path}.kind", KINDS)
    _expect_string(entry["label"], f"{path}.label")
    _expect_version(entry["version"], f"{path}.version", nullable=True)
    _validate_source(entry["source"], f"{path}.source", allow_example=allow_example)
    _validate_files(entry["files"], f"{path}.files", allow_example=allow_example)
    _validate_provider_identity(entry.get("provider_identity"), f"{path}.provider_identity", allow_example=allow_example)
    if entry["kind"] == "chat":
        source = entry["source"]
        if not isinstance(source, Mapping) or source.get("provider") != "ollama":
            raise CatalogError(f"{path}: chat entries must use the Ollama provider")
        if entry["files"]:
            raise CatalogError(f"{path}: Ollama chat entries cannot declare filesystem files")
        if "chat" not in entry["capabilities"]:
            raise CatalogError(f"{path}: chat entries must declare the chat capability")
        identity = entry.get("provider_identity")
        if identity is not None and identity["provider"] != source["provider"]:
            raise CatalogError(f"{path}: provider identity does not match the source provider")
        if identity is not None and identity["model"] != entry["key"]:
            raise CatalogError(f"{path}: provider identity model must match the catalog key")
    elif entry.get("provider_identity") is not None:
        raise CatalogError(f"{path}: provider identity is reserved for Ollama chat entries")
    elif entry["source"] is not None and entry["source"].get("provider") == "ollama":
        raise CatalogError(f"{path}: Ollama is reserved for chat entries")
    _validate_license(entry["license"], f"{path}.license", allow_example=allow_example)
    _validate_rights(entry["rights"], f"{path}.rights", allow_example=allow_example)
    _expect_nullable_string(entry["attribution"], f"{path}.attribution")
    _validate_acquisition(entry["acquisition"], f"{path}.acquisition")
    capabilities = _expect_sorted_unique_strings(entry["capabilities"], f"{path}.capabilities", set(CAPABILITIES))
    if not capabilities:
        raise CatalogError(f"{path}.capabilities cannot be empty")
    rights = entry["rights"]
    if (
        rights is not None
        and rights["commercial_use"] in {"restricted", "unknown"}
        and entry["acquisition"]["mirror_policy"] == "allowed-after-audit"
    ):
        raise CatalogError(f"{path}: non-commercial/restricted sources can never be mirrored")

    hardware = _expect_object(entry["hardware"], f"{path}.hardware")
    _expect_exact_keys(hardware, f"{path}.hardware", required={"min_vram_gb", "recommended_vram_gb", "gpu_vendor", "architectures"})
    _expect_nullable_nonnegative_int(hardware["min_vram_gb"], f"{path}.hardware.min_vram_gb")
    _expect_nullable_nonnegative_int(hardware["recommended_vram_gb"], f"{path}.hardware.recommended_vram_gb")
    gpu_vendor = _expect_string(hardware["gpu_vendor"], f"{path}.hardware.gpu_vendor")
    if gpu_vendor not in {"any", "nvidia"}:
        raise CatalogError(f"{path}.hardware.gpu_vendor is unknown")
    _expect_sorted_unique_strings(hardware["architectures"], f"{path}.hardware.architectures", {"aarch64", "x86_64"})

    storage = _expect_object(entry["storage"], f"{path}.storage")
    _expect_exact_keys(storage, f"{path}.storage", required={"download_size_bytes", "install_size_bytes", "library_subfolder"})
    _expect_nullable_nonnegative_int(storage["download_size_bytes"], f"{path}.storage.download_size_bytes")
    _expect_nullable_nonnegative_int(storage["install_size_bytes"], f"{path}.storage.install_size_bytes")
    _expect_nullable_string(storage["library_subfolder"], f"{path}.storage.library_subfolder")

    update = _expect_object(entry["update"], f"{path}.update")
    _expect_exact_keys(update, f"{path}.update", required={"strategy", "material_change_requires_acceptance", "previous_version"})
    if _expect_string(update["strategy"], f"{path}.update.strategy") != "pinned-hash":
        raise CatalogError(f"{path}.update.strategy must be pinned-hash")
    if not _expect_bool(update["material_change_requires_acceptance"], f"{path}.update.material_change_requires_acceptance"):
        raise CatalogError(f"{path}.update must require acceptance after source/license changes")
    _expect_version(update["previous_version"], f"{path}.update.previous_version", nullable=True)

    _expect_enum(entry["status"], f"{path}.status", STATUSES)
    _expect_sorted_unique_strings(entry["blocked_reasons"], f"{path}.blocked_reasons", BLOCKED_REASONS)
    provenance = _expect_object(entry["provenance"], f"{path}.provenance")
    _expect_exact_keys(provenance, f"{path}.provenance", required={"status", "notes"})
    provenance_status = _expect_enum(provenance["status"], f"{path}.provenance.status", PROVENANCE_STATUSES)
    if provenance_status == "example-only" and not allow_example:
        raise CatalogError(f"{path} is a development-only placeholder")
    _expect_string(provenance["notes"], f"{path}.provenance.notes")
    return entry


def validate_catalog(payload: object, *, allow_development: bool = False) -> dict[str, object]:
    """Validate catalog structure and security policy without downloading weights."""

    catalog = _expect_object(payload, "payload")
    _expect_exact_keys(
        catalog,
        "payload",
        required={"schema", "schema_version", "catalog_id", "catalog_version", "issued_at", "min_client_version", "entries"},
    )
    if catalog["schema"] != SCHEMA_NAME:
        raise CatalogError("payload.schema is not the supported Jinx model-catalog schema")
    if catalog["schema_version"] != SCHEMA_VERSION:
        raise CatalogError("payload.schema_version is unsupported")
    _expect_string(catalog["catalog_id"], "payload.catalog_id", pattern=CATALOG_ID_RE)
    _expect_version(catalog["catalog_version"], "payload.catalog_version")
    _expect_timestamp(catalog["issued_at"], "payload.issued_at")
    _expect_version(catalog["min_client_version"], "payload.min_client_version")
    entries = _expect_list(catalog["entries"], "payload.entries")
    if not entries:
        raise CatalogError("payload.entries cannot be empty")
    seen: set[str] = set()
    for index, raw_entry in enumerate(entries):
        entry = _validate_entry(raw_entry, index, allow_example=allow_development)
        key = entry["key"]
        if key in seen:
            raise CatalogError(f"duplicate catalog entry key: {key}")
        if index and entries[index - 1]["key"] >= key:
            raise CatalogError("payload.entries must be sorted by key")
        seen.add(key)
    canonical_json(catalog)
    return catalog


def _entry_blocked_reasons(entry: Mapping[str, object]) -> list[str]:
    reasons: set[str] = set()
    source = entry["source"]
    if source is None:
        reasons.add("missing_source")
    else:
        if source["url"] is None:
            reasons.add("missing_source")
        if source["revision"] is None:
            reasons.add("missing_revision")
    if entry["version"] is None:
        reasons.add("missing_version")
    license_data = entry["license"]
    if license_data is None:
        reasons.add("missing_license")
    else:
        if license_data["identifier"] is None:
            reasons.add("missing_license")
        if license_data["url"] is None:
            reasons.add("missing_license_url")
    if not entry["attribution"]:
        reasons.add("missing_attribution")
    if entry["rights"] is None:
        reasons.add("missing_rights")
    acquisition = entry["acquisition"]
    mode = acquisition["mode"]
    files = entry["files"]
    # Ollama owns a shared content-addressed store; chat entries are verified
    # after pull through /api/tags and /api/show rather than by catalog file
    # hashes. Every other direct/gated entry must still carry exact files.
    is_ollama_chat = entry["kind"] == "chat" and source is not None and source.get("provider") == "ollama"
    if is_ollama_chat and entry.get("provider_identity") is None:
        reasons.add("missing_provider_identity")
    if mode in {"direct", "gated-user-authorized", "blocked"} and not is_ollama_chat:
        if not files:
            reasons.add("missing_files")
        for model_file in files:
            if model_file["url"] is None:
                reasons.add("missing_file_url")
            if model_file["sha256"] is None:
                reasons.add("missing_hash")
            if model_file["size_bytes"] is None:
                reasons.add("missing_size")
    expected_status = {
        "direct": "downloadable",
        "gated-user-authorized": "terms-required",
        "browser-manual": "import-only",
        "blocked": "unavailable",
    }[mode]
    if entry["status"] != expected_status:
        reasons.add("inconsistent_status")
    return sorted(reasons)


def catalog_report(payload: Mapping[str, object]) -> CatalogReport:
    """Return the fail-closed acquisition status for every validated entry."""

    entries: list[CatalogEntryReport] = []
    for raw_entry in payload["entries"]:
        entry = raw_entry
        reasons = _entry_blocked_reasons(entry)
        mode = entry["acquisition"]["mode"]
        if reasons:
            status = "unavailable"
        else:
            status = {
                "direct": "downloadable",
                "gated-user-authorized": "terms-required",
                "browser-manual": "import-only",
                "blocked": "unavailable",
            }[mode]
        entries.append(
            CatalogEntryReport(
                key=entry["key"],
                kind=entry["kind"],
                status=status,
                downloadable=status == "downloadable",
                requires_user_acceptance=entry["acquisition"]["requires_user_acceptance"] or status == "terms-required",
                blocked_reasons=tuple(reasons),
            )
        )
    return CatalogReport(catalog_id=payload["catalog_id"], entries=tuple(entries))


def downloadable_entries(
    verified_catalog: VerifiedCatalog, accepted_keys: set[str] | None = None
) -> tuple[dict[str, object], ...]:
    """Return entries from a verified catalog that passed policy and acceptance gates."""

    payload = verified_catalog.payload
    accepted = accepted_keys or set()
    report_by_key = {entry.key: entry for entry in catalog_report(payload).entries}
    result: list[dict[str, object]] = []
    for entry in payload["entries"]:
        report = report_by_key[entry["key"]]
        if report.status == "downloadable" or (report.status == "terms-required" and entry["key"] in accepted):
            result.append(entry)
    return tuple(result)


def material_acceptance_fingerprint(entry: Mapping[str, object]) -> str:
    """Hash the source/license identity whose change requires user review."""

    material = {"source": entry["source"], "license": entry["license"]}
    return hashlib.sha256(canonical_json(material)).hexdigest()


def requires_renewed_acceptance(previous: Mapping[str, object], current: Mapping[str, object]) -> bool:
    """Return whether a catalog update changed material source/license terms."""

    if previous["key"] != current["key"]:
        return True
    return material_acceptance_fingerprint(previous) != material_acceptance_fingerprint(current)


def _decode_signature(value: object) -> bytes:
    signature = _expect_string(value, "envelope.signature")
    if "=" in signature or len(signature) != 86:
        raise CatalogError("envelope.signature must be an unpadded 64-byte base64url value")
    try:
        decoded = base64.b64decode(signature + "==", altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as exc:
        raise CatalogError("envelope.signature is not valid base64url") from exc
    if len(decoded) != 64:
        raise CatalogError("envelope.signature must decode to 64 bytes")
    return decoded


def _validate_envelope(envelope: object) -> dict[str, object]:
    data = _expect_object(envelope, "envelope")
    _expect_exact_keys(
        data,
        "envelope",
        required={"envelope_version", "algorithm", "key_id", "payload_sha256", "payload", "signature"},
    )
    if data["envelope_version"] != ENVELOPE_VERSION or data["algorithm"] != SIGNATURE_ALGORITHM:
        raise CatalogError("envelope version or algorithm is unsupported")
    _expect_string(data["key_id"], "envelope.key_id", pattern=KEY_ID_RE)
    _expect_string(data["payload_sha256"], "envelope.payload_sha256", pattern=SHA256_RE)
    _expect_object(data["payload"], "envelope.payload")
    _decode_signature(data["signature"])
    return data


def make_envelope(payload: Mapping[str, object], key_id: str, private_key: str | Path, *, allow_development: bool = False) -> dict[str, object]:
    validate_catalog(payload, allow_development=allow_development)
    if KEY_ID_RE.fullmatch(key_id) is None:
        raise CatalogError("key id is invalid")
    signature = sign_payload(payload, private_key)
    return {
        "algorithm": SIGNATURE_ALGORITHM,
        "envelope_version": ENVELOPE_VERSION,
        "key_id": key_id,
        "payload": payload,
        "payload_sha256": hashlib.sha256(canonical_json(payload)).hexdigest(),
        "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
    }


def verify_catalog_envelope(
    envelope: object,
    public_key: str | Path,
    *,
    expected_key_id: str,
    client_version: str | None = None,
    allow_development: bool = False,
) -> VerifiedCatalog:
    data = _validate_envelope(envelope)
    if KEY_ID_RE.fullmatch(expected_key_id) is None or data["key_id"] != expected_key_id:
        raise CatalogError("envelope key id is not trusted")
    payload = validate_catalog(data["payload"], allow_development=allow_development)
    canonical = canonical_json(payload)
    digest = hashlib.sha256(canonical).hexdigest()
    if digest != data["payload_sha256"]:
        raise CatalogError("envelope payload_sha256 does not match canonical payload")
    if not verify_signature(payload, _decode_signature(data["signature"]), public_key):
        raise CatalogError("envelope signature verification failed")
    if client_version is not None:
        _expect_version(client_version, "client_version")
        if _compare_versions(client_version, payload["min_client_version"]) < 0:
            raise CatalogError("desktop client is older than the catalog minimum")
    return VerifiedCatalog(data, payload, canonical, catalog_report(payload))


def _version_tuple(version: str) -> tuple[int, int, int, int, str]:
    parts = re.split(r"[-+]", version, maxsplit=1)
    numbers = tuple(int(part) for part in parts[0].split("."))
    numbers = numbers + (0,) * (4 - len(numbers))
    return numbers[0], numbers[1], numbers[2], numbers[3], parts[1] if len(parts) == 2 else ""


def _compare_versions(left: str, right: str) -> int:
    left_parts = _version_tuple(left)
    right_parts = _version_tuple(right)
    if left_parts[:4] != right_parts[:4]:
        return (left_parts[:4] > right_parts[:4]) - (left_parts[:4] < right_parts[:4])
    if not left_parts[4] or not right_parts[4]:
        return (not left_parts[4]) - (not right_parts[4])
    return (left_parts[4] > right_parts[4]) - (left_parts[4] < right_parts[4])


def _write_json(path: str | Path, value: object) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(canonical_json(value) + b"\n")


def _write_json_exclusive(path: str | Path, value: object) -> None:
    """Write generated signed-input data without replacing an existing file."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(canonical_json(value).decode("utf-8"))
            stream.write("\n")
    except FileExistsError as exc:
        raise CatalogError(f"refusing to overwrite existing generated catalog: {destination}") from exc


def _audit_identity(audit: object, entry_key: str) -> dict[str, object]:
    """Check the audit record before copying provider-owned identity into a catalog."""

    record = _expect_object(audit, "ollama audit")
    if record.get("schema") != "jinx.ollama-model-catalog-audit" or record.get("schema_version") != 1:
        raise CatalogError("ollama audit schema is unsupported")
    if record.get("model") != entry_key:
        raise CatalogError("ollama audit model does not match the catalog entry key")
    identity = _expect_object(record.get("provider_identity"), "ollama audit.provider_identity")
    if identity.get("provider") != "ollama" or identity.get("model") != entry_key:
        raise CatalogError("ollama audit provider identity does not match the catalog entry")
    local = _expect_object(record.get("local"), "ollama audit.local")
    registry = _expect_object(record.get("registry"), "ollama audit.registry")
    verification = _expect_object(record.get("verification"), "ollama audit.verification")
    if verification.get("local_manifest_matches_registry") is not True:
        raise CatalogError("ollama audit did not verify the local manifest against the registry")
    if verification.get("local_size_matches_config_and_layers") is not True:
        raise CatalogError("ollama audit did not verify the local size against registry layers")
    if (
        local.get("manifest_sha256") != identity.get("manifest_sha256")
        or registry.get("manifest_sha256") != identity.get("manifest_sha256")
        or local.get("size_bytes") != identity.get("size_bytes")
        or registry.get("size_bytes") != identity.get("size_bytes")
        or registry.get("layers") != identity.get("layers")
    ):
        raise CatalogError("ollama audit contains inconsistent provider identity fields")
    config = _expect_object(registry.get("config"), "ollama audit.registry.config")
    config_size = _expect_nonnegative_int(config.get("size_bytes"), "ollama audit.registry.config.size_bytes")
    layers = _expect_list(registry.get("layers"), "ollama audit.registry.layers")
    layer_total = config_size
    for index, raw_layer in enumerate(layers):
        layer = _expect_object(raw_layer, f"ollama audit.registry.layers[{index}]")
        layer_total += _expect_nonnegative_int(
            layer.get("size_bytes"), f"ollama audit.registry.layers[{index}].size_bytes"
        )
    if len(layers) != len(identity["layers"]) or layer_total != identity["size_bytes"]:
        raise CatalogError("ollama audit registry config/layer sizes do not match the provider identity")
    # Re-run the existing strict provider-identity schema checks before the
    # identity is copied into a catalog entry.
    _validate_provider_identity(identity, "ollama audit.provider_identity", allow_example=False)
    return copy.deepcopy(identity)


def _run_ollama_audit(
    model: str,
    *,
    ollama_url: str,
    registry_url: str,
    timeout: float,
) -> object:
    """Load the optional audit helper only for the publisher subcommand.

    ``model_catalog.py`` is also copied into the backend bundle as a
    standalone verifier.  Keeping this import lazy preserves that existing
    bundle contract; ordinary catalog validation never depends on the audit
    helper being packaged beside it.
    """

    try:
        from scripts.ollama_catalog_audit import OllamaCatalogAuditError, audit_ollama_model
    except ModuleNotFoundError:
        try:
            from ollama_catalog_audit import OllamaCatalogAuditError, audit_ollama_model  # type: ignore[no-redef]
        except ModuleNotFoundError as exc:
            raise CatalogError("Ollama catalog audit helper is not available") from exc
    try:
        return audit_ollama_model(
            model,
            ollama_url=ollama_url,
            registry_url=registry_url,
            timeout=timeout,
        )
    except OllamaCatalogAuditError as exc:
        raise CatalogError(str(exc)) from exc


def hydrate_ollama_catalog(payload: Mapping[str, object], entry_key: str, audit: object) -> dict[str, object]:
    """Apply a successful local Ollama audit to one catalog template.

    The input remains unchanged.  A template can therefore stay checked in as
    a fail-closed source of truth while CI writes a one-time generated payload
    that is the only artifact eligible for signing.
    """

    template = validate_catalog(payload)
    if not isinstance(entry_key, str) or not entry_key:
        raise CatalogError("ollama catalog entry key is required")
    hydrated = copy.deepcopy(template)
    entries = hydrated["entries"]
    entry = next((candidate for candidate in entries if candidate["key"] == entry_key), None)
    if entry is None:
        raise CatalogError(f"catalog has no entry for {entry_key!r}")
    if entry["kind"] != "chat" or entry["source"] is None or entry["source"]["provider"] != "ollama":
        raise CatalogError("ollama audit can hydrate only an Ollama chat entry")
    if entry["acquisition"]["mode"] != "direct":
        raise CatalogError("Ollama chat catalog entries must use direct provider acquisition")
    identity = _audit_identity(audit, entry_key)
    expected_revision = entry["source"]["revision"]
    if expected_revision is not None and expected_revision != identity["manifest_sha256"]:
        raise CatalogError("local Ollama manifest does not match the catalog source revision")
    entry["provider_identity"] = identity
    entry["source"]["revision"] = identity["manifest_sha256"]
    entry["storage"]["download_size_bytes"] = identity["size_bytes"]
    entry["storage"]["install_size_bytes"] = identity["size_bytes"]
    entry["status"] = "downloadable"
    entry["blocked_reasons"] = []
    entry["provenance"]["status"] = "audited"
    entry["provenance"]["notes"] = (
        "Official Ollama/Qwen metadata and Apache-2.0 license were audited. "
        "A local Ollama pull audit captured the exact /api/tags digest and size "
        "and matching registry config/layer identities; Ollama owns the provider "
        "store and Jinx never mirrors model weights."
    )
    return validate_catalog(hydrated)


def _report_json(report: CatalogReport) -> dict[str, object]:
    return {
        "catalog_id": report.catalog_id,
        "blocked_count": len(report.blocked),
        "entries": [
            {
                "blocked_reasons": list(entry.blocked_reasons),
                "downloadable": entry.downloadable,
                "kind": entry.kind,
                "key": entry.key,
                "requires_user_acceptance": entry.requires_user_acceptance,
                "status": entry.status,
            }
            for entry in report.entries
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command in ("validate", "report"):
        command_parser = subparsers.add_parser(command, help=f"{command} a catalog payload")
        command_parser.add_argument("catalog", type=Path)
        command_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    sign_parser = subparsers.add_parser("sign", help="validate and sign a catalog payload")
    sign_parser.add_argument("catalog", type=Path)
    sign_parser.add_argument("--private-key", required=True, type=Path)
    sign_parser.add_argument("--key-id", required=True)
    sign_parser.add_argument("--output", required=True, type=Path)
    sign_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    verify_parser = subparsers.add_parser("verify", help="verify a signed catalog envelope")
    verify_parser.add_argument("envelope", type=Path)
    verify_parser.add_argument("--public-key", required=True, type=Path)
    verify_parser.add_argument("--key-id", required=True)
    verify_parser.add_argument("--client-version")
    verify_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    audit_parser = subparsers.add_parser(
        "audit-ollama",
        help="audit an already-pulled Ollama model and generate a catalog payload ready for signing",
    )
    audit_parser.add_argument("catalog", type=Path, help="fail-closed catalog template")
    audit_parser.add_argument("--entry-key", required=True, help="Ollama chat entry to hydrate")
    audit_parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    audit_parser.add_argument("--registry-url", default="https://registry.ollama.ai")
    audit_parser.add_argument("--timeout", type=float, default=30.0)
    audit_parser.add_argument("--output", required=True, type=Path, help="new catalog payload for signing")
    audit_parser.add_argument("--audit-output", type=Path, help="optional new machine-readable audit evidence file")
    return parser


def _print_report(report: CatalogReport) -> None:
    for entry in report.entries:
        suffix = f" ({', '.join(entry.blocked_reasons)})" if entry.blocked_reasons else ""
        print(f"{entry.key}: {entry.status}{suffix}")


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command in {"validate", "report"}:
            payload = validate_catalog(load_json(args.catalog), allow_development=args.development)
            report = catalog_report(payload)
            if args.command == "report":
                print(canonical_json(_report_json(report)).decode("utf-8"))
            else:
                print(f"valid catalog: {args.catalog}")
                _print_report(report)
            return 0
        if args.command == "sign":
            envelope = make_envelope(
                load_json(args.catalog),
                args.key_id,
                args.private_key,
                allow_development=args.development,
            )
            _write_json(args.output, envelope)
            print(f"signed catalog envelope: {args.output}")
            return 0
        if args.command == "verify":
            verified = verify_catalog_envelope(
                load_json(args.envelope),
                args.public_key,
                expected_key_id=args.key_id,
                client_version=args.client_version,
                allow_development=args.development,
            )
            print(f"verified catalog envelope: {args.envelope}")
            _print_report(verified.report)
            return 0
        if args.command == "audit-ollama":
            output_paths = [args.output]
            if args.audit_output is not None:
                output_paths.append(args.audit_output)
            resolved_paths = [path.resolve() for path in output_paths]
            if len(set(resolved_paths)) != len(resolved_paths):
                raise CatalogError("generated catalog and audit evidence must use different paths")
            if any(path.exists() for path in output_paths):
                raise CatalogError("refusing to overwrite an existing generated catalog or audit evidence file")
            audit = _run_ollama_audit(
                args.entry_key,
                ollama_url=args.ollama_url,
                registry_url=args.registry_url,
                timeout=args.timeout,
            )
            hydrated = hydrate_ollama_catalog(load_json(args.catalog), args.entry_key, audit)
            _write_json_exclusive(args.output, hydrated)
            if args.audit_output is not None:
                _write_json_exclusive(args.audit_output, audit)
            print(f"generated Ollama catalog payload: {args.output}")
            if args.audit_output is not None:
                print(f"wrote Ollama catalog audit: {args.audit_output}")
            print("catalog payload is ready for an external signing step")
            return 0
    except SigningUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except (CatalogError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
