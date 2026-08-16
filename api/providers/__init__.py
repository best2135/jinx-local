"""Typed provider boundary — the shared exception vocabulary both providers
raise, so callers (job_runner.py, and any future caller) can catch one
exception hierarchy instead of guessing at raw requests/urllib exception
shapes per call site. See ORCHESTRATION_PLAN.md §7.

Exactly two providers exist and ever will at this scope (`comfyui.py`,
`ollama.py`, see ORCHESTRATION_PLAN.md §7's "explicit pushback") — this is
not a plugin/ABC framework, just a shared exception module.
"""


class ProviderError(Exception):
    """Base class for every typed provider-boundary failure."""


class ProviderUnavailableError(ProviderError):
    """The provider (ComfyUI/Ollama) could not be reached, or rejected the
    request outright — connection refused, DNS failure, or a non-2xx HTTP
    response. Distinct from a timeout: this is "never got a good response",
    not "no response in time"."""


class ProviderTimeoutError(ProviderError, TimeoutError):
    """The provider accepted the request but didn't finish before the
    caller's deadline. Also a builtin `TimeoutError` — existing call sites
    (`api/main.py`'s `/image` route and its chat-visuals equivalents) already
    catch `TimeoutError` to return a 504; multiple inheritance preserves that
    contract instead of requiring every call site to learn a new type."""


class ProviderModelNotFoundError(ProviderError):
    """The provider doesn't have the requested model available. Not yet
    raised anywhere as of Phase 2 — ComfyUI's workflow validation errors
    aren't parsed closely enough to distinguish "model missing" from other
    bad-request causes yet (see ORCHESTRATION_PLAN.md §9/§12, capability
    checks land in a later phase) — defined now so that phase is a pure code
    change, not another exception-hierarchy edit."""
