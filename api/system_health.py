"""Read-only host telemetry — originally the mobile app's System Health
screen, now also the web app's header widget (see ORCHESTRATION_PLAN.md
Phase 6; the actual HTTP-layer split lives in the two Next.js routes,
src/app/api/system/health and .../health/web).

GPU stats shell out to `nvidia-smi`. Container reachability reuses each
service's own existing health surface (the same ones compose.yaml's
healthchecks already hit) instead of mounting a Docker socket into `api` —
this keeps the endpoint strictly read-only with no new host privileges.
"""
import subprocess
import time
import urllib.error
import urllib.request

from api import config

_NVIDIA_SMI_FIELDS = "index,name,utilization.gpu,memory.used,memory.total,temperature.gpu"


def get_gpu_stats() -> list[dict]:
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={_NVIDIA_SMI_FIELDS}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return []

    gpus = []
    for line in result.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 6:
            continue
        index, name, util, vram_used, vram_total, temp = parts
        try:
            gpus.append(
                {
                    "index": int(index),
                    "name": name,
                    "utilization_pct": int(float(util)),
                    "vram_used_mb": int(float(vram_used)),
                    "vram_total_mb": int(float(vram_total)),
                    "temp_c": int(float(temp)),
                }
            )
        except ValueError:
            continue
    return gpus


def _reachable(url: str, timeout: float = 3.0) -> bool:
    try:
        urllib.request.urlopen(url, timeout=timeout)
        return True
    except (urllib.error.URLError, OSError):
        return False


def get_container_status() -> list[dict]:
    return [
        {"name": "ollama", "status": "healthy" if _reachable(f"{config.LOCAL_LLM_URL}/api/tags") else "down"},
        {"name": "comfyui", "status": "healthy" if _reachable(f"{config.COMFYUI_URL}/system_stats") else "down"},
        # api reporting on itself is trivially "healthy" if this code is running at all.
        {"name": "api", "status": "healthy"},
    ]


_CACHE_TTL_SECONDS = 2.0
_cache: dict | None = None
_cache_at: float = 0.0


def get_health_snapshot() -> dict:
    """`{"gpu": [...], "containers": [...]}`, cached for `_CACHE_TTL_SECONDS`
    — both mobile's poll and the web widget's ~5s poll (plus any advisory
    VRAM check at job-submission time) share one `nvidia-smi` shell and one
    round of container reachability probes instead of re-running them on
    every single request. No lock: a concurrent request racing past the TTL
    check just means an occasional redundant shell-out, not a correctness
    bug, and this app has no concurrent-request volume that would matter."""
    global _cache, _cache_at
    now = time.monotonic()
    if _cache is not None and now - _cache_at < _CACHE_TTL_SECONDS:
        return _cache
    snapshot = {"gpu": get_gpu_stats(), "containers": get_container_status()}
    _cache, _cache_at = snapshot, now
    return snapshot
