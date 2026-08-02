"""Video generation for the public web app — Wan 2.2 14B via local ComfyUI.

Job-based, unlike image_models.py's request/response shape: a clip takes
minutes to render, not seconds, so this starts a background job and the
frontend polls for status/result rather than one long-held HTTP request.
Same ComfyUI-as-execution-engine pattern as image_models.py. There's no
cloud fallback for video or image gen in this app — a failure surfaces as
a failed job, not a silent degradation.

Wan 2.2 is a two-expert (high-noise / low-noise) diffusion model — two
UNETLoaders, two KSamplerAdvanced passes handing off via
start_at_step/end_at_step/return_with_leftover_noise, same pattern as an
SDXL base+refiner chain. Verified against this project's actual installed
ComfyUI (object_info + comfy_extras/nodes_video.py source), not guessed from
memory — SaveVideo's history output lands under the same "images" key
image nodes use (see PreviewVideo.as_dict() in ComfyUI's comfy_api), so the
result-fetching logic below mirrors image_models.py's exactly.

Model definitions are hot-swappable — see api/models/README.md and
api/model_registry.py. Ships with one entry (standard Wan 2.2 14B, official
Comfy-Org repackaged weights) — deliberately not a community
"uncensored"/NSFW fine-tune.
"""
import random
import threading
import time
import uuid
from pathlib import Path

import requests

from api.config import COMFYUI_TIMEOUT, COMFYUI_URL

from api import db
from api.model_registry import load_registry

MODEL_CHOICES = load_registry("video")
DEFAULT_MODEL = "wan22"

_NEGATIVE_PROMPT = "worst quality, low quality, blurry, static, watermark, text"
_MAX_PROMPT_LEN = 400
_VIDEO_TIMEOUT = 900  # seconds — generation takes minutes, COMFYUI_TIMEOUT (image default) is too short
VIDEO_DIR = Path(__file__).resolve().parent / "data" / "videos"

_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


def _workflow(prompt: str, seed: int, model_key: str) -> dict:
    profile = MODEL_CHOICES[model_key]
    d = profile["defaults"]

    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": profile["high_noise_unet"], "weight_dtype": "default"}},
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": profile["low_noise_unet"], "weight_dtype": "default"}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": profile["clip_name"], "type": "wan"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": profile["vae_name"]}},
        "5": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": d["shift"]}},
        "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["2", 0], "shift": d["shift"]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "8": {"class_type": "CLIPTextEncode", "inputs": {"text": _NEGATIVE_PROMPT, "clip": ["3", 0]}},
        "9": {
            # Text-to-video: no start_image. WanImageToVideo doubles as the
            # t2v latent/conditioning prep node when start_image is omitted.
            "class_type": "WanImageToVideo",
            "inputs": {
                "positive": ["7", 0], "negative": ["8", 0], "vae": ["4", 0],
                "width": d["width"], "height": d["height"], "length": d["length"], "batch_size": 1,
            },
        },
        "10": {
            # High-noise expert: first half of the schedule, hands off remaining noise.
            "class_type": "KSamplerAdvanced",
            "inputs": {
                "model": ["5", 0], "add_noise": "enable", "noise_seed": seed,
                "steps": d["steps"], "cfg": d["cfg"], "sampler_name": "euler", "scheduler": "simple",
                "positive": ["9", 0], "negative": ["9", 1], "latent_image": ["9", 2],
                "start_at_step": 0, "end_at_step": d["high_noise_steps"], "return_with_leftover_noise": "enable",
            },
        },
        "11": {
            # Low-noise expert: finishes denoising from where node 10 left off.
            "class_type": "KSamplerAdvanced",
            "inputs": {
                "model": ["6", 0], "add_noise": "disable", "noise_seed": seed,
                "steps": d["steps"], "cfg": d["cfg"], "sampler_name": "euler", "scheduler": "simple",
                "positive": ["9", 0], "negative": ["9", 1], "latent_image": ["10", 0],
                "start_at_step": d["high_noise_steps"], "end_at_step": 10000, "return_with_leftover_noise": "disable",
            },
        },
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["4", 0]}},
        "13": {"class_type": "CreateVideo", "inputs": {"images": ["12", 0], "fps": d["fps"]}},
        "14": {
            "class_type": "SaveVideo",
            "inputs": {"video": ["13", 0], "filename_prefix": "jinxweb_video", "format": "mp4", "codec": "auto"},
        },
    }


def _comfy_generate_video(prompt: str, model_key: str) -> bytes:
    """Blocking. Queues a prompt on local ComfyUI and waits for the mp4 bytes."""
    seed = random.randint(0, 2**32 - 1)
    payload = {"prompt": _workflow(prompt, seed, model_key), "client_id": "jinxweb-video"}

    res = requests.post(f"{COMFYUI_URL}/prompt", json=payload, timeout=10)
    res.raise_for_status()
    prompt_id = res.json()["prompt_id"]

    deadline = time.monotonic() + _VIDEO_TIMEOUT
    history = None
    while time.monotonic() < deadline:
        res = requests.get(f"{COMFYUI_URL}/history/{prompt_id}", timeout=10)
        res.raise_for_status()
        data = res.json()
        if prompt_id in data:
            history = data[prompt_id]
            break
        time.sleep(2)

    if history is None:
        raise TimeoutError("ComfyUI did not finish rendering in time")

    # SaveVideo's history output lands under "images" (PreviewVideo.as_dict()
    # in ComfyUI's comfy_api) — same shape as image nodes, just with an
    # "animated" flag alongside. Not a typo.
    video_info = history["outputs"]["14"]["images"][0]
    res = requests.get(
        f"{COMFYUI_URL}/view",
        params={"filename": video_info["filename"], "subfolder": video_info["subfolder"], "type": video_info["type"]},
        timeout=60,
    )
    res.raise_for_status()
    return res.content


def _run_job(job_id: str, prompt: str, model_key: str, user_id: str):
    with _jobs_lock:
        _jobs[job_id]["status"] = "running"
    try:
        data = _comfy_generate_video(prompt, model_key)
        VIDEO_DIR.mkdir(parents=True, exist_ok=True)
        file_name = f"{job_id}.mp4"
        path = VIDEO_DIR / file_name
        path.write_bytes(data)
        with _jobs_lock:
            _jobs[job_id]["status"] = "done"
            _jobs[job_id]["result_path"] = str(path)
        db.record_generation(user_id, "video", model_key, prompt, file_name)
    except Exception as e:
        print(f"[api/video_models] job {job_id} failed: {e}")
        with _jobs_lock:
            _jobs[job_id]["status"] = "error"
            _jobs[job_id]["error"] = str(e)


def start_job(prompt: str, user_id: str, model_key: str = DEFAULT_MODEL) -> str:
    if model_key not in MODEL_CHOICES:
        model_key = DEFAULT_MODEL
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]

    job_id = uuid.uuid4().hex
    with _jobs_lock:
        _jobs[job_id] = {"status": "queued", "result_path": None, "error": None, "model": model_key}

    threading.Thread(target=_run_job, args=(job_id, prompt, model_key, user_id), daemon=True).start()
    return job_id


def get_job_status(job_id: str) -> dict | None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None


def get_job_result_path(job_id: str) -> Path | None:
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job or job["status"] != "done":
        return None
    return Path(job["result_path"])
