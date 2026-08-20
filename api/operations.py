"""Cross-modal operations — a small, fixed dispatch table, not a graph
engine. ComfyUI already owns intra-generation DAGs (every `_workflow()`
dict in image_models.py/video_models.py *is* a graph, executed by ComfyUI's
own `/prompt` API); a Jinx-level generic DAG engine on top of that would be
redundant. See ORCHESTRATION_PLAN.md §9/§10.

Each operation takes an existing archived artifact as input and produces a
new one, provenance-linked via `generations.parent_id` (Phase 4). A
multi-step chain, if one is ever needed, is just sequential Python calls
into this module — no different in kind from chat_visuals' existing
synchronous-compose precedent.

`generate_image` isn't listed here even though ORCHESTRATION_PLAN.md's §9
sketch includes it — it already has its own dedicated route (`POST /image`)
with no input artifact, so routing it through here too would just be a
second, redundant way to do the same thing. Only the operations that
genuinely need input-artifact resolution belong in this table.
"""
from dataclasses import dataclass

from api import db, image_models, video_models
from api.capabilities import Capability, installed_models_for


@dataclass(frozen=True)
class OperationSpec:
    capability: Capability
    input_kind: str  # the `generations.kind` `input_artifact_id` must have


OPERATIONS: dict[str, OperationSpec] = {
    "upscale_image": OperationSpec(capability=Capability.UPSCALE, input_kind="image"),
    "image_to_video": OperationSpec(capability=Capability.IMAGE_TO_VIDEO, input_kind="image"),
}


class OperationError(ValueError):
    """A well-formed 400: unknown operation, missing/wrong-kind/missing-file
    input artifact, or no installed model supports the capability. Caught
    once at the api/main.py route boundary — see ORCHESTRATION_PLAN.md §12's
    "Missing/corrupted artifact file" row."""


def _resolve_input(spec: OperationSpec, input_artifact_id: str | None, user_id: str) -> tuple[dict, bytes]:
    if not input_artifact_id:
        raise OperationError("this operation requires an input_artifact_id")
    artifact = db.get_generation(input_artifact_id, user_id)
    if artifact is None:
        raise OperationError("input artifact not found")
    if artifact["kind"] != spec.input_kind:
        raise OperationError(f"input artifact must be a {spec.input_kind}, got {artifact['kind']}")

    directory = image_models.IMAGE_DIR if spec.input_kind == "image" else video_models.VIDEO_DIR
    path = directory / str(artifact["file_name"])
    if not path.exists():
        raise OperationError("input artifact's source file is missing on disk")
    return artifact, path.read_bytes()


def _default_installed_model(capability: Capability) -> str | None:
    candidates = installed_models_for(capability)
    return candidates[0]["key"] if candidates else None


def start_operation(name: str, user_id: str, input_artifact_id: str | None, params: dict) -> str:
    """Returns a job_id. Raises OperationError on anything that should
    surface as a 400 to the caller."""
    spec = OPERATIONS.get(name)
    if spec is None:
        raise OperationError(f"unknown operation: {name!r}")

    artifact, data = _resolve_input(spec, input_artifact_id, user_id)
    model_key = params.get("model") or _default_installed_model(spec.capability)
    if model_key is None:
        raise OperationError(f"no installed model supports {spec.capability.value} — download one in Settings first")
    prompt = params.get("prompt") or artifact["prompt"]

    if name == "upscale_image":
        return image_models.start_upscale_job(data, user_id, model_key, prompt=prompt, parent_id=input_artifact_id)

    if name == "image_to_video":
        # enhancer_model_key=the *source image's* model, not the i2v video
        # model in `model_key` — an NSFW-sourced image (e.g.
        # wai_nsfw_illustrious) needs the uncensored enhancer for its video
        # rewrite too, even though no wan22_* video checkpoint is itself
        # NSFW-specific (see prompt_enhancer.py's module docstring).
        return video_models.start_job(
            prompt, user_id, model_key, start_image_bytes=data,
            parent_id=input_artifact_id, operation="image_to_video",
            enhancer_model_key=artifact["model"],
        )

    raise OperationError(f"operation {name!r} has no dispatch implementation")
