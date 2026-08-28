#!/usr/bin/env python3
"""Publish, verify, and plan signed Jinx desktop updates.

An update index is metadata only.  It binds an application installer to one
runtime-manifest and one model-catalog release set; it never contains an
installer or model bytes and it never mutates an installation.  The signed
envelope uses the same canonical JSON and Ed25519 primitives as the runtime
manifest and model catalog, but its trust key is supplied by the caller.

The planner is deliberately pure.  A Tauri implementation can use its result
to decide whether to download, defer until restart, create a database snapshot,
refuse an update, or roll back a failed update.  It must perform the actual
filesystem, process, and download work outside this module.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import datetime as dt
import hashlib
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cmp_to_key
from pathlib import Path
from typing import Any, Literal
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
except ModuleNotFoundError:  # Direct ``python scripts/update_manifest.py`` execution.
    from runtime_manifest import (  # type: ignore[no-redef]
        KEY_ID_RE,
        ManifestError,
        SigningUnavailable,
        canonical_json,
        load_json,
        sign_payload,
        verify_signature,
    )


SCHEMA_NAME = "jinx.update-channel-index"
SCHEMA_VERSION = 1
ENVELOPE_VERSION = 1
SIGNATURE_ALGORITHM = "Ed25519"
CHANNELS = ("stable", "beta")
AUDIT_STATUSES = ("audited", "example-only")
MIGRATION_MODES = ("none", "forward-compatible", "requires-snapshot")
UPDATE_ACTIONS = ("download", "wait-for-restart", "snapshot-required", "refuse", "rollback")
INDEX_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
ENTRY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
RELEASE_SET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
ARTIFACT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
PATH_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
MAX_INTEGER = (1 << 63) - 1


class UpdateManifestError(ManifestError):
    """Raised when an update index, envelope, state, or plan is unsafe."""


_VERIFIED_MARKER = object()


@dataclass(frozen=True, slots=True)
class VerifiedUpdateIndex:
    """A signature-verified update index and its canonical payload bytes."""

    envelope: dict[str, Any]
    payload: dict[str, Any]
    canonical_payload: bytes
    allow_development: bool = False
    _verification_marker: object = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class InstalledState:
    """Read-only facts about the currently installed desktop release."""

    channel: str
    app_version: str
    runtime_manifest_version: str
    catalog_version: str
    db_schema_version: int
    beta_opt_in: bool = False
    active_jobs: bool = False
    active_transfers: bool = False
    pre_migration_snapshot_schema: int | None = None
    previous_runtime_available: bool = False


@dataclass(frozen=True, slots=True)
class UpdatePlan:
    """Pure planner output consumed by the future Tauri updater."""

    action: Literal["download", "wait-for-restart", "snapshot-required", "refuse", "rollback"]
    reason: str
    channel: str
    entry_id: str | None = None
    app_version: str | None = None
    release_set_id: str | None = None
    mandatory: bool = False
    requires_restart: bool = False


def _expect_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise UpdateManifestError(f"{path} must be an object")
    return value


def _expect_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise UpdateManifestError(f"{path} must be an array")
    return value


def _expect_string(value: Any, path: str, *, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value:
        raise UpdateManifestError(f"{path} must be a non-empty string")
    if not value.isascii():
        raise UpdateManifestError(f"{path} must contain ASCII text")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise UpdateManifestError(f"{path} has an invalid value")
    return value


def _expect_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise UpdateManifestError(f"{path} must be a boolean")
    return value


def _expect_nonnegative_int(value: Any, path: str, *, maximum: int = MAX_INTEGER) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > maximum:
        raise UpdateManifestError(f"{path} must be a non-negative integer no larger than {maximum}")
    return value


def _expect_positive_int(value: Any, path: str) -> int:
    integer = _expect_nonnegative_int(value, path)
    if integer == 0:
        raise UpdateManifestError(f"{path} must be a positive integer")
    return integer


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
        raise UpdateManifestError(f"{path} contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise UpdateManifestError(f"{path} is missing field(s): {', '.join(missing)}")


def _expect_version(value: Any, path: str) -> str:
    return _expect_string(value, path, pattern=VERSION_RE)


def _expect_url(value: Any, path: str, *, allow_development: bool) -> str:
    url = _expect_string(value, path)
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise UpdateManifestError(f"{path} is malformed: {exc}") from exc
    if parsed.scheme != "https" or not host:
        raise UpdateManifestError(f"{path} must be an HTTPS URL")
    if port is not None:
        raise UpdateManifestError(f"{path} must not contain an explicit port")
    if not parsed.path or parsed.path == "/":
        raise UpdateManifestError(f"{path} must name a remote resource")
    if parsed.username or parsed.password or parsed.fragment:
        raise UpdateManifestError(f"{path} must not contain credentials or a fragment")
    if host.lower().endswith(".invalid") or host.lower() in {"example.invalid", "localhost"}:
        if not allow_development:
            raise UpdateManifestError(f"{path} uses a development-only host")
    return url


def _expect_filename(value: Any, path: str) -> str:
    name = _expect_string(value, path)
    if "\\" in name or "/" in name or ":" in name or name in {".", ".."}:
        raise UpdateManifestError(f"{path} must be a single safe filename")
    if PATH_PART_RE.fullmatch(name) is None:
        raise UpdateManifestError(f"{path} must contain only safe filename characters")
    if not name.lower().endswith(".exe"):
        raise UpdateManifestError(f"{path} must name a Windows executable installer")
    return name


def _expect_sha256(value: Any, path: str) -> str:
    return _expect_string(value, path, pattern=SHA256_RE)


def _expect_sorted_unique_strings(value: Any, path: str) -> list[str]:
    entries = _expect_list(value, path)
    result = [_expect_string(item, f"{path}[{index}]", pattern=ENTRY_ID_RE) for index, item in enumerate(entries)]
    if result != sorted(set(result)):
        raise UpdateManifestError(f"{path} must be sorted and contain no duplicates")
    return result


def _expect_rfc3339_utc(value: Any, path: str) -> str:
    timestamp = _expect_string(value, path, pattern=RFC3339_UTC_RE)
    try:
        parsed = dt.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise UpdateManifestError(f"{path} is not a valid UTC timestamp") from exc
    if parsed.year < 2000:
        raise UpdateManifestError(f"{path} is outside the supported release range")
    return timestamp


def _version_parts(value: str) -> tuple[tuple[int, int, int, int], tuple[str, ...]]:
    if VERSION_RE.fullmatch(value) is None:
        raise UpdateManifestError(f"invalid version: {value}")
    without_build = value.split("+", 1)[0]
    core, separator, prerelease = without_build.partition("-")
    numeric = tuple(int(part) for part in core.split("."))
    numeric = numeric + (0,) * (4 - len(numeric))
    return (numeric[0], numeric[1], numeric[2], numeric[3]), tuple(prerelease.split(".")) if separator else ()


def _compare_versions(left: str, right: str) -> int:
    left_parts = _version_parts(left)
    right_parts = _version_parts(right)
    if left_parts[0] != right_parts[0]:
        return (left_parts[0] > right_parts[0]) - (left_parts[0] < right_parts[0])
    left_prerelease, right_prerelease = left_parts[1], right_parts[1]
    if not left_prerelease or not right_prerelease:
        return (not left_prerelease) - (not right_prerelease)
    for left_identifier, right_identifier in zip(left_prerelease, right_prerelease, strict=False):
        if left_identifier == right_identifier:
            continue
        left_numeric = left_identifier.isdigit()
        right_numeric = right_identifier.isdigit()
        if left_numeric and right_numeric:
            return (int(left_identifier) > int(right_identifier)) - (int(left_identifier) < int(right_identifier))
        if left_numeric != right_numeric:
            return -1 if left_numeric else 1
        return (left_identifier > right_identifier) - (left_identifier < right_identifier)
    return (len(left_prerelease) > len(right_prerelease)) - (len(left_prerelease) < len(right_prerelease))


def _validate_provenance(value: Any, path: str, *, allow_development: bool) -> None:
    provenance = _expect_object(value, path)
    _expect_exact_keys(
        provenance,
        path,
        required={"source_url", "source_revision", "license_id", "license_url", "audit_status"},
    )
    _expect_url(provenance["source_url"], f"{path}.source_url", allow_development=allow_development)
    _expect_string(provenance["source_revision"], f"{path}.source_revision")
    _expect_string(provenance["license_id"], f"{path}.license_id")
    _expect_url(provenance["license_url"], f"{path}.license_url", allow_development=allow_development)
    status = _expect_string(provenance["audit_status"], f"{path}.audit_status")
    if status not in AUDIT_STATUSES:
        raise UpdateManifestError(f"{path}.audit_status is unknown")
    if status == "example-only" and not allow_development:
        raise UpdateManifestError(f"{path} is a development-only placeholder")


def _validate_artifact(
    value: Any,
    path: str,
    *,
    artifact_id_field: str,
    allow_development: bool,
) -> dict[str, Any]:
    artifact = _expect_object(value, path)
    required = {
        "release_set_id",
        artifact_id_field,
        "version",
        "url",
        "size_bytes",
        "sha256",
        "key_id",
        "provenance",
    }
    if artifact_id_field == "installer_name":
        required = {"release_set_id", "installer_name", "version", "url", "size_bytes", "sha256", "provenance"}
    _expect_exact_keys(artifact, path, required=required)
    _expect_string(artifact["release_set_id"], f"{path}.release_set_id", pattern=RELEASE_SET_ID_RE)
    if artifact_id_field == "installer_name":
        _expect_filename(artifact["installer_name"], f"{path}.installer_name")
    else:
        _expect_string(artifact[artifact_id_field], f"{path}.{artifact_id_field}", pattern=ARTIFACT_ID_RE)
        _expect_string(artifact["key_id"], f"{path}.key_id", pattern=KEY_ID_RE)
    _expect_version(artifact["version"], f"{path}.version")
    _expect_url(artifact["url"], f"{path}.url", allow_development=allow_development)
    _expect_positive_int(artifact["size_bytes"], f"{path}.size_bytes")
    _expect_sha256(artifact["sha256"], f"{path}.sha256")
    _validate_provenance(artifact["provenance"], f"{path}.provenance", allow_development=allow_development)
    return artifact


def _validate_database(value: Any, path: str) -> dict[str, Any]:
    database = _expect_object(value, path)
    _expect_exact_keys(
        database,
        path,
        required={"from_schema_version", "target_schema_version", "minimum_readable_schema_version", "migration"},
    )
    from_schema = _expect_positive_int(database["from_schema_version"], f"{path}.from_schema_version")
    target_schema = _expect_positive_int(database["target_schema_version"], f"{path}.target_schema_version")
    minimum_readable = _expect_positive_int(
        database["minimum_readable_schema_version"], f"{path}.minimum_readable_schema_version"
    )
    if minimum_readable > from_schema:
        raise UpdateManifestError(f"{path}.minimum_readable_schema_version cannot exceed from_schema_version")
    if target_schema < from_schema:
        raise UpdateManifestError(f"{path}.target_schema_version cannot downgrade the database schema")
    migration = _expect_string(database["migration"], f"{path}.migration")
    if migration not in MIGRATION_MODES:
        raise UpdateManifestError(f"{path}.migration is unknown")
    if target_schema == from_schema and migration != "none":
        raise UpdateManifestError(f"{path}.migration must be none when the schema is unchanged")
    if target_schema > from_schema and migration == "none":
        raise UpdateManifestError(f"{path}.migration cannot be none when the schema changes")
    return database


def _validate_rollback(value: Any, path: str) -> dict[str, Any]:
    rollback = _expect_object(value, path)
    _expect_exact_keys(
        rollback,
        path,
        required={
            "minimum_readable_app_version",
            "minimum_readable_runtime_manifest_version",
            "minimum_readable_schema_version",
            "previous_runtime_required",
            "snapshot_required",
            "compatible",
        },
    )
    _expect_version(rollback["minimum_readable_app_version"], f"{path}.minimum_readable_app_version")
    _expect_version(
        rollback["minimum_readable_runtime_manifest_version"],
        f"{path}.minimum_readable_runtime_manifest_version",
    )
    _expect_positive_int(rollback["minimum_readable_schema_version"], f"{path}.minimum_readable_schema_version")
    if not _expect_bool(rollback["previous_runtime_required"], f"{path}.previous_runtime_required"):
        raise UpdateManifestError(f"{path}.previous_runtime_required must be true")
    if not _expect_bool(rollback["snapshot_required"], f"{path}.snapshot_required"):
        raise UpdateManifestError(f"{path}.snapshot_required must be true")
    if not _expect_bool(rollback["compatible"], f"{path}.compatible"):
        raise UpdateManifestError(f"{path}.compatible must be true")
    return rollback


def _validate_rollout(value: Any, path: str) -> dict[str, Any]:
    rollout = _expect_object(value, path)
    _expect_exact_keys(rollout, path, required={"percentage", "mandatory", "paused"})
    percentage = _expect_nonnegative_int(rollout["percentage"], f"{path}.percentage", maximum=100)
    _expect_bool(rollout["mandatory"], f"{path}.mandatory")
    _expect_bool(rollout["paused"], f"{path}.paused")
    if percentage == 0 and rollout["mandatory"]:
        raise UpdateManifestError(f"{path}.mandatory cannot be true for a zero-percent rollout")
    return rollout


def _compare_entries(left: Mapping[str, Any], right: Mapping[str, Any]) -> int:
    left_channel = CHANNELS.index(left["channel"])
    right_channel = CHANNELS.index(right["channel"])
    if left_channel != right_channel:
        return (left_channel > right_channel) - (left_channel < right_channel)
    version_order = _compare_versions(left["app_version"], right["app_version"])
    if version_order:
        return version_order
    return (left["entry_id"] > right["entry_id"]) - (left["entry_id"] < right["entry_id"])


def validate_update_index(payload: Any, *, allow_development: bool = False) -> dict[str, Any]:
    """Validate a strict unsigned update-channel index payload."""

    index = _expect_object(payload, "payload")
    _expect_exact_keys(
        index,
        "payload",
        required={"schema", "schema_version", "index_id", "issued_at", "min_client_version", "channels", "entries"},
    )
    if index["schema"] != SCHEMA_NAME:
        raise UpdateManifestError("payload.schema is not the supported Jinx update schema")
    if index["schema_version"] != SCHEMA_VERSION:
        raise UpdateManifestError("payload.schema_version is unsupported")
    _expect_string(index["index_id"], "payload.index_id", pattern=INDEX_ID_RE)
    _expect_rfc3339_utc(index["issued_at"], "payload.issued_at")
    _expect_version(index["min_client_version"], "payload.min_client_version")

    channels = _expect_list(index["channels"], "payload.channels")
    if len(channels) != len(CHANNELS):
        raise UpdateManifestError("payload.channels must contain stable and beta exactly once")
    channel_ids: dict[str, list[str]] = {}
    for channel_index, raw_channel in enumerate(channels):
        path = f"payload.channels[{channel_index}]"
        channel = _expect_object(raw_channel, path)
        _expect_exact_keys(channel, path, required={"name", "opt_in", "entry_ids"})
        name = _expect_string(channel["name"], f"{path}.name")
        if name not in CHANNELS:
            raise UpdateManifestError(f"{path}.name is unknown")
        if channel_index and CHANNELS.index(name) <= CHANNELS.index(channels[channel_index - 1]["name"]):
            raise UpdateManifestError("payload.channels must be sorted as stable then beta")
        expected_opt_in = name == "beta"
        if _expect_bool(channel["opt_in"], f"{path}.opt_in") != expected_opt_in:
            raise UpdateManifestError(f"{path}.opt_in does not match the channel policy")
        if name in channel_ids:
            raise UpdateManifestError(f"duplicate channel: {name}")
        channel_ids[name] = _expect_sorted_unique_strings(channel["entry_ids"], f"{path}.entry_ids")
    if set(channel_ids) != set(CHANNELS):
        raise UpdateManifestError("payload.channels must contain stable and beta exactly once")

    entries = _expect_list(index["entries"], "payload.entries")
    if not entries:
        raise UpdateManifestError("payload.entries cannot be empty")
    entries_by_id: dict[str, dict[str, Any]] = {}
    release_sets: set[str] = set()
    for entry_index, raw_entry in enumerate(entries):
        path = f"payload.entries[{entry_index}]"
        entry = _expect_object(raw_entry, path)
        _expect_exact_keys(
            entry,
            path,
            required={
                "entry_id",
                "channel",
                "release_set_id",
                "app_version",
                "installer",
                "runtime_manifest",
                "catalog",
                "database",
                "rollback",
                "release_notes_url",
                "rollout",
                "requires_restart",
            },
        )
        entry_id = _expect_string(entry["entry_id"], f"{path}.entry_id", pattern=ENTRY_ID_RE)
        if entry_id in entries_by_id:
            raise UpdateManifestError(f"duplicate entry id: {entry_id}")
        channel = _expect_string(entry["channel"], f"{path}.channel")
        if channel not in CHANNELS:
            raise UpdateManifestError(f"{path}.channel is unknown")
        release_set_id = _expect_string(entry["release_set_id"], f"{path}.release_set_id", pattern=RELEASE_SET_ID_RE)
        if release_set_id in release_sets:
            raise UpdateManifestError(f"duplicate release set id: {release_set_id}")
        release_sets.add(release_set_id)
        app_version = _expect_version(entry["app_version"], f"{path}.app_version")
        installer = _validate_artifact(
            entry["installer"],
            f"{path}.installer",
            artifact_id_field="installer_name",
            allow_development=allow_development,
        )
        runtime_manifest = _validate_artifact(
            entry["runtime_manifest"],
            f"{path}.runtime_manifest",
            artifact_id_field="manifest_id",
            allow_development=allow_development,
        )
        catalog = _validate_artifact(
            entry["catalog"],
            f"{path}.catalog",
            artifact_id_field="catalog_id",
            allow_development=allow_development,
        )
        if installer["version"] != app_version:
            raise UpdateManifestError(f"{path}.installer.version must equal app_version")
        for artifact_name, artifact in (
            ("installer", installer),
            ("runtime_manifest", runtime_manifest),
            ("catalog", catalog),
        ):
            if artifact["release_set_id"] != release_set_id:
                raise UpdateManifestError(f"{path}.{artifact_name}.release_set_id does not match release_set_id")
        _validate_database(entry["database"], f"{path}.database")
        rollback = _validate_rollback(entry["rollback"], f"{path}.rollback")
        database = entry["database"]
        if rollback["minimum_readable_schema_version"] > database["from_schema_version"]:
            raise UpdateManifestError(
                f"{path}.rollback.minimum_readable_schema_version exceeds the pre-migration schema"
            )
        _expect_url(entry["release_notes_url"], f"{path}.release_notes_url", allow_development=allow_development)
        _validate_rollout(entry["rollout"], f"{path}.rollout")
        if not _expect_bool(entry["requires_restart"], f"{path}.requires_restart"):
            raise UpdateManifestError(f"{path}.requires_restart must be true for desktop updates")
        entries_by_id[entry_id] = entry
        if entry_index and _compare_entries(entries[entry_index - 1], entry) > 0:
            raise UpdateManifestError("payload.entries must be sorted by channel and app_version")

    referenced_ids = [entry_id for channel in CHANNELS for entry_id in channel_ids[channel]]
    if len(referenced_ids) != len(set(referenced_ids)):
        raise UpdateManifestError("channel entry_ids must not overlap")
    if set(referenced_ids) != set(entries_by_id):
        missing = sorted(set(entries_by_id) - set(referenced_ids))
        unknown = sorted(set(referenced_ids) - set(entries_by_id))
        details = []
        if missing:
            details.append(f"unreferenced entries: {', '.join(missing)}")
        if unknown:
            details.append(f"unknown entries: {', '.join(unknown)}")
        raise UpdateManifestError("; ".join(details))
    for channel, entry_ids in channel_ids.items():
        for entry_id in entry_ids:
            if entries_by_id[entry_id]["channel"] != channel:
                raise UpdateManifestError(f"entry {entry_id} is assigned to the wrong channel")

    # This also rejects floats, non-ASCII strings, unsupported values, and
    # object keys that cannot be reproduced by the Tauri canonicalizer.
    canonical_json(index)
    return index


def _decode_signature(value: Any) -> bytes:
    signature = _expect_string(value, "envelope.signature")
    if "=" in signature or len(signature) != 86:
        raise UpdateManifestError("envelope.signature must be an unpadded 64-byte base64url value")
    try:
        decoded = base64.b64decode(signature + "==", altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as exc:
        raise UpdateManifestError("envelope.signature is not valid base64url") from exc
    if len(decoded) != 64:
        raise UpdateManifestError("envelope.signature must decode to 64 bytes")
    return decoded


def _validate_envelope(envelope: Any) -> dict[str, Any]:
    data = _expect_object(envelope, "envelope")
    _expect_exact_keys(
        data,
        "envelope",
        required={"envelope_version", "algorithm", "key_id", "payload_sha256", "payload", "signature"},
    )
    if data["envelope_version"] != ENVELOPE_VERSION or data["algorithm"] != SIGNATURE_ALGORITHM:
        raise UpdateManifestError("envelope version or algorithm is unsupported")
    _expect_string(data["key_id"], "envelope.key_id", pattern=KEY_ID_RE)
    _expect_sha256(data["payload_sha256"], "envelope.payload_sha256")
    _expect_object(data["payload"], "envelope.payload")
    _decode_signature(data["signature"])
    return data


def make_envelope(
    payload: Mapping[str, Any],
    key_id: str,
    private_key: str | Path,
    *,
    allow_development: bool = False,
) -> dict[str, Any]:
    """Validate and sign an update index with a caller-owned Ed25519 key."""

    validated = validate_update_index(payload, allow_development=allow_development)
    if KEY_ID_RE.fullmatch(key_id) is None:
        raise UpdateManifestError("key id is invalid")
    signature = sign_payload(validated, private_key)
    return {
        "algorithm": SIGNATURE_ALGORITHM,
        "envelope_version": ENVELOPE_VERSION,
        "key_id": key_id,
        "payload": validated,
        "payload_sha256": hashlib.sha256(canonical_json(validated)).hexdigest(),
        "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
    }


def verify_update_envelope(
    envelope: Any,
    public_key: str | Path,
    *,
    expected_key_id: str,
    client_version: str | None = None,
    allow_development: bool = False,
) -> VerifiedUpdateIndex:
    """Authenticate an update index using a separately trusted public key."""

    data = _validate_envelope(envelope)
    if KEY_ID_RE.fullmatch(expected_key_id) is None or data["key_id"] != expected_key_id:
        raise UpdateManifestError("envelope key id is not trusted")
    payload = validate_update_index(data["payload"], allow_development=allow_development)
    canonical = canonical_json(payload)
    digest = hashlib.sha256(canonical).hexdigest()
    if digest != data["payload_sha256"]:
        raise UpdateManifestError("envelope payload_sha256 does not match canonical payload")
    if not verify_signature(payload, _decode_signature(data["signature"]), public_key):
        raise UpdateManifestError("envelope signature verification failed")
    if client_version is not None:
        _expect_version(client_version, "client_version")
        if _compare_versions(client_version, payload["min_client_version"]) < 0:
            raise UpdateManifestError("desktop client is older than the update index minimum")
    return VerifiedUpdateIndex(
        envelope=data,
        payload=payload,
        canonical_payload=canonical,
        allow_development=allow_development,
        _verification_marker=_VERIFIED_MARKER,
    )


def installed_state_from_mapping(value: Any) -> InstalledState:
    """Parse the strict JSON state object used by the planner CLI."""

    state = _expect_object(value, "installed_state")
    _expect_exact_keys(
        state,
        "installed_state",
        required={"channel", "app_version", "runtime_manifest_version", "catalog_version", "db_schema_version"},
        optional={
            "beta_opt_in",
            "active_jobs",
            "active_transfers",
            "pre_migration_snapshot_schema",
            "previous_runtime_available",
        },
    )
    snapshot = state.get("pre_migration_snapshot_schema")
    if snapshot is not None:
        snapshot = _expect_positive_int(snapshot, "installed_state.pre_migration_snapshot_schema")
    return InstalledState(
        channel=_expect_string(state["channel"], "installed_state.channel"),
        app_version=_expect_version(state["app_version"], "installed_state.app_version"),
        runtime_manifest_version=_expect_version(
            state["runtime_manifest_version"], "installed_state.runtime_manifest_version"
        ),
        catalog_version=_expect_version(state["catalog_version"], "installed_state.catalog_version"),
        db_schema_version=_expect_positive_int(state["db_schema_version"], "installed_state.db_schema_version"),
        beta_opt_in=_expect_bool(state.get("beta_opt_in", False), "installed_state.beta_opt_in"),
        active_jobs=_expect_bool(state.get("active_jobs", False), "installed_state.active_jobs"),
        active_transfers=_expect_bool(state.get("active_transfers", False), "installed_state.active_transfers"),
        pre_migration_snapshot_schema=snapshot,
        previous_runtime_available=_expect_bool(
            state.get("previous_runtime_available", False), "installed_state.previous_runtime_available"
        ),
    )


def _validate_installed_state(state: InstalledState) -> None:
    if state.channel not in CHANNELS:
        raise UpdateManifestError("installed_state.channel is unknown")
    _expect_version(state.app_version, "installed_state.app_version")
    _expect_version(state.runtime_manifest_version, "installed_state.runtime_manifest_version")
    _expect_version(state.catalog_version, "installed_state.catalog_version")
    _expect_positive_int(state.db_schema_version, "installed_state.db_schema_version")
    _expect_bool(state.beta_opt_in, "installed_state.beta_opt_in")
    _expect_bool(state.active_jobs, "installed_state.active_jobs")
    _expect_bool(state.active_transfers, "installed_state.active_transfers")
    _expect_bool(state.previous_runtime_available, "installed_state.previous_runtime_available")
    if state.pre_migration_snapshot_schema is not None:
        _expect_positive_int(state.pre_migration_snapshot_schema, "installed_state.pre_migration_snapshot_schema")


def _require_verified(index: VerifiedUpdateIndex) -> dict[str, Any]:
    if not isinstance(index, VerifiedUpdateIndex) or index._verification_marker is not _VERIFIED_MARKER:
        raise UpdateManifestError("planner requires a signature-verified update index")
    payload = validate_update_index(index.payload, allow_development=index.allow_development)
    canonical = canonical_json(payload)
    if canonical != index.canonical_payload:
        raise UpdateManifestError("verified update index payload was modified")
    if hashlib.sha256(canonical).hexdigest() != index.envelope.get("payload_sha256"):
        raise UpdateManifestError("verified update index envelope no longer matches its payload")
    return payload


def _plan_refusal(channel: str, reason: str, entry: Mapping[str, Any] | None = None) -> UpdatePlan:
    return UpdatePlan(
        action="refuse",
        reason=reason,
        channel=channel,
        entry_id=entry.get("entry_id") if entry else None,
        app_version=entry.get("app_version") if entry else None,
        release_set_id=entry.get("release_set_id") if entry else None,
        mandatory=bool(entry.get("rollout", {}).get("mandatory", False)) if entry else False,
        requires_restart=bool(entry.get("requires_restart", False)) if entry else False,
    )


def _plan_for_entry(
    action: Literal["download", "wait-for-restart", "snapshot-required", "rollback"],
    reason: str,
    entry: Mapping[str, Any],
) -> UpdatePlan:
    return UpdatePlan(
        action=action,
        reason=reason,
        channel=entry["channel"],
        entry_id=entry["entry_id"],
        app_version=entry["app_version"],
        release_set_id=entry["release_set_id"],
        mandatory=entry["rollout"]["mandatory"],
        requires_restart=entry["requires_restart"],
    )


def plan_update(
    index: VerifiedUpdateIndex,
    state: InstalledState,
    *,
    requested_channel: str | None = None,
    channel_change_confirmed: bool = False,
    rollout_bucket: int = 0,
) -> UpdatePlan:
    """Return a safe update decision without changing the installation."""

    payload = _require_verified(index)
    _validate_installed_state(state)
    if requested_channel is not None and requested_channel not in CHANNELS:
        raise UpdateManifestError("requested_channel is unknown")
    if isinstance(rollout_bucket, bool) or not isinstance(rollout_bucket, int) or not 0 <= rollout_bucket <= 99:
        raise UpdateManifestError("rollout_bucket must be an integer from 0 through 99")

    channel = requested_channel or state.channel
    if channel != state.channel and not channel_change_confirmed:
        return _plan_refusal(channel, "channel-switch-requires-confirmation")
    if channel == "beta" and not state.beta_opt_in:
        return _plan_refusal(channel, "beta-opt-in-required")

    entries = [entry for entry in payload["entries"] if entry["channel"] == channel]
    if not entries:
        return _plan_refusal(channel, "no-release-for-channel")
    newer_entries = [entry for entry in entries if _compare_versions(entry["app_version"], state.app_version) > 0]
    if not newer_entries:
        if all(_compare_versions(entry["app_version"], state.app_version) < 0 for entry in entries):
            return _plan_refusal(channel, "downgrade-not-allowed")
        return _plan_refusal(channel, "no-newer-release")
    entry = max(newer_entries, key=cmp_to_key(_compare_entries))
    rollout = entry["rollout"]
    if rollout["paused"]:
        return _plan_refusal(channel, "rollout-paused", entry)
    if rollout["percentage"] == 0 or rollout_bucket >= rollout["percentage"]:
        return _plan_refusal(channel, "rollout-not-active", entry)
    database = entry["database"]
    if database["from_schema_version"] != state.db_schema_version:
        return _plan_refusal(channel, "database-schema-mismatch", entry)
    if state.active_jobs or state.active_transfers:
        return _plan_for_entry("wait-for-restart", "active-work", entry)
    if database["target_schema_version"] != database["from_schema_version"]:
        if state.pre_migration_snapshot_schema != state.db_schema_version:
            return _plan_for_entry("snapshot-required", "pre-migration-snapshot-required", entry)
    return _plan_for_entry("download", "update-ready", entry)


def plan_rollback(index: VerifiedUpdateIndex, state: InstalledState, *, entry_id: str) -> UpdatePlan:
    """Plan rollback to the retained previous runtime, without mutating it."""

    payload = _require_verified(index)
    _validate_installed_state(state)
    _expect_string(entry_id, "entry_id", pattern=ENTRY_ID_RE)
    entries = {entry["entry_id"]: entry for entry in payload["entries"]}
    if entry_id not in entries:
        raise UpdateManifestError(f"unknown update entry: {entry_id}")
    entry = entries[entry_id]
    if state.channel != entry["channel"]:
        return _plan_refusal(state.channel, "channel-switch-requires-confirmation", entry)
    if _compare_versions(state.app_version, entry["app_version"]) != 0:
        return _plan_refusal(state.channel, "rollback-entry-mismatch", entry)
    if (
        state.runtime_manifest_version != entry["runtime_manifest"]["version"]
        or state.catalog_version != entry["catalog"]["version"]
    ):
        return _plan_refusal(state.channel, "rollback-entry-mismatch", entry)
    if state.active_jobs or state.active_transfers:
        return _plan_for_entry("wait-for-restart", "active-work", entry)
    rollback = entry["rollback"]
    if not rollback["compatible"] or not rollback["previous_runtime_required"] or not state.previous_runtime_available:
        return _plan_refusal(state.channel, "rollback-incompatible", entry)
    if _compare_versions(state.app_version, rollback["minimum_readable_app_version"]) < 0:
        return _plan_refusal(state.channel, "rollback-incompatible", entry)
    if _compare_versions(state.runtime_manifest_version, rollback["minimum_readable_runtime_manifest_version"]) < 0:
        return _plan_refusal(state.channel, "rollback-incompatible", entry)
    if state.db_schema_version < rollback["minimum_readable_schema_version"]:
        return _plan_refusal(state.channel, "rollback-incompatible", entry)
    if rollback["snapshot_required"]:
        expected_snapshot = entry["database"]["from_schema_version"]
        if state.pre_migration_snapshot_schema != expected_snapshot:
            return _plan_refusal(state.channel, "rollback-snapshot-required", entry)
    return _plan_for_entry("rollback", "rollback-compatible", entry)


def verify_update_artifact_file(
    index: VerifiedUpdateIndex,
    *,
    entry_id: str,
    artifact: Literal["installer", "runtime_manifest", "catalog"],
    file_path: str | Path,
) -> None:
    """Verify one staged update artifact's exact size and SHA-256 digest.

    This helper only reads the supplied file.  It does not move, replace, or
    execute it; atomic promotion belongs to the Tauri installer after every
    artifact in the release set passes this check.
    """

    payload = _require_verified(index)
    _expect_string(entry_id, "entry_id", pattern=ENTRY_ID_RE)
    entries = {entry["entry_id"]: entry for entry in payload["entries"]}
    if entry_id not in entries:
        raise UpdateManifestError(f"unknown update entry: {entry_id}")
    if artifact not in {"installer", "runtime_manifest", "catalog"}:
        raise UpdateManifestError("artifact must be installer, runtime_manifest, or catalog")
    record = entries[entry_id][artifact]
    path = Path(file_path)
    try:
        stat = path.stat()
    except OSError as exc:
        raise UpdateManifestError(f"cannot inspect update artifact {path}: {exc}") from exc
    if not path.is_file():
        raise UpdateManifestError(f"update artifact path is not a regular file: {path}")
    if stat.st_size != record["size_bytes"]:
        raise UpdateManifestError(
            f"update artifact {artifact} size mismatch: expected {record['size_bytes']}, got {stat.st_size}"
        )
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise UpdateManifestError(f"cannot hash update artifact {path}: {exc}") from exc
    if digest.hexdigest() != record["sha256"]:
        raise UpdateManifestError(f"update artifact {artifact} SHA-256 mismatch")


def plan_to_mapping(plan: UpdatePlan) -> dict[str, Any]:
    """Return a stable JSON object for logs and the Tauri bridge."""

    return {
        "action": plan.action,
        "app_version": plan.app_version,
        "channel": plan.channel,
        "entry_id": plan.entry_id,
        "mandatory": plan.mandatory,
        "reason": plan.reason,
        "release_set_id": plan.release_set_id,
        "requires_restart": plan.requires_restart,
    }


def _write_canonical_json(path: str | Path, value: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(canonical_json(value) + b"\n")


def _report_mapping(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "index_id": payload["index_id"],
        "channels": [
            {
                "name": channel["name"],
                "opt_in": channel["opt_in"],
                "entry_ids": channel["entry_ids"],
            }
            for channel in payload["channels"]
        ],
        "entries": [
            {
                "app_version": entry["app_version"],
                "channel": entry["channel"],
                "entry_id": entry["entry_id"],
                "mandatory": entry["rollout"]["mandatory"],
                "paused": entry["rollout"]["paused"],
                "release_set_id": entry["release_set_id"],
                "rollout_percentage": entry["rollout"]["percentage"],
            }
            for entry in payload["entries"]
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command in ("validate", "report"):
        command_parser = subparsers.add_parser(command, help=f"{command} an unsigned update index")
        command_parser.add_argument("index", type=Path)
        command_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    sign_parser = subparsers.add_parser("sign", help="validate and sign an update index")
    sign_parser.add_argument("index", type=Path)
    sign_parser.add_argument("--private-key", required=True, type=Path)
    sign_parser.add_argument("--key-id", required=True)
    sign_parser.add_argument("--output", required=True, type=Path)
    sign_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    verify_parser = subparsers.add_parser("verify", help="verify a signed update envelope")
    verify_parser.add_argument("envelope", type=Path)
    verify_parser.add_argument("--public-key", required=True, type=Path)
    verify_parser.add_argument("--key-id", required=True)
    verify_parser.add_argument("--client-version")
    verify_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    plan_parser = subparsers.add_parser("plan", help="plan an update without mutating an installation")
    plan_parser.add_argument("envelope", type=Path)
    plan_parser.add_argument("--public-key", required=True, type=Path)
    plan_parser.add_argument("--key-id", required=True)
    plan_parser.add_argument("--state", required=True, type=Path)
    plan_parser.add_argument("--client-version")
    plan_parser.add_argument("--channel", choices=CHANNELS)
    plan_parser.add_argument("--confirm-channel-change", action="store_true")
    plan_parser.add_argument("--rollout-bucket", type=int, default=0)
    plan_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")

    rollback_parser = subparsers.add_parser("rollback", help="plan rollback without mutating an installation")
    rollback_parser.add_argument("envelope", type=Path)
    rollback_parser.add_argument("--public-key", required=True, type=Path)
    rollback_parser.add_argument("--key-id", required=True)
    rollback_parser.add_argument("--state", required=True, type=Path)
    rollback_parser.add_argument("--entry-id", required=True)
    rollback_parser.add_argument("--client-version")
    rollback_parser.add_argument("--development", action="store_true", help="allow example-only placeholders")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command in {"validate", "report"}:
            payload = validate_update_index(load_json(args.index), allow_development=args.development)
            if args.command == "report":
                print(canonical_json(_report_mapping(payload)).decode("utf-8"))
            else:
                print(f"valid update index: {args.index}")
            return 0
        if args.command == "sign":
            envelope = make_envelope(
                load_json(args.index),
                args.key_id,
                args.private_key,
                allow_development=args.development,
            )
            _write_canonical_json(args.output, envelope)
            print(f"signed update envelope: {args.output}")
            return 0
        if args.command == "verify":
            verified = verify_update_envelope(
                load_json(args.envelope),
                args.public_key,
                expected_key_id=args.key_id,
                client_version=args.client_version,
                allow_development=args.development,
            )
            print(f"verified update envelope: {args.envelope}")
            print(canonical_json(_report_mapping(verified.payload)).decode("utf-8"))
            return 0
        if args.command in {"plan", "rollback"}:
            verified = verify_update_envelope(
                load_json(args.envelope),
                args.public_key,
                expected_key_id=args.key_id,
                client_version=args.client_version,
                allow_development=args.development,
            )
            state = installed_state_from_mapping(load_json(args.state))
            if args.command == "plan":
                plan = plan_update(
                    verified,
                    state,
                    requested_channel=args.channel,
                    channel_change_confirmed=args.confirm_channel_change,
                    rollout_bucket=args.rollout_bucket,
                )
            else:
                plan = plan_rollback(verified, state, entry_id=args.entry_id)
            print(canonical_json(plan_to_mapping(plan)).decode("utf-8"))
            return 0
    except SigningUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except (UpdateManifestError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
