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

Every prompt is rewritten by the local Ollama model via api/prompt_enhancer.py
before it reaches ComfyUI by default — still fully local, the enhancer call
stays on the same on-machine Ollama server chat uses. start_job/start_chain_job's
`enhance` flag (surfaced on /video and /video/chain) lets a caller opt out and
send their exact prompt straight to ComfyUI unmodified.
"""
import json
import math
import random
import subprocess
import tempfile
from pathlib import Path

from api import db, job_runner, job_states, prompt_enhancer, storage
from api.model_registry import load_registry
from api.providers.comfyui import ComfyUIProvider

MODEL_CHOICES = load_registry("video")
DEFAULT_MODEL = "wan22"

_comfy = ComfyUIProvider()

_NEGATIVE_PROMPT = "worst quality, low quality, blurry, static, watermark, text"
# See api/image_models.py's _MAX_PROMPT_LEN for why this isn't 400 anymore —
# same fix, same reasoning, applied to both the raw and enhancer-rewritten prompt.
_MAX_PROMPT_LEN = 2_000
# ComfyUI-TeaCache (custom node, not core ComfyUI) has no Wan 2.2 entry in its
# model_type dropdown — only Wan 2.1. Wan 2.2's 14B experts reuse the same
# comfy.ldm.wan.model.WanModel class Wan 2.1's 14B checkpoints use (confirmed
# against the node's teacache_wanmodel_forward, which patches generically on
# that class), so the closest same-resolution Wan 2.1 calibration is used as
# an approximation — the caching heuristic is a little off-calibration for
# 2.2's weights, not architecturally incompatible. wan22_ti2v_5b uses a
# different (dense, single-model) architecture this node doesn't support at
# all, so it's excluded.
_TEACACHE_MODEL_TYPE = {"wan22_t2v": "wan2.1_t2v_14B", "wan22_i2v": "wan2.1_i2v_480p_14B"}
_TEACACHE_REL_L1_THRESH = 0.2  # conservative — ~1.5-2x speedup, small quality tradeoff
_VIDEO_TIMEOUT = 2700  # seconds — a two-expert 14B (or unquantized 5B) model exceeds most consumer GPUs'
# VRAM once the text encoder is loaded too, forcing slow CPU<->GPU weight streaming; a single clip can
# legitimately take >15min on a 16GB card, so 900s was killing clean, still-progressing jobs prematurely
VIDEO_DIR = storage.initial_media_dir("video")

def _png_size(data: bytes) -> tuple[int, int] | None:
    """Width/height straight from a PNG's IHDR chunk — every start image here
    is one of our own generated PNGs (image_models.py / a prior video frame
    via ffmpeg), never an arbitrary user upload, so this is the only format
    that needs handling."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _fit_to_pixel_budget(src_w: int, src_h: int, budget_w: int, budget_h: int) -> tuple[int, int]:
    """WanImageToVideo center-crops the start image to exactly the width/height
    it's given (comfy_extras/nodes_wan.py's common_upscale(..., "center")) — so
    a model's fixed default resolution crops any source image with a different
    aspect ratio. Rescale that resolution to the source's own aspect ratio
    instead, at roughly the same pixel count (so VRAM/step time stays close to
    what the model's defaults were tuned for), rounded to a multiple of 16 as
    WanImageToVideo's width/height inputs require."""
    area = budget_w * budget_h
    aspect = src_w / src_h
    w = math.sqrt(area * aspect)
    h = area / w
    return max(16, round(w / 16) * 16), max(16, round(h / 16) * 16)


