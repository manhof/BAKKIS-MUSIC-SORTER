"""Delivery, Dropbox upload polling, local fallback, and pass/play actions for Belter Promo."""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

from ...config import safe_segment
from ...logger import get_logger
from ...session import SessionError
from ..models import InflytePromo, InflyteTrack
from ..trackstack.downloader import download_presigned_file, promo_download_dir, unique_download_dest

logger = get_logger("belter")

DROPBOX_POLL_INTERVAL_SEC = 2.0
DROPBOX_POLL_TIMEOUT_SEC = 65.0

DROPBOX_ERROR_MESSAGES: dict[str, str] = {
    "dropbox_not_connected": "Belter Dropbox not connected — connect Dropbox in Belter Settings.",
    "dropbox_disconnected": "Belter Dropbox session expired — reconnect Dropbox in Belter Settings.",
    "dropbox_session_expired": "Belter Dropbox session expired — reconnect Dropbox in Belter Settings.",
    "dropbox_full": "Your Dropbox storage is full — free up space to download from Belter.",
    "social_required": "Connect SoundCloud, Instagram, or TikTok in Belter Settings before downloading.",
}

_FORMAT_EXTENSIONS: dict[str, str] = {
    "aiff": ".aiff",
    "wav": ".wav",
    "flac": ".flac",
}


def mark_track_played(api_request: Callable[..., tuple[int, Any]], contact_id: Optional[int], track_id: int) -> None:
    """Record a play event on Belter Promo (best-effort)."""
    if not contact_id or not track_id:
        return
    api_request(
        "POST",
        "/sharings/update",
        payload={
            "track_id": int(track_id),
            "user_id": int(contact_id),
            "type": "plays",
            "context_type": "general",
            "context_value": None,
        },
    )


def mark_not_for_me(api_request: Callable[..., tuple[int, Any]], contact_id: int, track_id: int) -> None:
    """Mark a single Belter track as ``not_for_me`` (Pass)."""
    api_request(
        "POST",
        "/sharings/update",
        payload={
            "user_id": int(contact_id),
            "track_id": int(track_id),
            "type": "not_for_me",
            "context_type": "general",
            "context_value": None,
        },
        priority=True,
    )


def send_track_to_dropbox(
    api_request: Callable[..., tuple[int, Any]],
    track_id: int,
    fmt: str,
) -> dict[str, Any]:
    """Call Belter's native Send-to-Dropbox API and poll async HTTP 202 jobs until saved."""
    path = f"/tracks/{int(track_id)}/send-to-dropbox"
    status, data = api_request(
        "POST",
        path,
        payload={"format": fmt, "context_type": "general", "context_value": None},
        allow_202=True,
        priority=True,
    )
    deadline = time.monotonic() + DROPBOX_POLL_TIMEOUT_SEC
    while status == 202 and isinstance(data, dict) and data.get("job") and time.monotonic() < deadline:
        time.sleep(DROPBOX_POLL_INTERVAL_SEC)
        job = urllib.parse.quote(str(data["job"]), safe="")
        status, data = api_request("GET", f"{path}/{job}", allow_202=True, priority=True)

    if status == 200 and isinstance(data, dict) and data.get("status") == "saved":
        return {
            "delivery": "dropbox",
            "name": str(data.get("name") or ""),
            "format": str(data.get("format") or fmt),
        }
    code = data.get("code") if isinstance(data, dict) else None
    if code and code in DROPBOX_ERROR_MESSAGES:
        raise SessionError(DROPBOX_ERROR_MESSAGES[code])
    if status == 202:
        raise SessionError("Belter Dropbox upload timed out — please try again.")
    raise SessionError("Belter Dropbox upload did not complete.")


def download_track_locally(
    api_request: Callable[..., tuple[int, Any]],
    track: InflyteTrack,
    fmt: str,
    *,
    contact_id: Optional[int],
    dest_dir: Optional[Path],
    default_download_dir: Optional[Path] = None,
) -> Path:
    """Fallback: sign a Belter download URL and stream the audio file into ``dest_dir``."""
    qs = urllib.parse.urlencode({"format": fmt})
    _, data = api_request("GET", f"/tracks/{int(track.inflyte_track_id)}/download-url?{qs}", priority=True)
    url = data.get("url") if isinstance(data, dict) else None
    if not url:
        raise SessionError("Belter did not return a download URL.")
    actual_fmt = str(data.get("format") or fmt).lower()
    ext = _FORMAT_EXTENSIONS.get(actual_fmt, ".mp3")
    raw_name = str(data.get("filename") or "").strip()
    if not raw_name:
        base = safe_segment(f"{track.artist_name} - {track.name}" if track.artist_name else track.name)
        raw_name = f"{base}{ext}"
    target_dir = dest_dir or default_download_dir or promo_download_dir()
    dest = unique_download_dest(target_dir, raw_name)
    saved = download_presigned_file(str(url), dest)
    if saved is None:
        raise SessionError(f"Failed to download {track.name} from Belter.")
    if contact_id:
        try:
            api_request(
                "POST",
                "/sharings/update",
                payload={
                    "track_id": int(track.inflyte_track_id),
                    "user_id": int(contact_id),
                    "type": "downloads",
                    "context_type": "general",
                    "context_value": None,
                },
            )
        except SessionError as exc:
            logger.debug("Non-fatal: Belter download sharing update failed: %s", exc)
    return saved
