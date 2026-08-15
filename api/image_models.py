"""Image generation for jinx-web — local ComfyUI only, no cloud fallback.

Self-contained, LoRA-free pipeline with its own model roster (see
api/models/image.json / api/model_registry.py) — never imports a Discord
bot's image_gen.py or anything NSFW-unlock related.
"""
import random
import time
from pathlib import Path

import requests

from api.config import COMFYUI_CKPT, COMFYUI_TIMEOUT, COMFYUI_URL
from api.model_registry import load_registry

_NEGATIVE_PROMPT = "worst quality, low quality, blurry, deformed, extra limbs, watermark, text"
_MAX_PROMPT_LEN = 400
IMAGE_DIR = Path(__file__).resolve().parent / "data" / "images"

# Hot-swappable — see api/models/README.md.
MODEL_CHOICES = load_registry("image", {"COMFYUI_CKPT": COMFYUI_CKPT})
DEFAULT_MODEL = "juggernaut"


def _clamp_dim(value: int) -> int:
    """Round to a multiple of 8 (ComfyUI's latent requirement) within a sane range."""
    return max(512, min(2048, round(value / 8) * 8))


def _workflow(prompt: str, seed: int, model_key: str, width: int | None = None, height: int | None = None) -> dict:
    profile = MODEL_CHOICES[model_key]
    width = _clamp_dim(width) if width else profile.get("width", 1024)
    height = _clamp_dim(height) if height else profile.get("height", 1024)

    if profile["type"] == "flux":
        model_ref, clip_ref = ["1", 0], ["2", 0]
        graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": profile["unet_name"], "weight_dtype": "default"}},
            "2": {
                "class_type": "DualCLIPLoader",
                "inputs": {
                    "clip_name1": profile["clip_name1"], "clip_name2": profile["clip_name2"],
                    "type": "flux", "device": "default",
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": profile["vae_name"]}},
        }
        if profile.get("lora_name"):
            strength = profile.get("lora_strength", 1.0)
            graph["10"] = {
                "class_type": "LoraLoader",
                "inputs": {
                    "lora_name": profile["lora_name"],
                    "strength_model": strength, "strength_clip": strength,
                    "model": model_ref, "clip": clip_ref,
                },
            }
            model_ref, clip_ref = ["10", 0], ["10", 1]
        graph.update({
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": clip_ref}},
            "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
            "6": {
                "class_type": "EmptySD3LatentImage",
                "inputs": {"width": width, "height": height, "batch_size": 1},
            },
            "7": {
                "class_type": "KSampler",
                "inputs": {
                    "cfg": 1, "denoise": 1, "sampler_name": "euler", "scheduler": "simple",
                    "seed": seed, "steps": 20,
                    "model": model_ref, "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
                },
            },
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb_flux", "images": ["8", 0]}},
        })
        return graph

    clip_ref = ["4", 1]
    graph = {
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "cfg": profile.get("cfg", 4), "denoise": 1,
                "sampler_name": profile.get("sampler_name", "dpmpp_2m"),
                "scheduler": profile.get("scheduler", "karras"),
                "seed": seed, "steps": profile.get("steps", 30),
                "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0],
            },
        },
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": profile["ckpt_name"]}},
        "5": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
    }
    if profile.get("clip_skip"):
        graph["10"] = {
            "class_type": "CLIPSetLastLayer",
            "inputs": {"stop_at_clip_layer": -profile["clip_skip"], "clip": clip_ref},
        }
        clip_ref = ["10", 0]
    graph.update({
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": clip_ref}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": _NEGATIVE_PROMPT, "clip": clip_ref}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb", "images": ["8", 0]}},
    })
    return graph


def _comfy_generate(prompt: str, model_key: str, width: int | None = None, height: int | None = None) -> bytes:
    """Blocking. Queues a prompt on local ComfyUI and waits for the PNG."""
    seed = random.randint(0, 2**32 - 1)
    payload = {"prompt": _workflow(prompt, seed, model_key, width, height), "client_id": "jinxweb"}

    res = requests.post(f"{COMFYUI_URL}/prompt", json=payload, timeout=10)
    res.raise_for_status()
    prompt_id = res.json()["prompt_id"]

    deadline = time.monotonic() + COMFYUI_TIMEOUT
    history = None
    while time.monotonic() < deadline:
        res = requests.get(f"{COMFYUI_URL}/history/{prompt_id}", timeout=10)
        res.raise_for_status()
        data = res.json()
        if prompt_id in data:
            history = data[prompt_id]
            break
        time.sleep(1)

    if history is None:
        raise TimeoutError("ComfyUI did not finish rendering in time")

    image_info = history["outputs"]["9"]["images"][0]
    res = requests.get(
        f"{COMFYUI_URL}/view",
        params={"filename": image_info["filename"], "subfolder": image_info["subfolder"], "type": image_info["type"]},
        timeout=30,
    )
    res.raise_for_status()
    return res.content


def generate_image(
    prompt: str, model_key: str = DEFAULT_MODEL, width: int | None = None, height: int | None = None
) -> tuple[bytes, str]:
    """Returns (png_bytes, backend). Always local ComfyUI — no cloud fallback.

    width/height are optional per-request overrides (clamped to a multiple of
    8 in [512, 2048] by `_workflow`) — omit either to fall back to the
    model's own registry default, or 1024 if that isn't set either.
    """
    if model_key not in MODEL_CHOICES:
        model_key = DEFAULT_MODEL
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]
    return _comfy_generate(prompt, model_key, width, height), "local"