def _workflow(
    prompt: str, seed: int, model_key: str,
    start_image_name: str | None = None, width: int | None = None, height: int | None = None,
    negative_prompt: str | None = None,
) -> tuple[dict, dict]:
    """Returns (graph, params) — `params` is the parameter snapshot captured
    into `generations.params_json` (see ARCHITECTURE.md, "Generation and operations")."""
    profile = MODEL_CHOICES[model_key]
    d = profile["defaults"]
    resolved_negative = (
        str(profile.get("negative_prompt", _NEGATIVE_PROMPT))[:_MAX_PROMPT_LEN]
        if negative_prompt is None
        else negative_prompt.strip()[:_MAX_PROMPT_LEN]
    )

    if profile["type"] == "wan22_ti2v_5b":
        return _workflow_5b(profile, prompt, seed, start_image_name, width, height, resolved_negative)

    graph = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": profile["high_noise_unet"], "weight_dtype": "default"}},
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": profile["low_noise_unet"], "weight_dtype": "default"}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": profile["clip_name"], "type": "wan"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": profile["vae_name"]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "8": {"class_type": "CLIPTextEncode", "inputs": {"text": resolved_negative, "clip": ["3", 0]}},
    }

    # Optional Lightning-LoRA distillation (see wan22_lightning/wan22_i2v_lightning
    # in video.json) — each expert gets its own matching LoRA; applying the
    # wrong one to the wrong expert still runs but motion quality drops.
    model1_ref, model2_ref = ["1", 0], ["2", 0]
    strength = profile.get("lora_strength", 1.0)
    if profile.get("high_noise_lora"):
        graph["15"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {"model": model1_ref, "lora_name": profile["high_noise_lora"], "strength_model": strength},
        }
        model1_ref = ["15", 0]
    if profile.get("low_noise_lora"):
        graph["16"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {"model": model2_ref, "lora_name": profile["low_noise_lora"], "strength_model": strength},
        }
        model2_ref = ["16", 0]

    # TeaCache's skip heuristic is calibrated for standard (~20-50 step) sampling;
    # stacked on the 4-step lightning distillation it skips a large fraction of an
    # already-minimal step budget and visibly tanks quality, so lightning variants
    # opt out rather than compound two quality/speed tradeoffs.
    is_lightning = bool(profile.get("high_noise_lora") or profile.get("low_noise_lora"))
    teacache_type = None if is_lightning else _TEACACHE_MODEL_TYPE.get(profile["type"])
    if teacache_type:
        teacache_inputs = {
            "model_type": teacache_type, "rel_l1_thresh": _TEACACHE_REL_L1_THRESH,
            "start_percent": 0.0, "end_percent": 1.0, "cache_device": "cuda",
        }
        graph["17"] = {"class_type": "TeaCache", "inputs": {"model": model1_ref, **teacache_inputs}}
        graph["18"] = {"class_type": "TeaCache", "inputs": {"model": model2_ref, **teacache_inputs}}
        model1_ref, model2_ref = ["17", 0], ["18", 0]

    graph["5"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": model1_ref, "shift": d["shift"]}}
    graph["6"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": model2_ref, "shift": d["shift"]}}

    wan_image_to_video_inputs = {
        "positive": ["7", 0], "negative": ["8", 0], "vae": ["4", 0],
        "width": width or d["width"], "height": height or d["height"], "length": d["length"], "batch_size": 1,
    }
    if start_image_name:
        # Image-to-video: LoadImage feeds WanImageToVideo's start_image input,
        # which conditions both KSamplerAdvanced passes below on it. Requires
        # an I2V-trained checkpoint (wan22_i2v) — a T2V checkpoint (wan22)
        # wasn't trained on this conditioning signal and would largely ignore it.
        graph["0"] = {"class_type": "LoadImage", "inputs": {"image": start_image_name}}
        wan_image_to_video_inputs["start_image"] = ["0", 0]

    graph["9"] = {"class_type": "WanImageToVideo", "inputs": wan_image_to_video_inputs}
    graph.update({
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
    })
    params = {
        "seed": seed, "width": width or d["width"], "height": height or d["height"],
        "steps": d["steps"], "cfg": d["cfg"], "length": d["length"], "fps": d["fps"],
        "negative_prompt": resolved_negative,
    }
    return graph, params


def _workflow_5b(
    profile: dict, prompt: str, seed: int,
    start_image_name: str | None, width: int | None = None, height: int | None = None,
    negative_prompt: str = _NEGATIVE_PROMPT,
) -> tuple[dict, dict]:
    """wan22_ti2v_5b: a single dense model, not a high/low-noise expert pair —
    one UNETLoader, one KSampler pass. Structurally simpler than the 14B
    two-expert graph in _workflow above."""
    d = profile["defaults"]
    graph = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": profile["unet_name"], "weight_dtype": "default"}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": profile["clip_name"], "type": "wan"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": profile["vae_name"]}},
        "5": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": d["shift"]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "8": {"class_type": "CLIPTextEncode", "inputs": {"text": negative_prompt, "clip": ["3", 0]}},
    }

    wan_image_to_video_inputs = {
        "positive": ["7", 0], "negative": ["8", 0], "vae": ["4", 0],
        "width": width or d["width"], "height": height or d["height"], "length": d["length"], "batch_size": 1,
    }
    if start_image_name:
        graph["0"] = {"class_type": "LoadImage", "inputs": {"image": start_image_name}}
        wan_image_to_video_inputs["start_image"] = ["0", 0]
    graph["9"] = {"class_type": "WanImageToVideo", "inputs": wan_image_to_video_inputs}

    graph.update({
        "10": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["5", 0], "seed": seed, "steps": d["steps"], "cfg": d["cfg"],
                "sampler_name": "euler", "scheduler": "simple", "denoise": 1,
                "positive": ["9", 0], "negative": ["9", 1], "latent_image": ["9", 2],
            },
        },
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["4", 0]}},
        "13": {"class_type": "CreateVideo", "inputs": {"images": ["12", 0], "fps": d["fps"]}},
        "14": {
            "class_type": "SaveVideo",
            "inputs": {"video": ["13", 0], "filename_prefix": "jinxweb_video", "format": "mp4", "codec": "auto"},
        },
    })
    params = {
        "seed": seed, "width": width or d["width"], "height": height or d["height"],
        "steps": d["steps"], "cfg": d["cfg"], "length": d["length"], "fps": d["fps"],
        "negative_prompt": negative_prompt,
    }
    return graph, params


