"""Web chat history — thin async wrappers around db.py's sync sqlite3 calls,
run via asyncio.to_thread so a DB read/write never blocks the event loop.
"""
import asyncio

from api.config import HISTORY_SENT_TO_MODEL

from api import db


async def create_session(user_id: str) -> str:
    return await asyncio.to_thread(db.create_session, user_id)


async def list_sessions(user_id: str) -> list[dict]:
    return await asyncio.to_thread(db.list_sessions, user_id)


async def get_messages(session_id: str, user_id: str) -> list[dict] | None:
    """Full ordered message history for a session, or None if it doesn't
    exist / isn't owned by user_id."""
    return await asyncio.to_thread(db.get_messages, session_id, user_id)


async def recent_turns(session_id: str) -> list[dict]:
    """Last HISTORY_SENT_TO_MODEL turns for this session, in the {"role","message"}
    shape llm.py expects — excludes whatever the caller is about to append as the
    latest turn.
    """
    return await asyncio.to_thread(db.recent_turns, session_id, HISTORY_SENT_TO_MODEL)


async def append_turn(session_id: str, role: str, message: str):
    await asyncio.to_thread(db.append_turn, session_id, role, message)


async def delete_session(session_id: str, user_id: str) -> bool:
    return await asyncio.to_thread(db.delete_session, session_id, user_id)
