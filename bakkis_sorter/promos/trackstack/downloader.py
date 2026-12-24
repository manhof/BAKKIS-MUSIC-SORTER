"""File and download helpers for Trackstack promos."""

from __future__ import annotations

import hashlib
import os
import re
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

from ...config import config_dir
from ...logger import get_logger
from ...url_safety import is_public_http_url, redact_url_for_log

logger = get_logger("trackstack")

DEFAULT_PROMO_DOWNLOAD_DIR = "~/Downloads"
MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024  # 500 MB ceiling for lossless WAV/AIFF downloads
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def trackstack_cache_dir() -> Path:
    d = config_dir() / "trackstack_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def promo_download_dir(custom_dir: Optional[str] = None) -> Path:
    raw = (custom_dir or os.environ.get("BAKKIS_PROMO_DOWNLOAD_DIR") or DEFAULT_PROMO_DOWNLOAD_DIR).strip()
    d = Path(raw).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def stable_int_id(uuid_str: str) -> int:
    """Deterministic positive integer ID from a Trackstack UUID string."""
    digest = hashlib.sha256(str(uuid_str).encode("utf-8")).digest()
    return (int.from_bytes(digest[:6], "big") % 800_000_000) + 100_000_000


def split_display_title(display_title: str, fallback_sender: str = "") -> tuple[str, str]:
    """Split Trackstack ``displayTitle`` ( typically ``Track Title - Artist Name`` ) into ``(title, artist)``."""
    raw = str(display_title or "").strip()
    if not raw:
        return ("Untitled Promo", fallback_sender)
    if " - " in raw:
        parts = [p.strip() for p in raw.rsplit(" - ", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            return (parts[0], parts[1])
    if " – " in raw:
        parts = [p.strip() for p in raw.rsplit(" – ", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            return (parts[0], parts[1])
    return (raw, fallback_sender)


def unique_download_dest(folder: Path, filename: str) -> Path:
    """Atomically reserve (O_EXCL) a non-colliding path in ``folder`` so existing files are never overwritten."""
    from ... import library

    folder.mkdir(parents=True, exist_ok=True)
    raw = _CONTROL_CHARS_RE.sub("", str(filename or "").strip())
    clean_name = os.path.basename(raw).replace("/", "-").replace("\\", "-").strip()
    if not clean_name or clean_name.startswith(".") or clean_name in (".", ".."):
        clean_name = f"trackstack_{uuid.uuid4().hex[:8]}.wav"
    reserved = library.reserve_destination(folder, clean_name)
    if not reserved.resolve().is_relative_to(folder.resolve()):
        try:
            reserved.unlink(missing_ok=True)
        except OSError:
            pass
        raise ValueError("Refusing download destination outside target folder")
    return reserved


def download_presigned_file(url: str, dest: Path, *, max_bytes: int = MAX_DOWNLOAD_BYTES) -> Optional[Path]:
    """Atomically stream a full-quality Trackstack file to ``dest`` without overwriting existing files."""
    if not is_public_http_url(url, require_https=True):
        raise ValueError("Refusing non-HTTPS or private download URL")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
        )
        written = 0
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as out:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if max_bytes > 0 and written > max_bytes:
                    raise ValueError(f"Download exceeded {max_bytes} byte safety limit")
                out.write(chunk)
        if written > 0:
            os.replace(tmp, dest)
            return dest
        # Empty download: clean up temp file and any empty O_EXCL placeholder
        if tmp.exists():
            tmp.unlink()
        if dest.exists() and dest.stat().st_size == 0:
            dest.unlink()
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        logger.error("Download failed for Trackstack URL %s -> %s: %s", redact_url_for_log(url), dest, exc, exc_info=True)
        for p in (tmp, dest):
            try:
                if p.exists() and (p == tmp or p.stat().st_size == 0):
                    p.unlink()
            except OSError:
                pass
        raise
    return None
