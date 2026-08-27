"""Model-independent image LoRA catalog, stack resolution, and graph wiring.

The browser and phone exchange only stable LoRA ids plus strengths. ComfyUI
filenames stay behind this module. A stack is resolved once before a job is
started, then the immutable result is used for prompt triggers, graph wiring,
and generation provenance.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from api import db
from api.config import COMFYUI_MODELS_DIR
from api.model_registry import load_registry

MAX_STACK_SIZE = 4
SUPPORTED_FAMILIES = frozenset({"sdxl", "illustrious", "flux"})
SUPPORTED_REGIONS = frozenset({"global", "left", "right", "top", "bottom"})
_DISCOVERABLE_SUFFIXES = frozenset({".safetensors", ".pt"})
_MIN_STRENGTH = -2.0
_MAX_STRENGTH = 2.0

REGION_BOUNDS = {
    "global": {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
    "left": {"x": 0.0, "y": 0.0, "width": 0.5, "height": 1.0},
    "right": {"x": 0.5, "y": 0.0, "width": 0.5, "height": 1.0},
    "top": {"x": 0.0, "y": 0.0, "width": 1.0, "height": 0.5},
    "bottom": {"x": 0.0, "y": 0.5, "width": 1.0, "height": 0.5},
}

REGIONAL_COMFY_NODES = frozenset(
    {
        "CreateHookLoraModelOnly",
        "SolidMask",
        "MaskComposite",
        "PairConditioningSetPropertiesAndCombine",
    }
)


@dataclass(frozen=True)
class ResolvedLora:
    id: str
    label: str
    file_name: str
    family: str
    strength_model: float
    strength_clip: float
    trigger_words: tuple[str, ...]
    region: str = "global"

    def provenance(self) -> dict:
        bounds = REGION_BOUNDS[self.region]
        return {
            "id": self.id,
            "label": self.label,
            "family": self.family,
            "strength_model": self.strength_model,
            "strength_clip": self.strength_clip,
            "trigger_words": list(self.trigger_words),
            "region": self.region,
            "application": (
                "global_loader" if self.region == "global" else "masked_model_hook"
            ),
            "clip_applied": self.region == "global",
            "schedule": None,
            "mask": (
                None
                if self.region == "global"
                else {"kind": "rectangle", "bounds": dict(bounds), "feather": 0}
            ),
        }



def model_family(profile: Mapping[str, object]) -> str:
    return str(profile.get("lora_family") or profile.get("type") or "")


def _video_lora_names() -> set[str]:
    names: set[str] = set()
    for profile in load_registry("video", {}).values():
        for field in ("high_noise_lora", "low_noise_lora"):
            value = profile.get(field)
            if isinstance(value, str) and value:
                names.add(value.replace("\\", "/"))
    return names


def _logical_id(file_name: str) -> str:
    digest = hashlib.sha256(file_name.casefold().encode("utf-8")).hexdigest()[:16]
    return f"lora_{digest}"


def _default_label(file_name: str) -> str:
    stem = Path(file_name).stem
    return re.sub(r"[_-]+", " ", stem).strip()[:120] or "Unnamed LoRA"


def _inferred_family(file_name: str) -> str:
    lowered = file_name.casefold()
    if "flux" in lowered:
        return "flux"
    if "illustrious" in lowered:
        return "illustrious"
    return "unconfigured"


def _installed_files() -> dict[str, Path]:
    root = Path(COMFYUI_MODELS_DIR) / "loras"
    if not root.is_dir():
        return {}
    reserved = _video_lora_names()
    files: dict[str, Path] = {}
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in _DISCOVERABLE_SUFFIXES:
            continue
        relative = path.relative_to(root).as_posix()
        if relative in reserved:
            continue
        files[relative] = path
    return files


def _sync_catalog() -> dict[str, Path]:
    installed = _installed_files()
    db.sync_image_lora_files(
        [
            {
                "id": _logical_id(file_name),
                "file_name": file_name,
                "label": _default_label(file_name),
                "family": _inferred_family(file_name),
            }
            for file_name in installed
        ]
    )
    return installed


def list_loras(model_choices: Mapping[str, Mapping[str, object]]) -> list[dict]:
    installed = _sync_catalog()
    compatible_models_by_family: dict[str, list[str]] = {}
    for key, profile in model_choices.items():
        compatible_models_by_family.setdefault(model_family(profile), []).append(key)
    result: list[dict] = []
    for item in db.list_image_loras():
        is_installed = item["file_name"] in installed
        result.append(
            {
                "id": item["id"],
                "label": item["label"],
                "family": item["family"],
                "trigger_words": item["trigger_words"],
                "default_strength": item["default_strength"],
                "installed": is_installed,
                "compatible_model_keys": compatible_models_by_family.get(item["family"], []),
                "created_at": item["created_at"],
                "updated_at": item["updated_at"],
            }
        )
    return result


def update_lora(
    lora_id: str,
    *,
    label: object,
    family: object,
    trigger_words: object,
    default_strength: object,
    model_choices: Mapping[str, Mapping[str, object]],
) -> dict | None:
    _sync_catalog()
    clean_label = str(label or "").strip()[:120]
    clean_family = str(family or "").strip().casefold()
    if not clean_label:
        raise ValueError("LoRA name cannot be empty")
    if clean_family not in SUPPORTED_FAMILIES | {"unconfigured"}:
        raise ValueError("LoRA family must be SDXL, Illustrious, Flux, or unconfigured")
    if not isinstance(trigger_words, list):
        raise ValueError("trigger words must be a list")
    clean_triggers: list[str] = []
    seen: set[str] = set()
    for value in trigger_words[:12]:
        trigger = str(value or "").strip()[:100]
        if trigger and trigger.casefold() not in seen:
            seen.add(trigger.casefold())
            clean_triggers.append(trigger)
    try:
        clean_strength = float(default_strength)
    except (TypeError, ValueError) as exc:
        raise ValueError("default strength must be a number") from exc
    if not _MIN_STRENGTH <= clean_strength <= _MAX_STRENGTH:
        raise ValueError("default strength must be between -2 and 2")
    updated = db.update_image_lora(
        lora_id,
        {
            "label": clean_label,
            "family": clean_family,
            "trigger_words_json": json.dumps(clean_triggers, separators=(",", ":")),
            "default_strength": clean_strength,
        },
    )
    if updated is None:
        return None
    return next((item for item in list_loras(model_choices) if item["id"] == lora_id), None)


def _selection_values(selection: object) -> tuple[str, float | None, str]:
    if hasattr(selection, "model_dump"):
        selection = selection.model_dump()
    if not isinstance(selection, Mapping):
        raise ValueError("each LoRA selection must be an object")
    lora_id = str(selection.get("id") or "").strip()
    raw_strength = selection.get("strength")
    raw_region = str(selection.get("region") or "global").strip().casefold()
    if raw_region not in SUPPORTED_REGIONS:
        raise ValueError(f"unknown LoRA region: {raw_region}")
    if raw_strength is None:
        return lora_id, None, raw_region
    try:
        return lora_id, float(raw_strength), raw_region
    except (TypeError, ValueError) as exc:
        raise ValueError("LoRA strength must be a number") from exc


def resolve_stack(
    model_key: str,
    selections: Iterable[object],
    model_choices: Mapping[str, Mapping[str, object]],
) -> tuple[ResolvedLora, ...]:
    profile = model_choices.get(model_key)
    if profile is None:
        raise ValueError("unknown image model")
    requested = list(selections)
    if len(requested) > MAX_STACK_SIZE:
        raise ValueError(f"choose at most {MAX_STACK_SIZE} LoRAs")
    installed = _sync_catalog()
    catalog = {item["id"]: item for item in db.list_image_loras()}
    family = model_family(profile)
    seen: set[str] = set()
    resolved: list[ResolvedLora] = []
    for selection in requested:
        lora_id, strength, region = _selection_values(selection)
        if not lora_id or lora_id in seen:
            raise ValueError("LoRA selections must use unique installed ids")
        seen.add(lora_id)
        item = catalog.get(lora_id)
        if item is None or item["file_name"] not in installed:
            raise ValueError("one selected LoRA is not installed")
        if item["family"] != family:
            raise ValueError(f"{item['label']} is for {item['family']}, not {family}")
        resolved_strength = float(item["default_strength"] if strength is None else strength)
        if not _MIN_STRENGTH <= resolved_strength <= _MAX_STRENGTH:
            raise ValueError("LoRA strength must be between -2 and 2")
        resolved.append(
            ResolvedLora(
                id=lora_id,
                label=item["label"],
                file_name=item["file_name"],
                family=family,
                strength_model=resolved_strength,
                strength_clip=resolved_strength,
                trigger_words=tuple(item["trigger_words"]),
                region=region,
            )
        )
    return tuple(resolved)


def normalize_character_defaults(
    defaults: object,
    model_choices: Mapping[str, Mapping[str, object]],
) -> dict[str, list[dict]]:
    if not isinstance(defaults, Mapping):
        raise ValueError("character LoRA defaults must be grouped by model family")
    normalized: dict[str, list[dict]] = {}
    representative_model = {
        family: next(
            (key for key, profile in model_choices.items() if model_family(profile) == family),
            None,
        )
        for family in SUPPORTED_FAMILIES
    }
    for raw_family, raw_stack in defaults.items():
        family = str(raw_family).strip().casefold()
        if family not in SUPPORTED_FAMILIES:
            raise ValueError("unknown character LoRA family")
        if not isinstance(raw_stack, list):
            raise ValueError("each character LoRA default must be a list")
        model_key = representative_model.get(family)
        if model_key is None and raw_stack:
            raise ValueError(f"no configured image model supports {family} LoRAs")
        if model_key is None:
            continue
        stack = resolve_stack(model_key, raw_stack, model_choices)
        normalized[family] = [
            {"id": item.id, "strength": item.strength_model, "region": item.region} for item in stack
        ]
    return normalized



def character_stack(
    character: Mapping[str, object] | None,
    model_key: str,
    model_choices: Mapping[str, Mapping[str, object]],
) -> tuple[ResolvedLora, ...]:
    if not character:
        return ()
    defaults = character.get("lora_defaults")
    if not isinstance(defaults, Mapping):
        return ()
    profile = model_choices.get(model_key)
    if profile is None:
        return ()
    stack = defaults.get(model_family(profile), [])
    return resolve_stack(model_key, stack if isinstance(stack, list) else [], model_choices)


def restore_trigger_words(prompt: str, stack: Iterable[ResolvedLora]) -> str:
    result = prompt.strip()
    lowered = result.casefold()
    missing: list[str] = []
    for item in stack:
        if item.region != "global":
            continue
        for trigger in item.trigger_words:
            if trigger.casefold() not in lowered and trigger.casefold() not in {
                value.casefold() for value in missing
            }:
                missing.append(trigger)
    return f"{result}, {', '.join(missing)}" if missing else result



def apply_global_stack_to_graph(
    graph: dict,
    model_ref: list,
    clip_ref: list,
    stack: Iterable[ResolvedLora],
    *,
    first_node_id: int = 20,
) -> tuple[list, list]:
    """Apply only whole-image LoRAs through standard ComfyUI loaders.

    Regional LoRAs must never enter this chain: doing so patches the shared
    model globally before masked conditioning is evaluated, which is the
    source of the whole-image bleed this module is designed to prevent.
    """
    global_stack = [item for item in stack if item.region == "global"]
    for offset, item in enumerate(global_stack):
        node_id = str(first_node_id + offset)
        graph[node_id] = {
            "class_type": "LoraLoader",
            "inputs": {
                "model": model_ref,
                "clip": clip_ref,
                "lora_name": item.file_name,
                "strength_model": item.strength_model,
                "strength_clip": item.strength_clip,
            },
        }
        model_ref, clip_ref = [node_id, 0], [node_id, 1]
    return model_ref, clip_ref


def required_comfy_nodes(stack: Iterable[ResolvedLora]) -> frozenset[str]:
    """Return optional ComfyUI nodes needed by this exact LoRA plan."""
    return REGIONAL_COMFY_NODES if any(item.region != "global" for item in stack) else frozenset()


def _regional_prompt(prompt: str, item: ResolvedLora) -> str:
    result = prompt.strip()
    lowered = result.casefold()
    missing = [trigger for trigger in item.trigger_words if trigger.casefold() not in lowered]
    return f"{result}, {', '.join(missing)}" if missing else result


def _pixel_bounds(region: str, width: int, height: int) -> tuple[int, int, int, int]:
    bounds = REGION_BOUNDS[region]
    x = round(width * bounds["x"])
    y = round(height * bounds["y"])
    region_width = width - x if bounds["x"] else round(width * bounds["width"])
    region_height = height - y if bounds["y"] else round(height * bounds["height"])
    return x, y, region_width, region_height


def apply_regional_conditioning_to_graph(
    graph: dict,
    clip_ref: list,
    prompt: str,
    negative_prompt: str | None,
    stack: Iterable[ResolvedLora],
    positive_ref: list,
    negative_ref: list,
    *,
    width: int,
    height: int,
    first_node_id: int = 30,
) -> tuple[list, list]:
    """Attach each regional LoRA to masked positive/negative conditioning.

    This follows ComfyUI's native model-hook workflow: each region is encoded
    through the one shared CLIP, then a model-only LoRA hook and concrete mask
    are attached to that conditioning pair. Avoiding private hooked CLIP
    clones is important on consumer GPUs because an SDXL text encoder can use
    several additional gigabytes for every regional branch.
    """
    regional_stack = [item for item in stack if item.region != "global"]
    next_id = first_node_id
    for item in regional_stack:
        hook_id = str(next_id)
        positive_id = str(next_id + 1)
        negative_id = str(next_id + 2)
        canvas_mask_id = str(next_id + 3)
        region_mask_id = str(next_id + 4)
        mask_id = str(next_id + 5)
        combine_id = str(next_id + 6)
        next_id += 7

        x, y, region_width, region_height = _pixel_bounds(item.region, width, height)
        graph[hook_id] = {
            "class_type": "CreateHookLoraModelOnly",
            "inputs": {
                "lora_name": item.file_name,
                "strength_model": item.strength_model,
            },
        }
        graph[positive_id] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": _regional_prompt(prompt, item), "clip": clip_ref},
        }
        if negative_prompt is None:
            graph[negative_id] = {
                "class_type": "ConditioningZeroOut",
                "inputs": {"conditioning": [positive_id, 0]},
            }
        else:
            graph[negative_id] = {
                "class_type": "CLIPTextEncode",
                "inputs": {"text": negative_prompt, "clip": clip_ref},
            }
        graph[canvas_mask_id] = {
            "class_type": "SolidMask",
            "inputs": {"value": 0.0, "width": width, "height": height},
        }
        graph[region_mask_id] = {
            "class_type": "SolidMask",
            "inputs": {"value": 1.0, "width": region_width, "height": region_height},
        }
        graph[mask_id] = {
            "class_type": "MaskComposite",
            "inputs": {
                "destination": [canvas_mask_id, 0],
                "source": [region_mask_id, 0],
                "x": x,
                "y": y,
                "operation": "add",
            },
        }
        graph[combine_id] = {
            "class_type": "PairConditioningSetPropertiesAndCombine",
            "inputs": {
                "positive": positive_ref,
                "negative": negative_ref,
                "positive_NEW": [positive_id, 0],
                "negative_NEW": [negative_id, 0],
                "mask": [mask_id, 0],
                "hooks": [hook_id, 0],
                "strength": 1.0,
                "set_cond_area": "mask bounds",
            },
        }
        positive_ref, negative_ref = [combine_id, 0], [combine_id, 1]

    return positive_ref, negative_ref


def plan_provenance(stack: Iterable[ResolvedLora]) -> dict:
    return {
        "version": 3,
        "policy": "exact",
        "stack": [item.provenance() for item in stack],
    }
