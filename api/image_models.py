"""Image generation for jinx-web — local ComfyUI only, no cloud fallback.

Self-contained pipeline with its own base-model roster and independent image
LoRA library (see api/models/image.json and api/image_loras.py) — never imports a Discord
bot's image_gen.py or anything NSFW-unlock related.

Job-based, mirroring video_models.py's shape exactly (same start_job/
_run_job/get_job_status/get_job_result_path split) — before this, image
generation was the one synchronous request/response path left in the app,
the asymmetry ORCHESTRATION_PLAN.md's Phase 3 calls out. There's no cloud
fallback here either — a failure surfaces as a failed job, not a silent
degradation.

Every prompt is rewritten by the local Ollama model via api/prompt_enhancer.py
before it reaches ComfyUI by default — still fully local, the enhancer call
stays on the same on-machine Ollama server chat uses. start_job's `enhance`
flag (surfaced on the plain /image endpoint) lets a caller opt out and send
their exact prompt straight to ComfyUI unmodified.
"""
import json
import random
from pathlib import Path

from api import db, image_loras, job_runner, job_states, prompt_enhancer
from api.config import COMFYUI_CKPT, COMFYUI_TIMEOUT
from api.model_registry import load_registry
from api.providers.comfyui import ComfyUIProvider

_NEGATIVE_PROMPT = "worst quality, low quality, blurry, deformed, extra limbs, watermark, text"
# Per-model default — overridden by a "negative_prompt" field in that model's
# api/models/image.json entry (see wai_nsfw_illustrious), same profile.get(...)
# pattern as cfg/steps/sampler_name/scheduler.
# Applied to both the raw user prompt and the enhanced rewrite prompt_enhancer.py
# produces from it. 400 was tight enough that the enhancer's "detailed generation
# prompt" instruction routinely got chopped mid-sentence before reaching ComfyUI.
# ComfyUI's CLIPTextEncode already chunks long text into multiple 77-token
# segments rather than hard-truncating, so this cap exists to bound job/DB
# storage size, not to match a text-encoder limit.
_MAX_PROMPT_LEN = 2_000
IMAGE_DIR = Path(__file__).resolve().parent / "data" / "images"

_comfy = ComfyUIProvider()

# Hot-swappable — see api/models/README.md.
MODEL_CHOICES = load_registry("image", {"COMFYUI_CKPT": COMFYUI_CKPT})
DEFAULT_MODEL = "juggernaut"


def _clamp_dim(value: int) -> int:
    """Round to a multiple of 8 (ComfyUI's latent requirement) within a sane range."""
    return max(512, min(2048, round(value / 8) * 8))


