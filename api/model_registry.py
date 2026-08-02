"""Shared, hot-swappable model registry for image/video generation.

Model definitions live in JSON (api/models/<kind>.json), not Python — adding
or swapping a checkpoint means editing a config entry and dropping the file
into ComfyUI's models folder, never a code change. String values may
reference `${VAR_NAME}` placeholders, resolved from the `substitutions` dict
the caller passes in (callers pass values already resolved by config.py,
so config.py stays the single source of truth for env-var defaults — this
module doesn't read os.environ itself).
"""
import json
from pathlib import Path

_REGISTRY_DIR = Path(__file__).resolve().parent / "models"


def _substitute(value, subs: dict[str, str]):
    if isinstance(value, str):
        for key, val in subs.items():
            value = value.replace(f"${{{key}}}", val)
        return value
    if isinstance(value, dict):
        return {k: _substitute(v, subs) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, subs) for v in value]
    return value


def load_registry(name: str, substitutions: dict[str, str] | None = None) -> dict:
    """Loads api/models/<name>.json. Raises FileNotFoundError / json errors
    loudly — a broken registry file should fail at import time, not produce
    a confusing runtime error on first generation request."""
    path = _REGISTRY_DIR / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if substitutions:
        data = _substitute(data, substitutions)
    return data
