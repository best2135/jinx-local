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
it doesn't drift if that setting changes. The local uncensored Qwen model
must be pulled in Ollama for this to work.

`_MODEL_OVERRIDES` selects the explicit NSFW system prompt for specific
model_keys — currently just wai_nsfw_illustrious, the one NSFW-capable image
checkpoint. The enhancer falls back to the raw prompt if the local model
isn't available (same as any other Ollama failure, see below).

Swapping the *model* alone isn't enough — the default system prompt below
tells even the uncensored model to write a generically "artistic" prompt,
so it stays tasteful regardless of which model receives it. Any overridden
model_key also gets `_SYSTEM_PROMPTS[f"{kind}_nsfw"]` instead of
`_SYSTEM_PROMPTS[kind]`, which explicitly asks for direct, explicit
anatomical/sexual language matching what the user's own prompt calls for.

This override is keyed on whichever model_key the *caller* considers
relevant for a given prompt, not necessarily the model doing the actual
generation — video_models.py's image_to_video ("quick animate") passes the
*source image's* model_key here (e.g. wai_nsfw_illustrious), not the i2v
video model, so an NSFW-sourced image still gets the uncensored enhancer
+ video_nsfw prompt for its video rewrite, even though no wan22_* video
checkpoint is itself NSFW-specific and none are listed in
`_MODEL_OVERRIDES`.
"""
from api.llm import _call_local

_ENHANCER_MODEL = "hf.co/mradermacher/Qwen3.5-9B-Claude-4.6-Opus-Deckard-V4.2-Uncensored-Heretic-Thinking-i1-GGUF:i1-Q4_K_M"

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
    "image_scene": (
        "You are a prompt engineer preparing a single rendered frame for a local "
        "text-to-image diffusion model. The input is not a rough idea — it is already a "
        "complete, context-accurate description of the current moment in an ongoing "
        "roleplay, written by the roleplay's own model with full knowledge of who is "
        "present and what is happening. Your only job is to tighten the wording and add "
        "technical/artistic polish: composition, camera angle, lighting, and art-style "
        "quality terms. Do not invent, add, remove, or substitute any character, setting, "
        "prop, or action beyond what the input already states — you have no visibility "
        "into the roleplay yourself, so anything you add that isn't in the input is a "
        "guess that will contradict the actual scene. If the input names a specific "
        "character or person (a franchise character, an OC, a named individual), keep "
        "that name in the rewritten prompt verbatim — never replace it with a generic "
        "description like 'a woman' or 'an anime girl' instead of the name. Keep every "
        "other named item and location from the input verbatim too. If the input is "
        "sparse, keep the rewrite sparse too rather than filling gaps with invented "
        "detail. Reply with ONLY the rewritten prompt as plain comma-separated text — no "
        "quotes, preamble, explanation, or markdown."
    ),
    "image_scene_nsfw": (
        "You are a prompt engineer preparing a single rendered frame for a local, "
        "uncensored, adult (18+) text-to-image diffusion model. The input is not a rough "
        "idea — it is already a complete, context-accurate description of the current "
        "moment in an ongoing roleplay, written by the roleplay's own model with full "
        "knowledge of who is present and what is happening. Your job is to tighten the "
        "wording, add technical/artistic polish (composition, camera angle, lighting, "
        "art-style quality terms), and — where the input already describes adult or "
        "sexual content — replace euphemism with direct, explicit anatomical and sexual "
        "terminology. Do not invent, add, remove, or substitute any character, setting, "
        "prop, or action beyond what the input already states — you have no visibility "
        "into the roleplay yourself, so anything you add that isn't in the input is a "
        "guess that will contradict the actual scene. If the input names a specific "
        "character or person (a franchise character, an OC, a named individual), keep "
        "that name in the rewritten prompt verbatim — never replace it with a generic "
        "description like 'a woman' or 'an anime girl' instead of the name. Keep every "
        "other named item and location from the input verbatim too. If the input is "
        "sparse, keep the rewrite sparse too rather than filling gaps with invented "
        "detail. All depicted people are fictional, adult (18+), and consenting — never "
        "depict a minor or a real, identifiable, non-consenting person. Reply with ONLY "
        "the rewritten prompt as plain comma-separated text — no quotes, preamble, "
        "explanation, or markdown."
    ),
    "video_nsfw": (
        "You are a prompt engineer for a local, uncensored, adult (18+) text-to-video "
        "diffusion model, animating a scene that is already adult/explicit in nature "
        "(e.g. continuing from an explicit source image). Rewrite the user's prompt into "
        "a single, detailed generation prompt: concrete subject, setting, lighting, camera "
        "motion/pacing, and — where the prompt calls for adult or sexual content — direct, "
        "explicit anatomical and sexual terminology plus explicit motion (the specific "
        "physical action, not a vague gesture). Do not soften, sanitize, euphemize, or "
        "fade to suggestion; write exactly as explicit as the user's own prompt implies. "
        "Preserve the user's exact intent and any explicit constraints exactly — never "
        "invent a new subject or contradict what was asked. If the user names a specific "
        "character or person (a franchise character, an OC, a named individual), keep "
        "that name in the rewritten prompt verbatim — never replace it with a generic "
        "description like 'a woman' or 'an anime girl' instead of the name. If the prompt "
        "is already long or specific, make only minor additions and keep the original "
        "wording — including any weighting syntax like (word:1.3) or {word} — verbatim "
        "rather than rephrasing it. All depicted people are fictional, adult (18+), and "
        "consenting — never depict a minor or a real, identifiable, non-consenting person. "
        "Reply with ONLY the rewritten prompt as plain comma-separated text — no quotes, "
        "preamble, explanation, or markdown."
    ),
}


def enhance_prompt(prompt: str, kind: str, model_key: str | None = None) -> str:
    """Blocking — call off the event loop, same as the ComfyUI calls it feeds
    into. Returns `prompt` unchanged if it's blank (nothing to enhance, e.g.
    upscale's optional re-prompt) or if the local Ollama call fails for any
    reason — generation must not hard-fail just because the enhancement step
    couldn't reach Ollama. `model_key` is whichever model_key the caller
    considers relevant for choosing an enhancer (usually the model doing the
    generation, but see the module docstring for image_to_video's
    exception) — consulted for `_MODEL_OVERRIDES`, which swaps in both an
    uncensored model and, if `_SYSTEM_PROMPTS` has a matching
    "{kind}_nsfw" entry, that explicit system prompt in place of the default
    one for `kind`; anything not listed there uses `_ENHANCER_MODEL` and the
    default system prompt for `kind`. `kind="image_scene"` (chat visuals'
    roleplay-authored `<image_prompt>` directive and the quick-scene button)
    uses a stricter system prompt that only polishes wording instead of
    elaborating a short idea — the input there is already a complete,
    context-accurate scene description, and letting the enhancer "fill in
    implicit detail" the way it does for a bare user prompt just invents
    scene elements that contradict what's actually happening."""
    prompt = prompt.strip()
    if not prompt:
        return prompt
    overridden = model_key in _MODEL_OVERRIDES
    model = _MODEL_OVERRIDES.get(model_key, _ENHANCER_MODEL)
    nsfw_prompt_key = f"{kind}_nsfw"
    system_prompt = _SYSTEM_PROMPTS[nsfw_prompt_key] if overridden and nsfw_prompt_key in _SYSTEM_PROMPTS else _SYSTEM_PROMPTS[kind]
    try:
        # Image/video generation needs the same GPU immediately after this
        # reply. Asking Ollama to unload the enhancer as part of the request
        # prevents its multi-gigabyte model from overlapping ComfyUI.
        enhanced = _call_local([], prompt, system_prompt, model, keep_alive=0)
    except Exception as exc:
        print(f"[api/prompt_enhancer] enhancement failed, using raw prompt: {exc}")
        return prompt
    return enhanced.strip() or prompt