def _cancel_prompt(prompt_id: str) -> None:
    """Cancels an in-flight ComfyUI prompt via the shared provider: stop
    whatever's executing, dequeue it if it hadn't started, then unload
    models. That last step isn't optional cleanup — confirmed via manual
    smoke test (Phase 1) that leaving a model loaded after interrupting it
    mid-sampling corrupts ComfyUI-TeaCache's cross-execution
    `previous_residual` cache for every *subsequent* job on that model
    (crashes with `AttributeError: 'NoneType' object has no attribute 'to'`
    inside the custom node, surfacing here as `KeyError: '14'` since the
    crashed prompt's history has no SaveVideo output). Reproduced twice in a
    row without the `free()` call, confirmed fixed with it."""
    _comfy.interrupt()
    _comfy.dequeue(prompt_id)
    _comfy.free()


def _comfy_generate_video(
    prompt: str, model_key: str, start_image_bytes: bytes | None = None, job_id: str | None = None,
    negative_prompt: str | None = None,
) -> tuple[bytes, dict]:
    """Blocking. Queues a prompt on local ComfyUI and waits for the mp4
    bytes, returning them alongside the parameter snapshot `_workflow`
    resolved for it. When `job_id` is given, the poll loop checks that job's
    `cancel_requested` flag on every tick and raises `JobCancelledError`
    instead of continuing to wait."""
    seed = random.randint(0, 2**32 - 1)
    start_image_name = _comfy.upload_image(start_image_bytes) if start_image_bytes else None

    width = height = None
    if start_image_bytes:
        size = _png_size(start_image_bytes)
        if size:
            d = MODEL_CHOICES[model_key]["defaults"]
            width, height = _fit_to_pixel_budget(size[0], size[1], d["width"], d["height"])

    graph, params = _workflow(
        prompt, seed, model_key, start_image_name, width, height, negative_prompt=negative_prompt
    )
    prompt_id = _comfy.submit_workflow(graph)

    def on_tick():
        return bool(job_id and db.job_cancel_requested(job_id))

    history = _comfy.poll_history(prompt_id, timeout=_VIDEO_TIMEOUT, poll_interval=2.0, on_tick=on_tick)
    if history is None:
        _cancel_prompt(prompt_id)
        raise job_states.JobCancelledError("cancelled by user")

    # SaveVideo's history output lands under "images" (PreviewVideo.as_dict()
    # in ComfyUI's comfy_api) — same shape as image nodes, just with an
    # "animated" flag alongside. Not a typo.
    video_info = history["outputs"]["14"]["images"][0]
    data = _comfy.fetch_output_bytes(video_info["filename"], video_info["subfolder"], video_info["type"])
    return data, params


