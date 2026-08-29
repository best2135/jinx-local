#!/usr/bin/env python3
"""Validate the checked-in runtime evidence and fail closed for release use.

The records capture upstream facts, not legal clearance.  This dependency-free
checker deliberately treats an unknown version, dynamic source, missing bytes,
missing notice/source evidence, unresolved redistribution terms, or an
unaudited binary as a blocker.  It never downloads a URL and never invents a
digest.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import urlparse


SCHEMA = "jinx.release-runtime-evidence"
REPORT_SCHEMA = "jinx.release-runtime-evidence-report"
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
REDISTRIBUTION = {"allowed", "notice-required", "conditional", "forbidden", "unknown"}
NOTICE_STATUSES = {"included", "not-applicable", "missing", "unknown"}
SOURCE_OFFER_STATUSES = {"available", "missing", "not-required", "unknown"}
BUILDCONF_STATUSES = {"captured", "not-applicable", "missing", "unknown"}
EVIDENCE_STATUSES = {"verified", "conditional", "missing", "unknown"}
AUDIT_STATUSES = {"audited", "blocked", "unknown", "reference-only"}


class EvidenceError(ValueError):
    """Raised when the evidence document is malformed."""


def _duplicate_key_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_float(value: str) -> object:
    raise EvidenceError(f"floating-point JSON value is not allowed: {value}")


def _reject_constant(value: str) -> object:
    raise EvidenceError(f"non-finite JSON value is not allowed: {value}")


def load_document(path: str | Path) -> dict[str, object]:
    """Load strict JSON without network access or silent duplicate-key loss."""

    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise EvidenceError(f"cannot read {source}: {exc}") from exc
    try:
        value = json.loads(
            raw,
            object_pairs_hook=_duplicate_key_object,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except EvidenceError:
        raise
    except (json.JSONDecodeError, UnicodeError, ValueError) as exc:
        raise EvidenceError(f"invalid JSON in {source}: {exc}") from exc
    return _object(value, "document")


def _object(value: object, path: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise EvidenceError(f"{path} must be an object")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise EvidenceError(f"{path} must be an array")
    return value


def _string(value: object, path: str) -> str:
    if not isinstance(value, str) or not value or not value.isascii():
        raise EvidenceError(f"{path} must be a non-empty ASCII string")
    return value


def _bool(value: object, path: str) -> bool:
    if not isinstance(value, bool):
        raise EvidenceError(f"{path} must be a boolean")
    return value


def _exact_keys(value: Mapping[str, object], path: str, required: set[str]) -> None:
    unknown = sorted(set(value) - required)
    missing = sorted(required - set(value))
    if unknown:
        raise EvidenceError(f"{path} contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise EvidenceError(f"{path} is missing field(s): {', '.join(missing)}")


def _enum(value: object, path: str, allowed: set[str]) -> str:
    result = _string(value, path)
    if result not in allowed:
        raise EvidenceError(f"{path} contains an unknown value: {result}")
    return result


def _date(value: object, path: str) -> str:
    result = _string(value, path)
    if DATE_RE.fullmatch(result) is None:
        raise EvidenceError(f"{path} must be an ISO date")
    try:
        dt.date.fromisoformat(result)
    except ValueError as exc:
        raise EvidenceError(f"{path} is not a real calendar date") from exc
    return result


def _url(value: object, path: str) -> str:
    result = _string(value, path)
    try:
        parsed = urlparse(result)
        port = parsed.port
    except ValueError as exc:
        raise EvidenceError(f"{path} is malformed: {exc}") from exc
    if parsed.scheme != "https" or not parsed.hostname or parsed.path in {"", "/"}:
        raise EvidenceError(f"{path} must be an HTTPS resource URL")
    if port is not None or parsed.username or parsed.password or parsed.fragment:
        raise EvidenceError(f"{path} must not contain a port, credentials, or fragment")
    return result


def _validate_artifact(value: object, path: str) -> None:
    data = _object(value, path)
    required = {
        "present",
        "exact_version",
        "sha256",
        "size_bytes",
        "hash_verified",
        "size_verified",
        "exact_binary_audited",
    }
    _exact_keys(data, path, required)
    for key in ("present", "exact_version", "hash_verified", "size_verified", "exact_binary_audited"):
        _bool(data[key], f"{path}.{key}")
    digest = data["sha256"]
    if digest is not None and (not isinstance(digest, str) or SHA256_RE.fullmatch(digest) is None):
        raise EvidenceError(f"{path}.sha256 must be null or a lowercase SHA-256 digest")
    size = data["size_bytes"]
    if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size <= 0):
        raise EvidenceError(f"{path}.size_bytes must be null or a positive integer")


def _validate_evidence(value: object, path: str) -> None:
    data = _object(value, path)
    _exact_keys(data, path, {"status", "url", "notes"})
    _enum(data["status"], f"{path}.status", EVIDENCE_STATUSES)
    _url(data["url"], f"{path}.url")
    _string(data["notes"], f"{path}.notes")


def _validate_notice(value: object, path: str) -> None:
    data = _object(value, path)
    _exact_keys(data, path, {"status", "items"})
    _enum(data["status"], f"{path}.status", NOTICE_STATUSES)
    items = _list(data["items"], f"{path}.items")
    if not items:
        raise EvidenceError(f"{path}.items cannot be empty")
    for index, item in enumerate(items):
        _string(item, f"{path}.items[{index}]")


def _validate_source_offer(value: object, path: str) -> None:
    data = _object(value, path)
    _exact_keys(data, path, {"required", "status", "url", "notes"})
    _bool(data["required"], f"{path}.required")
    _enum(data["status"], f"{path}.status", SOURCE_OFFER_STATUSES)
    _url(data["url"], f"{path}.url")
    _string(data["notes"], f"{path}.notes")


def _validate_buildconf(value: object, path: str) -> None:
    data = _object(value, path)
    _exact_keys(data, path, {"required", "status", "value", "notes"})
    _bool(data["required"], f"{path}.required")
    _enum(data["status"], f"{path}.status", BUILDCONF_STATUSES)
    if data["value"] is not None:
        _string(data["value"], f"{path}.value")
    _string(data["notes"], f"{path}.notes")


def _validate_sources(value: object, path: str) -> None:
    sources = _list(value, path)
    if not sources:
        raise EvidenceError(f"{path} cannot be empty")
    seen: set[str] = set()
    for index, item in enumerate(sources):
        data = _object(item, f"{path}[{index}]")
        _exact_keys(data, f"{path}[{index}]", {"kind", "url"})
        kind = _string(data["kind"], f"{path}[{index}].kind")
        url = _url(data["url"], f"{path}[{index}].url")
        if url in seen:
            raise EvidenceError(f"{path} contains a duplicate URL")
        seen.add(url)
        if not kind:
            raise EvidenceError(f"{path}[{index}].kind cannot be empty")


def _validate_record(value: object, path: str, document_date: str) -> dict[str, object]:
    record = _object(value, path)
    required = {
        "id",
        "component",
        "version",
        "version_basis",
        "source_url",
        "source_revision",
        "source_revision_immutable",
        "license_id",
        "license_url",
        "retrieved_date",
        "redistribution_classification",
        "redistribution_evidence",
        "required_notices",
        "source_offer",
        "buildconf",
        "artifact",
        "audit_status",
        "blockers",
        "claims",
        "primary_sources",
        "notes",
    }
    _exact_keys(record, path, required)
    record_id = _string(record["id"], f"{path}.id")
    if ID_RE.fullmatch(record_id) is None:
        raise EvidenceError(f"{path}.id has an invalid value")
    for key in ("component", "version", "version_basis", "source_revision", "license_id", "notes"):
        _string(record[key], f"{path}.{key}")
    _url(record["source_url"], f"{path}.source_url")
    _url(record["license_url"], f"{path}.license_url")
    _bool(record["source_revision_immutable"], f"{path}.source_revision_immutable")
    record_date = _date(record["retrieved_date"], f"{path}.retrieved_date")
    if record_date != document_date:
        raise EvidenceError(f"{path}.retrieved_date differs from document.retrieved_date")
    _enum(record["redistribution_classification"], f"{path}.redistribution_classification", REDISTRIBUTION)
    _validate_evidence(record["redistribution_evidence"], f"{path}.redistribution_evidence")
    _validate_notice(record["required_notices"], f"{path}.required_notices")
    _validate_source_offer(record["source_offer"], f"{path}.source_offer")
    _validate_buildconf(record["buildconf"], f"{path}.buildconf")
    _validate_artifact(record["artifact"], f"{path}.artifact")
    _enum(record["audit_status"], f"{path}.audit_status", AUDIT_STATUSES)
    blockers = _list(record["blockers"], f"{path}.blockers")
    for index, blocker in enumerate(blockers):
        _string(blocker, f"{path}.blockers[{index}]")
    claims = _list(record["claims"], f"{path}.claims")
    if not claims:
        raise EvidenceError(f"{path}.claims cannot be empty")
    for index, claim in enumerate(claims):
        _string(claim, f"{path}.claims[{index}]")
    _validate_sources(record["primary_sources"], f"{path}.primary_sources")
    return record


def validate_document(document: Mapping[str, object]) -> dict[str, object]:
    """Validate shape, types, dates, and safe URLs without judging readiness."""

    _exact_keys(
        document,
        "document",
        {"schema", "schema_version", "retrieved_date", "purpose", "release_ready_policy", "records"},
    )
    if document["schema"] != SCHEMA or document["schema_version"] != 1:
        raise EvidenceError("document schema is unsupported")
    document_date = _date(document["retrieved_date"], "document.retrieved_date")
    _string(document["purpose"], "document.purpose")
    policy = _object(document["release_ready_policy"], "document.release_ready_policy")
    policy_keys = {
        "requires_exact_artifact",
        "requires_verified_hash_and_size",
        "requires_immutable_source_revision",
        "requires_included_notice_evidence",
        "requires_resolved_redistribution_evidence",
        "requires_audited_binary",
        "unknown_or_dynamic_evidence_blocks",
    }
    _exact_keys(policy, "document.release_ready_policy", policy_keys)
    for key in policy_keys:
        if _bool(policy[key], f"document.release_ready_policy.{key}") is not True:
            raise EvidenceError(f"document.release_ready_policy.{key} must be true")
    records = _list(document["records"], "document.records")
    if not records:
        raise EvidenceError("document.records cannot be empty")
    validated = [_validate_record(item, f"document.records[{index}]", document_date) for index, item in enumerate(records)]
    ids = [str(record["id"]) for record in validated]
    if len(ids) != len(set(ids)):
        raise EvidenceError("document.records must contain unique ids")
    return dict(document)


def _record_blockers(record: Mapping[str, object]) -> list[str]:
    """Return deterministic release blockers for one validated record."""

    blockers = {str(item) for item in record["blockers"]}  # type: ignore[index]
    artifact = record["artifact"]  # type: ignore[index]
    assert isinstance(artifact, dict)
    source_offer = record["source_offer"]  # type: ignore[index]
    assert isinstance(source_offer, dict)
    notices = record["required_notices"]  # type: ignore[index]
    assert isinstance(notices, dict)
    buildconf = record["buildconf"]  # type: ignore[index]
    assert isinstance(buildconf, dict)
    redistribution = record["redistribution_evidence"]  # type: ignore[index]
    assert isinstance(redistribution, dict)

    if not bool(record["source_revision_immutable"]) or str(record["source_revision"]).lower().startswith("unknown"):
        blockers.add("source-revision-unpinned")
    if str(record["audit_status"]) != "audited":
        blockers.add("audit-incomplete")
    if str(record["redistribution_classification"]) == "forbidden":
        blockers.add("redistribution-forbidden")
    if str(record["redistribution_classification"]) == "unknown":
        blockers.add("redistribution-classification-unknown")
    if str(redistribution["status"]) != "verified":
        blockers.add("redistribution-evidence-unresolved")

    if not bool(artifact["present"]):
        blockers.add("artifact-missing")
    if not bool(artifact["exact_version"]):
        blockers.add("exact-artifact-version-missing")
    if artifact["sha256"] is None:
        blockers.add("artifact-hash-missing")
    if not bool(artifact["hash_verified"]):
        blockers.add("artifact-hash-unverified")
    if artifact["size_bytes"] is None:
        blockers.add("artifact-size-missing")
    if not bool(artifact["size_verified"]):
        blockers.add("artifact-size-unverified")
    if not bool(artifact["exact_binary_audited"]):
        blockers.add("exact-binary-audit-missing")

    if str(notices["status"]) != "included":
        blockers.add("notice-evidence-missing")
    if bool(source_offer["required"]) and str(source_offer["status"]) != "available":
        blockers.add("source-offer-missing")
    if bool(buildconf["required"]) and (str(buildconf["status"]) != "captured" or not buildconf["value"]):
        blockers.add("buildconf-missing")
    return sorted(blockers)


def check_document(document: Mapping[str, object]) -> dict[str, object]:
    """Return a stable report; an empty blocker list is the only pass state."""

    validated = validate_document(document)
    record_status: list[dict[str, object]] = []
    all_blockers: list[dict[str, str]] = []
    records = validated["records"]
    assert isinstance(records, list)
    ordered_records = sorted(records, key=lambda item: str(item["id"]))
    for record in ordered_records:
        assert isinstance(record, dict)
        blockers = _record_blockers(record)
        record_status.append({"id": record["id"], "status": "blocked" if blockers else "pass", "blockers": blockers})
        all_blockers.extend({"id": str(record["id"]), "code": code} for code in blockers)
    all_blockers.sort(key=lambda item: (item["code"], item["id"]))
    return {
        "schema": REPORT_SCHEMA,
        "schema_version": 1,
        "retrieved_date": validated["retrieved_date"],
        "record_count": len(ordered_records),
        "outcome": "pass" if not all_blockers else "blocked",
        "blocker_count": len(all_blockers),
        "blockers": all_blockers,
        "records": record_status,
    }


def render_report(report: Mapping[str, object]) -> str:
    return json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "evidence",
        nargs="?",
        type=Path,
        default=Path(__file__).with_name("runtime-evidence.json"),
        help="runtime evidence JSON (default: runtime-evidence.json beside this checker)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        document = load_document(args.evidence)
        report = check_document(document)
    except EvidenceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(render_report(report))
    return 0 if report["outcome"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