def _build_positive_conditioning(
    graph: dict,
    clip_ref: list,
    prompt: str,
    lora_stack: tuple[image_loras.ResolvedLora, ...],
    base_node_id: str = "6",
    start_extra_id: int = 30,
) -> list:
    """Encodes the base prompt, and if regional LoRAs exist, layers each regional
    trigger set using ConditioningSetAreaPercentage + ConditioningCombine."""
    graph[base_node_id] = {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": clip_ref}}
    pos_ref = [base_node_id, 0]

    regional_loras = [item for item in lora_stack if item.region != "global" and item.trigger_words]
    if not regional_loras:
        return pos_ref

    next_id = start_extra_id
    for item in regional_loras:
        bounds = image_loras.REGION_BOUNDS.get(item.region, image_loras.REGION_BOUNDS["global"])
        regional_text = ", ".join(item.trigger_words)

        enc_id = str(next_id)
        area_id = str(next_id + 1)
        combine_id = str(next_id + 2)
        next_id += 3

        graph[enc_id] = {"class_type": "CLIPTextEncode", "inputs": {"text": regional_text, "clip": clip_ref}}
        graph[area_id] = {
            "class_type": "ConditioningSetAreaPercentage",
            "inputs": {
                "conditioning": [enc_id, 0],
                "width": bounds["width"],
                "height": bounds["height"],
                "x": bounds["x"],
                "y": bounds["y"],
                "strength": 1.0,
            },
        }
        graph[combine_id] = {
            "class_type": "ConditioningCombine",
            "inputs": {
                "conditioning_1": pos_ref,
                "conditioning_2": [area_id, 0],
            },
        }
        pos_ref = [combine_id, 0]

    return pos_ref


def _workflow(
    prompt: str, seed: int, model_key: str, width: int | None = None, height: int | None = None,
    lora_stack: tuple[image_loras.ResolvedLora, ...] = (),
    negative_prompt: str | None = None,
) -> tuple[dict, dict]:
    """Returns (graph, params) — `params` is the parameter snapshot captured
    into `generations.params_json` (see ORCHESTRATION_PLAN.md §6), built
    here rather than recomputed by the caller since this function already
    resolves every value that goes into it (seed/steps/cfg/width/height)."""
    profile = MODEL_CHOICES[model_key]
    width = _clamp_dim(width) if width else profile.get("width", 1024)
    height = _clamp_dim(height) if height else profile.get("height", 1024)
    resolved_negative = (
        negative_prompt.strip()[:_MAX_PROMPT_LEN]
        if negative_prompt and negative_prompt.strip()
        else profile.get("negative_prompt", _NEGATIVE_PROMPT)
    )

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
        model_ref, clip_ref = image_loras.apply_stack_to_graph(
            graph, model_ref, clip_ref, lora_stack
        )
        pos_ref = _build_positive_conditioning(graph, clip_ref, prompt, lora_stack, base_node_id="4", start_extra_id=30)
        graph.update({
            "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": pos_ref}},
            "6": {
                "class_type": "EmptySD3LatentImage",
                "inputs": {"width": width, "height": height, "batch_size": 1},
            },
            "7": {
                "class_type": "KSampler",
                "inputs": {
                    "cfg": 1, "denoise": 1, "sampler_name": "euler", "scheduler": "simple",
                    "seed": seed, "steps": 20,
                    "model": model_ref, "positive": pos_ref, "negative": ["5", 0], "latent_image": ["6", 0],
                },
            },
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb_flux", "images": ["8", 0]}},
        })
        params = {
            "seed": seed, "width": width, "height": height, "steps": 20, "cfg": 1,
            "negative_prompt": resolved_negative,
            "lora_plan": image_loras.plan_provenance(lora_stack),
        }
        return graph, params

    model_ref, clip_ref = ["4", 0], ["4", 1]
    graph = {
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "cfg": profile.get("cfg", 4), "denoise": 1,
                "sampler_name": profile.get("sampler_name", "dpmpp_2m"),
                "scheduler": profile.get("scheduler", "karras"),
                "seed": seed, "steps": profile.get("steps", 30),
                "model": model_ref, "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0],
            },
        },
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": profile["ckpt_name"]}},
        "5": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
    }
    model_ref, clip_ref = image_loras.apply_stack_to_graph(
        graph, model_ref, clip_ref, lora_stack
    )
    graph["3"]["inputs"]["model"] = model_ref
    if profile.get("clip_skip"):
        graph["10"] = {
            "class_type": "CLIPSetLastLayer",
            "inputs": {"stop_at_clip_layer": -profile["clip_skip"], "clip": clip_ref},
        }
        clip_ref = ["10", 0]
    pos_ref = _build_positive_conditioning(graph, clip_ref, prompt, lora_stack, base_node_id="6", start_extra_id=30)
    graph["3"]["inputs"]["positive"] = pos_ref
    graph.update({
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": resolved_negative, "clip": clip_ref}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb", "images": ["8", 0]}},
    })
    params = {
        "seed": seed, "width": width, "height": height,
        "steps": profile.get("steps", 30), "cfg": profile.get("cfg", 4),
        "negative_prompt": resolved_negative,
        "lora_plan": image_loras.plan_provenance(lora_stack),
    }
    return graph, params




_UPSCALE_SCALE_BY = 1.5  # conservative — a bigger factor drifts further from the source at a fixed denoise
_UPSCALE_DENOISE = 0.4  # low enough to preserve the source's composition; high enough to add real detail
_EDIT_DENOISE = 0.68  # stronger than upscale: enough freedom for a requested restyle, still source-aware
# A roleplay scene reference (character_pfp, or the chat's latest generated
# image once the reference starts chaining scene-to-scene — see
# api/visual_reference.py) still needs identity/appearance/clothing/style to
# survive, but each new scene has its own pose, action, location, lighting,
# and camera angle in the prompt, and chained img2img compounds: a denoise
# too close to _EDIT_DENOISE's "one deliberate edit" territory left every
# scene barely different from the last, visibly static over a conversation.
# Raised above _EDIT_DENOISE so the prompt — not the anchor frame — drives
# composition; identity still holds up at this level in practice. Per-model
# override via image.json's "reference_denoise" field — see start_scene_job.
_REFERENCE_DENOISE_DEFAULT = 0.72


