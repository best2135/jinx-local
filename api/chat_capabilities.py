"""Advisory capabilities inferred from installed Ollama chat tags.

Ollama does not expose the workflow-oriented capabilities Jinx needs, so the
model tag is the only portable metadata available at discovery time. These
labels are intentionally advisory: an explicit model choice always wins and
the workflow router still has a safe fallback when a tag is unfamiliar.
"""

from __future__ import annotations


CHAT_MODEL_MARKERS: dict[str, tuple[str, ...]] = {
    "coding": (
        "coder",
        "code",
        "codestral",
        "starcoder",
        "deepseek-coder",
        "qwen2.5-coder",
        "qwen3-coder",
    ),
    "education": ("instruct", "qwen", "llama", "gemma", "mistral", "phi", "deepseek"),
    "roleplay": (
        "roleplay",
        "mythomax",
        "dolphin",
        "nous",
        "hermes",
        "heretic",
        "uncensored",
        "abliterated",
        "noromaid",
        "lumimaid",
        "synthia",
        "midnight-miqu",
    ),
    "open-roleplay": (
        "heretic",
        "uncensored",
        "abliterated",
        "dolphin",
        "nous",
        "hermes",
        "noromaid",
        "lumimaid",
        "synthia",
        "midnight-miqu",
    ),
}

WORKFLOW_PREFERRED_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "coding": ("coding",),
    "roleplay": ("open-roleplay", "roleplay"),
    "education": ("education",),
}


def infer_chat_capabilities(tag: str) -> list[str]:
    """Return stable, display-safe capability labels for an Ollama tag."""

    lowered = tag.casefold()
    capabilities = ["chat"]
    for capability, markers in CHAT_MODEL_MARKERS.items():
        if any(marker in lowered for marker in markers):
            capabilities.append(capability)
    return capabilities
