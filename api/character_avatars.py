"""Local, owner-scoped character avatar storage.

Uploads are decoded and re-encoded as bounded WebP files. This strips source
metadata, avoids serving arbitrary uploaded bytes, and keeps the database
small while the existing api/data volume provides durable local storage.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from api import db

MAX_AVATAR_BYTES = 5 * 1024 * 1024
MAX_AVATAR_PIXELS = 25_000_000
AVATAR_SIZE = 512
ALLOWED_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
ALLOWED_IMAGE_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})

_AVATAR_DIR = Path(
    os.getenv(
        "JINX_CHARACTER_AVATAR_DIR",
        str(Path(__file__).resolve().parent / "data" / "character_avatars"),
    )
)


def _avatar_path(character_id: str) -> Path:
    safe_name = hashlib.sha256(character_id.encode("utf-8")).hexdigest()
    return _AVATAR_DIR / f"{safe_name}.webp"


def get_avatar_path(character_id: str, user_id: str) -> Path | None:
    character = db.get_character(character_id, user_id)
    if character is None or not character.get("avatar_updated_at"):
        return None
    path = _avatar_path(character_id)
    return path if path.is_file() else None


def save_avatar(
    character_id: str,
    user_id: str,
    data: bytes,
    content_type: str,
) -> dict | None:
    character = db.get_character(character_id, user_id)
    if character is None:
        return None
    if character.get("archived_at"):
        raise ValueError("restore this character before changing its profile picture")
    if content_type.lower().split(";", 1)[0].strip() not in ALLOWED_CONTENT_TYPES:
        raise ValueError("profile pictures must be JPEG, PNG, or WebP")
    if not data:
        raise ValueError("profile picture is empty")
    if len(data) > MAX_AVATAR_BYTES:
        raise ValueError("profile picture must be 5 MB or smaller")

    try:
        with Image.open(BytesIO(data)) as source:
            if source.format not in ALLOWED_IMAGE_FORMATS:
                raise ValueError("profile pictures must be JPEG, PNG, or WebP")
            if source.width * source.height > MAX_AVATAR_PIXELS:
                raise ValueError("profile picture dimensions are too large")
            source.load()
            oriented = ImageOps.exif_transpose(source)
            has_alpha = "A" in oriented.getbands() or "transparency" in oriented.info
            normalized = oriented.convert("RGBA" if has_alpha else "RGB")
            avatar = ImageOps.fit(
                normalized,
                (AVATAR_SIZE, AVATAR_SIZE),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.5),
            )
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError) as exc:
        raise ValueError("profile picture could not be read") from exc

    _AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    destination = _avatar_path(character_id)
    temporary = _AVATAR_DIR / f".{destination.stem}.{uuid.uuid4().hex}.tmp"
    try:
        avatar.save(temporary, format="WEBP", quality=88, method=4)
        temporary.replace(destination)
        version = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        updated = db.set_character_avatar_updated_at(character_id, user_id, version)
        if updated is None:
            destination.unlink(missing_ok=True)
        return updated
    finally:
        temporary.unlink(missing_ok=True)


def delete_avatar(character_id: str, user_id: str) -> dict | None:
    character = db.get_character(character_id, user_id)
    if character is None:
        return None
    if character.get("archived_at"):
        raise ValueError("restore this character before changing its profile picture")
    _avatar_path(character_id).unlink(missing_ok=True)
    return db.set_character_avatar_updated_at(character_id, user_id, None)


def delete_avatar_file(character_id: str) -> None:
    """Remove avatar bytes after an owner-scoped character deletion."""
    _avatar_path(character_id).unlink(missing_ok=True)
