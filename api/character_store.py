"""Validated, owner-scoped persistence for CrewAI character profiles.

CrewAI's own memory and knowledge stores are deliberately not used. This
module and SQLite are the only durable character-memory source in Jinx.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any
from urllib.parse import urlparse, urlunparse

from api import character_avatars, db, image_loras, image_models, settings_store

IMPORT_SOURCE_BROWSER_CONTEXT_V1 = "browser_context_v1"
MAX_NOTES_PER_TYPE = 24
MAX_CONTEXT_CHARS = 8_000


def _bounded_text(value: object, limit: int, *, required: str | None = None) -> str:
    text = str(value or "").strip()[:limit]
    if required and not text:
        raise ValueError(f"{required} cannot be empty")
    return text


def canonicalize_mcp_url(value: object) -> str:
    raw = _bounded_text(value, 500, required="MCP URL")
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("MCP URLs must use http:// or https://")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("MCP URLs cannot include credentials or fragments")
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = parsed.port
    default_port = (parsed.scheme.lower() == "http" and port == 80) or (
        parsed.scheme.lower() == "https" and port == 443
    )
    netloc = host if port is None or default_port else f"{host}:{port}"
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower(), netloc, path, "", parsed.query, ""))


def normalize_allowed_mcp_urls(values: object) -> list[str]:
    if not isinstance(values, list):
        raise ValueError("allowed MCP URLs must be a list")
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values[:20]:
        url = canonicalize_mcp_url(value)
        if url not in seen:
            seen.add(url)
            normalized.append(url)
    return normalized


def normalize_character_fields(values: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    limits = {
        "name": (80, "name"),
        "role": (160, "role"),
        "goal": (1_000, "goal"),
        "backstory": (3_000, None),
        "style_instructions": (2_000, None),
    }
    normalized: dict[str, Any] = {}
    for field, (limit, required) in limits.items():
        if partial and field not in values:
            continue
        normalized[field] = _bounded_text(values.get(field), limit, required=required)
    if not partial or "model_override" in values:
        model = _bounded_text(values.get("model_override"), 160)
        normalized["model_override"] = model or None
    for field in ("allow_web_search", "allow_web_fetch"):
        if not partial or field in values:
            normalized[field] = values.get(field) is True
    if not partial or "allowed_mcp_urls" in values:
        normalized["allowed_mcp_urls"] = normalize_allowed_mcp_urls(
            values.get("allowed_mcp_urls", [])
        )
    if not partial or "lora_defaults" in values:
        normalized["lora_defaults"] = image_loras.normalize_character_defaults(
            values.get("lora_defaults", {}), image_models.MODEL_CHOICES
        )
    return normalized


def normalized_note_hash(content: str) -> str:
    normalized = re.sub(r"\s+", " ", content).strip().casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def normalize_note_fields(values: dict[str, Any], *, note_type: str | None = None) -> dict[str, str]:
    resolved_type = note_type or _bounded_text(values.get("type"), 16, required="note type")
    if resolved_type not in {"memory", "lore"}:
        raise ValueError("note type must be memory or lore")
    content_limit = 280 if resolved_type == "memory" else 800
    content = _bounded_text(values.get("content"), content_limit, required="note content")
    title = _bounded_text(values.get("title"), 80) or (
        "Memory" if resolved_type == "memory" else "Lore"
    )
    return {
        "type": resolved_type,
        "title": title,
        "keywords": _bounded_text(values.get("keywords"), 120),
        "content": content,
        "normalized_hash": normalized_note_hash(content),
    }


async def create_character(user_id: str, values: dict[str, Any]) -> dict:
    fields = normalize_character_fields(values)
    return await asyncio.to_thread(db.create_character, user_id, **fields)


async def list_characters(user_id: str, include_archived: bool = False) -> list[dict]:
    return await asyncio.to_thread(db.list_characters, user_id, include_archived)


async def get_character(character_id: str, user_id: str) -> dict | None:
    return await asyncio.to_thread(db.get_character, character_id, user_id)


async def update_character(character_id: str, user_id: str, values: dict[str, Any]) -> dict | None:
    fields = normalize_character_fields(values, partial=True)
    lora_defaults = fields.pop("lora_defaults", None)
    if "allowed_mcp_urls" in fields:
        fields["allowed_mcp_urls_json"] = json.dumps(
            fields.pop("allowed_mcp_urls"), separators=(",", ":")
        )
    for field in ("allow_web_search", "allow_web_fetch"):
        if field in fields:
            fields[field] = 1 if fields[field] else 0
    character = await asyncio.to_thread(db.update_character, character_id, user_id, fields)
    if character is None:
        return None
    if lora_defaults is not None:
        updated = await asyncio.to_thread(
            db.replace_character_lora_defaults,
            character_id,
            user_id,
            lora_defaults,
        )
        if not updated:
            return None
        character = await asyncio.to_thread(db.get_character, character_id, user_id)
    return character


async def set_archived(character_id: str, user_id: str, archived: bool) -> dict | None:
    character = await asyncio.to_thread(db.set_character_archived, character_id, user_id, archived)
    if character and archived and await settings_store.get_default_character_id() == character_id:
        await settings_store.set_default_character_id(None)
    return character


async def delete_character(character_id: str, user_id: str) -> bool:
    deleted = await asyncio.to_thread(db.delete_character, character_id, user_id)
    if not deleted:
        return False
    await asyncio.to_thread(character_avatars.delete_avatar_file, character_id)
    if await settings_store.get_default_character_id() == character_id:
        await settings_store.set_default_character_id(None)
    return True


async def list_notes(character_id: str, user_id: str) -> list[dict] | None:
    return await asyncio.to_thread(db.list_character_notes, character_id, user_id)


async def create_note(character_id: str, user_id: str, values: dict[str, Any]) -> dict | None:
    note = normalize_note_fields(values)
    note_type = note.pop("type")
    return await asyncio.to_thread(
        db.create_character_note,
        character_id,
        user_id,
        note_type=note_type,
        **note,
    )


async def update_note(
    character_id: str, note_id: str, user_id: str, values: dict[str, Any]
) -> dict | None:
    existing_notes = await list_notes(character_id, user_id)
    if existing_notes is None:
        return None
    existing = next((note for note in existing_notes if note["id"] == note_id), None)
    if existing is None:
        return None
    note = normalize_note_fields(values, note_type=existing["type"])
    note.pop("type")
    return await asyncio.to_thread(
        db.update_character_note,
        character_id,
        note_id,
        user_id,
        **note,
    )


async def delete_note(character_id: str, note_id: str, user_id: str) -> bool:
    return await asyncio.to_thread(db.delete_character_note, character_id, note_id, user_id)


async def compile_character_context(character: dict, latest_message: str) -> str:
    notes = await list_notes(character["id"], character["user_id"])
    if notes is None:
        notes = []
    memories = [note for note in notes if note["type"] == "memory"]
    query_words = set(re.findall(r"[\w'-]{3,}", latest_message.casefold()))
    lore = [
        note
        for note in notes
        if note["type"] == "lore"
        and (
            not note["keywords"].strip()
            or query_words.intersection(re.findall(r"[\w'-]{3,}", note["keywords"].casefold()))
        )
    ]
    sections = [
        f"Character name: {character['name']}",
        f"Role: {character['role']}",
        f"Goal: {character['goal']}",
    ]
    if character["backstory"]:
        sections.append(f"Backstory:\n{character['backstory']}")
    if character["style_instructions"]:
        sections.append(f"Style instructions:\n{character['style_instructions']}")
    if memories:
        sections.append("Durable memory:\n" + "\n".join(f"- {note['content']}" for note in memories))
    if lore:
        sections.append(
            "Relevant lore:\n"
            + "\n".join(f"- {note['title']}: {note['content']}" for note in lore)
        )
    return "\n\n".join(sections)[:MAX_CONTEXT_CHARS]


async def import_browser_context(
    user_id: str,
    *,
    assistant_name: str,
    persona: str,
    memories: list[str],
    lore: list[dict[str, Any]],
    active_session_id: str | None,
) -> dict:
    character = await asyncio.to_thread(
        db.get_character_by_import_source, user_id, IMPORT_SOURCE_BROWSER_CONTEXT_V1
    )
    created = character is None
    if character is None:
        character = await asyncio.to_thread(
            db.create_character,
            user_id,
            name=_bounded_text(assistant_name, 80) or "Imported character",
            role="Imported local character",
            goal="Stay in character and help the user while respecting the imported context.",
            backstory=_bounded_text(persona, 1_600),
            style_instructions="",
            model_override=None,
            allow_web_search=False,
            allow_web_fetch=False,
            allowed_mcp_urls=[],
            import_source=IMPORT_SOURCE_BROWSER_CONTEXT_V1,
        )

    existing = await list_notes(character["id"], user_id) or []
    existing_hashes = {(note["type"], note["normalized_hash"]) for note in existing}
    imported_values: list[dict[str, Any]] = [
        {"type": "memory", "title": "Imported memory", "keywords": "", "content": value}
        for value in memories[:MAX_NOTES_PER_TYPE]
    ]
    imported_values.extend(
        {
            "type": "lore",
            "title": item.get("title"),
            "keywords": item.get("keywords"),
            "content": item.get("content"),
        }
        for item in lore[:MAX_NOTES_PER_TYPE]
        if isinstance(item, dict)
    )
    type_counts = {
        "memory": sum(note["type"] == "memory" for note in existing),
        "lore": sum(note["type"] == "lore" for note in existing),
    }
    for values in imported_values:
        try:
            note = normalize_note_fields(values)
        except ValueError:
            continue
        note_type = note.pop("type")
        dedupe_key = (note_type, note["normalized_hash"])
        if dedupe_key in existing_hashes or type_counts[note_type] >= MAX_NOTES_PER_TYPE:
            continue
        await asyncio.to_thread(
            db.create_character_note,
            character["id"],
            user_id,
            note_type=note_type,
            **note,
        )
        existing_hashes.add(dedupe_key)
        type_counts[note_type] += 1

    await settings_store.set_default_character_id(character["id"])
    attached = False
    if active_session_id:
        attached = (
            await asyncio.to_thread(
                db.update_session_character, active_session_id, user_id, character["id"]
            )
            == "updated"
        )
    return {"character": character, "created": created, "attached": attached}
