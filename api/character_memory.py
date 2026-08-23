"""Bounded local metadata extraction for character titles and durable notes."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from api import character_store, db
from api.config import LOCAL_LLM_TIMEOUT
from api.llm import _THINK_RE, _post_local_chat

_SENSITIVE_RE = re.compile(
    r"(?:password|passcode|api[_ -]?key|access[_ -]?token|private[_ -]?key|secret\s*[:=]|-----BEGIN)",
    re.IGNORECASE,
)
_TRANSIENT_RE = re.compile(
    r"https?://|\b(?:today|tonight|yesterday|tomorrow|currently|latest|breaking|"
    r"weather|forecast|stock price|score|standings|news)\b",
    re.IGNORECASE,
)


def _safe_title(value: object) -> str | None:
    text = str(value or "").splitlines()[0].strip().strip("\"'“”‘’ ")[:60].strip()
    return text or None


def _safe_scene_summary(value: object) -> str | None:
    text = str(value or "").strip()[:900]
    if not text or _SENSITIVE_RE.search(text):
        return None
    return text


def _safe_note(candidate: object, allowed_replace_ids: set[str]) -> dict[str, str | None] | None:
    if not isinstance(candidate, dict):
        return None
    note_type = str(candidate.get("type") or "").strip().casefold()
    if note_type not in {"memory", "lore"}:
        return None
    try:
        normalized = character_store.normalize_note_fields(candidate, note_type=note_type)
    except ValueError:
        return None
    content = normalized["content"]
    if _SENSITIVE_RE.search(content) or _TRANSIENT_RE.search(content):
        return None
    replace_id = str(candidate.get("replace_id") or "").strip() or None
    if replace_id not in allowed_replace_ids:
        replace_id = None
    return {**normalized, "replace_id": replace_id}


async def extract_title_and_memory(
    *,
    user_id: str,
    session_id: str,
    character: dict[str, Any],
    user_message: str,
    assistant_reply: str,
    model: str,
    first_turn: bool,
    previous_scene_summary: str | None = None,
) -> tuple[str | None, bool, str | None]:
    """Return ``(title, memory_changed, scene_summary)``; all failures are
    intentionally soft. ``scene_summary`` is the rolling short-term "what's
    happening right now" state (api/db.py's chat_sessions.scene_summary) —
    distinct from the durable memory/lore notes below, which deliberately
    exclude transient scene detail so it needs its own carrier."""
    notes = await character_store.list_notes(character["id"], user_id) or []
    auto_notes = [note for note in notes if note["auto_generated"]]
    replace_ids = {note["id"] for note in auto_notes}
    candidates = [
        {
            "id": note["id"],
            "type": note["type"],
            "content": note["content"],
        }
        for note in auto_notes[-12:]
    ]
    prompt = (
        "Extract private local conversation metadata. Reply with exactly one JSON object and no markdown. "
        "Save at most two durable notes. Durable means a stable user preference, relationship fact, character fact, "
        "or world rule likely to matter later. Never save greetings, credentials, secrets, URLs, raw tool output, "
        "or current/transient facts such as news, weather, prices, scores, or schedules. Use replace_id only when a "
        "new note supersedes one of the supplied automatic note IDs; otherwise use null. Separately, update the "
        "scene summary: one short paragraph (2-3 sentences max) describing what is happening RIGHT NOW — the "
        "setting, who is present, the immediate physical situation, and any unresolved action. This is exactly "
        "the kind of current/transient detail the durable notes must NOT contain, so it belongs only in "
        "scene_summary. Rewrite it fresh from the previous scene summary plus this exchange; do not just append.\n\n"
        f"Character: {character['name']}\n"
        f"Existing automatic notes: {json.dumps(candidates, ensure_ascii=False)}\n"
        f"Previous scene summary: {(previous_scene_summary or 'none yet').strip()[:900]}\n"
        f"User: {user_message[:2_000]}\n"
        f"Assistant: {assistant_reply[:3_000]}\n\n"
        "JSON shape: {\"title\": string|null, \"notes\": [{\"type\": \"memory\"|\"lore\", "
        "\"title\": string, \"keywords\": string, \"content\": string, \"replace_id\": string|null}], "
        "\"scene_summary\": string}. "
        + (
            "Create a concise 3-6 word conversation title."
            if first_turn
            else "Set title to null because this is not the first turn."
        )
    )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "format": {
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "notes", "scene_summary"],
            "properties": {
                "title": {"type": ["string", "null"]},
                "notes": {
                    "type": "array",
                    "maxItems": 2,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["type", "title", "keywords", "content", "replace_id"],
                        "properties": {
                            "type": {"enum": ["memory", "lore"]},
                            "title": {"type": "string"},
                            "keywords": {"type": "string"},
                            "content": {"type": "string"},
                            "replace_id": {"type": ["string", "null"]},
                        },
                    },
                },
                "scene_summary": {"type": "string"},
            },
        },
        "options": {"temperature": 0.1, "num_predict": 400},
    }
    try:
        body = await asyncio.wait_for(
            _post_local_chat(payload, model, min(20.0, LOCAL_LLM_TIMEOUT)),
            timeout=min(25.0, LOCAL_LLM_TIMEOUT + 5),
        )
        raw = _THINK_RE.sub("", str((body.get("message") or {}).get("content") or "")).strip()
        parsed = json.loads(raw)
        if not isinstance(parsed, dict) or set(parsed).difference({"title", "notes", "scene_summary"}):
            raise ValueError("metadata response has an invalid shape")
        raw_notes = parsed.get("notes")
        if not isinstance(raw_notes, list):
            raise ValueError("metadata notes must be a list")
    except Exception as exc:
        print(f"[api/character-memory] metadata skipped: {type(exc).__name__}")
        return None, False, None

    title = _safe_title(parsed.get("title")) if first_turn else None
    scene_summary = _safe_scene_summary(parsed.get("scene_summary"))
    changed = False
    for raw_note in raw_notes[:2]:
        note = _safe_note(raw_note, replace_ids)
        if note is None:
            continue
        try:
            changed = (
                await asyncio.to_thread(
                    db.save_auto_character_note,
                    character["id"],
                    user_id,
                    note_type=str(note["type"]),
                    title=str(note["title"]),
                    keywords=str(note["keywords"]),
                    content=str(note["content"]),
                    normalized_hash=str(note["normalized_hash"]),
                    source_session_id=session_id,
                    replace_id=note["replace_id"],
                )
                or changed
            )
        except Exception as exc:
            print(f"[api/character-memory] note save skipped: {type(exc).__name__}")
    return title, changed, scene_summary