def _png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read dimensions from ComfyUI's PNG output without another dependency."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _upscale_workflow(
    prompt: str, seed: int, model_key: str, image_name: str, negative_prompt: str | None = None,
) -> tuple[dict, dict]:
    """LoadImage -> ImageScaleBy -> VAEEncode -> KSampler(low denoise) ->
    VAEDecode -> SaveImage — the standard ComfyUI "hires fix"-style img2img
    upscale: scale up, then a low-denoise sampling pass adds detail without
    destroying the upscaled structure. Reuses whichever installed sdxl
    checkpoint the caller picked for its own CLIP/VAE/sampling defaults, so
    output quality matches how that checkpoint already renders. Only
    sdxl-type checkpoints are supported — see start_upscale_job's guard;
    flux's separate UNETLoader/DualCLIPLoader chain doesn't fit this graph."""
    profile = MODEL_CHOICES[model_key]
    resolved_negative = (
        negative_prompt.strip()[:_MAX_PROMPT_LEN]
        if negative_prompt and negative_prompt.strip()
        else profile.get("negative_prompt", _NEGATIVE_PROMPT)
    )
    graph = {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": profile["ckpt_name"]}},
        "3": {
            "class_type": "ImageScaleBy",
            "inputs": {"image": ["1", 0], "upscale_method": "lanczos", "scale_by": _UPSCALE_SCALE_BY},
        },
        "4": {"class_type": "VAEEncode", "inputs": {"pixels": ["3", 0], "vae": ["2", 2]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 1]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": resolved_negative, "clip": ["2", 1]}},
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed, "steps": profile.get("steps", 30), "cfg": profile.get("cfg", 4),
                "sampler_name": profile.get("sampler_name", "dpmpp_2m"),
                "scheduler": profile.get("scheduler", "karras"),
                "denoise": _UPSCALE_DENOISE,
                "model": ["2", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["4", 0],
            },
        },
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["2", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb_upscale", "images": ["8", 0]}},
    }
    params = {
        "seed": seed, "scale_by": _UPSCALE_SCALE_BY, "denoise": _UPSCALE_DENOISE,
        "steps": profile.get("steps", 30), "cfg": profile.get("cfg", 4),
        "negative_prompt": resolved_negative,
    }
    return graph, params


def _edit_workflow(
    prompt: str, seed: int, model_key: str, image_name: str, denoise: float | None = None,
    lora_stack: tuple[image_loras.ResolvedLora, ...] = (),
    negative_prompt: str | None = None,
) -> tuple[dict, dict]:
    """LoadImage -> VAEEncode -> KSampler -> VAEDecode for image editing.

    Editing keeps the source dimensions and composition instead of applying
    the upscale operation's 1.5x resize. `denoise` defaults to `_EDIT_DENOISE`
    (an explicit "edit this image" request) but callers doing reference-based
    scene continuity (see start_scene_job) pass a lower, model-appropriate
    value so identity/appearance/clothing/style survive while the prompt is
    free to change location, pose, action, lighting, and camera angle. Either
    way the value is exposed in the archive parameter snapshot so a later UI
    can offer a controlled "preserve more / change more" setting without
    changing the job contract.
    """
    profile = MODEL_CHOICES[model_key]
    resolved_negative = (
        negative_prompt.strip()[:_MAX_PROMPT_LEN]
        if negative_prompt and negative_prompt.strip()
        else profile.get("negative_prompt", _NEGATIVE_PROMPT)
    )
    denoise = _EDIT_DENOISE if denoise is None else denoise
    model_ref, clip_ref = ["2", 0], ["2", 1]
    graph = {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": profile["ckpt_name"]}},
        "3": {"class_type": "VAEEncode", "inputs": {"pixels": ["1", 0], "vae": ["2", 2]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": clip_ref}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": resolved_negative, "clip": clip_ref}},
        "6": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": profile.get("steps", 30),
                "cfg": profile.get("cfg", 4),
                "sampler_name": profile.get("sampler_name", "dpmpp_2m"),
                "scheduler": profile.get("scheduler", "karras"),
                "denoise": denoise,
                "model": model_ref,
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["3", 0],
            },
        },
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["2", 2]}},
        "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jinxweb_edit", "images": ["7", 0]}},
    }
    model_ref, clip_ref = image_loras.apply_stack_to_graph(
        graph, model_ref, clip_ref, lora_stack
    )
    graph["6"]["inputs"]["model"] = model_ref
    if profile.get("clip_skip"):
        graph["9"] = {
            "class_type": "CLIPSetLastLayer",
            "inputs": {"stop_at_clip_layer": -profile["clip_skip"], "clip": clip_ref},
        }
        clip_ref = ["9", 0]
    pos_ref = _build_positive_conditioning(graph, clip_ref, prompt, lora_stack, base_node_id="4", start_extra_id=30)
    graph["6"]["inputs"]["positive"] = pos_ref
    graph["5"]["inputs"]["clip"] = clip_ref
    params = {
        "mode": "image-to-image",
        "seed": seed,
        "source_dimensions": "preserved",
        "denoise": denoise,
        "steps": profile.get("steps", 30),
        "cfg": profile.get("cfg", 4),
        "negative_prompt": resolved_negative,
        "lora_plan": image_loras.plan_provenance(lora_stack),
    }
    return graph, params


