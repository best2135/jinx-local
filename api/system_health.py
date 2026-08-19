"""Read-only host telemetry — originally the mobile app's System Health
screen, now also the web app's header widget (see ORCHESTRATION_PLAN.md
Phase 6; the actual HTTP-layer split lives in the two Next.js routes,
src/app/api/system/health and .../health/web).

GPU stats shell out to `nvidia-smi`. Container reachability reuses each
service's own existing health surface (the same ones compose.yaml's
healthchecks already hit) instead of mounting a Docker socket into `api` —
this keeps the endpoint strictly read-only with no new host privileges.

Disk telemetry is two things, both Linux-only (`/proc`, no subprocess):
space via `shutil.disk_usage` (same numbers `df -h` reports), and live I/O
throughput/%util via `/proc/diskstats` deltas between two calls (same
numbers `iostat` reports, computed the same way `iostat` itself does — two
snapshots of the kernel's cumulative per-device counters, divided by the
elapsed time between them). A path is resolved to the *actual* block device
that owns it by longest-prefix match against `/proc/mounts`, not by
`os.stat().st_dev` — btrfs subvolumes, overlayfs, and bind mounts can report
a synthetic `st_dev` that doesn't correspond to any real entry in
`/proc/diskstats`, silently mismatching the device this is supposed to be
measuring.
"""
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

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


# The two disks that actually fill up on this app: ComfyUI's model checkpoints
# (COMFYUI_MODELS_DIR, can be tens of GB per model) and this service's own
# generated images/videos (api/data). Reported per-mount, grouped by whichever
# filesystem actually owns each path — two configured paths landing on the
# same disk (the common non-Docker-dev case) collapse into one entry, same as
# `df -h` would.
_DISK_PATHS = {
    "models": Path(config.COMFYUI_MODELS_DIR),
    "generations": Path(__file__).resolve().parent / "data",
}

_MOUNTS_PATH = Path("/proc/mounts")
_DISKSTATS_PATH = Path("/proc/diskstats")
# reads_completed, reads_merged, sectors_read, ms_reading,
# writes_completed, writes_merged, sectors_written, ms_writing,
# ios_in_progress, ms_doing_io, weighted_ms_doing_io — see
# https://www.kernel.org/doc/Documentation/iostats.txt. Sectors are always
# 512 bytes here regardless of the device's real physical sector size.
_SECTOR_BYTES = 512


def _existing_ancestor(path: Path) -> Path:
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    return Path("/")


def _find_mount(path: Path) -> tuple[str, str] | None:
    """Returns (device, mount_point) for whichever `/proc/mounts` entry owns
    `path`, via the same longest-prefix match `df`/`findmnt` use — the root
    mount ("/") always matches since every absolute path starts with "/",
    so it's the fallback once every more specific candidate is ruled out.
    Deliberately not `os.stat(path).st_dev`: that's a fine *identity* for
    "are these two paths on the same filesystem" (get_disk_stats groups by
    the mount_point string this returns, which has the same property), but
    not a reliable route to a real block device — btrfs subvolumes and
    overlayfs mint their own synthetic st_dev with no corresponding entry in
    `/proc/diskstats`, so I/O counters would silently never match."""
    resolved = str(path.resolve())
    best: tuple[str, str] | None = None
    try:
        with _MOUNTS_PATH.open() as f:
            for line in f:
                parts = line.split()
                if len(parts) < 2:
                    continue
                device, mount_point = parts[0], parts[1]
                if resolved == mount_point or resolved.startswith(mount_point.rstrip("/") + "/"):
                    if best is None or len(mount_point) > len(best[1]):
                        best = (device, mount_point)
    except OSError:
        return None
    return best


def _diskstats_device_name(device: str) -> str | None:
    """`/proc/mounts`'s device column is a path (`/dev/sda2`, or a symlink
    like `/dev/mapper/vg-root`) — `/proc/diskstats` keys its rows by the
    kernel's short device name (`sda2`, `dm-0`) instead, so this resolves
    any symlink and strips the `/dev/` prefix. Returns None for a source
    that isn't a real block device (overlay, tmpfs, a network filesystem),
    which just means no I/O counters are available for it."""
    if not device.startswith("/dev/"):
        return None
    real = Path(device).resolve()
    return real.name if str(real).startswith("/dev/") else None


