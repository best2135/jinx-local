"""Visual continuity across roleplay scenes.

A chat session's "visual reference" is whichever image should seed the
*next* generated scene through the local image-to-image workflow: either a
character's profile picture (before any image has been generated in the
chat) or the most recently generated image in that chat, whichever is more
recent. It is persisted as `chat_sessions.visual_reference_json` (see
api/db.py's `_migration_visual_reference`) and updated only after a
successful generation, so a failed job always leaves the previous reference
untouched.

Resolution never leaves the local machine: a character portrait comes from
api/character_avatars.py's on-disk WebP file, and a generated-image
reference comes from api/image_models.py's own archive directory. Neither
path makes a network call.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

from api import character_avatars, image_models

ReferenceStatus = Literal[
    "using_character_portrait",
    "continuing_from_latest_image",
    "generating_without_reference",
    "fallback_missing_reference",
    "model_unsupported",
]

STATUS_MESSAGES: dict[ReferenceStatus, str] = {
    "using_character_portrait": "Using the character portrait as a reference.",
    "continuing_from_latest_image": "Continuing from the latest generated image.",
    "generating_without_reference": "Generating a scene without a reference.",
    "fallback_missing_reference": "The saved visual reference is unavailable — falling back.",
    "model_unsupported": "This model doesn't support image-to-image, so scenes render without a reference.",
}


@dataclass(frozen=True)
class ResolvedReference:
    image_bytes: bytes | None
    status: ReferenceStatus
    message: str


def _character_pfp_bytes(character: dict | None, user_id: str) -> bytes | None:
    if not character or not character.get("avatar_updated_at"):
        return None
    path = character_avatars.get_avatar_path(character["id"], user_id)
    return path.read_bytes() if path is not None else None


def resolve_reference(
    user_id: str, character: dict | None, stored_reference: dict | None
) -> ResolvedReference:
    """`stored_reference` is `chat_sessions.visual_reference_json`, already
    decoded (see db.get_visual_reference / db.get_session). `character` is
    the session's bound character (or None for a non-character chat)."""
    if stored_reference:
        ref_type = stored_reference.get("type")
        if ref_type == "generated_image":
            generation_id = stored_reference.get("generation_id")
            data = image_models.get_generation_image_bytes(generation_id, user_id) if generation_id else None
            if data is not None:
                return ResolvedReference(data, "continuing_from_latest_image", STATUS_MESSAGES["continuing_from_latest_image"])
            # The referenced generation is gone (archive deletion, moved file,
            # foreign user) — fall back down the chain instead of failing.
            fallback = _character_pfp_bytes(character, user_id)
            return ResolvedReference(fallback, "fallback_missing_reference", STATUS_MESSAGES["fallback_missing_reference"])
        if ref_type == "character_pfp":
            data = _character_pfp_bytes(character, user_id)
            if data is not None:
                return ResolvedReference(data, "using_character_portrait", STATUS_MESSAGES["using_character_portrait"])
            return ResolvedReference(None, "fallback_missing_reference", STATUS_MESSAGES["fallback_missing_reference"])

    # No reference has been recorded yet — the ordinary first-scene flow,
    # not a fallback: fresh chat with a character portrait, or a chat with
    # no character and nothing generated so far.
    data = _character_pfp_bytes(character, user_id)
    if data is not None:
        return ResolvedReference(data, "using_character_portrait", STATUS_MESSAGES["using_character_portrait"])
    return ResolvedReference(None, "generating_without_reference", STATUS_MESSAGES["generating_without_reference"])


def reference_after_success(
    *, session_id: str, character_id: str | None, generation_id: str, model: str, method: str,
) -> dict:
    """The provenance record to persist via db.set_visual_reference after a
    successful generation — always type "generated_image": the image that
    was just produced immediately outranks any prior reference, portrait
    included, per the "most recent generated image always takes priority"
    rule."""
    return {
        "type": "generated_image",
        "generation_id": generation_id,
        "character_id": character_id,
        "model": model,
        "method": method,
        "session_id": session_id,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