def _run_job(
    job_id: str, prompt: str, model_key: str, user_id: str, start_image_bytes: bytes | None = None,
    parent_id: str | None = None, operation: str | None = None, enhancer_model_key: str | None = None,
    enhance: bool = True,
    negative_prompt: str | None = None,
):
    def work():
        if enhance:
            db.update_job(job_id, status_text="enhancing prompt…")
            enhanced_prompt = prompt_enhancer.enhance_prompt(prompt, "video", enhancer_model_key or model_key)[:_MAX_PROMPT_LEN]
        else:
            enhanced_prompt = prompt
        data, params = _comfy_generate_video(
            enhanced_prompt, model_key, start_image_bytes, job_id=job_id, negative_prompt=negative_prompt
        )
        VIDEO_DIR.mkdir(parents=True, exist_ok=True)
        file_name = f"{job_id}.mp4"
        (VIDEO_DIR / file_name).write_bytes(data)
        db.record_generation(
            user_id, "video", model_key, enhanced_prompt, file_name,
            job_id=job_id, params_json=json.dumps(params, separators=(",", ":")),
            parent_id=parent_id, operation=operation,
        )
        return {"result_file": file_name}

    job_runner.run_job(job_id, work, label="video job")


def start_job(
    prompt: str, user_id: str, model_key: str = DEFAULT_MODEL, start_image_bytes: bytes | None = None,
    parent_id: str | None = None, operation: str | None = None, enhancer_model_key: str | None = None,
    enhance: bool = True,
    negative_prompt: str | None = None,
) -> str:
    """`parent_id`/`operation`, if given, provenance-link the resulting
    artifact back to the source image it was animated from (see
    api/operations.py's `image_to_video`) — omitted by the plain `/video`
    route, which operates on raw uploaded bytes with no archived source to
    link to.

    `enhancer_model_key`, if given, is used instead of `model_key` when
    picking the prompt enhancer (see prompt_enhancer.enhance_prompt) — an
    image_to_video ("quick animate") call passes the *source image's*
    model_key here, since that's what determines whether the prompt needs
    the uncensored enhancer, not the wan22_* i2v model actually rendering
    the video (none of which are themselves NSFW-specific).

    `enhance=False` skips prompt_enhancer.py entirely and sends `prompt` to
    ComfyUI verbatim — the plain /video endpoint's opt-out for a caller who
    wants their exact wording, not the local model's rewrite of it."""
    storage.ensure_generation_storage()
    if model_key not in MODEL_CHOICES:
        model_key = DEFAULT_MODEL
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]

    job_id = db.create_job(user_id, "video", model_key)
    _run_job(
        job_id, prompt, model_key, user_id, start_image_bytes, parent_id, operation, enhancer_model_key, enhance,
        negative_prompt=negative_prompt,
    )
    return job_id