def _read_diskstats() -> dict[str, list[int]]:
    stats: dict[str, list[int]] = {}
    try:
        with _DISKSTATS_PATH.open() as f:
            for line in f:
                parts = line.split()
                if len(parts) < 14:
                    continue
                stats[parts[2]] = [int(x) for x in parts[3:14]]
    except OSError:
        pass
    return stats


# device name -> (monotonic timestamp, raw /proc/diskstats counters) from the
# previous get_disk_stats() call — I/O rates are a delta between two samples,
# same as `iostat` itself computes them. No rates on the very first call ever
# made (nothing to diff against yet); every call after that is live.
_prev_io: dict[str, tuple[float, list[int]]] = {}


def get_disk_stats() -> list[dict]:
    diskstats = _read_diskstats()
    now = time.monotonic()

    groups: dict[str, dict] = {}
    for label, path in _DISK_PATHS.items():
        mount = _find_mount(_existing_ancestor(path))
        if mount is None:
            continue
        device, mount_point = mount
        groups.setdefault(mount_point, {"device": device, "sources": []})["sources"].append(label)

    disks = []
    for mount_point, info in groups.items():
        try:
            usage = shutil.disk_usage(mount_point)
        except OSError:
            continue
        used_bytes = usage.total - usage.free

        entry = {
            "mount": mount_point,
            "device": info["device"],
            "sources": info["sources"],
            "total_gb": round(usage.total / 1024**3, 1),
            "used_gb": round(used_bytes / 1024**3, 1),
            "used_pct": round(used_bytes / usage.total * 100) if usage.total else 0,
            "read_kb_s": 0.0,
            "write_kb_s": 0.0,
            "reads_per_sec": 0.0,
            "writes_per_sec": 0.0,
            "util_pct": 0.0,
        }

        dev_name = _diskstats_device_name(info["device"])
        raw = diskstats.get(dev_name) if dev_name else None
        if raw is not None:
            prev = _prev_io.get(dev_name)
            if prev is not None:
                prev_at, prev_raw = prev
                elapsed = now - prev_at
                if elapsed > 0:
                    d_reads, d_sectors_read = raw[0] - prev_raw[0], raw[2] - prev_raw[2]
                    d_writes, d_sectors_written = raw[4] - prev_raw[4], raw[6] - prev_raw[6]
                    d_io_ms = raw[9] - prev_raw[9]
                    entry["reads_per_sec"] = round(d_reads / elapsed, 1)
                    entry["writes_per_sec"] = round(d_writes / elapsed, 1)
                    entry["read_kb_s"] = round(d_sectors_read * _SECTOR_BYTES / 1024 / elapsed, 1)
                    entry["write_kb_s"] = round(d_sectors_written * _SECTOR_BYTES / 1024 / elapsed, 1)
                    entry["util_pct"] = round(min(100.0, d_io_ms / (elapsed * 1000) * 100), 1)
            _prev_io[dev_name] = (now, raw)

        disks.append(entry)
    return disks


_CACHE_TTL_SECONDS = 2.0
_cache: dict | None = None
_cache_at: float = 0.0


def get_health_snapshot() -> dict:
    """`{"gpu": [...], "containers": [...], "disk": [...]}`, cached for
    `_CACHE_TTL_SECONDS` — both mobile's poll and the web widget's ~5s poll
    (plus any advisory VRAM check at job-submission time) share one
    `nvidia-smi` shell, one round of container reachability probes, and one
    round of disk space/`/proc/diskstats` reads instead of re-running them on
    every single request. This also sets the resolution of the live I/O
    rates below — two callers within the same TTL window see the same
    numbers, since there's no new sample to diff against yet. No lock: a
    concurrent request racing past the TTL check just means an occasional
    redundant shell-out, not a correctness bug, and this app has no
    concurrent-request volume that would matter."""
    global _cache, _cache_at
    now = time.monotonic()
    if _cache is not None and now - _cache_at < _CACHE_TTL_SECONDS:
        return _cache
    snapshot = {"gpu": get_gpu_stats(), "containers": get_container_status(), "disk": get_disk_stats()}
    _cache, _cache_at = snapshot, now
    return snapshot
