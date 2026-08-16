"""Thin facade over Ollama's HTTP API. `chat` wraps the existing, untouched
chat-calling logic in api/llm.py (`_call_local`) — that module's think-tag
stripping and reasoning-model retry logic stay exactly as they are, this only
adds a typed-exception translation layer at the boundary, for the same
reason ComfyUIProvider exists: a caller catching `ProviderUnavailableError`
shouldn't need to know whether the failure came from `requests` (ComfyUI) or
`urllib` (Ollama, via llm.py). `pull` is new here — it replaces the raw
`requests.post(f"{LOCAL_LLM_URL}/api/pull", ...)` streaming call that used to
live directly in models_download.py.

Ollama tag discovery (`GET /api/tags`) deliberately stays in
models_download.py, not here — see ORCHESTRATION_PLAN.md §7's capability
section: chat-model discovery is a different concern (installed-model
listing) from the chat/pull operations this class wraps. See
ORCHESTRATION_PLAN.md §7.
"""
import json
import urllib.error
from collections.abc import Iterator

import requests

from api import llm
from api.config import LOCAL_LLM_URL
from api.providers import ProviderUnavailableError


class OllamaProvider:
    def chat(self, history_turns: list[dict], latest_message: str, system_prompt: str, model: str) -> str:
        """Blocking. See api/llm.py's `_call_local` for the actual request
        shape/retry behavior — this only translates a connection/HTTP
        failure into the shared provider exception type."""
        try:
            return llm._call_local(history_turns, latest_message, system_prompt, model)
        except urllib.error.URLError as e:
            raise ProviderUnavailableError(f"could not reach Ollama: {e}") from e

    def pull(self, tag: str) -> Iterator[dict]:
        """Streams Ollama's own progress objects
        (`{"status": ..., "completed": ..., "total": ...}` per line) while it
        downloads `tag`. Raises `RuntimeError` on an in-stream
        `{"error": ...}` line (same as before this refactor — a
        successfully-started pull that fails partway through isn't a
        provider-unavailable condition), or `ProviderUnavailableError` if the
        request itself couldn't be made."""
        try:
            res = requests.post(f"{LOCAL_LLM_URL}/api/pull", json={"name": tag, "stream": True}, stream=True, timeout=None)
            res.raise_for_status()
        except requests.RequestException as e:
            raise ProviderUnavailableError(f"could not reach Ollama: {e}") from e
        with res:
            for line in res.iter_lines():
                if not line:
                    continue
                data = json.loads(line)
                if data.get("error"):
                    raise RuntimeError(data["error"])
                yield data
