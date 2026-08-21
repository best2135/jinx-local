"""Deterministic local routing for image-capable chat turns.

This is intentionally a small lexical router rather than a second model call.
The chat model remains responsible for conversation; this module only decides
whether a clearly visual request should enter the existing local image job.
"""

from dataclasses import dataclass
import re
from typing import Literal

ImageIntentRoute = Literal["chat", "image_generate", "image_edit"]
ImageMode = Literal["auto", "chat", "image_generate", "image_edit"]


@dataclass(frozen=True)
class ImageIntent:
    route: ImageIntentRoute
    reason: str


_EDIT_RE = re.compile(
    r"\b(?:edit|modify|change|redesign|restyle|retouch|transform|rework|alter|"
    r"remove|replace|erase|improve|fix|turn\s+(?:this|it)|make\s+(?:this|it))\b",
    re.IGNORECASE,
)
_EDIT_OBJECT_RE = re.compile(
    r"\b(?:background|spacing|hierarchy|layout|style|anime|watercolor|illustration|"
    r"portrait|product|image|picture|screenshot|ui|design)\b",
    re.IGNORECASE,
)
_REFERENCE_RE = re.compile(r"\b(?:this|it|that)\b", re.IGNORECASE)
_GENERATE_RE = re.compile(
    r"\b(?:generate|create|make|draw|design|visuali[sz]e|render|illustrate|paint|"
    r"produce|compose)\b",
    re.IGNORECASE,
)
_VISUAL_OBJECT_RE = re.compile(
    r"\b(?:image|picture|illustration|diagram|mockup|portrait|scene|artwork|logo|"
    r"poster|wallpaper|photo|avatar|character|city|landscape|room|cat|robot|"
    r"accretion\s+disk|landing\s+page)\b",
    re.IGNORECASE,
)
_EXPLANATION_RE = re.compile(
    r"\b(?:what\s+is|how\s+(?:do|does|are|is)|should\s+i|explain|difference\s+between|"
    r"meaning\s+of|tell\s+me\s+about|can\s+you\s+explain)\b",
    re.IGNORECASE,
)


def route_image_intent(
    message: str,
    *,
    has_attachments: bool = False,
    explicit_mode: ImageMode = "auto",
) -> ImageIntent:
    """Return the smallest useful route for one chat submission.

    Explicit composer modes win. In automatic mode an attached image turns a
    clear modification request into ``image_edit``; otherwise attachments stay
    ordinary chat context. Explanatory questions are deliberately excluded
    from generation even when they mention image terminology.
    """

    mode = explicit_mode if explicit_mode in {"auto", "chat", "image_generate", "image_edit"} else "auto"
    if mode == "chat":
        return ImageIntent("chat", "explicit chat mode")
    if mode == "image_edit":
        return ImageIntent("image_edit" if has_attachments else "chat", "explicit edit mode")
    if mode == "image_generate":
        return ImageIntent(
            "image_edit" if has_attachments else "image_generate",
            "explicit create-image mode" if not has_attachments else "attached image in create-image mode",
        )

    normalized = " ".join((message or "").strip().split())
    if not normalized:
        return ImageIntent("chat", "empty message")

    if has_attachments and _EDIT_RE.search(normalized) and (
        _EDIT_OBJECT_RE.search(normalized) or _REFERENCE_RE.search(normalized)
    ):
        return ImageIntent("image_edit", "attached image plus modification language")

    if _EXPLANATION_RE.search(normalized):
        return ImageIntent("chat", "explanatory question")

    if _GENERATE_RE.search(normalized) and _VISUAL_OBJECT_RE.search(normalized):
        return ImageIntent("image_edit" if has_attachments else "image_generate", "visual creation language")

    return ImageIntent("chat", "no unambiguous image request")