def _cancel_prompt(prompt_id: str) -> None:
    """Cancels an in-flight ComfyUI prompt via the shared provider — same
    interrupt/dequeue/free sequence video_models.py uses (see that module's
    docstring on why `free()` isn't optional cleanup: leaving a model loaded
    after interrupting it mid-sampling can corrupt a stateful custom node's
    cross-execution cache for every subsequent job on that model)."""
    _comfy.interrupt()
    _comfy.dequeue(prompt_id)
    _comfy.free()


def _comfy_generate(
    prompt: str, model_key: str, width: int | None = None, height: int | None = None, job_id: str | None = None,
    lora_stack: tuple[image_loras.ResolvedLora, ...] = (),
    negative_prompt: str | None = None,
) -> tuple[bytes, dict]:
    """Blocking. Queues a prompt on local ComfyUI and waits for the PNG,
    returning it alongside the parameter snapshot `_workflow` resolved for
    it. When `job_id` is given, checks that job's `cancel_requested` flag on
    every poll tick and raises `JobCancelledError` instead of continuing to
    wait — same cooperative-cancellation shape as video_models.py's
    _comfy_generate_video."""
    seed = random.randint(0, 2**32 - 1)
    graph, params = _workflow(prompt, seed, model_key, width, height, lora_stack, negative_prompt)

    prompt_id = _comfy.submit_workflow(graph)

    def on_tick():
        return bool(job_id and db.job_cancel_requested(job_id))

    history = _comfy.poll_history(prompt_id, timeout=COMFYUI_TIMEOUT, poll_interval=1.0, on_tick=on_tick)
    if history is None:
        _cancel_prompt(prompt_id)
        raise job_states.JobCancelledError("cancelled by user")

    image_info = history["outputs"]["9"]["images"][0]
    data = _comfy.fetch_output_bytes(image_info["filename"], image_info["subfolder"], image_info["type"])
    return data, params


def _run_job(
    job_id: str, prompt: str, model_key: str, user_id: str,
    width: int | None = None, height: int | None = None, gen_id: str | None = None, session_id: str | None = None,
    operation: str | None = None, params_extra: dict | None = None, enhancer_kind: str = "image",
    enhance: bool = True,
    lora_stack: tuple[image_loras.ResolvedLora, ...] = (),
    negative_prompt: str | None = None,
):
    def work():
        if enhance:
            db.update_job(job_id, status_text="enhancing prompt…")
            enhanced_prompt = prompt_enhancer.enhance_prompt(prompt, enhancer_kind, model_key)[:_MAX_PROMPT_LEN]
        else:
            enhanced_prompt = prompt
        enhanced_prompt = image_loras.restore_trigger_words(enhanced_prompt, lora_stack)[:_MAX_PROMPT_LEN]
        data, params = _comfy_generate(
            enhanced_prompt, model_key, width, height, job_id=job_id, lora_stack=lora_stack,
            negative_prompt=negative_prompt,
        )
        if params_extra:
            params.update(params_extra)
        IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        file_name = f"{job_id}.png"
        (IMAGE_DIR / file_name).write_bytes(data)
        db.record_generation(
            user_id, "image", model_key, enhanced_prompt, file_name, gen_id=gen_id,
            job_id=job_id, operation=operation, params_json=json.dumps(params, separators=(",", ":")), session_id=session_id,
        )
        return {"result_file": file_name}

    job_runner.run_job(job_id, work, label="image job")


