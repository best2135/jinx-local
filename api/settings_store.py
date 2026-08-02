"""User-editable assistant settings (name, system prompt) — thin async
wrappers around db.py's sync sqlite3 calls, same shape as chat_store.py.
"""
import asyncio
from pathlib import Path

from api import db

DEFAULT_NAME = "Jinx"
_DEFAULT_SYSTEM_PROMPT = (Path(__file__).resolve().parent / "web_system_prompt.txt").read_text(
    encoding="utf-8"
).strip()

_NAME_KEY = "assistant_name"
_PROMPT_KEY = "system_prompt"


async def ensure_defaults():
    await asyncio.to_thread(
        db.seed_setting_defaults,
        {_NAME_KEY: DEFAULT_NAME, _PROMPT_KEY: _DEFAULT_SYSTEM_PROMPT},
    )


async def get_assistant_settings() -> dict:
    values = await asyncio.to_thread(db.get_settings, [_NAME_KEY, _PROMPT_KEY])
    return {
        "name": values.get(_NAME_KEY, DEFAULT_NAME),
        "system_prompt": values.get(_PROMPT_KEY, _DEFAULT_SYSTEM_PROMPT),
    }


async def set_assistant_settings(name: str, system_prompt: str):
    await asyncio.to_thread(db.set_settings, {_NAME_KEY: name, _PROMPT_KEY: system_prompt})


def render_system_prompt(name: str, system_prompt: str) -> str:
    return system_prompt.replace("{{name}}", name)
