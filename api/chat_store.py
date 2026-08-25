"""Web chat history — thin async wrappers around db.py's sync sqlite3 calls,
run via asyncio.to_thread so a DB read/write never blocks the event loop.
"""
import asyncio

from api import db
from api.config import HISTORY_SENT_TO_MODEL


async def create_session(
    user_id: str,
    model: str | None = None,
    workflow: str = "general",
    internet_enabled: bool | None = None,
    character_id: str | None = None,
) -> str:
    return await asyncio.to_thread(
        db.create_session, user_id, model, workflow, internet_enabled, character_id
    )


async def list_sessions(
    user_id: str,
    fallback_model: str | None = None,
    query: str | None = None,
) -> list[dict]:
    return await asyncio.to_thread(db.list_sessions, user_id, fallback_model, query)


async def get_session(session_id: str, user_id: str, fallback_model: str | None = None) -> dict | None:
    return await asyncio.to_thread(db.get_session, session_id, user_id, fallback_model)


async def update_session_model(session_id: str, user_id: str, model: str) -> bool:
    return await asyncio.to_thread(db.update_session_model, session_id, user_id, model)


async def update_session_character(
    session_id: str, user_id: str, character_id: str | None
) -> str:
    return await asyncio.to_thread(
        db.update_session_character, session_id, user_id, character_id
    )


async def update_session_metadata(
    session_id: str,
    user_id: str,
    *,
    title: str | None = None,
    pinned: bool | None = None,
    workflow: str | None = None,
    internet_enabled: bool | None = None,
    update_internet: bool = False,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> bool:
    return await asyncio.to_thread(
        db.update_session_metadata,
        session_id,
        user_id,
        title=title,
        pinned=pinned,
        workflow=workflow,
        internet_enabled=internet_enabled,
        update_internet=update_internet,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    )


async def get_messages(session_id: str, user_id: str) -> list[dict] | None:
    """Full ordered message history for a session, or None if it doesn't
    exist / isn't owned by user_id."""
    return await asyncio.to_thread(db.get_messages, session_id, user_id)


async def recent_turns(session_id: str, limit: int | None = None) -> list[dict]:
    """Last ``limit`` (default HISTORY_SENT_TO_MODEL) turns for this session, in
    the {"role","message"} shape llm.py expects — excludes whatever the caller
    is about to append as the latest turn. Character sessions pass a larger
    limit (api.config.CHARACTER_HISTORY_SENT_TO_MODEL) since roleplay needs
    more raw continuity than plain chat.
    """
    return await asyncio.to_thread(db.recent_turns, session_id, limit or HISTORY_SENT_TO_MODEL)


async def update_scene_summary(session_id: str, user_id: str, summary: str) -> bool:
    return await asyncio.to_thread(db.update_scene_summary, session_id, user_id, summary)


async def get_visual_reference(session_id: str, user_id: str) -> dict | None:
    return await asyncio.to_thread(db.get_visual_reference, session_id, user_id)


async def set_visual_reference(session_id: str, user_id: str, reference: dict) -> bool:
    return await asyncio.to_thread(db.set_visual_reference, session_id, user_id, reference)


async def append_turn(session_id: str, role: str, message: str, attachment: dict | None = None):
    await asyncio.to_thread(db.append_turn, session_id, role, message, attachment)


async def delete_session(session_id: str, user_id: str) -> bool:
    return await asyncio.to_thread(db.delete_session, session_id, user_id)


async def branch_session(
    session_id: str,
    user_id: str,
    model: str | None = None,
    message_index: int | None = None,
) -> dict | None:
    return await asyncio.to_thread(db.branch_session, session_id, user_id, model, message_index)
