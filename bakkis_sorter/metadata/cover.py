"""Embedded artwork extraction and image downsampling."""
from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Optional

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

from .reader import _open

MAX_COVER_BYTES = 5 * 1024 * 1024
META_CACHE_SIZE = 2000
COVER_MAX_DIM = 320
COVER_THUMB_QUALITY = 82
COVER_CACHE_ITEMS = 128
COVER_CACHE_BYTES = 8 * 1024 * 1024
COVER_CACHE_SIZE = COVER_CACHE_ITEMS
PREFETCH_WORKERS = 3

def _size(path: Path) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


# --------------------------------------------------------------------------- cover art


def image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _pick(pics: list) -> Optional[bytes]:
    """Prefer the front cover (picture type 3)."""
    if not pics:
        return None
    chosen = next((p for p in pics if getattr(p, "type", None) == 3), pics[0])
    data = getattr(chosen, "data", chosen)
    if isinstance(data, (bytes, bytearray, memoryview)):
        b = bytes(data)
        return b if 0 < len(b) <= MAX_COVER_BYTES else None
    return None


def _cover_from_audio(audio: object) -> Optional[bytes]:
    try:
        images = getattr(audio, "images", None)
        if images is not None:
            chosen = getattr(images, "front_cover", None) or getattr(images, "any", None)
            if chosen is not None:
                data = getattr(chosen, "data", chosen)
                if isinstance(data, (bytes, bytearray, memoryview)):
                    b = bytes(data)
                    return b if 0 < len(b) <= MAX_COVER_BYTES else None
    except Exception:  # noqa: BLE001
        return None
    return None


def read_cover(path: Path) -> Optional[bytes]:
    audio = _open(path, image=True)
    return _cover_from_audio(audio) if audio is not None else None


def downsample_cover(
    raw_bytes: Optional[bytes],
    max_dim: int = COVER_MAX_DIM,
    quality: int = COVER_THUMB_QUALITY,
) -> Optional[bytes]:
    """Downsample large embedded artwork to a crisp, lightweight thumbnail (max 320x320, ~15-25KB)."""
    if not raw_bytes or Image is None:
        return raw_bytes
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            w, h = im.size
            if w <= max_dim and h <= max_dim:
                return raw_bytes
            im = im.convert("RGB")
            im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            im.save(out, format="JPEG", quality=quality, optimize=True)
            return out.getvalue()
    except Exception:
        return raw_bytes


# --------------------------------------------------------------------------- cache


