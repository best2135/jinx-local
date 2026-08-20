"""Capability tagging — lets a caller ask for "an installed model that can do
X" instead of hardcoding model keys. See ORCHESTRATION_PLAN.md §7. This
phase only tags what already exists in the app; it doesn't build any new
ComfyUI graph (upscale, image-to-video dispatch — that's a later phase).

Capability data lives in two different places depending on who owns it:
image/video models are Jinx-owned and static — a `"capabilities"` array on
each api/models/image.json / video.json entry, read via model_registry.py
(a generic JSON reader, no loader change needed). Chat models are
Ollama-owned and discovered live via models_download.list_chat_models();
every installed Ollama tag is implicitly CHAT-capable. Jinx also derives
advisory workflow labels from the tag for local routing, but those labels are
not treated as hard provider guarantees. This module is the one place those
two sources combine — everywhere else keeps reading its own source of truth.
"""
from enum import StrEnum

from api import models_download


class Capability(StrEnum):
    CHAT = "chat"
    TEXT_TO_IMAGE = "text_to_image"
    IMAGE_TO_IMAGE = "image_to_image"  # covers "variation"
    UPSCALE = "upscale"
    TEXT_TO_VIDEO = "text_to_video"
    IMAGE_TO_VIDEO = "image_to_video"


def installed_models_for(capability: Capability) -> list[dict]:
    """Every *installed* model (image, video, or chat) that has
    `capability`, as `{"kind": "image"|"video"|"chat", "key": ..., "label":
    ...}` dicts. Chat models are always returned for `Capability.CHAT` (every
    installed Ollama tag counts); if Ollama itself is unreachable, chat
    entries are silently omitted rather than raising — this is an advisory
    lookup, not a hard dependency on Ollama being up."""
    results: list[dict] = []
    for kind in ("image", "video"):
        for model in models_download.list_models(kind):
            if model["installed"] and capability.value in (model.get("capabilities") or []):
                results.append({"kind": kind, "key": model["key"], "label": model["label"]})

    if capability == Capability.CHAT:
        try:
            for model in models_download.list_chat_models():
                results.append({"kind": "chat", "key": model["key"], "label": model["label"]})
        except models_download.OllamaUnavailableError:
            pass

    return results
