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

`_MODEL_OVERRIDES` swaps the enhancer model for specific *image* model_keys
(api/models/image.json) — currently just wai_nsfw_illustrious, the one
NSFW-capable checkpoint, since the default aligned qwen3.5:9b can refuse or
sanitize an explicit prompt instead of rewriting it. Both must be pulled in
Ollama for the respective path to work; the enhancer falls back to the raw
prompt if either isn't (same as any other Ollama failure, see below).

Swapping the *model* alone isn't enough — the default system prompt below
tells even the uncensored model to write a generically "artistic" prompt,
so it stays tasteful regardless of which model receives it. Any model_key
in `_MODEL_OVERRIDES` also gets `_SYSTEM_PROMPTS["image_nsfw"]` instead of
`_SYSTEM_PROMPTS["image"]`, which explicitly asks for direct, explicit
anatomical/sexual language matching what the user's own prompt calls for.
"""
from api.llm import _call_local

_ENHANCER_MODEL = "qwen3.5:9b"

_MODEL_OVERRIDES = {
    "wai_nsfw_illustrious": "hf.co/mradermacher/Qwen3.5-9B-Claude-4.6-Opus-Deckard-V4.2-Uncensored-Heretic-Thinking-i1-GGUF:i1-Q4_K_M",
}

_SYSTEM_PROMPTS = {
    "image": (
        "You are a prompt engineer for a local text-to-image diffusion model. Rewrite "
        "the user's prompt into a single, detailed generation prompt: concrete subject, "
        "setting, lighting, composition, and artistic style, filling in reasonable detail "
        "the user left implicit. Preserve the user's exact intent and any explicit "
        "constraints (subject, count, pose, text, etc.) exactly — never invent a new "
        "subject or contradict what was asked. If the user names a specific character or "
        "person (a franchise character, an OC, a named individual), keep that name in the "
        "rewritten prompt verbatim — never replace it with a generic description like "
        "'a woman' or 'an anime girl' instead of the name. If the prompt is already long or specific, "
        "make only minor additions and keep the original wording — including any weighting "
        "syntax like (word:1.3) or {word} — verbatim rather than rephrasing it. Reply with "
        "ONLY the rewritten prompt as plain comma-separated text — no quotes, preamble, "
        "explanation, or markdown."
    ),
    "image_nsfw": (
        "You are a prompt engineer for a local, uncensored, adult (18+) text-to-image "
        "diffusion model. Rewrite the user's prompt into a single, detailed generation "
        "prompt: concrete subject, setting, lighting, composition, pose, and — where the "
        "user's prompt calls for adult or sexual content — direct, explicit anatomical "
        "and sexual terminology. Do not soften, sanitize, euphemize, or fade to suggestion; "
        "write exactly as explicit as the user's own prompt implies. Preserve the user's "
        "exact intent and any explicit constraints (subject, count, pose, text, etc.) "
        "exactly — never invent a new subject or contradict what was asked. If the user "
        "names a specific character or person (a franchise character, an OC, a named "
        "individual), keep that name in the rewritten prompt verbatim — never replace it "
        "with a generic description like 'a woman' or 'an anime girl' instead of the name. "
        "If the prompt is already long or specific, make only minor additions and keep the original "
        "wording — including any weighting syntax like (word:1.3) or {word} — verbatim "
        "rather than rephrasing it. All depicted people are fictional, adult (18+), and "
        "consenting — never depict a minor or a real, identifiable, non-consenting person. "
        "Reply with ONLY the rewritten prompt as plain comma-separated text — no quotes, "
        "preamble, explanation, or markdown."
    ),
    "video": (
        "You are a prompt engineer for a local text-to-video diffusion model. Rewrite "
        "the user's prompt into a single, detailed generation prompt: concrete subject, "
        "setting, lighting, and camera motion/pacing, filling in reasonable detail the "
        "user left implicit. Preserve the user's exact intent and any explicit "
        "constraints exactly — never invent a new subject or contradict what was asked. "
        "If the user names a specific character or person (a franchise character, an OC, "
        "a named individual), keep that name in the rewritten prompt verbatim — never "
        "replace it with a generic description like 'a woman' or 'an anime girl' instead "
        "of the name. If the prompt is already long or specific, make only minor additions and keep "
        "the original wording — including any weighting syntax like (word:1.3) or "
        "{word} — verbatim rather than rephrasing it. Reply with ONLY the rewritten "
        "prompt as plain comma-separated text — no quotes, preamble, explanation, or "
        "markdown."
    ),
}


def enhance_prompt(prompt: str, kind: str, model_key: str | None = None) -> str:
    """Blocking — call off the event loop, same as the ComfyUI calls it feeds
    into. Returns `prompt` unchanged if it's blank (nothing to enhance, e.g.
    upscale's optional re-prompt) or if the local Ollama call fails for any
    reason — generation must not hard-fail just because the enhancement step
    couldn't reach Ollama. `model_key` is the image/video model this prompt
    is generating with (api/models/{image,video}.json) — consulted for
    `_MODEL_OVERRIDES`, which swaps in both an uncensored model and (for
    `kind == "image"`) the explicit `image_nsfw` system prompt; anything not
    listed there uses `_ENHANCER_MODEL` and the default system prompt for
    `kind`."""
    prompt = prompt.strip()
    if not prompt:
        return prompt
    overridden = model_key in _MODEL_OVERRIDES
    model = _MODEL_OVERRIDES.get(model_key, _ENHANCER_MODEL)
    system_prompt = _SYSTEM_PROMPTS["image_nsfw"] if overridden and kind == "image" else _SYSTEM_PROMPTS[kind]
    try:
        enhanced = _call_local([], prompt, system_prompt, model)
    except Exception as exc:
        print(f"[api/prompt_enhancer] enhancement failed, using raw prompt: {exc}")
        return prompt
    return enhanced.strip() or prompt
