"""Local-LLM prompt enhancement for image/video generation.

Every prompt that reaches ComfyUI (plain /image, /video, /video/chain, the
upscale re-prompt, and chat visuals' auto-written scene prompt) is rewritten
here first, unconditionally — there is no setting to skip it. The rewrite
runs on the same local Ollama server chat already uses (see api/llm.py), so
this stays within the app's fully-local guarantee; it never calls out to
anything else.

Deliberately pinned to `_ENHANCER_MODEL` below rather than reading
`config.LOCAL_LLM_MODEL` — the enhancer must keep working the same way
regardless of which chat model the user has selected as their default, so
it doesn't drift if that setting changes. qwen3.5:9b must be pulled in
Ollama for this to work; it's the same model config.LOCAL_LLM_MODEL
defaults to, so a stock install already has it.
"""
from api.llm import _call_local

_ENHANCER_MODEL = "qwen3.5:9b"

_SYSTEM_PROMPTS = {
    "image": (
        "You are a prompt engineer for a local text-to-image diffusion model. Rewrite "
        "the user's prompt into a single, detailed generation prompt: concrete subject, "
        "setting, lighting, composition, and artistic style, filling in reasonable detail "
        "the user left implicit. Preserve the user's exact intent and any explicit "
        "constraints (subject, count, pose, text, etc.) exactly — never invent a new "
        "subject or contradict what was asked. If the prompt is already long or specific, "
        "make only minor additions and keep the original wording — including any weighting "
        "syntax like (word:1.3) or {word} — verbatim rather than rephrasing it. Reply with "
        "ONLY the rewritten prompt as plain comma-separated text — no quotes, preamble, "
        "explanation, or markdown."
    ),
    "video": (
        "You are a prompt engineer for a local text-to-video diffusion model. Rewrite "
        "the user's prompt into a single, detailed generation prompt: concrete subject, "
        "setting, lighting, and camera motion/pacing, filling in reasonable detail the "
        "user left implicit. Preserve the user's exact intent and any explicit "
        "constraints exactly — never invent a new subject or contradict what was asked. "
        "If the prompt is already long or specific, make only minor additions and keep "
        "the original wording — including any weighting syntax like (word:1.3) or "
        "{word} — verbatim rather than rephrasing it. Reply with ONLY the rewritten "
        "prompt as plain comma-separated text — no quotes, preamble, explanation, or "
        "markdown."
    ),
}


def enhance_prompt(prompt: str, kind: str) -> str:
    """Blocking — call off the event loop, same as the ComfyUI calls it feeds
    into. Returns `prompt` unchanged if it's blank (nothing to enhance, e.g.
    upscale's optional re-prompt) or if the local Ollama call fails for any
    reason — generation must not hard-fail just because the enhancement step
    couldn't reach Ollama."""
    prompt = prompt.strip()
    if not prompt:
        return prompt
    try:
        enhanced = _call_local([], prompt, _SYSTEM_PROMPTS[kind], _ENHANCER_MODEL)
    except Exception as exc:
        print(f"[api/prompt_enhancer] enhancement failed, using raw prompt: {exc}")
        return prompt
    return enhanced.strip() or prompt
