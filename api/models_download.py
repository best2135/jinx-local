"""In-app model install/download — lets the Settings UI fetch image/video
checkpoints and pull Ollama chat models without a terminal.

Job-based, same pattern as video_models.py: a download can take minutes, so
this starts a background thread and the frontend polls for progress rather
than holding one long HTTP request open. Nothing here talks to the network
except the checkpoint's own host (Hugging Face) and the local Ollama server
— still fully local aside from fetching the weights themselves once, same
"no cloud fallback, no cloud APIs used at runtime" posture as the rest of
the app.
"""
import hashlib
import json
import threading
import time
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

import requests

from api import db, image_models, job_runner, job_states, model_assets, settings_store, video_models
from api.chat_capabilities import infer_chat_capabilities
from api.config import COMFYUI_MODELS_DIR, LOCAL_LLM_URL
from api.providers.ollama import OllamaProvider

_CHUNK_SIZE = 8 * 1024 * 1024

_ollama = OllamaProvider()
_CHAT_PULL_START_LOCK = threading.Lock()

# Maps a registry entry's `type` to which of its own fields point at a model
# file, and which ComfyUI models/ subfolder that file lives in. This is how
# "installed" is determined — by checking the profile's own filenames on
# disk, not by trusting a separate installed flag — so a checkpoint dropped
# in by hand (e.g. Juggernaut XL, CivitAI-gated, no auto-download) is picked
# up correctly too.
_FIELD_SUBFOLDERS = {
    "sdxl": [("ckpt_name", "checkpoints")],
    "flux": [
        ("unet_name", "diffusion_models"),
        ("clip_name1", "text_encoders"),
        ("clip_name2", "text_encoders"),
        ("vae_name", "vae"),
    ],
    "wan22_t2v": [
        ("high_noise_unet", "diffusion_models"),
        ("low_noise_unet", "diffusion_models"),
        ("clip_name", "text_encoders"),
        ("vae_name", "vae"),
        # Optional Lightning-LoRA fields — see the same note on wan22_i2v below.
        ("high_noise_lora", "loras"),
        ("low_noise_lora", "loras"),
    ],
    "wan22_i2v": [
        ("high_noise_unet", "diffusion_models"),
        ("low_noise_unet", "diffusion_models"),
        ("clip_name", "text_encoders"),
        ("vae_name", "vae"),
        # Optional Lightning-LoRA fields — absent on the base wan22_i2v entry
        # (filtered out by _required_paths' `if profile.get(field)`), present
        # on wan22_i2v_lightning, which reuses this same type.
        ("high_noise_lora", "loras"),
        ("low_noise_lora", "loras"),
    ],
    "wan22_ti2v_5b": [
        ("unet_name", "diffusion_models"),
        ("clip_name", "text_encoders"),
        ("vae_name", "vae"),
    ],
}

class OllamaUnavailableError(RuntimeError):
    """The local Ollama model registry could not be queried."""


class OllamaModelVerificationError(RuntimeError):
    """Ollama responded, but did not provide a safe model identity."""


class OllamaModelNotFoundError(OllamaModelVerificationError):
    """Ollama does not currently list the requested model tag."""


def _registry_for(kind: str) -> dict:
    if kind == "image":
        return image_models.MODEL_CHOICES
    if kind == "video":
        return video_models.MODEL_CHOICES
    raise ValueError(f"unknown model kind: {kind}")


def _required_paths(profile: dict) -> list[Path]:
    fields = _FIELD_SUBFOLDERS.get(profile.get("type"), [])
    return [Path(COMFYUI_MODELS_DIR) / subfolder / profile[field] for field, subfolder in fields if profile.get(field)]


def _relative_file_spec(file_spec: object) -> PurePosixPath:
    if not isinstance(file_spec, Mapping):
        raise RuntimeError("model registry file metadata is invalid")
    subfolder = file_spec.get("subfolder") or ""
    filename = file_spec.get("filename")
    if not isinstance(subfolder, str) or not isinstance(filename, str) or not filename.strip():
        raise RuntimeError("model registry file metadata is invalid")
    raw = f"{subfolder.rstrip('/\\')}/{filename}" if subfolder else filename
    relative = PurePosixPath(raw.replace("\\", "/"))
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise RuntimeError("model registry file path is unsafe")
    return relative


