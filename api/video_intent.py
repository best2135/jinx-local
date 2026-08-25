"""Deterministic local routing for explicit video-generation chat turns."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class VideoIntent:
    generate: bool
    reason: str


_GENERATE_RE = re.compile(
    r"\b(?:generate|create|make|render|produce|animate|film|compose)\b",
    re.IGNORECASE,
)
_VIDEO_OBJECT_RE = re.compile(
    r"\b(?:video|clip|animation|movie|film|motion\s+sequence|moving\s+scene)\b",
    re.IGNORECASE,
)
_EXPLANATION_RE = re.compile(
    r"\b(?:what\s+is|how\s+(?:do|does|are|is)|explain|difference\s+between|"
    r"tell\s+me\s+about)\b",
    re.IGNORECASE,
)


def route_video_intent(message: str, *, explicit: bool = False) -> VideoIntent:
    if explicit:
        return VideoIntent(True, "explicit create-video mode")
    normalized = " ".join((message or "").strip().split())
    if not normalized:
        return VideoIntent(False, "empty message")
    if _EXPLANATION_RE.search(normalized):
        return VideoIntent(False, "explanatory question")
    if _GENERATE_RE.search(normalized) and _VIDEO_OBJECT_RE.search(normalized):
        return VideoIntent(True, "video creation language")
    return VideoIntent(False, "no unambiguous video request")
