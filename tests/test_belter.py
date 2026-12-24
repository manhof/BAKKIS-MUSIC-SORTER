"""Unit tests for Belter Promo client grouping, profile resolution, auth expiry, and delivery."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from bakkis_sorter.promos.belter import (
    BelterAuthExpiredError,
    BelterBridge,
    group_belter_tracks,
    is_radio_variant,
    normalize_belter_pair_key,
)
from bakkis_sorter.promos.models import InflytePromo, InflyteTrack
from bakkis_sorter.session import SessionError


class _FakeStorage:
    def __init__(self) -> None:
        self.kv: dict[str, dict] = {}
        self.reviewed: set[str] = set()

    def get_kv(self, key: str):
        return self.kv.get(key)

    def put_kv(self, key: str, value: dict) -> None:
        self.kv[key] = dict(value)

    def get_reviewed_keys(self, source: str) -> set[str]:
        return set(self.reviewed) if source == "belter" else set()


def test_radio_extended_pairing_collapses_pairs_and_orders_extended_first():
    raw = [
        {"campaign_id": 100, "track_id": 1, "track": "Midnight Pulse (Radio  Edit)", "radio": True, "duration": 170},
        {"campaign_id": 100, "track_id": 2, "track": "Midnight Pulse (Extended Mix)", "radio": False, "duration": 315},
        {"campaign_id": 100, "track_id": 3, "track": "Midnight Pulse (Nova Remix)", "radio": False, "duration": 210},
        {"campaign_id": 100, "track_id": 4, "track": "Midnight Pulse (Nova Extended Remix)", "radio": False, "duration": 340},
        {"campaign_id": 100, "track_id": 5, "track": "Midnight Pulse (Kairo Dub)", "radio": False, "duration": 300},
    ]
    groups = group_belter_tracks(raw)
    assert len(groups) == 3
    assert [t["track_id"] for t in groups[0]] == [2, 1]
    assert is_radio_variant(groups[0][1]) is True
    assert is_radio_variant(groups[0][0]) is False
    assert [t["track_id"] for t in groups[1]] == [4, 3]
    assert [t["track_id"] for t in groups[2]] == [5]


def test_normalize_pair_key_keeps_different_campaigns_separate():
    k1 = normalize_belter_pair_key({"campaign_id": 1, "track": "Skyline (Extended Mix)"})
    k2 = normalize_belter_pair_key({"campaign_id": 2, "track": "Skyline (Radio Edit)"})
    assert k1 != k2
    assert k1[1] == k2[1] == "skyline"

    from bakkis_sorter.promos.belter.client import build_belter_async_fetch_js

    js = build_belter_async_fetch_js(api_base_url="https://api.belter.promo", method="GET", path="/onboarding/me")
    assert "JSON.stringify(" in js


def test_belter_bridge_handles_malformed_kv_and_expired_jwt_and_401():
    store = _FakeStorage()
    store.put_kv("belter_context", {"user_id": "bad", "contact_id": None, "download_format": "unknown"})
    bridge = BelterBridge(storage=store)
    assert bridge.user_id is None
    assert bridge.download_format == "aiff"

    bridge._win = MagicMock()
    with patch.object(bridge, "_eval_js", return_value={"ready": False, "tokenExpired": True, "hasAuth": False, "isLogin": False}):
        st = bridge.check_auth_status()
    assert st["connected"] is False
    assert st["expired"] is True

    with patch.object(bridge, "_eval_async_js", return_value={"status": 401, "data": None}), patch.object(
        bridge, "_try_silent_refresh", return_value=False
    ):
        with pytest.raises(BelterAuthExpiredError):
            bridge._api_request("GET", "/onboarding/me")
    assert bridge._auth_expired is True
    assert bridge._is_connected is False


def test_belter_ensure_profile_and_fetch_pending_promos():
    store = _FakeStorage()
    bridge = BelterBridge(storage=store)
    bridge.user_id = 10

    def fake_api(method: str, path: str, payload=None, *, allow_202: bool = False, priority: bool = False):
        if path == "/contacts/10":
            return (
                200,
                {
                    "id": 10,
                    "if_contact_id": 99,
                    "download_format": "aiff",
                    "settings": {"downloadToDropbox": True, "dropbox": {"connected": True, "hasRefreshToken": True}},
                },
            )
        if path.startswith("/tracks/dj/all"):
            return (
                200,
                [
                    {"campaign_id": 50, "track_id": 1, "artist": "Artist A", "track": "Pulse (Radio Edit)", "radio": True, "duration": 180, "downloads": 0, "not_for_me": 0, "aac_128": "https://cdn.example/1.m4a", "mp3_192": "https://cdn.example/1.mp3"},
                    {"campaign_id": 50, "track_id": 2, "artist": "Artist A", "track": "Pulse (Extended Mix)", "radio": False, "duration": 310, "downloads": 0, "not_for_me": 0, "aac_128": "https://cdn.example/2.m4a", "mp3_192": "https://cdn.example/2.mp3"},
                    {"campaign_id": 50, "track_id": 3, "artist": "Artist A", "track": "Already Downloaded", "downloads": 1, "not_for_me": 0},
                    {"campaign_id": 50, "track_id": 4, "artist": "Artist A", "track": "Already Passed", "downloads": 0, "not_for_me": 1},
                    {"campaign_id": 50, "track_id": 5, "artist": "Artist A", "track": "Already Reviewed Locally", "downloads": 0, "not_for_me": 0},
                ],
            )
        raise AssertionError(f"Unexpected call: {method} {path}")

    store.reviewed.add("50:5")
    with patch.object(bridge, "ensure_authenticated"), patch.object(bridge, "_api_request", side_effect=fake_api):
        promos = bridge.fetch_pending_promos()

    assert bridge.contact_id == 99
    assert bridge.download_to_dropbox is True
    assert bridge.dropbox_connected is True
    assert len(promos) == 1
    assert promos[0].promo_key == "50:2"
    assert [t.inflyte_track_id for t in promos[0].tracks] == [2, 1]
    assert promos[0].tracks[0].preview_url == "https://cdn.example/2.m4a"


def test_belter_bridge_send_to_dropbox_polls_202_and_clears_companion_radio():
    store = _FakeStorage()
    store.put_kv(
        "belter_context",
        {"user_id": 10, "contact_id": 20, "download_format": "aiff", "download_to_dropbox": True, "dropbox_connected": True},
    )
    bridge = BelterBridge(storage=store)
    promo = InflytePromo(
        release_id=100,
        name="Horizon (Extended Mix)",
        sender_label="Test Label",
        release_date="2026-05-01",
        thumbnail_url="",
        full_image_url="",
        summary="",
        source="belter",
        submission_id="100:501",
        tracks=[
            InflyteTrack(id="belter-1", inflyte_track_id=501, release_id=100, name="Horizon (Extended Mix)", artist_name="DJ Sample", duration=320.0, track_index=0, track_total=2, source="belter"),
            InflyteTrack(id="belter-2", inflyte_track_id=502, release_id=100, name="Horizon (Radio Edit)", artist_name="DJ Sample", duration=180.0, track_index=1, track_total=2, source="belter"),
        ],
    )
    calls: list[tuple[str, str, object]] = []

    def fake_api_request(method: str, path: str, payload=None, *, allow_202: bool = False, priority: bool = False):
        calls.append((method, path, payload))
        if method == "POST" and path == "/tracks/501/send-to-dropbox":
            return (202, {"job": "job-abc"})
        if method == "GET" and path == "/tracks/501/send-to-dropbox/job-abc":
            return (200, {"status": "saved", "name": "DJ Sample - Horizon.aiff", "format": "aiff"})
        if method == "POST" and path == "/sharings/update":
            return (200, {"success": True})
        raise AssertionError(f"Unexpected call: {method} {path}")

    with patch.object(bridge, "_api_request", side_effect=fake_api_request), patch("bakkis_sorter.promos.belter.delivery.time.sleep"):
        res = bridge.download_track(promo, active_track=promo.tracks[0])

    assert res["delivery"] == "dropbox"
    assert res["name"] == "DJ Sample - Horizon.aiff"
    assert calls[2][2]["track_id"] == 502
    assert calls[2][2]["type"] == "not_for_me"
    # Both Extended (501) and companion Radio Edit (502) are persisted so neither reappears on reload
    assert store.get_kv("belter_reviewed_track_ids") == {"ids": [501, 502]}


def test_belter_bridge_surfaces_dropbox_error_code():
    store = _FakeStorage()
    store.put_kv("belter_context", {"user_id": 10, "contact_id": 20, "download_to_dropbox": True, "dropbox_connected": True})
    bridge = BelterBridge(storage=store)
    promo = InflytePromo(
        release_id=100,
        name="Track",
        sender_label="Label",
        release_date="2026-05-01",
        thumbnail_url="",
        full_image_url="",
        summary="",
        source="belter",
        submission_id="100:501",
        tracks=[InflyteTrack(id="b-1", inflyte_track_id=501, release_id=100, name="Track", artist_name="DJ", duration=200.0, track_index=0, track_total=1, source="belter")],
    )
    with patch.object(bridge, "_eval_async_js", return_value={"status": 400, "data": {"code": "dropbox_full"}}):
        with pytest.raises(SessionError, match="Dropbox storage is full"):
            bridge.download_track(promo)


def test_belter_bridge_local_download_fallback_flac(tmp_path: Path):
    store = _FakeStorage()
    store.put_kv("belter_context", {"user_id": 10, "contact_id": 20, "download_format": "flac", "download_to_dropbox": False, "dropbox_connected": False})
    bridge = BelterBridge(storage=store, download_dir=tmp_path)
    promo = InflytePromo(
        release_id=200,
        name="Solaris (Extended Mix)",
        sender_label="Test Label",
        release_date="2026-05-01",
        thumbnail_url="",
        full_image_url="",
        summary="",
        source="belter",
        submission_id="200:601",
        tracks=[InflyteTrack(id="belter-10", inflyte_track_id=601, release_id=200, name="Solaris (Extended Mix)", artist_name="DJ Sample", duration=300.0, track_index=0, track_total=1, source="belter")],
    )

    def fake_api_request(method: str, path: str, payload=None, *, allow_202: bool = False, priority: bool = False):
        if method == "GET" and path.startswith("/tracks/601/download-url"):
            return (200, {"url": "https://cdn.example/solaris.flac", "format": "flac", "filename": ""})
        if method == "POST" and path == "/sharings/update":
            return (200, {"success": True})
        raise AssertionError(f"Unexpected call: {method} {path}")

    def fake_download(url: str, dest: Path) -> Path:
        dest.write_bytes(b"fLaCtest")
        return dest

    with patch.object(bridge, "_api_request", side_effect=fake_api_request), patch(
        "bakkis_sorter.promos.belter.delivery.download_presigned_file", side_effect=fake_download
    ):
        res = bridge.download_track(promo, active_track=promo.tracks[0], dest_dir=tmp_path)

    assert res["delivery"] == "local"
    assert res["path"].endswith(".flac")
    assert Path(res["path"]).is_file()


def test_belter_silent_refresh_recovers_from_401_and_status_grace():
    store = _FakeStorage()
    store.put_kv("belter_context", {"user_id": 10, "contact_id": 20})
    bridge = BelterBridge(storage=store)
    bridge._win = MagicMock()

    # 1. check_auth_status keeps connected=True while refresh hint is present and triggers background refresh
    with patch.object(bridge, "_eval_js", return_value={
        "ready": False,
        "tokenExpired": True,
        "hasRefreshHint": True,
        "hasAuth": False,
        "isLogin": False,
    }), patch.object(bridge, "_trigger_background_refresh") as mock_bg:
        st = bridge.check_auth_status()
    assert st["connected"] is True
    assert st["expired"] is False
    mock_bg.assert_called_once()

    # 2. _api_request retries once after silent refresh succeeds on HTTP 401
    responses = iter([{"status": 401, "data": None}, {"status": 200, "data": {"id": 10}}])
    with patch.object(bridge, "_eval_async_js", side_effect=lambda *a, **k: next(responses)), patch.object(
        bridge, "_try_silent_refresh", return_value=True
    ) as mock_refresh:
        code, data = bridge._api_request("GET", "/onboarding/me")
    assert code == 200
    assert data == {"id": 10}
    mock_refresh.assert_called_once()
    assert bridge._auth_expired is False

    # 3. _try_silent_refresh reloads URL, polls until ready, and enforces 60s cooldown
    bridge._last_refresh_attempt = 0.0
    poll_states = iter([{"ready": False, "isLogin": False}, {"ready": True, "userId": 10}])
    with patch("bakkis_sorter.promos.belter.bridge.time.sleep", return_value=None), patch.object(
        bridge, "_eval_js", side_effect=lambda *a, **k: next(poll_states)
    ):
        assert bridge._try_silent_refresh(timeout=5.0) is True
        # Immediate second call is blocked by the 60s cooldown
        assert bridge._try_silent_refresh(timeout=5.0) is False
    bridge._win.load_url.assert_called_once()