# --- clip chaining (several short I2V clips joined into one longer video) ---
# Wan 2.2 clips default to ~5s (see video.json's `defaults.length`/`fps`); a
# single very long generation isn't configured/verified here, so "want both
# speed and length" is served by rendering several short clips back to back
# instead — each one continuing from the previous clip's last frame via the
# same I2V pipeline generate_image-to-video uses — then stitching the result
# with ffmpeg. GPU work is serial either way on this single-GPU local setup,
# so chaining costs nothing over independent clips and looks far more
# coherent than unrelated clips glued together.

def _extract_last_frame(video_bytes: bytes) -> bytes:
    """Returns PNG bytes of an mp4's last frame, via ffmpeg (system binary,
    not a Python dependency — same tool used by _concat_clips below).

    -c:v libopenh264 forces the OpenH264 decoder explicitly — this box's
    ffmpeg build ships without the default h264 decoder (Fedora strips
    patent-encumbered codecs from the base package), and SaveVideo's
    codec="auto" produces h264, confirmed via ffprobe against a real
    ComfyUI-rendered clip. libopenh264 is the one h264 codec this build
    does carry, both directions.
    """
    with tempfile.TemporaryDirectory() as tmp:
        video_path = Path(tmp) / "clip.mp4"
        frame_path = Path(tmp) / "frame.png"
        video_path.write_bytes(video_bytes)
        subprocess.run(
            [
                "ffmpeg", "-y", "-c:v", "libopenh264", "-sseof", "-1", "-i", str(video_path),
                "-update", "1", "-frames:v", "1", str(frame_path),
            ],
            check=True, capture_output=True, timeout=30,
        )
        return frame_path.read_bytes()


