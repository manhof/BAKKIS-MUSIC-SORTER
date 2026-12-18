"""Tests for Music Sorter Local Promo Metadata API (`/api/v1/*`, matcher, daemon, settings)."""

from __future__ import annotations

import http.client
import json
import secrets
from pathlib import Path

from bakkis_sorter.config.settings import normalize_settings
from bakkis_sorter.local_api.daemon import (
    LocalApiDaemonServer,
    build_launch_agent_plist,
    clear_discovery_file,
    read_discovery_file,
    sync_daemon_state,
    write_discovery_file,
)
from bakkis_sorter.local_api.matcher import compare_tracks
from bakkis_sorter.promos.models import PromoRelease, PromoTrack
from bakkis_sorter.server import AppServer
from bakkis_sorter.storage import EncryptedStorage, ReadOnlyCatalogReader


class _DummyBackend:
    def __init__(self, storage: EncryptedStorage, *, local_api_enabled: bool = True) -> None:
        self.storage = storage
        self.settings = {"local_api_enabled": local_api_enabled}

    def dispatch(self, method: str, params: dict) -> object:
        return {"ok": True}

    def audio_path(self, track_id: str):
        return None

    def cover(self, track_id: str):
        return None


def _seed_storage(tmp_path: Path) -> EncryptedStorage:
    st = EncryptedStorage(db_path=tmp_path / "music_sorter.db", master_key=secrets.token_bytes(32))
    inflyte_rel = PromoRelease(
        release_id=42,
        name="Perverse",
        sender_label="Short Circuit",
        release_date="2026-12-04",
        thumbnail_url="",
        full_image_url="",
        summary="Promo",
        source="inflyte",
        tracks=[
            PromoTrack(
                id="1",
                inflyte_track_id=101,
                release_id=42,
                name="Perverse (Extended Mix)",
                artist_name="Jeff Sorkowitz",
                duration=350.0,
                track_index=0,
                track_total=1,
                source="inflyte",
            )
        ],
    )
    ts_rel = PromoRelease(
        release_id=99,
        name="Murda (Extended Mix)",
        sender_label="PJAMA SAM",
        release_date="",
        submitted_at="2026-12-16T17:49:00Z",
        thumbnail_url="",
        full_image_url="",
        summary="PJAMA SAM",
        source="trackstack",
        submission_id="sub_99",
        tracks=[
            PromoTrack(
                id="2",
                inflyte_track_id=202,
                release_id=99,
                name="Murda (Extended Mix)",
                artist_name="PJAMA SAM",
                duration=238.15,
                track_index=0,
                track_total=1,
                source="trackstack",
                submission_track_id="st_202",
            )
        ],
    )
    st.upsert_promo_catalog(inflyte_rel, decision="rate_5", rating=5)
    st.upsert_promo_catalog(
        ts_rel,
        decision="rate_5",
        downloaded_paths=["/tmp/Murda - PJAMA SAM (Extended Mix).wav"],
    )
    return st


def test_matcher_exact_and_swapped_artist_title(tmp_path: Path) -> None:
    st = _seed_storage(tmp_path)
    try:
        rels = st.query_catalog_releases(limit=0)
        trks = st.query_catalog_tracks(limit=0)

        res = compare_tracks(
            [
                {
                    "filename": "Jeff Sorkowitz 'Perverse' (Extended Mix)_PN.aiff",
                    "artist": "Jeff Sorkowitz",
                    "title": "Perverse (Extended Mix)",
                    "release_date": "",
                    "label": "",
                    "duration": 350.2,
                },
                {
                    "filename": "Murda - PJAMA SAM (Extended Mix)_PN.aiff",
                    "artist": "Murda",
                    "title": "PJAMA SAM (Extended Mix)",
                    "release_date": "",
                    "label": "",
                    "duration": 238.15,
                },
            ],
            trks,
            rels,
        )
        assert len(res) == 2
        assert res[0]["matched"] is True
        assert res[0]["source"] == "inflyte"
        assert res[0]["provided"]["release_date"] == "2026-12-04"
        assert any(d["field"] == "release_date" and d["action"] == "fill_missing" for d in res[0]["diffs"])

        assert res[1]["matched"] is True
        assert res[1]["source"] == "trackstack"
        assert res[1]["provided"]["artist"] == "PJAMA SAM"
        assert res[1]["provided"]["title"] == "Murda (Extended Mix)"
        assert any(d["field"] == "artist" and d["action"] == "flag_mismatch" for d in res[1]["diffs"])
    finally:
        st.close()