def start_job(
    prompt: str, user_id: str, model_key: str = DEFAULT_MODEL,
    width: int | None = None, height: int | None = None, gen_id: str | None = None, session_id: str | None = None,
    *, operation: str | None = None, params_extra: dict | None = None, enhancer_kind: str = "image",
    enhance: bool = True,
    loras: list[dict] | None = None,
    negative_prompt: str | None = None,
) -> str:
    """Returns a job_id immediately — width/height are optional per-request
    overrides (clamped to a multiple of 8 in [512, 2048] by `_workflow`),
    omit either to fall back to the model's own registry default, or 1024 if
    that isn't set either. `gen_id`, if given, becomes the resulting
    `generations` row's id instead of a freshly-generated one — lets a
    caller (chat_visuals) know the generation id up front, before the job
    finishes, without needing it echoed back through the job row. `session_id`
    links the resulting artifact back to the chat session that requested it,
    when there is one. `enhancer_kind` selects prompt_enhancer.py's system
    prompt — "image_scene" for an already-authored roleplay scene description
    that must not be embellished with invented detail, vs. the default
    "image" for a short user idea meant to be elaborated. `enhance=False`
    skips prompt_enhancer.py entirely and sends `prompt` to ComfyUI verbatim —
    the plain /image endpoint's opt-out for a caller who wants their exact
    wording, not the local model's rewrite of it."""
    if model_key not in MODEL_CHOICES:
        model_key = DEFAULT_MODEL
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]
    lora_stack = image_loras.resolve_stack(model_key, loras or [], MODEL_CHOICES)

    job_id = db.create_job(user_id, "image", model_key)
    _run_job(
        job_id, prompt, model_key, user_id, width, height, gen_id, session_id, operation, params_extra, enhancer_kind,
        enhance, lora_stack, negative_prompt=negative_prompt,
    )
    return job_id


def _upscale_comfy_generate(
    image_bytes: bytes, prompt: str, model_key: str, job_id: str | None = None,
    negative_prompt: str | None = None,
) -> tuple[bytes, dict]:
    seed = random.randint(0, 2**32 - 1)
    image_name = _comfy.upload_image(image_bytes, filename="jinxweb-upscale-src.png")
    graph, params = _upscale_workflow(prompt, seed, model_key, image_name, negative_prompt=negative_prompt)

    prompt_id = _comfy.submit_workflow(graph)

    def on_tick():
        return bool(job_id and db.job_cancel_requested(job_id))

    history = _comfy.poll_history(prompt_id, timeout=COMFYUI_TIMEOUT, poll_interval=1.0, on_tick=on_tick)
    if history is None:
        _cancel_prompt(prompt_id)
        raise job_states.JobCancelledError("cancelled by user")

    image_info = history["outputs"]["9"]["images"][0]
    data = _comfy.fetch_output_bytes(image_info["filename"], image_info["subfolder"], image_info["type"])
    return data, params


def _edit_comfy_generate(
    image_bytes: bytes, prompt: str, model_key: str, job_id: str | None = None, denoise: float | None = None,
    lora_stack: tuple[image_loras.ResolvedLora, ...] = (),
    negative_prompt: str | None = None,
) -> tuple[bytes, dict]:
    seed = random.randint(0, 2**32 - 1)
    image_name = _comfy.upload_image(image_bytes, filename="jinxweb-edit-src.png")
    graph, params = _edit_workflow(
        prompt, seed, model_key, image_name, denoise, lora_stack, negative_prompt=negative_prompt
    )

    prompt_id = _comfy.submit_workflow(graph)

    def on_tick():
        return bool(job_id and db.job_cancel_requested(job_id))

    history = _comfy.poll_history(prompt_id, timeout=COMFYUI_TIMEOUT, poll_interval=1.0, on_tick=on_tick)
    if history is None:
        _cancel_prompt(prompt_id)
        raise job_states.JobCancelledError("cancelled by user")

    image_info = history["outputs"]["8"]["images"][0]
    data = _comfy.fetch_output_bytes(image_info["filename"], image_info["subfolder"], image_info["type"])
    return data, params


