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


def _workflow(prompt: str, seed: int, model_key: str) -> dict:
    profile = MODEL_CHOICES[model_key]

    if profile["type"] == "flux":
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": profile["unet_name"], "weight_dtype": "default"}},
            "2": {
                "class_type": "DualCLIPLoader",
                "inputs": {
                    "clip_name1": profile["clip_name1"], "clip_name2": profile["clip_name2"],
                    "type": "flux", "device": "default",
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": profile["vae_name"]}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
            "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
            "6": {"class_type": "EmptySD3LatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
            "7": {
                "class_type": "KSampler",
                "inputs": {
                    "cfg": 1, "denoise": 1, "sampler_name": "euler", "scheduler": "simple",
                    "seed": seed, "steps": 20,
                    "model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
                },
            },
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb_flux", "images": ["8", 0]}},
        }

    return {
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "cfg": 4, "denoise": 1, "sampler_name": "dpmpp_2m", "scheduler": "karras",
                "seed": seed, "steps": 30,
                "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0],
            },
        },
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": profile["ckpt_name"]}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": _NEGATIVE_PROMPT, "clip": ["4", 1]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb", "images": ["8", 0]}},
    }


def _comfy_generate(prompt: str, model_key: str) -> bytes:
    """Blocking. Queues a prompt on local ComfyUI and waits for the PNG."""
    seed = random.randint(0, 2**32 - 1)
    payload = {"prompt": _workflow(prompt, seed, model_key), "client_id": "jinxweb"}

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


def generate_image(prompt: str, model_key: str = DEFAULT_MODEL) -> tuple[bytes, str]:
    """Returns (png_bytes, backend). Always local ComfyUI — no cloud fallback."""
    if model_key not in MODEL_CHOICES:
        model_key = DEFAULT_MODEL
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]
    return _comfy_generate(prompt, model_key), "local"
