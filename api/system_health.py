"""Read-only host telemetry for the mobile app's System Health screen.

GPU stats shell out to `nvidia-smi`. Container reachability reuses each
service's own existing health surface (the same ones compose.yaml's
healthchecks already hit) instead of mounting a Docker socket into `api` —
this keeps the endpoint strictly read-only with no new host privileges.
"""
import subprocess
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