def start_upscale_job(
    image_bytes: bytes, user_id: str, model_key: str, prompt: str = "", parent_id: str | None = None,
    negative_prompt: str | None = None,
) -> str:
    """The `upscale_image` operation (see api/operations.py) — takes an
    existing image's bytes (not a prompt-from-scratch), so this doesn't go
    through the ordinary start_job(); it's its own small job wrapper with
    the same lifecycle. `parent_id` is the source generation's id, so the
    resulting artifact is provenance-linked to it (see ORCHESTRATION_PLAN.md
    §6/§9)."""
    if model_key not in MODEL_CHOICES:
        raise ValueError(f"unknown image model: {model_key}")
    if MODEL_CHOICES[model_key]["type"] != "sdxl":
        raise ValueError("upscale currently only supports sdxl-type checkpoints")
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]

    job_id = db.create_job(user_id, "image", model_key)

    def work():
        db.update_job(job_id, status_text="enhancing prompt…")
        enhanced_prompt = prompt_enhancer.enhance_prompt(prompt, "image", model_key)[:_MAX_PROMPT_LEN]
        data, params = _upscale_comfy_generate(
            image_bytes, enhanced_prompt, model_key, job_id=job_id, negative_prompt=negative_prompt
        )
        IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        file_name = f"{job_id}.png"
        (IMAGE_DIR / file_name).write_bytes(data)
        db.record_generation(
            user_id, "image", model_key, enhanced_prompt or "(upscale)", file_name,
            job_id=job_id, parent_id=parent_id, operation="upscale_image",
            params_json=json.dumps(params, separators=(",", ":")),
        )
        return {"result_file": file_name}

    job_runner.run_job(job_id, work, label="upscale job")
    return job_id


def start_edit_job(
    image_bytes: bytes,
    user_id: str,
    model_key: str,
    prompt: str = "",
    parent_id: str | None = None,
    session_id: str | None = None,
    source_metadata: list[dict] | None = None,
    gen_id: str | None = None,
    *,
    operation: str = "image_edit",
    enhancer_kind: str = "image",
    denoise: float | None = None,
    params_extra: dict | None = None,
    loras: list[dict] | None = None,
    negative_prompt: str | None = None,
) -> str:
    """Start a local image-to-image edit while preserving archive provenance.

    Defaults match an explicit user "edit this image" request. start_scene_job
    reuses this for reference-based scene continuity with a different
    `operation` tag, the stricter "image_scene" enhancer kind, and a lower
    `denoise` so identity/appearance/style survive the pass."""
    if model_key not in MODEL_CHOICES:
        raise ValueError(f"unknown image model: {model_key}")
    if "image_to_image" not in MODEL_CHOICES[model_key].get("capabilities", []):
        raise ValueError("the selected image model does not support image editing")
    if not image_bytes:
        raise ValueError("an image is required for editing")
    prompt = prompt.strip()[:_MAX_PROMPT_LEN]
    lora_stack = image_loras.resolve_stack(model_key, loras or [], MODEL_CHOICES)

    job_id = db.create_job(user_id, "image", model_key)

    def work():
        db.update_job(job_id, status_text="enhancing edit prompt…")
        enhanced_prompt = prompt_enhancer.enhance_prompt(prompt, enhancer_kind, model_key)[:_MAX_PROMPT_LEN]
        enhanced_prompt = image_loras.restore_trigger_words(enhanced_prompt, lora_stack)[:_MAX_PROMPT_LEN]
        data, params = _edit_comfy_generate(
            image_bytes,
            enhanced_prompt,
            model_key,
            job_id=job_id,
            denoise=denoise,
            lora_stack=lora_stack,
            negative_prompt=negative_prompt,
        )
        IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        inputs_dir = IMAGE_DIR / "inputs"
        inputs_dir.mkdir(parents=True, exist_ok=True)
        source_file = f"inputs/{job_id}.png"
        (IMAGE_DIR / source_file).write_bytes(image_bytes)
        source_dimensions = _png_dimensions(image_bytes)
        output_dimensions = _png_dimensions(data)
        params.update({
            "source_file": source_file,
            "source_images": source_metadata or [],
            "source_dimensions": {
                "width": source_dimensions[0], "height": source_dimensions[1],
            } if source_dimensions else "preserved",
        })
        if output_dimensions:
            width, height = output_dimensions
            params.update({
                "width": width,
                "height": height,
                "aspect_ratio": f"{width}:{height}",
            })
        if params_extra:
            params.update(params_extra)
        file_name = f"{job_id}.png"
        (IMAGE_DIR / file_name).write_bytes(data)
        db.record_generation(
            user_id, "image", model_key, enhanced_prompt or "(image edit)", file_name,
            gen_id=gen_id, job_id=job_id, parent_id=parent_id, operation=operation,
            params_json=json.dumps(params, separators=(",", ":")), session_id=session_id,
        )
        return {"result_file": file_name}

    job_runner.run_job(job_id, work, label="image edit job")
    return job_id


