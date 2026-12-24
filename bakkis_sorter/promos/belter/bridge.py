"""Belter Promo WKWebView bridge and REST API client."""

from __future__ import annotations

import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

from ...bridge import BaseWebViewBridge
from ...logger import get_logger
from ...ratelimit import RateLimitError, RateLimiter, call_with_backoff
from ...session import SessionError
from ...storage import EncryptedStorage, get_storage
from ...types import BelterAuthState
from ..models import InflytePromo, InflyteTrack, _INFLYTE_TRACK_IDS
from .client import (
    BELTER_API_BASE_URL,
    BELTER_APP_URL,
    BELTER_DEFAULT_FORMAT,
    BELTER_VALID_FORMATS,
    _INTERCEPTOR_JS,
    build_belter_async_fetch_js,
    build_belter_sync_request_js,
    group_belter_tracks,
)
from .delivery import (
    DROPBOX_ERROR_MESSAGES,
    download_track_locally,
    mark_not_for_me,
    mark_track_played as _mark_track_played,
    send_track_to_dropbox,
)

logger = get_logger("belter")


def _safe_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        parsed = int(val)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


class BelterAuthExpiredError(SessionError):
    """Raised when Belter Promo rejects a request with HTTP 401/403 or an expired JWT."""


class BelterBridge(BaseWebViewBridge):
    """Communicates with ``https://dj.belter.promo`` and ``https://api.belter.promo`` via WKWebView."""

    def __init__(
        self,
        *,
        storage: Optional[EncryptedStorage] = None,
        limiter: Optional[RateLimiter] = None,
        download_dir: Optional[Path] = None,
    ) -> None:
        super().__init__(window_title="Belter Promo — Connect", url=BELTER_APP_URL, width=1080, height=760)
        self.storage = storage or get_storage()
        self.limiter = limiter or RateLimiter(rate_per_sec=4.0, burst=10)
        self._custom_download_dir = download_dir
        self.api_base_url: str = BELTER_API_BASE_URL

        cached = self.storage.get_kv("belter_context") or {}
        if not isinstance(cached, dict):
            cached = {}
        self.user_id: Optional[int] = _safe_int(cached.get("user_id"))
        self.contact_id: Optional[int] = _safe_int(cached.get("contact_id"))
        fmt = str(cached.get("download_format") or BELTER_DEFAULT_FORMAT).strip().lower()
        self.download_format: str = fmt if fmt in BELTER_VALID_FORMATS else BELTER_DEFAULT_FORMAT
        self.download_to_dropbox: bool = bool(cached.get("download_to_dropbox", False))
        self.dropbox_connected: bool = bool(cached.get("dropbox_connected", False))
        self._is_connected: bool = bool(self.user_id and self.contact_id)
        self._auth_expired: bool = False
        self._last_refresh_attempt: float = 0.0
        self._refresh_failed: bool = False
        self._refreshing: bool = False
        rev_kv = self.storage.get_kv("belter_reviewed_track_ids") or {}
        raw_ids = rev_kv.get("ids") if isinstance(rev_kv, dict) else []
        self._reviewed_track_ids: set[int] = {
            tid for tid in (_safe_int(x) for x in (raw_ids if isinstance(raw_ids, list) else [])) if tid is not None
        }

    def _remember_reviewed_tracks(self, promo: InflytePromo) -> None:
        added = False
        for tr in promo.tracks:
            if tr.inflyte_track_id and tr.inflyte_track_id not in self._reviewed_track_ids:
                self._reviewed_track_ids.add(int(tr.inflyte_track_id))
                added = True
        if added:
            self.storage.put_kv("belter_reviewed_track_ids", {"ids": sorted(self._reviewed_track_ids)})

    def _mark_auth_expired(self, reason: str = "") -> None:
        with self._lock:
            self._is_connected = False
            self._auth_expired = True
        logger.warning("Belter Promo session expired%s", f": {reason}" if reason else "")

    def _save_context(self) -> None:
        self.storage.put_kv(
            "belter_context",
            {
                "user_id": self.user_id,
                "contact_id": self.contact_id,
                "download_format": self.download_format,
                "download_to_dropbox": self.download_to_dropbox,
                "dropbox_connected": self.dropbox_connected,
            },
        )

    def _sync_state_from_js(self, st: dict[str, Any]) -> None:
        if not isinstance(st, dict):
            return
        changed = False
        uid = _safe_int(st.get("userId"))
        if uid and uid != self.user_id:
            self.user_id = uid
            changed = True
        with self._lock:
            if st.get("ready"):
                self._is_connected = True
                self._auth_expired = False
                self._refresh_failed = False
            elif st.get("isLogin"):
                self._is_connected = False
                self._auth_expired = True
                self._refresh_failed = True
            elif st.get("tokenExpired") and (not st.get("hasRefreshHint") or self._refresh_failed):
                self._is_connected = False
                self._auth_expired = True
        if changed:
            self._save_context()

    def _try_silent_refresh(self, *, timeout: float = 8.0) -> bool:
        """Reload the hidden Belter WKWebView once (with cooldown) so the SPA can refresh an expired JWT."""
        now = time.monotonic()
        with self._lock:
            win = self._win
            if win is None:
                return False
            if self._refreshing:
                return False
            if self._last_refresh_attempt > 0.0 and (now - self._last_refresh_attempt) < 60.0:
                return False
            self._refreshing = True
            self._last_refresh_attempt = now
        try:
            load_url = getattr(win, "load_url", None)
            if callable(load_url):
                try:
                    load_url(BELTER_APP_URL)
                except (AttributeError, RuntimeError) as exc:
                    logger.debug("Belter silent refresh load_url failed: %s", exc)
                    with self._lock:
                        self._refresh_failed = True
                    return False
            else:
                with self._lock:
                    self._refresh_failed = True
                return False

            deadline = time.monotonic() + float(timeout)
            while time.monotonic() < deadline:
                time.sleep(0.5)
                try:
                    st = self._eval_js(_INTERCEPTOR_JS, timeout=3.0, visible=False) or {}
                except (SessionError, TimeoutError):
                    continue
                if isinstance(st, dict):
                    if st.get("ready"):
                        self._sync_state_from_js(st)
                        logger.info("Belter Promo JWT refreshed silently.")
                        return True
                    if st.get("isLogin"):
                        self._sync_state_from_js(st)
                        return False
            with self._lock:
                self._refresh_failed = True
            return False
        finally:
            with self._lock:
                self._refreshing = False

    def _trigger_background_refresh(self) -> None:
        """Kick off a non-blocking silent refresh if one is not already running or in cooldown."""
        now = time.monotonic()
        with self._lock:
            if self._win is None or self._refreshing:
                return
            if self._last_refresh_attempt > 0.0 and (now - self._last_refresh_attempt) < 60.0:
                return
        threading.Thread(
            target=self._try_silent_refresh,
            daemon=True,
            name="belter-silent-refresh",
        ).start()

    def _auth_state_dict(self, *, connected: bool, window_open: bool) -> dict[str, Any]:
        return BelterAuthState(
            connected=connected,
            window_open=window_open,
            user_id=self.user_id,
            contact_id=self.contact_id,
            download_to_dropbox=self.download_to_dropbox,
            dropbox_connected=self.dropbox_connected,
            expired=self._auth_expired,
        ).to_dict()

    def check_auth_status(self) -> dict[str, Any]:
        """Non-blocking check returning BelterAuthState dictionary without popping a window."""
        with self._lock:
            win = self._win
        if win is None:
            return self._auth_state_dict(connected=bool(self._is_connected and not self._auth_expired), window_open=False)
        try:
            st = self._eval_js(_INTERCEPTOR_JS, timeout=3.0, visible=False) or {}
            self._sync_state_from_js(st)
            ready = bool(st.get("ready"))
            if not ready:
                if st.get("isLogin"):
                    self._is_connected = False
                    self._auth_expired = True
                elif st.get("tokenExpired") and st.get("hasRefreshHint") and not self._refresh_failed:
                    self._trigger_background_refresh()
                    return self._auth_state_dict(connected=True, window_open=True)
                elif st.get("tokenExpired") or not st.get("hasAuth"):
                    self._is_connected = False
                    if st.get("tokenExpired"):
                        self._auth_expired = True
            if ready and self._login_window_shown:
                try:
                    self._login_window_shown = False
                    win.hide()
                except (AttributeError, RuntimeError) as hide_err:
                    logger.debug("Could not hide Belter login window: %s", hide_err)
            return self._auth_state_dict(connected=ready, window_open=True)
        except (SessionError, TimeoutError) as exc:
            logger.debug("Belter auth status check timed out or window inactive: %s", exc)
            return self._auth_state_dict(connected=bool(self._is_connected and not self._auth_expired), window_open=False)

    def open_login_window(self) -> dict[str, Any]:
        """Show the Belter Promo login window and poll for sign-in completion."""
        with self._lock:
            self._login_window_shown = True
        win = self._ensure_window(visible=True)
        try:
            win.show()
        except (AttributeError, RuntimeError):
            pass

        def on_auth_ready() -> None:
            with self._lock:
                self._login_window_shown = False
            try:
                win.hide()
            except (AttributeError, RuntimeError):
                pass
            try:
                self.ensure_profile(force_refresh=True)
            except SessionError as exc:
                logger.debug("Non-fatal: Belter profile refresh after login failed: %s", exc)

        self._start_auth_watcher(interceptor_js=_INTERCEPTOR_JS, on_ready=on_auth_ready, timeout=300.0, poll_interval=1.0)
        return self.check_auth_status()

    def ensure_authenticated(self, on_status: Optional[Callable[[str], None]] = None) -> None:
        """Verify Belter Promo authentication or pop the login window."""
        if self.check_auth_status().get("connected"):
            return
        if on_status:
            on_status("Waiting for Belter Promo login window…")
        self.open_login_window()
        deadline = time.time() + 300.0
        while time.time() < deadline:
            time.sleep(1.0)
            if self.check_auth_status().get("connected"):
                if on_status:
                    on_status("Belter Promo sign-in detected!")
                self.ensure_profile(force_refresh=True)
                return
        raise SessionError("Timed out waiting for Belter Promo sign-in.")

    def _api_request(
        self,
        method: str,
        path: str,
        payload: Any = None,
        *,
        allow_202: bool = False,
        priority: bool = False,
    ) -> tuple[int, Any]:
        """Execute an authenticated REST request inside the Belter WKWebView under rate-limit + backoff."""

        retried_after_refresh = False

        def do_call() -> tuple[int, Any]:
            nonlocal retried_after_refresh
            async_js = build_belter_async_fetch_js(api_base_url=self.api_base_url, method=method, path=path, payload=payload)
            sync_js = build_belter_sync_request_js(api_base_url=self.api_base_url, method=method, path=path, payload=payload)
            res = self._eval_async_js(async_js, sync_fallback=sync_js, timeout=25.0) or {}
            status = int(res.get("status") or 0)
            if status == 401 and not retried_after_refresh and self._try_silent_refresh():
                retried_after_refresh = True
                res = self._eval_async_js(async_js, sync_fallback=sync_js, timeout=25.0) or {}
                status = int(res.get("status") or 0)
            if status in (401, 403):
                self._mark_auth_expired(f"HTTP {status} on {method} {path}")
                raise BelterAuthExpiredError(f"Belter Promo session expired (HTTP {status}) — please sign in again.")
            if status in (429, 502, 503, 504):
                raise RateLimitError(
                    f"Belter Promo HTTP {status} on {method} {path}",
                    status_code=status,
                    retry_after=res.get("retryAfter"),
                )
            if status == 202 and allow_202:
                return (status, res.get("data"))
            if status < 200 or status >= 300:
                body = res.get("data")
                code = body.get("code") if isinstance(body, dict) else None
                if code and code in DROPBOX_ERROR_MESSAGES:
                    raise SessionError(DROPBOX_ERROR_MESSAGES[code])
                raise SessionError(f"Belter Promo HTTP {status} on {method} {path}")
            return (status, res.get("data"))

        return call_with_backoff(do_call, limiter=self.limiter, priority=priority)

    def ensure_profile(self, *, force_refresh: bool = False) -> None:
        """Resolve user_id, if_contact_id, preferred download format, and Dropbox connection state."""
        if not force_refresh and self.user_id and self.contact_id:
            return
        if not self.user_id:
            st = self._eval_js(_INTERCEPTOR_JS, timeout=4.0, visible=False) or {}
            self._sync_state_from_js(st)
        if not self.user_id:
            _, me = self._api_request("GET", "/onboarding/me", priority=True)
            if isinstance(me, dict):
                self.user_id = _safe_int(me.get("id"))
        if not self.user_id:
            raise BelterAuthExpiredError("Belter Promo session expired — please sign in again.")

        _, contact = self._api_request("GET", f"/contacts/{self.user_id}", priority=True)
        if isinstance(contact, dict):
            cid = _safe_int(contact.get("if_contact_id")) or _safe_int(contact.get("id"))
            if cid:
                self.contact_id = cid
            settings = contact.get("settings") if isinstance(contact.get("settings"), dict) else {}
            fmt = str(
                contact.get("download_format") or settings.get("downloadPreferred") or self.download_format or BELTER_DEFAULT_FORMAT
            ).strip().lower()
            self.download_format = fmt if fmt in BELTER_VALID_FORMATS else BELTER_DEFAULT_FORMAT

            dl_to_dbx = settings.get("downloadToDropbox")
            self.download_to_dropbox = (
                dl_to_dbx if isinstance(dl_to_dbx, bool) else str(contact.get("download_type") or "").lower() == "dropbox"
            )
            dbx = settings.get("dropbox") if isinstance(settings.get("dropbox"), dict) else {}
            self.dropbox_connected = bool(dbx.get("connected") and (dbx.get("hasRefreshToken") or dbx.get("refresh_token")))
            self._is_connected = True
            self._auth_expired = False
            self._save_context()

    def fetch_pending_promos(self, *, on_status: Optional[Callable[[str], None]] = None) -> list[InflytePromo]:
        """Fetch unreviewed Belter inbox tracks, pairing Radio/Extended mixes into single cards."""
        if on_status:
            on_status("Connecting to Belter Promo…")
        self.ensure_authenticated(on_status=on_status)
        self.ensure_profile(force_refresh=True)
        if not self.user_id or not self.contact_id:
            raise SessionError("Could not resolve Belter Promo account identifiers.")
        if on_status:
            on_status("Loading Belter Promo inbox…")
        qs = urllib.parse.urlencode({"user_id": self.user_id, "contact_id": self.contact_id, "discover": "false", "tab": "inbox"})
        _, raw_tracks = self._api_request("GET", f"/tracks/dj/all?{qs}", priority=True)
        if not isinstance(raw_tracks, list):
            return []

        reviewed_keys = self.storage.get_reviewed_keys("belter") if hasattr(self.storage, "get_reviewed_keys") else set()
        pending = [
            tr
            for tr in raw_tracks
            if isinstance(tr, dict)
            and int(tr.get("downloads") or 0) == 0
            and int(tr.get("not_for_me") or 0) == 0
            and int(tr.get("track_id") or 0) not in self._reviewed_track_ids
        ]
        promos: list[InflytePromo] = []
        for group in group_belter_tracks(pending):
            primary = group[0]
            campaign_id = int(primary.get("campaign_id") or 0)
            primary_track_id = int(primary.get("track_id") or 0)
            promo_key = f"{campaign_id}:{primary_track_id}"
            if promo_key in reviewed_keys:
                continue
            label = str(primary.get("label") or "Belter Promo").strip()
            start_date = str(primary.get("start_date") or "")[:10]
            thumb_url = str(primary.get("artwork_thumb") or primary.get("thumb_url") or "").strip()
            full_img_url = str(primary.get("artwork_large") or thumb_url).strip()

            promo_tracks = [
                InflyteTrack(
                    id=f"belter-{next(_INFLYTE_TRACK_IDS)}",
                    inflyte_track_id=int(tr.get("track_id") or 0),
                    release_id=campaign_id,
                    name=str(tr.get("track") or "Untitled Track").strip(),
                    artist_name=str(tr.get("artist") or "").strip(),
                    duration=float(tr.get("duration") or 0.0),
                    track_index=idx,
                    track_total=len(group),
                    peak_url=str(tr.get("peaks_url") or ""),
                    preview_url=str(tr.get("aac_128") or tr.get("opus_96") or "").strip() or None,
                    source="belter",
                    submission_track_id=str(int(tr.get("track_id") or 0)),
                    genre=", ".join(str(g) for g in tr["genres"] if g) if isinstance(tr.get("genres"), list) else None,
                )
                for idx, tr in enumerate(group)
            ]
            if not promo_tracks:
                continue
            promos.append(
                InflytePromo(
                    release_id=campaign_id,
                    name=promo_tracks[0].name,
                    sender_label=label,
                    release_date=start_date,
                    thumbnail_url=thumb_url,
                    full_image_url=full_img_url,
                    summary="",
                    tracks=promo_tracks,
                    source="belter",
                    submission_id=f"{campaign_id}:{primary_track_id}",
                    submitted_at=start_date,
                )
            )
        return promos

    def mark_track_played(self, track_id: int) -> None:
        _mark_track_played(self._api_request, self.contact_id, track_id)

    def pass_promo(self, promo: InflytePromo) -> None:
        """Mark all tracks in a Belter card (including paired Radio Edit) as ``not_for_me``."""
        if not self.contact_id:
            self.ensure_profile()
        if not self.contact_id:
            raise SessionError("Belter Promo contact ID is not available.")
        for tr in promo.tracks:
            if tr.inflyte_track_id:
                mark_not_for_me(self._api_request, self.contact_id, tr.inflyte_track_id)
        self._remember_reviewed_tracks(promo)

    def download_track(
        self,
        promo: InflytePromo,
        active_track: Optional[InflyteTrack] = None,
        *,
        dest_dir: Optional[Path] = None,
    ) -> dict[str, Any]:
        """Deliver active DJ/Extended track via Belter's Dropbox API (or local fallback) and clear companion radio mix."""
        target = active_track or (promo.tracks[0] if promo.tracks else None)
        if target is None or not target.inflyte_track_id:
            raise SessionError("No Belter track available to download.")
        self.ensure_profile()
        fmt = self.download_format or BELTER_DEFAULT_FORMAT

        if self.download_to_dropbox and self.dropbox_connected:
            result = send_track_to_dropbox(self._api_request, target.inflyte_track_id, fmt)
        else:
            saved_path = download_track_locally(
                self._api_request,
                target,
                fmt,
                contact_id=self.contact_id,
                dest_dir=dest_dir,
                default_download_dir=self._custom_download_dir,
            )
            result = {"delivery": "local", "path": str(saved_path), "name": saved_path.name, "format": fmt}

        if self.contact_id:
            for companion in promo.tracks:
                if companion.inflyte_track_id and companion.inflyte_track_id != target.inflyte_track_id:
                    try:
                        mark_not_for_me(self._api_request, self.contact_id, companion.inflyte_track_id)
                    except SessionError as exc:
                        logger.debug("Non-fatal: companion radio cleanup failed for %s: %s", companion.inflyte_track_id, exc)
        self._remember_reviewed_tracks(promo)
        return result
