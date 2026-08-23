"""Small, deterministic helpers for the in-chat image tool.

The local chat model does not need a provider-specific tool-calling API. When
the user enables visuals, it receives a tiny XML-like protocol and may append
one ``<image_prompt>...</image_prompt>`` directive to a reply. The directive
is removed from the visible reply and becomes an image-generation request.
"""

import re

# The character/chat model is asked for "characters, action, setting, mood,
# camera, lighting, and art direction" in one directive — 400 chars routinely
# cut that mid-sentence before it ever reached the enhancer, which (with no
# other context of its own) then had to invent whatever was missing. See
# prompt_enhancer.py's "image_scene" kind for the other half of that fix.
IMAGE_PROMPT_MAX_LENGTH = 1_200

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


def scene_generation_prompt(
    history: list[dict],
    character: dict | None = None,
    *,
    character_context: str | None = None,
    scene_summary: str | None = None,
) -> str:
    """Build a bounded visual brief from saved chat state, with no fake turn.

    Draws from the current conversation (`history`), the character profile
    and durable memories/lore (`character_context` — pass
    api.character_store.compile_character_context's result; falls back to a
    bare name/role/backstory/style summary when omitted, e.g. for a
    non-character chat), the current scene state (`scene_summary` — see
    api.character_memory's rolling per-session summary), and relevant recent
    events (also `history`). The image pipeline performs its normal local
    prompt-enhancement pass after this. Keeping this step deterministic
    avoids a second LLM call when the user explicitly clicks the scene
    button.
    """

    def compact(value: object, limit: int) -> str:
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        if limit <= 0:
            return ""
        if limit <= 3:
            return text[:limit]
        if len(text) <= limit:
            return text
        first = max(1, (limit - 3) // 2)
        return f"{text[:first]}...{text[-(limit - first - 3):]}"

    identity = compact(character_context, 500) if character_context else ""
    if not identity and character:
        details = [
            compact(character.get("name"), 60),
            compact(character.get("role"), 80),
            compact(character.get("backstory"), 150),
            compact(character.get("style_instructions"), 80),
        ]
        identity = "; ".join(value for value in details if value)

    recent_lines: list[str] = []
    for turn in history[-6:]:
        message = compact(turn.get("message"), 140)
        if not message:
            continue
        role = "User" if turn.get("role") == "USER" else "Character"
        recent_lines.append(f"{role}: {message}")
    recent = " | ".join(recent_lines)

    prefix = "Depict the current roleplay moment as one still image. "
    if identity:
        prefix += f"Character: {identity}. "
    scene_state = compact(scene_summary, 300) if scene_summary else ""
    if scene_state:
        prefix += f"Current scene state: {scene_state}. "
    prefix += "Recent scene: "
    remaining = max(0, IMAGE_PROMPT_MAX_LENGTH - len(prefix))
    return f"{prefix}{compact(recent, remaining)}"[:IMAGE_PROMPT_MAX_LENGTH].strip()