def test_app_server_v1_endpoints_and_disable_toggle(tmp_path: Path) -> None:
    st = _seed_storage(tmp_path)
    backend = _DummyBackend(st, local_api_enabled=True)
    server = AppServer(backend, port=0).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        try:
            # 1. Missing token -> 403
            conn.request("GET", "/api/v1/health", headers={"Host": f"127.0.0.1:{server.port}"})
            assert conn.getresponse().status == 403
            conn.close()

            # 2. DNS rebinding host -> 403
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
            conn.request("GET", "/api/v1/health", headers={"Host": "evil.invalid", "X-Bakkis-Token": server.token})
            assert conn.getresponse().status == 403
            conn.close()

            # 3. Valid health check -> 200
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
            conn.request("GET", "/api/v1/health", headers={"Host": f"127.0.0.1:{server.port}", "X-Bakkis-Token": server.token})
            resp = conn.getresponse()
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["status"] == "ok"
            assert data["release_count"] == 2
            assert data["track_count"] == 2

            # 4. POST /api/v1/promos/compare -> 200
            body = json.dumps({"tracks": [{"artist": "Jeff Sorkowitz", "title": "Perverse (Extended Mix)"}]})
            conn.request(
                "POST",
                "/api/v1/promos/compare",
                body=body,
                headers={
                    "Host": f"127.0.0.1:{server.port}",
                    "X-Bakkis-Token": server.token,
                    "Content-Type": "application/json",
                },
            )
            resp2 = conn.getresponse()
            assert resp2.status == 200
            cmp_data = json.loads(resp2.read().decode("utf-8"))
            assert cmp_data["matched"] == 1

            # 5. Turning local_api_enabled=False -> 503
            backend.settings["local_api_enabled"] = False
            conn.request("GET", "/api/v1/health", headers={"Host": f"127.0.0.1:{server.port}", "X-Bakkis-Token": server.token})
            resp3 = conn.getresponse()
            assert resp3.status == 503
            resp3.read()
        finally:
            conn.close()
    finally:
        server.stop()
        st.close()


def test_standalone_daemon_server_and_settings_normalization(tmp_path: Path) -> None:
    st = _seed_storage(tmp_path)
    st.close()

    # Settings normalization: disabling API forces daemon OFF
    norm = normalize_settings({"local_api_enabled": False, "local_api_daemon_enabled": True, "local_api_port": 99999})
    assert norm["local_api_enabled"] is False
    assert norm["local_api_daemon_enabled"] is False
    assert norm["local_api_port"] == 48625

    reader = ReadOnlyCatalogReader(tmp_path / "music_sorter.db")
    srv = LocalApiDaemonServer(reader, port=0).start()
    try:
        write_discovery_file(port=srv.port, token=srv.token, mode="daemon", cfg_dir=tmp_path)
        disc = read_discovery_file(tmp_path)
        assert disc is not None and disc["mode"] == "daemon"

        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        conn.request("GET", "/api/v1/health", headers={"Host": f"127.0.0.1:{srv.port}", "X-Bakkis-Token": srv.token})
        resp = conn.getresponse()
        assert resp.status == 200
        health = json.loads(resp.read().decode("utf-8"))
        assert health["mode"] == "daemon"
        assert health["release_count"] == 2
        conn.close()

        plist = build_launch_agent_plist(cfg_dir=tmp_path)
        assert plist["RunAtLoad"] is True
        assert plist["KeepAlive"] is True

        # Turning off via sync_daemon_state clears discovery file without touching real launchctl
        sync_daemon_state(
            local_api_enabled=False,
            local_api_daemon_enabled=False,
            cfg_dir=tmp_path,
            run_launchctl=False,
        )
        assert read_discovery_file(tmp_path) is None
    finally:
        clear_discovery_file(cfg_dir=tmp_path)
        srv.stop()
