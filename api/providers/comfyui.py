"""Thin, typed wrapper over ComfyUI's HTTP API — the one place this app's
prompt-submit/poll/fetch/interrupt logic lives. Before this, image_models.py
and video_models.py each reimplemented the same POST /prompt → poll
/history/{id} → GET /view sequence, with subtly different poll intervals,
timeouts, and hardcoded client_id strings ("jinxweb" vs "jinxweb-video" —
nothing in this app actually depended on them being distinct, since no
websocket progress relay exists yet, so this collapses them to one).

The `_workflow()` graph builders themselves stay in image_models.py /
video_models.py (model/operation-specific) — this class only owns the
mechanical HTTP plumbing around whatever graph dict it's handed. See
ARCHITECTURE.md, "Orchestration".
"""
import time
from collections.abc import Callable

import requests

from api.config import COMFYUI_URL
from api.providers import ProviderConfigurationError, ProviderTimeoutError, ProviderUnavailableError

_CLIENT_ID = "jinxweb"

# Exported so callers that lose the exception itself across an async
# boundary (e.g. api/main.py's chat-visuals polling, which only sees a job's
# `error` string, not the ProviderTimeoutError that produced it) can still
# distinguish "timed out" from any other failure without re-parsing a
# free-form message — check against this constant instead of a duplicated
# literal that could drift out of sync with the one below.
TIMEOUT_MESSAGE = "ComfyUI did not finish rendering in time"


class ComfyUIProvider:
    def __init__(self, base_url: str = COMFYUI_URL, client_id: str = _CLIENT_ID):
        self.base_url = base_url
        self.client_id = client_id

    def require_nodes(self, required: set[str] | frozenset[str]) -> None:
        """Fail clearly before queueing when a workflow needs unavailable nodes."""
        if not required:
            return
        try:
            res = requests.get(f"{self.base_url}/object_info", timeout=10)
            res.raise_for_status()
        except requests.RequestException as e:
            raise ProviderUnavailableError(f"could not reach ComfyUI: {e}") from e
        available = res.json()
        missing = sorted(required - set(available if isinstance(available, dict) else {}))
        if missing:
            raise ProviderConfigurationError(
                "ComfyUI is missing nodes required for regional LoRAs: " + ", ".join(missing)
            )

    def submit_workflow(self, graph: dict) -> str:
        """POSTs a workflow graph, returns the prompt_id ComfyUI assigned it."""
        try:
            res = requests.post(
                f"{self.base_url}/prompt", json={"prompt": graph, "client_id": self.client_id}, timeout=10,
            )
            res.raise_for_status()
        except requests.RequestException as e:
            raise ProviderUnavailableError(f"could not reach ComfyUI: {e}") from e
        return res.json()["prompt_id"]

    def poll_history(
        self,
        prompt_id: str,
        timeout: float,
        poll_interval: float = 2.0,
        on_tick: Callable[[], bool] | None = None,
    ) -> dict | None:
        """Blocks until `prompt_id` shows up in ComfyUI's /history, returning
        its history entry. Raises `ProviderTimeoutError` if `timeout` elapses
        first. If `on_tick` is given, it's called once per poll (before the
        HTTP request); if it returns True, polling stops immediately and this
        returns `None` instead of raising — this module has no opinion on
        what "stopped early" means (cancellation, or anything else); that's
        the caller's call, not this HTTP-plumbing layer's."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if on_tick and on_tick():
                return None
            try:
                res = requests.get(f"{self.base_url}/history/{prompt_id}", timeout=10)
                res.raise_for_status()
            except requests.RequestException as e:
                raise ProviderUnavailableError(f"could not reach ComfyUI: {e}") from e
            data = res.json()
            if prompt_id in data:
                return data[prompt_id]
            time.sleep(poll_interval)
        raise ProviderTimeoutError(TIMEOUT_MESSAGE)

    def fetch_output_bytes(self, filename: str, subfolder: str, type_: str) -> bytes:
        try:
            res = requests.get(
                f"{self.base_url}/view",
                params={"filename": filename, "subfolder": subfolder, "type": type_},
                timeout=60,
            )
            res.raise_for_status()
        except requests.RequestException as e:
            raise ProviderUnavailableError(f"could not reach ComfyUI: {e}") from e
        return res.content

    def upload_image(self, image_bytes: bytes, filename: str = "jinxweb-start.png", type_: str = "input") -> str:
        """Uploads a source image to ComfyUI's input store, returns the
        filename to reference from a LoadImage node."""
        try:
            res = requests.post(
                f"{self.base_url}/upload/image",
                files={"image": (filename, image_bytes, "image/png")},
                data={"type": type_},
                timeout=30,
            )
            res.raise_for_status()
        except requests.RequestException as e:
            raise ProviderUnavailableError(f"could not reach ComfyUI: {e}") from e
        return res.json()["name"]

    def interrupt(self) -> None:
        """Best-effort: stops whatever ComfyUI is currently executing.
        ComfyUI's API doesn't scope this to a specific prompt_id — safe to
        call unconditionally in this app because JOB_CONCURRENCY caps
        ComfyUI-backed jobs at 1 concurrent job (see job_runner.py), so
        "whatever is currently executing" is always the one job being
        cancelled. Never raises — a failed best-effort cancel shouldn't stop
        the caller from finishing the cancellation on its own side."""
        try:
            requests.post(f"{self.base_url}/interrupt", timeout=10)
        except requests.RequestException:
            pass

    def dequeue(self, prompt_id: str) -> None:
        """Best-effort: removes `prompt_id` from ComfyUI's queue if it hadn't
        started executing yet — covers a job cancelled while still waiting
        behind another one in ComfyUI's own queue, distinct from
        `interrupt`'s already-executing case. Never raises."""
        try:
            requests.post(f"{self.base_url}/queue", json={"delete": [prompt_id]}, timeout=10)
        except requests.RequestException:
            pass

    def free(self, unload_models: bool = True, free_memory: bool = True) -> None:
        """Best-effort: unloads ComfyUI's currently loaded models. Not just a
        Phase 8 idle-unload nicety — this is load-bearing for correctness of
        cancellation itself: confirmed via manual smoke test (Phase 1) that
        leaving a model loaded after interrupting it mid-sampling corrupts
        ComfyUI-TeaCache's cross-execution `previous_residual` cache for
        every *subsequent* job on that model, until the model is reloaded
        clean. Never raises."""
        try:
            requests.post(
                f"{self.base_url}/free",
                json={"unload_models": unload_models, "free_memory": free_memory},
                timeout=30,
            )
        except requests.RequestException:
            pass
