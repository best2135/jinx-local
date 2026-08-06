"""Small, deterministic helpers for the in-chat image tool.

The local chat model does not need a provider-specific tool-calling API. When
the user enables visuals, it receives a tiny XML-like protocol and may append
one ``<image_prompt>...</image_prompt>`` directive to a reply. The directive
is removed from the visible reply and becomes an image-generation request.
"""

import re

IMAGE_PROMPT_MAX_LENGTH = 400

_IMAGE_PROMPT_RE = re.compile(r"<image_prompt>\s*(.*?)\s*</image_prompt>", re.IGNORECASE | re.DOTALL)

IMAGE_TOOL_INSTRUCTIONS = """\
Visual generation is available for this turn. You may render one still image
when the user explicitly asks for a visual or when the current roleplay has a
clear scene worth showing. Keep the conversation natural and do not generate
an image on every turn.

If you decide to render, append exactly one directive at the end of your reply:
<image_prompt>self-contained visual prompt with the current characters, action,
setting, mood, camera, lighting, and art direction</image_prompt>

The directive is a private tool instruction: never explain the tag, never show
it to the user, and never put conversational prose inside it. If no image is
useful, omit the directive entirely. Do not include a negative prompt or model
settings; the local image pipeline supplies those.
"""


def add_image_tool_instructions(system_prompt: str) -> str:
    """Append the visual tool contract without changing the user's prompt."""

    return f"{system_prompt.rstrip()}\n\n{IMAGE_TOOL_INSTRUCTIONS}"


def extract_image_prompt(reply: str) -> tuple[str, str | None]:
    """Return ``(visible_reply, image_prompt)`` from a model response.

    Only the last directive is used. This keeps malformed model output from
    accidentally queuing multiple expensive local renders in one turn.
    """

    matches = list(_IMAGE_PROMPT_RE.finditer(reply))
    if not matches:
        return reply.strip(), None

    prompt = matches[-1].group(1).strip()[:IMAGE_PROMPT_MAX_LENGTH]
    visible = _IMAGE_PROMPT_RE.sub("", reply)
    visible = re.sub(r"\n{3,}", "\n\n", visible).strip()
    return visible, prompt or None


def attachment_context(attachment: dict | None) -> str:
    """Describe a persisted attachment to the next chat-model turn."""

    if not attachment or attachment.get("kind") != "image":
        return ""
    model = str(attachment.get("model") or "local image model").strip()
    prompt = str(attachment.get("prompt") or "").strip()
    if not prompt:
        return f"\n[The assistant generated an image with {model}.]"
    return f"\n[The assistant generated an image with {model}. Image prompt: {prompt}]"
