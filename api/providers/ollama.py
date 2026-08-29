"""Thin facade over Ollama's HTTP API. `chat` wraps the existing, untouched
chat-calling logic in api/llm.py (`_call_local`) — that module's think-tag
stripping and reasoning-model retry logic stay exactly as they are, this only
adds a typed-exception translation layer at the boundary, for the same
reason ComfyUIProvider exists: a caller catching `ProviderUnavailableError`
shouldn't need to know whether the failure came from `requests` (ComfyUI) or
`urllib` (Ollama, via llm.py). `pull` is new here — it replaces the raw
`requests.post(f"{LOCAL_LLM_URL}/api/pull", ...)` streaming call that used to
live directly in models_download.py.

The model lifecycle methods use only Ollama's supported local API endpoints:
``/api/tags`` for the content digest, ``/api/show`` for model metadata, and
``/api/delete`` for provider-owned removal. Jinx never walks or unlinks
Ollama's shared content-addressed store. See ARCHITECTURE.md, "Models and
LoRAs".
"""
import json
import urllib.error
from collections.abc import Iterator

import requests

from api import llm
from api.config import LOCAL_LLM_URL
from api.providers import ProviderConfigurationError, ProviderUnavailableError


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

    def tags(self) -> list[dict]:
        """Return Ollama's installed model records from ``/api/tags``."""

        try:
            response = requests.get(f"{LOCAL_LLM_URL.rstrip('/')}/api/tags", timeout=5)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise ProviderUnavailableError("could not reach Ollama's model registry") from exc
        except ValueError as exc:
            raise ProviderConfigurationError("Ollama returned invalid model registry JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
            raise ProviderConfigurationError("Ollama returned an invalid model registry response")
        return [item for item in payload["models"] if isinstance(item, dict)]

    def show(self, tag: str) -> dict:
        """Return supported model metadata from Ollama's ``/api/show``."""

        try:
            response = requests.post(
                f"{LOCAL_LLM_URL.rstrip('/')}/api/show",
                json={"model": tag, "verbose": False},
                timeout=10,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise ProviderUnavailableError("could not read Ollama model metadata") from exc
        except ValueError as exc:
            raise ProviderConfigurationError("Ollama returned invalid model metadata JSON") from exc
        if not isinstance(payload, dict):
            raise ProviderConfigurationError("Ollama returned an invalid model metadata response")
        return payload

    def delete(self, tag: str) -> None:
        """Request provider-owned model deletion through ``/api/delete``."""

        try:
            response = requests.delete(
                f"{LOCAL_LLM_URL.rstrip('/')}/api/delete",
                json={"model": tag},
                timeout=30,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise ProviderUnavailableError("could not remove the Ollama model") from exc