def _concat_clips(clips: list[bytes]) -> bytes:
    """Joins same-codec mp4 clips end to end. Tries a fast stream copy first
    (clips all come from the same SaveVideo node, so codec/format should
    match); falls back to a re-encode if the copy-concat rejects them."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        list_file = tmp_path / "concat.txt"
        for i, data in enumerate(clips):
            (tmp_path / f"clip{i}.mp4").write_bytes(data)
        list_file.write_text("\n".join(f"file 'clip{i}.mp4'" for i in range(len(clips))))
        out_path = tmp_path / "joined.mp4"

        copy_cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(out_path)]
        result = subprocess.run(copy_cmd, cwd=tmp_path, capture_output=True, timeout=60)
        if result.returncode != 0:
            # libopenh264, not libx264 — see _extract_last_frame's note on
            # why this build only carries the OpenH264 h264 codec.
            reencode_cmd = [
                "ffmpeg", "-y", "-c:v", "libopenh264", "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-c:v", "libopenh264", "-pix_fmt", "yuv420p", str(out_path),
            ]
            subprocess.run(reencode_cmd, cwd=tmp_path, capture_output=True, timeout=180, check=True)
        return out_path.read_bytes()


def _run_chain_job(
    job_id: str, prompt: str, num_clips: int, user_id: str,
    start_image_bytes: bytes | None, t2v_key: str | None, i2v_key: str, enhance: bool = True,
    negative_prompt: str | None = None,
):
    def work():
        if enhance:
            db.update_job(job_id, status_text="enhancing prompt…", progress=0.0)
            # i2v_key as the enhancer signal (not per-clip model_key, resolved
            # below per clip) — consistent with _run_job passing a real model_key
            # through, though no wan22_* key is in _MODEL_OVERRIDES today.
            enhanced_prompt = prompt_enhancer.enhance_prompt(prompt, "video", i2v_key)[:_MAX_PROMPT_LEN]
        else:
            enhanced_prompt = prompt
        db.update_job(job_id, status_text=f"clip 1/{num_clips}", progress=0.0)
        clips: list[bytes] = []
        clip_params: dict = {}
        current_start_image = start_image_bytes
        for i in range(num_clips):
            if db.job_cancel_requested(job_id):
                raise job_states.JobCancelledError("cancelled by user")
            # Clip 1 without a supplied source image is plain text-to-video;
            # every clip after that (and clip 1 if a source image was given)
            # continues from a real frame via the i2v model.
            model_key = i2v_key if current_start_image is not None else t2v_key
            data, clip_params = _comfy_generate_video(
                enhanced_prompt, model_key, current_start_image, job_id=job_id, negative_prompt=negative_prompt
            )
            clips.append(data)
            db.update_job(job_id, status_text=f"clip {min(i + 2, num_clips)}/{num_clips}", progress=(i + 1) / (num_clips + 1))
            if i < num_clips - 1:
                current_start_image = _extract_last_frame(data)

        db.update_job(job_id, status_text="joining clips…", progress=num_clips / (num_clips + 1))
        joined = clips[0] if len(clips) == 1 else _concat_clips(clips)

        VIDEO_DIR.mkdir(parents=True, exist_ok=True)
        file_name = f"{job_id}.mp4"
        (VIDEO_DIR / file_name).write_bytes(joined)
        # Snapshot of the last clip's sampling params, plus num_clips — a
        # chain job has no single "the" seed/params the way one clip does.
        params = {**clip_params, "num_clips": num_clips}
        db.record_generation(
            user_id, "video", i2v_key, enhanced_prompt, file_name,
            job_id=job_id, params_json=json.dumps(params, separators=(",", ":")),
        )
        return {"result_file": file_name, "progress": 1.0}

    job_runner.run_job(job_id, work, label="chain job")


def _is_lightning(profile: dict) -> bool:
    return bool(profile.get("high_noise_lora") or profile.get("low_noise_lora"))


def resolve_chain_models(
    requested_key: str | None, is_installed=lambda _key: True,
) -> tuple[str | None, str | None]:
    """Picks the t2v/i2v pair a chain job should use. Matches the requested
    model's lightning-ness (distilled vs full) so, e.g., picking the fast
    lightning i2v model for continuation clips also gets the fast lightning
    t2v model for clip 1 — instead of always defaulting to the first
    registered model of each type, which was always the slow full-14B one
    since it's registered before its lightning variant in video.json.
    Falls back to any installed model of that type if the lightning-matched
    one isn't installed, then to the first registered one (old behavior) so
    the caller's own install check still produces a clear error."""
    requested = MODEL_CHOICES.get(requested_key) if requested_key else None
    want_lightning = _is_lightning(requested) if requested else None

    def pick(model_type: str) -> str | None:
        candidates = [k for k, p in MODEL_CHOICES.items() if p.get("type") == model_type]
        if want_lightning is not None:
            matching = [k for k in candidates if _is_lightning(MODEL_CHOICES[k]) == want_lightning and is_installed(k)]
            if matching:
                return matching[0]
        installed = [k for k in candidates if is_installed(k)]
        if installed:
            return installed[0]
        return candidates[0] if candidates else None

    return pick("wan22_t2v"), pick("wan22_i2v")


def start_chain_job(
    prompt: str, user_id: str, num_clips: int,
    start_image_bytes: bytes | None, t2v_key: str | None, i2v_key: str, enhance: bool = True,
    negative_prompt: str | None = None,
) -> str:
    storage.ensure_generation_storage()
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]
    job_id = db.create_job(user_id, "video", i2v_key)
    _run_chain_job(
        job_id, prompt, num_clips, user_id, start_image_bytes, t2v_key, i2v_key, enhance,
        negative_prompt=negative_prompt,
    )
    return job_id



def get_job_status(job_id: str, user_id: str | None = None) -> dict | None:
    return db.get_job(job_id, user_id)


def get_job_result_path(job_id: str, user_id: str | None = None) -> Path | None:
    job = db.get_job(job_id, user_id)
    if not job or job["status"] != "done" or not job.get("result_file"):
        return None
    return VIDEO_DIR / str(job["result_file"])