def _destination_for(file_spec: object) -> Path:
    relative = _relative_file_spec(file_spec)
    configured_root = Path(COMFYUI_MODELS_DIR).expanduser()
    try:
        if model_assets._symlink_component(configured_root):
            raise RuntimeError("model storage path contains a symlink")
    except model_assets.ModelAssetError as exc:
        raise RuntimeError("could not inspect model storage path") from exc
    root = configured_root.resolve(strict=False)
    raw_candidate = root / Path(*relative.parts)
    try:
        if model_assets._symlink_component(raw_candidate):
            raise RuntimeError("model registry file path contains a symlink")
    except model_assets.ModelAssetError as exc:
        raise RuntimeError("could not inspect model registry file path") from exc
    candidate = raw_candidate.resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise RuntimeError("model registry file path escapes model storage") from exc
    return candidate


def is_installed(kind: str, key: str) -> bool:
    profile = _registry_for(kind).get(key)
    if profile is None:
        return False
    paths = _required_paths(profile)
    return bool(paths) and all(p.exists() for p in paths)


def _ollama_tag_entries() -> list[dict]:
    try:
        res = requests.get(f"{LOCAL_LLM_URL.rstrip('/')}/api/tags", timeout=5)
        res.raise_for_status()
        payload = res.json()
    except (requests.RequestException, ValueError) as exc:
        raise OllamaUnavailableError("could not reach Ollama's model registry") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        raise OllamaUnavailableError("Ollama returned an invalid model registry response")
    return [entry for entry in payload["models"] if isinstance(entry, dict)]


def _canonical_chat_tag(entry: dict) -> str | None:
    # Current Ollama responses expose the canonical tag as `model`; `name` is
    # retained as a compatibility fallback for older server versions.
    for field in ("model", "name"):
        value = entry.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _chat_model_hint(entry: dict) -> str | None:
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    family = details.get("family")
    if not family and isinstance(details.get("families"), list) and details["families"]:
        family = details["families"][0]
    parts = [
        family,
        details.get("parameter_size"),
        details.get("quantization_level"),
        details.get("format"),
    ]
    useful = [
        str(part).strip()
        for part in parts
        if part is not None
        and str(part).strip()
        and str(part).strip().casefold() not in {"unknown", "n/a", "none"}
    ]
    return " · ".join(dict.fromkeys(useful)) or None