def supports_reference(model_key: str) -> bool:
    """Whether `model_key` can drive the local image-to-image workflow at
    all (used both by start_scene_job to decide its own routing, and by a
    caller like api/main.py's _render_chat_image that needs to know in
    advance which mode a scene render will actually use — e.g. flux has no
    `image_to_image` capability in api/models/image.json)."""
    return "image_to_image" in MODEL_CHOICES.get(model_key, {}).get("capabilities", [])


def start_scene_job(
    prompt: str,
    user_id: str,
    model_key: str,
    reference_bytes: bytes | None,
    *,
    gen_id: str | None = None,
    session_id: str | None = None,
    operation: str = "chat_scene",
    params_extra: dict | None = None,
    loras: list[dict] | None = None,
    negative_prompt: str | None = None,
) -> str:
    """Generate a roleplay scene image, continuing visually from
    `reference_bytes` (a character portrait or the chat's latest generated
    image — see api/visual_reference.py) through the local image-to-image
    workflow when both a reference exists and `model_key` supports it;
    otherwise falls back to a plain text-to-image render (e.g. flux, which
    has no `image_to_image` capability in api/models/image.json). Always uses
    the stricter "image_scene" enhancer kind — see prompt_enhancer.py — since
    the prompt is already an authored, context-accurate scene description."""
    if model_key not in MODEL_CHOICES:
        model_key = DEFAULT_MODEL
    if reference_bytes and supports_reference(model_key):
        denoise = MODEL_CHOICES[model_key].get("reference_denoise", _REFERENCE_DENOISE_DEFAULT)
        return start_edit_job(
            reference_bytes, user_id, model_key, prompt,
            session_id=session_id, gen_id=gen_id, operation=operation,
            enhancer_kind="image_scene", denoise=denoise, params_extra=params_extra, loras=loras,
            negative_prompt=negative_prompt,
        )
    return start_job(
        prompt, user_id, model_key, gen_id=gen_id, session_id=session_id,
        operation=operation, params_extra=params_extra, enhancer_kind="image_scene", loras=loras,
        negative_prompt=negative_prompt,
    )



def get_generation_image_bytes(gen_id: str, user_id: str) -> bytes | None:
    """Read back a previously generated image's bytes for use as a fresh
    reference input — None for an unknown/foreign generation or one whose
    file is missing (deleted from the archive, moved, etc.), so callers can
    fall back safely instead of failing the whole scene render."""
    generation = db.get_generation(gen_id, user_id)
    if generation is None or generation["kind"] != "image":
        return None
    path = IMAGE_DIR / str(generation["file_name"])
    if not path.is_file():
        return None
    return path.read_bytes()


def get_job_status(job_id: str, user_id: str | None = None) -> dict | None:
    return db.get_job(job_id, user_id)


def get_job_result_path(job_id: str, user_id: str | None = None) -> Path | None:
    job = db.get_job(job_id, user_id)
    if not job or job["status"] != "done" or not job.get("result_file"):
        return None
    return IMAGE_DIR / str(job["result_file"])
