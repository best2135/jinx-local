#!/usr/bin/env python3
"""Capture a signed-input identity for one already-pulled Ollama model.

Ollama owns the model store, so this audit deliberately uses only the
provider's supported APIs and registry manifest.  It never walks Ollama's
private blob directory and never pulls model bytes.  A model must already be
present in ``/api/tags``; its reported digest and size must match the exact
official registry manifest, including every layer and the manifest config.

The resulting JSON is metadata evidence.  It is suitable for hydrating a
Jinx model-catalog template, but it is not itself a catalog envelope and does
not grant model rights.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

SCHEMA_NAME = "jinx.ollama-model-catalog-audit"
SCHEMA_VERSION = 1
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_REGISTRY_URL = "https://registry.ollama.ai"
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_MODEL_NAME_LENGTH = 128
MAX_DETAIL_FIELDS = 32
MAX_DETAIL_VALUE_LENGTH = 256
MAX_LIST_ITEMS = 64
MAX_SIZE_BYTES = (1 << 63) - 1
MODEL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,95}:[a-z0-9][a-z0-9._-]{0,31}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
SAFE_DETAIL_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class OllamaCatalogAuditError(ValueError):
    """Raised when local/provider identity evidence is incomplete or unsafe."""


def _duplicate_key_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise OllamaCatalogAuditError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_float(value: str) -> Any:
    raise OllamaCatalogAuditError(f"floating-point JSON values are not allowed: {value}")


def _reject_constant(value: str) -> Any:
    raise OllamaCatalogAuditError(f"non-finite JSON values are not allowed: {value}")


def _loads(raw: bytes, path: str, *, reject_floats: bool = False) -> Any:
    try:
        text = raw.decode("utf-8")
        return json.loads(
            text,
            object_pairs_hook=_duplicate_key_object,
            parse_float=_reject_float if reject_floats else float,
            parse_constant=_reject_constant,
        )
    except OllamaCatalogAuditError:
        raise
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise OllamaCatalogAuditError(f"{path} is not valid strict JSON: {exc}") from exc


def _canonical_value(value: Any, path: str = "value") -> None:
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return
    if isinstance(value, str):
        if not value.isascii():
            raise OllamaCatalogAuditError(f"{path} contains non-ASCII text")
        return
    if isinstance(value, float):
        raise OllamaCatalogAuditError(f"{path} contains a floating-point value")
    if isinstance(value, list):
        for index, item in enumerate(value):
            _canonical_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise OllamaCatalogAuditError(f"{path} contains an invalid object key")
            _canonical_value(item, f"{path}.{key}")
        return
    raise OllamaCatalogAuditError(f"{path} contains unsupported JSON type {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    """Return deterministic compact JSON bytes for audit evidence."""

    _canonical_value(value)
    try:
        return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True).encode(
            "ascii"
        )
    except (TypeError, ValueError) as exc:
        raise OllamaCatalogAuditError(f"cannot canonicalize audit evidence: {exc}") from exc


def _expect_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise OllamaCatalogAuditError(f"{path} must be an object")
    return value


def _expect_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise OllamaCatalogAuditError(f"{path} must be an array")
    if len(value) > MAX_LIST_ITEMS:
        raise OllamaCatalogAuditError(f"{path} contains too many items")
    return value


def _expect_string(
    value: Any,
    path: str,
    *,
    maximum: int = MAX_DETAIL_VALUE_LENGTH,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str) or (not value and not allow_empty) or not value.isascii() or len(value) > maximum:
        raise OllamaCatalogAuditError(f"{path} must be non-empty ASCII text of at most {maximum} characters")
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        raise OllamaCatalogAuditError(f"{path} contains control characters")
    return value


def _expect_positive_int(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > MAX_SIZE_BYTES:
        raise OllamaCatalogAuditError(f"{path} must be a positive integer no larger than {MAX_SIZE_BYTES}")
    return value


def _sha256_digest(value: Any, path: str) -> str:
    digest = _expect_string(value, path, maximum=71)
    match = DIGEST_RE.fullmatch(digest)
    if match is None:
        raise OllamaCatalogAuditError(f"{path} must be a sha256:<64 lowercase hex> digest")
    return match.group(1)


def _validate_ollama_url(value: str) -> str:
    value = _expect_string(value, "ollama_url", maximum=2048)
    try:
        parsed = urlparse(value)
        _ = parsed.port
    except ValueError as exc:
        raise OllamaCatalogAuditError(f"ollama_url is malformed: {exc}") from exc
    host = parsed.hostname
    if (
        parsed.scheme not in {"http", "https"}
        or not host
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise OllamaCatalogAuditError("ollama_url must be an HTTP(S) host URL without credentials or a path")
    return value.rstrip("/")


def _validate_registry_url(value: str) -> str:
    value = _expect_string(value, "registry_url", maximum=2048)
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError as exc:
        raise OllamaCatalogAuditError(f"registry_url is malformed: {exc}") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname is None
        or parsed.hostname.casefold() != "registry.ollama.ai"
        or port is not None
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise OllamaCatalogAuditError("registry_url must be the official https://registry.ollama.ai host")
    return value.rstrip("/")


def _read_response(response: Any, url: str) -> bytes:
    try:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, ValueError) as exc:
        raise OllamaCatalogAuditError(f"could not read response from {url}: {exc}") from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise OllamaCatalogAuditError(f"response from {url} exceeds the {MAX_RESPONSE_BYTES}-byte audit bound")
    return raw


def _fetch_bytes(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    timeout: float,
    opener: Callable[..., Any] = urlopen,
) -> bytes:
    request = Request(
        url,
        data=body,
        method=method,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json" if body is not None else "application/json",
        },
    )
    try:
        with opener(request, timeout=timeout) as response:
            return _read_response(response, url)
    except OllamaCatalogAuditError:
        raise
    except HTTPError as exc:
        raise OllamaCatalogAuditError(f"request to {url} failed with HTTP {exc.code}") from exc
    except (URLError, OSError, TimeoutError, ValueError) as exc:
        raise OllamaCatalogAuditError(f"request to {url} failed: {exc}") from exc


def _fetch_json(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    timeout: float,
    opener: Callable[..., Any] = urlopen,
    reject_floats: bool = False,
) -> Any:
    return _loads(
        _fetch_bytes(url, method=method, body=body, timeout=timeout, opener=opener),
        url,
        reject_floats=reject_floats,
    )


def _validate_model_name(value: str) -> str:
    model = _expect_string(value, "model", maximum=MAX_MODEL_NAME_LENGTH)
    if MODEL_NAME_RE.fullmatch(model) is None:
        raise OllamaCatalogAuditError("model must be a simple Ollama repository:tag name")
    return model


def _local_tag(tags: Any, model: str) -> dict[str, Any]:
    payload = _expect_object(tags, "Ollama /api/tags response")
    models = _expect_list(payload.get("models"), "Ollama /api/tags.models")
    matches: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for index, raw_model in enumerate(models):
        entry = _expect_object(raw_model, f"Ollama /api/tags.models[{index}]")
        name = _expect_string(entry.get("name"), f"Ollama /api/tags.models[{index}].name", maximum=MAX_MODEL_NAME_LENGTH)
        canonical = _expect_string(
            entry.get("model"), f"Ollama /api/tags.models[{index}].model", maximum=MAX_MODEL_NAME_LENGTH
        )
        if name != canonical:
            raise OllamaCatalogAuditError(f"Ollama /api/tags entry {name!r} has a mismatched model alias")
        if name in seen_names:
            raise OllamaCatalogAuditError(f"Ollama /api/tags contains duplicate model {name!r}")
        seen_names.add(name)
        if name == model:
            matches.append(entry)
    if not matches:
        raise OllamaCatalogAuditError(f"Ollama model {model!r} is not installed; pull it before auditing")
    if len(matches) != 1:
        raise OllamaCatalogAuditError(f"Ollama /api/tags returned more than one record for {model!r}")
    matched = matches[0]
    digest = _expect_string(matched.get("digest"), f"Ollama /api/tags[{model}].digest", maximum=64).casefold()
    if SHA256_RE.fullmatch(digest) is None:
        raise OllamaCatalogAuditError(f"Ollama /api/tags[{model}].digest is not an exact SHA-256 digest")
    size = _expect_positive_int(matched.get("size"), f"Ollama /api/tags[{model}].size")
    return {"model": model, "digest": digest, "size_bytes": size}


def _safe_show_details(value: Any) -> dict[str, Any]:
    details = _expect_object(value, "Ollama /api/show.details")
    if len(details) > MAX_DETAIL_FIELDS:
        raise OllamaCatalogAuditError("Ollama /api/show.details contains too many fields")
    normalized: dict[str, Any] = {}
    for key, item in details.items():
        if not isinstance(key, str) or SAFE_DETAIL_KEY_RE.fullmatch(key) is None:
            raise OllamaCatalogAuditError("Ollama /api/show.details contains an invalid field name")
        if key == "families":
            values = _expect_list(item, f"Ollama /api/show.details.{key}")
            families = [_expect_string(value, f"Ollama /api/show.details.{key}[]", maximum=64) for value in values]
            if families != sorted(set(families)):
                raise OllamaCatalogAuditError("Ollama /api/show.details.families must be sorted and unique")
            normalized[key] = families
            continue
        if isinstance(item, dict | list | tuple | set) or item is None:
            raise OllamaCatalogAuditError(f"Ollama /api/show.details.{key} has an unsupported value")
        if isinstance(item, bool):
            normalized[key] = item
        elif isinstance(item, int):
            if item < 0 or item > MAX_SIZE_BYTES:
                raise OllamaCatalogAuditError(f"Ollama /api/show.details.{key} has an invalid integer")
            normalized[key] = item
        else:
            normalized[key] = _expect_string(str(item), f"Ollama /api/show.details.{key}", allow_empty=True)
    if not normalized:
        raise OllamaCatalogAuditError("Ollama /api/show.details is empty")
    return {key: normalized[key] for key in sorted(normalized)}


def _show_metadata(shown: Any, model: str) -> dict[str, Any]:
    payload = _expect_object(shown, "Ollama /api/show response")
    capabilities = _expect_list(payload.get("capabilities"), "Ollama /api/show.capabilities")
    normalized_capabilities: list[str] = []
    for index, value in enumerate(capabilities):
        capability = _expect_string(value, f"Ollama /api/show.capabilities[{index}]", maximum=64).strip()
        if not capability:
            raise OllamaCatalogAuditError("Ollama /api/show.capabilities contains an empty value")
        normalized_capabilities.append(capability)
    if normalized_capabilities != sorted(set(normalized_capabilities)):
        normalized_capabilities = sorted(set(normalized_capabilities))
    if "completion" not in normalized_capabilities:
        raise OllamaCatalogAuditError(
            f"Ollama model {model!r} does not advertise the completion capability required by Jinx chat"
        )
    return {
        "capabilities": normalized_capabilities,
        "details": _safe_show_details(payload.get("details")),
    }


def _registry_manifest_url(registry_url: str, model: str) -> str:
    repository, tag = model.rsplit(":", 1)
    # Official unnamespaced models live under ``library``.  Namespaces are
    # retained in the URL, but path quoting prevents an input from creating a
    # second path segment or query component.
    repository_path = repository if "/" in repository else f"library/{repository}"
    return f"{registry_url}/v2/{quote(repository_path, safe="/-._~")}/manifests/{quote(tag, safe="._~-:")}"


def _manifest_layers(manifest: Any) -> tuple[dict[str, Any], dict[str, Any], int]:
    payload = _expect_object(manifest, "Ollama registry manifest")
    schema_version = payload.get("schemaVersion")
    if isinstance(schema_version, bool) or schema_version != 2:
        raise OllamaCatalogAuditError("Ollama registry manifest must use schemaVersion 2")
    config = _expect_object(payload.get("config"), "Ollama registry manifest.config")
    config_digest = _sha256_digest(config.get("digest"), "Ollama registry manifest.config.digest")
    config_size = _expect_positive_int(config.get("size"), "Ollama registry manifest.config.size")
    raw_layers = _expect_list(payload.get("layers"), "Ollama registry manifest.layers")
    if not raw_layers:
        raise OllamaCatalogAuditError("Ollama registry manifest.layers cannot be empty")
    layers: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_digests: set[str] = set()
    for index, raw_layer in enumerate(raw_layers):
        layer = _expect_object(raw_layer, f"Ollama registry manifest.layers[{index}]")
        media_type = _expect_string(
            layer.get("mediaType"), f"Ollama registry manifest.layers[{index}].mediaType", maximum=128
        )
        prefix = "application/vnd.ollama.image."
        if not media_type.startswith(prefix):
            raise OllamaCatalogAuditError(f"unsupported Ollama registry layer media type: {media_type}")
        layer_id = media_type[len(prefix) :]
        if SAFE_DETAIL_KEY_RE.fullmatch(layer_id) is None:
            raise OllamaCatalogAuditError(f"Ollama registry layer has an invalid identity: {layer_id!r}")
        digest = _sha256_digest(layer.get("digest"), f"Ollama registry manifest.layers[{index}].digest")
        if layer_id in seen_ids or digest in seen_digests:
            raise OllamaCatalogAuditError("Ollama registry manifest contains duplicate layer identity")
        seen_ids.add(layer_id)
        seen_digests.add(digest)
        layers.append(
            {
                "id": layer_id,
                "sha256": digest,
                "size_bytes": _expect_positive_int(layer.get("size"), f"Ollama registry manifest.layers[{index}].size"),
            }
        )
    layers.sort(key=lambda layer: layer["id"])
    total_size = config_size + sum(layer["size_bytes"] for layer in layers)
    if total_size > MAX_SIZE_BYTES:
        raise OllamaCatalogAuditError("Ollama registry manifest total size is too large")
    return (
        {"sha256": config_digest, "size_bytes": config_size},
        {"layers": layers},
        total_size,
    )


def audit_ollama_model(
    model: str,
    *,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    registry_url: str = DEFAULT_REGISTRY_URL,
    timeout: float = 30.0,
    opener: Callable[..., Any] = urlopen,
) -> dict[str, Any]:
    """Return exact local/provider identity evidence for an installed model.

    ``opener`` is injectable for deterministic unit tests.  Production calls
    use ``urllib`` directly and never accept a caller-supplied digest, size,
    or layer list.
    """

    model = _validate_model_name(model)
    if timeout <= 0 or timeout > 300:
        raise OllamaCatalogAuditError("timeout must be between 0 and 300 seconds")
    ollama_base = _validate_ollama_url(ollama_url)
    registry_base = _validate_registry_url(registry_url)
    tags = _fetch_json(f"{ollama_base}/api/tags", timeout=timeout, opener=opener)
    local = _local_tag(tags, model)
    show = _fetch_json(
        f"{ollama_base}/api/show",
        method="POST",
        body=canonical_json({"model": model, "verbose": False}),
        timeout=timeout,
        opener=opener,
    )
    shown = _show_metadata(show, model)

    manifest_url = _registry_manifest_url(registry_base, model)
    manifest_bytes = _fetch_bytes(manifest_url, timeout=timeout, opener=opener)
    registry_digest = hashlib.sha256(manifest_bytes).hexdigest()
    if registry_digest != local["digest"]:
        raise OllamaCatalogAuditError(
            "local Ollama /api/tags digest does not match the official registry manifest; refusing to hydrate catalog"
        )
    manifest = _loads(manifest_bytes, manifest_url, reject_floats=True)
    config, layer_data, registry_size = _manifest_layers(manifest)
    if registry_size != local["size_bytes"]:
        raise OllamaCatalogAuditError(
            "local Ollama /api/tags size does not match the registry config-plus-layer total; refusing to hydrate catalog"
        )
    provider_identity = {
        "provider": "ollama",
        "model": model,
        "manifest_sha256": local["digest"],
        "size_bytes": local["size_bytes"],
        "layers": layer_data["layers"],
    }
    audit = {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "model": model,
        "provider_identity": provider_identity,
        "local": {
            "api": {"tags": "/api/tags", "show": "/api/show"},
            "manifest_sha256": local["digest"],
            "size_bytes": local["size_bytes"],
            "capabilities": shown["capabilities"],
            "details": shown["details"],
        },
        "registry": {
            "manifest_url": manifest_url,
            "manifest_sha256": registry_digest,
            "config": config,
            "layers": layer_data["layers"],
            "size_bytes": registry_size,
        },
        "verification": {
            "local_manifest_matches_registry": True,
            "local_size_matches_config_and_layers": True,
            "chat_api_capability": "completion",
        },
    }
    canonical_json(audit)
    return audit


def _write_json_exclusive(path: str | Path, value: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(canonical_json(value).decode("ascii"))
            stream.write("\n")
    except FileExistsError as exc:
        raise OllamaCatalogAuditError(f"refusing to overwrite existing audit evidence: {destination}") from exc
    except OSError as exc:
        raise OllamaCatalogAuditError(f"cannot write audit evidence {destination}: {exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="already-pulled Ollama repository:tag, for example qwen3.5:9b")
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL)
    parser.add_argument("--registry-url", default=DEFAULT_REGISTRY_URL)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--output", type=Path, help="write canonical audit JSON to a new file")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        audit = audit_ollama_model(
            args.model,
            ollama_url=args.ollama_url,
            registry_url=args.registry_url,
            timeout=args.timeout,
        )
        if args.output is None:
            print(canonical_json(audit).decode("ascii"))
        else:
            _write_json_exclusive(args.output, audit)
            print(f"wrote Ollama catalog audit: {args.output}")
        return 0
    except OllamaCatalogAuditError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