def _safe_ollama_details(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise OllamaModelVerificationError("Ollama did not return model details")
    details: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key or len(key) > 64:
            raise OllamaModelVerificationError("Ollama returned invalid model details")
        if isinstance(item, dict | list | tuple | set) or item is None:
            raise OllamaModelVerificationError("Ollama returned invalid model details")
        text = str(item)
        if len(text) > 256 or any(ord(char) < 0x20 for char in text):
            raise OllamaModelVerificationError("Ollama returned invalid model details")
        details[key] = text
    return {key: details[key] for key in sorted(details)}


def get_chat_model_metadata(tag: str) -> dict[str, object]:
    """Verify one installed Ollama model through its supported local APIs.

    ``/api/tags`` is the only supported source of the model content digest and
    byte size. ``/api/show`` is required as a second provider check and gives
    us bounded model details/capabilities. Jinx never hashes Ollama's private
    shared blob store and never treats it as a regular file manifest.
    """

    candidate = str(tag or "").strip()
    if not candidate or len(candidate) > 512 or any(ord(char) < 0x20 for char in candidate):
        raise OllamaModelVerificationError("Ollama model tag is invalid")
    try:
        entries = _ollama.tags()
    except Exception as exc:
        if isinstance(exc, OllamaModelVerificationError):
            raise
        raise OllamaUnavailableError("could not reach Ollama's model registry") from exc
    matched: dict | None = None
    canonical: str | None = None
    for entry in entries:
        name = _canonical_chat_tag(entry)
        aliases = {name}
        alias = entry.get("name")
        if isinstance(alias, str) and alias.strip():
            aliases.add(alias.strip())
        if name and candidate in aliases:
            matched = entry
            canonical = name
            break
    if matched is None or canonical is None:
        raise OllamaModelNotFoundError(f"Ollama model {candidate!r} is not installed")
    digest = matched.get("digest")
    if not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdefABCDEF" for char in digest):
        raise OllamaModelVerificationError("Ollama did not report an exact model digest from /api/tags")
    size = matched.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise OllamaModelVerificationError("Ollama did not report an exact model size from /api/tags")
    shown = _ollama.show(canonical)
    details = _safe_ollama_details(shown.get("details"))
    capabilities = shown.get("capabilities")
    if not isinstance(capabilities, list) or any(
        not isinstance(item, str) or not item.strip() or len(item) > 64 or any(ord(char) < 0x20 for char in item)
        for item in capabilities
    ):
        raise OllamaModelVerificationError("Ollama did not return valid model capabilities from /api/show")
    normalized_capabilities = sorted(set(item.strip() for item in capabilities))
    modified_at = matched.get("modified_at")
    if modified_at is not None and (
        not isinstance(modified_at, str)
        or len(modified_at) > 128
        or any(ord(char) < 0x20 for char in modified_at)
    ):
        raise OllamaModelVerificationError("Ollama returned invalid model modification metadata")
    fingerprint_material = {
        "model": canonical,
        "details": details,
        "capabilities": normalized_capabilities,
        "modified_at": modified_at,
    }
    metadata_sha256 = hashlib.sha256(
        json.dumps(fingerprint_material, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "provider": "ollama",
        "model": canonical,
        "digest": digest.casefold(),
        "size_bytes": size,
        "modified_at": modified_at,
        "details": details,
        "capabilities": normalized_capabilities,
        "metadata_sha256": metadata_sha256,
    }


def delete_chat_model(tag: str, *, expected_digest: str | None = None) -> None:
    """Delete one model only through Ollama, after identity verification."""

    metadata = get_chat_model_metadata(tag)
    actual_digest = str(metadata["digest"])
    if expected_digest is not None and actual_digest != expected_digest.casefold():
        raise OllamaModelVerificationError("Ollama model digest changed; refusing to delete a different model")
    _ollama.delete(str(metadata["model"]))
    try:
        get_chat_model_metadata(str(metadata["model"]))
    except OllamaModelNotFoundError:
        return
    raise OllamaModelVerificationError("Ollama still reports the model after deletion")


def active_chat_download_job(key: str, user_id: str = "local") -> dict | None:
    """Return an existing queued/running pull for this logical model tag."""

    candidate = str(key or "").strip()
    owner = str(user_id or "").strip() or "local"
    for job in db.list_jobs(
        owner,
        kinds={"model_download", "model_catalog_download"},
        statuses=job_states.ACTIVE_STATUSES,
    ):
        if job.get("model") in {f"chat:{candidate}", f"catalog:{candidate}"}:
            return job
    return None


def list_chat_models() -> list[dict]:
    models_by_tag: dict[str, dict] = {}
    for entry in _ollama_tag_entries():
        tag = _canonical_chat_tag(entry)
        if tag is None:
            continue
        size = entry.get("size")
        size_gb = (
            round(size / 1_000_000_000, 2)
            if isinstance(size, int | float) and not isinstance(size, bool)
            else None
        )
        advisory_capabilities = infer_chat_capabilities(tag)
        runtime_capabilities = entry.get("capabilities")
        if isinstance(runtime_capabilities, list) and "tools" in runtime_capabilities:
            advisory_capabilities = [*advisory_capabilities, "tools"]
        models_by_tag[tag] = {
            "key": tag,
            "label": tag,
            "hint": _chat_model_hint(entry),
            "installed": True,
            "size_gb": size_gb,
            "license": None,
            "license_note": None,
            "source_url": None,
            "downloadable": False,
            # Ollama only guarantees chat support. The additional advisory
            # labels are inferred from the tag so workflow routing can prefer
            # coding, education, or open-roleplay models without changing the
            # explicit model picker contract.
            "capabilities": advisory_capabilities,
        }
    return sorted(models_by_tag.values(), key=lambda model: model["key"].casefold())


def resolve_installed_chat_model(tag: str) -> str | None:
    candidate = tag.strip()
    if not candidate:
        return None
    for entry in _ollama_tag_entries():
        canonical = _canonical_chat_tag(entry)
        name = entry.get("name")
        aliases = {canonical}
        if isinstance(name, str) and name.strip():
            aliases.add(name.strip())
        if candidate in aliases:
            return canonical
    return None


def is_chat_model_installed(tag: str) -> bool:
    return resolve_installed_chat_model(tag) is not None


def chat_model_supports(tag: str, capability: str) -> bool:
    """Return Ollama's advertised runtime capability for an installed model.

    This intentionally reads ``/api/tags`` instead of inferring support from
    the model name. Community GGUF builds can share a family/tag pattern while
    exposing very different capabilities (for example, completion-only versus
    native tool calling).
    """
    candidate = tag.strip()
    requested = capability.strip()
    if not candidate or not requested:
        return False
    for entry in _ollama_tag_entries():
        canonical = _canonical_chat_tag(entry)
        name = entry.get("name")
        aliases = {canonical}
        if isinstance(name, str) and name.strip():
            aliases.add(name.strip())
        if candidate not in aliases:
            continue
        capabilities = entry.get("capabilities")
        return isinstance(capabilities, list) and requested in capabilities
    return False


def list_models(kind: str) -> list[dict]:
    out = []
    for key, profile in _registry_for(kind).items():
        install = profile.get("install") or {}
        out.append(
            {
                "key": key,
                "label": profile["label"],
                "hint": profile.get("hint"),
                "type": profile.get("type"),
                "lora_family": profile.get("lora_family"),
                "installed": is_installed(kind, key),
                "size_gb": install.get("size_gb"),
                "license": install.get("license"),
                "license_note": install.get("license_note"),
                "source_url": install.get("source_url"),
                "downloadable": bool(install.get("files")),
                "capabilities": profile.get("capabilities") or [],
                "negative_prompt_supported": bool(profile.get("negative_prompt_supported", False)),
                "default_negative_prompt": profile.get("negative_prompt"),
            }
        )
    return out


def _set_job(job_id: str, **fields):
    db.update_job(job_id, **fields)


def _download_file(
    url: str,
    dest: Path,
    hf_token: str | None,
    on_progress,
    should_cancel=lambda: False,
    should_pause=lambda: False,
):
    try:
        if model_assets._symlink_component(dest):
            raise RuntimeError("model download destination path is unsafe")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if model_assets._symlink_component(dest):
            raise RuntimeError("model download destination path is unsafe")
    except model_assets.ModelAssetError as exc:
        raise RuntimeError("could not inspect model download destination") from exc
    if dest.exists():
        if dest.is_symlink():
            raise RuntimeError("model download destination path is unsafe")
        on_progress(1.0, dest.stat().st_size, dest.stat().st_size)
        return

    part = dest.with_name(dest.name + ".part")
    try:
        if model_assets._symlink_component(part):
            raise RuntimeError("model download temporary path is unsafe")
    except model_assets.ModelAssetError as exc:
        raise RuntimeError("could not inspect model download temporary path") from exc
    headers = {"Authorization": f"Bearer {hf_token}"} if hf_token else {}

    resume_from = part.stat().st_size if part.exists() else 0
    if resume_from:
        headers["Range"] = f"bytes={resume_from}-"

    with requests.get(url, headers=headers, stream=True, timeout=30) as res:
        if resume_from and res.status_code == 200:
            # server ignored Range (no byte-range support) — it's sending the
            # whole file again, so restart clean instead of appending garbage.
            resume_from = 0
        res.raise_for_status()
        content_length = int(res.headers.get("Content-Length") or 0) or None
        total = (resume_from + content_length) if content_length else None
        downloaded = resume_from
        with open(part, "wb" if resume_from == 0 else "ab") as f:
            for chunk in res.iter_content(chunk_size=_CHUNK_SIZE):
                if should_cancel():
                    raise job_states.JobCancelledError("cancelled by user")
                if should_pause():
                    raise job_states.JobPausedError("paused by user")
                if not chunk:
                    continue
                f.write(chunk)
                downloaded += len(chunk)
                on_progress(downloaded / total if total else 0.0, downloaded, total)
    if should_cancel():
        raise job_states.JobCancelledError("cancelled by user")
    if should_pause():
        raise job_states.JobPausedError("paused by user")
    part.replace(dest)


def _run_image_video_download(
    job_id: str,
    kind: str,
    key: str,
    user_id: str = "local",
) -> dict | None:
    profile = _registry_for(kind)[key]
    install = profile.get("install") or {}
    files = install.get("files") or []

    if not files:
        raise RuntimeError("this model has no automatic download — see api/models/README.md")

    hf_token = None
    if install.get("license") == "gated-hf":
        # Desktop credentials arrive only through the managed API process
        # environment; self-hosted mode continues to read its local setting.
        hf_token = settings_store.get_download_hf_token() or None
        if not hf_token:
            raise RuntimeError("add a Hugging Face token in Settings first, this model needs one")

    def should_cancel() -> bool:
        return db.job_cancel_requested(job_id)

    def should_pause() -> bool:
        return db.job_pause_requested(job_id)

    total_files = len(files)
    declared_sizes = [file_spec.get("size_bytes") for file_spec in files]
    declared_total = sum(value for value in declared_sizes if isinstance(value, int) and value >= 0)
    exact_total = declared_total if all(isinstance(value, int) and value >= 0 for value in declared_sizes) else None
    if exact_total is not None:
        _set_job(job_id, bytes_total=exact_total)
    started_at = time.monotonic()
    bytes_before = 0
    for i, file_spec in enumerate(files):
        if should_cancel():
            raise job_states.JobCancelledError("cancelled by user")
        if should_pause():
            raise job_states.JobPausedError("paused by user")
        dest = _destination_for(file_spec)

        def on_progress(frac, downloaded, current_total, i=i, bytes_before=bytes_before):
            bytes_done = bytes_before + downloaded
            elapsed = max(time.monotonic() - started_at, 0.001)
            speed = bytes_done / elapsed
            eta = ((exact_total - bytes_done) / speed) if exact_total is not None and speed > 0 else None
            _set_job(
                job_id,
                progress=(i + frac) / total_files,
                bytes_done=bytes_done,
                bytes_total=exact_total if exact_total is not None else None,
                speed_bps=speed if bytes_done else None,
                eta_seconds=max(0.0, eta) if eta is not None else None,
            )

        if dest.exists():
            # Already on disk — e.g. a text encoder/VAE shared with another
            # registry entry that's already installed. Don't re-fetch it.
            on_progress(1.0, dest.stat().st_size, dest.stat().st_size)
            bytes_before += dest.stat().st_size
            continue

        _download_file(file_spec["url"], dest, hf_token, on_progress, should_cancel, should_pause)
        if dest.exists():
            bytes_before += dest.stat().st_size
    try:
        manifest = []
        for file_spec in files:
            record = {
                "relative_path": _relative_file_spec(file_spec).as_posix(),
            }
            for field in ("sha256", "size_bytes"):
                if field in file_spec:
                    record[field] = file_spec[field]
            manifest.append(record)
        model_assets.reconcile_managed_asset(
            kind,
            key,
            manifest,
            user_id=str(user_id or "").strip() or "local",
            root_path=str(COMFYUI_MODELS_DIR),
            label=profile.get("label"),
            version=profile.get("version") or install.get("version"),
            source_url=install.get("source_url"),
            source_revision=profile.get("source_revision") or install.get("source_revision"),
            license_identifier=install.get("license"),
            license_url=install.get("license_url"),
            attribution=profile.get("attribution") or install.get("attribution") or install.get("license_note"),
            capabilities=profile.get("capabilities"),
            hardware={
                hardware_key: profile[hardware_key]
                for hardware_key in ("min_vram_gb", "recommended_vram_gb", "gpu_vendor", "architectures")
                if hardware_key in profile
            },
            metadata_status="supported",
            lora_family=profile.get("lora_family"),
            base_model_key=profile.get("base_model_key"),
        )
    except model_assets.ModelAssetError as exc:
        raise RuntimeError(f"download completed but could not be recorded: {exc}") from exc
    return {"progress": 1.0}


def _run_chat_pull(
    job_id: str,
    tag: str,
    *,
    asset_metadata: Mapping[str, object] | None = None,
    provider_identity: Mapping[str, object] | None = None,
) -> dict | None:
    started_at = time.monotonic()
    for data in _ollama.pull(tag):
        if db.job_cancel_requested(job_id):
            raise job_states.JobCancelledError("cancelled by user")
        if db.job_pause_requested(job_id):
            raise job_states.JobPausedError("paused by user")
        completed, total = data.get("completed"), data.get("total")
        progress = completed / total if completed and total else None
        speed = None
        eta = None
        if isinstance(completed, int | float) and not isinstance(completed, bool):
            elapsed = max(time.monotonic() - started_at, 0.001)
            speed = completed / elapsed if completed else None
            if isinstance(total, int | float) and not isinstance(total, bool) and speed:
                eta = max(0.0, (total - completed) / speed)
        _set_job(
            job_id,
            status_text=data.get("status"),
            progress=progress,
            bytes_done=completed if isinstance(completed, int | float) and not isinstance(completed, bool) else 0,
            bytes_total=total if isinstance(total, int | float) and not isinstance(total, bool) else None,
            speed_bps=speed,
            eta_seconds=eta,
        )
    # A pull stream ending successfully is not enough evidence to register a
    # model. Ollama's provider APIs must expose an exact digest and metadata
    # before the durable asset is marked ready.
    metadata = get_chat_model_metadata(tag)
    if provider_identity is not None:
        if provider_identity.get("provider") != "ollama" or provider_identity.get("model") != metadata["model"]:
            raise OllamaModelVerificationError("Ollama provider identity does not match the catalog entry")
        if (
            provider_identity.get("manifest_sha256") != metadata["digest"]
            or provider_identity.get("size_bytes") != metadata["size_bytes"]
        ):
            raise OllamaModelVerificationError("Ollama manifest identity does not match the catalog provider digest")
        layers = provider_identity.get("layers")
        if not isinstance(layers, list) or not layers:
            raise OllamaModelVerificationError("Ollama catalog provider layers are missing")
    if asset_metadata is None:
        asset_metadata = {
            "key": tag,
            "label": tag,
            "metadata_status": "missing",
        }
    try:
        reconciled = model_assets.reconcile_ollama_asset(
            asset_metadata.get("key") or tag,
            metadata,
            user_id=str(asset_metadata.get("user_id") or "local"),
            label=asset_metadata.get("label") or tag,
            version=asset_metadata.get("version"),
            source_url=asset_metadata.get("source_url"),
            source_revision=asset_metadata.get("source_revision"),
            license_identifier=asset_metadata.get("license_identifier"),
            license_url=asset_metadata.get("license_url"),
            attribution=asset_metadata.get("attribution"),
            capabilities=asset_metadata.get("capabilities"),
            hardware=asset_metadata.get("hardware"),
            metadata_status=asset_metadata.get("metadata_status") or "missing",
        )
    except model_assets.ModelAssetError as exc:
        raise RuntimeError(f"Ollama pull completed but could not be recorded: {exc}") from exc
    _set_job(
        job_id,
        status_text=f"Verified {reconciled['label']} through Ollama",
        progress=1.0,
        bytes_done=int(metadata["size_bytes"]),
        bytes_total=int(metadata["size_bytes"]),
        speed_bps=None,
        eta_seconds=None,
    )
    return {
        "progress": 1.0,
        "bytes_done": int(metadata["size_bytes"]),
        "bytes_total": int(metadata["size_bytes"]),
        "status_text": f"Verified {reconciled['label']} through Ollama",
    }


def run_catalog_chat_pull(job_id: str, entry: Mapping[str, object], user_id: str = "local") -> dict | None:
    """Pull a signed-catalog Ollama entry and persist its verified identity."""

    source = entry.get("source") if isinstance(entry.get("source"), Mapping) else {}
    license_info = entry.get("license") if isinstance(entry.get("license"), Mapping) else {}
    provider_identity = entry.get("provider_identity")
    if not isinstance(provider_identity, Mapping):
        raise OllamaModelVerificationError("catalog entry has no exact Ollama provider identity")
    return _run_chat_pull(
        job_id,
        str(entry.get("key") or ""),
        asset_metadata={
            "key": entry.get("key"),
            "user_id": user_id,
            "label": entry.get("label"),
            "version": entry.get("version"),
            "source_url": source.get("url"),
            "source_revision": source.get("revision"),
            "license_identifier": license_info.get("identifier"),
            "license_url": license_info.get("url"),
            "attribution": entry.get("attribution"),
            "capabilities": entry.get("capabilities"),
            "hardware": entry.get("hardware"),
            "metadata_status": "supported",
        },
        provider_identity=provider_identity,
    )


def _download_metadata(kind: str, key: str) -> dict[str, object]:
    if kind == "chat":
        return {
            "display_name": key,
            "source_label": "Ollama model registry",
            "license_label": None,
            "bytes_total": None,
        }
    profile = _registry_for(kind)[key]
    install = profile.get("install") or {}
    files = install.get("files") or []
    sizes = [file_spec.get("size_bytes") for file_spec in files if isinstance(file_spec, dict)]
    total = sum(size for size in sizes if isinstance(size, int) and size >= 0)
    return {
        "display_name": profile.get("label") or key,
        "source_label": install.get("source_url") or "Model registry",
        "license_label": install.get("license_note") or install.get("license"),
        "bytes_total": total if files and len(sizes) == len(files) and all(isinstance(size, int) and size >= 0 for size in sizes) else None,
    }


def start_download_job(kind: str, key: str, user_id: str = "local") -> str:
    if kind == "chat":
        with _CHAT_PULL_START_LOCK:
            existing = active_chat_download_job(key, user_id)
            if existing is not None:
                return str(existing["id"])
    metadata = _download_metadata(kind, key)
    owner = str(user_id or "").strip() or "local"
    job_id = db.create_job(
        owner,
        "model_download",
        f"{kind}:{key}",
        resumable=True,
        **metadata,
    )

    def work():
        if kind == "chat":
            return _run_chat_pull(job_id, key)
        return _run_image_video_download(job_id, kind, key, owner)

    job_runner.run_job(job_id, work, label=f"download job ({kind}:{key})")
    return job_id


def resume_download_job(job: dict):
    """Submit an existing model-download row after pause/restart/retry."""
    raw_model = str(job.get("model") or "")
    kind, separator, key = raw_model.partition(":")
    if not separator or kind not in {"chat", "image", "video"} or not key:
        return None
    owner = str(job.get("user_id") or "").strip() or "local"

    def work():
        if kind == "chat":
            return _run_chat_pull(str(job["id"]), key)
        return _run_image_video_download(str(job["id"]), kind, key, owner)

    return job_runner.run_job(str(job["id"]), work, label=f"download job ({kind}:{key})")


def get_job_status(job_id: str, user_id: str | None = None) -> dict | None:
    return db.get_job(job_id, user_id)
