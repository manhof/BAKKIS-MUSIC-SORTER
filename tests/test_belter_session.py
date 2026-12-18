"""Session, offline sync, and AppBackend integration tests for Belter Promo."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock

from bakkis_sorter.backend import AppBackend
from bakkis_sorter.promos.belter import BelterAuthExpiredError
from bakkis_sorter.promos.models import InflytePromo, InflyteTrack
from bakkis_sorter.promos.session import InflyteSession


class _FakeSessionStorage:
    def __init__(self) -> None:
        self.reviews: list[tuple] = []
        self.catalog: list[tuple] = []
        self.signatures: list[dict] = []
        self.offline: list[dict] = []
        self.promo_cache: dict[tuple[str, str], dict] = {}
        self.synced_ids: list[int] = []

    def record_review(self, source: str, promo_key: str, decision: str, payload: dict, media_paths=None) -> None:
        self.reviews.append((source, promo_key, decision, payload))

    def upsert_promo_catalog(self, promo, **kwargs) -> None:
        self.catalog.append((promo.promo_key, kwargs))

    def record_track_signature(self, **kwargs) -> None:
        self.signatures.append(kwargs)

    def get_pending_offline_reviews(self) -> list[dict]:
        return [o for o in self.offline if o["id"] not in self.synced_ids]

    def get_promo_cache(self, source: str, promo_key: str):
        return self.promo_cache.get((source, promo_key))

    def mark_offline_review_synced(self, rev_id: int) -> None:
        self.synced_ids.append(rev_id)

    def mark_offline_review_failed(self, rev_id: int, err: str) -> None:
        raise AssertionError(f"Offline sync failed unexpectedly: {err}")

    def get_offline_review_count(self) -> int:
        return len(self.get_pending_offline_reviews())


def _sample_belter_promo(rel_id: int, tid: int, name: str) -> InflytePromo:
    return InflytePromo(
        release_id=rel_id,
        name=name,
        sender_label="Test Label",
        release_date="2026-05-01",
        thumbnail_url="",
        full_image_url="",
        summary="",
        source="belter",
        submission_id=f"{rel_id}:{tid}",
        tracks=[
            InflyteTrack(
                id=f"b-{tid}",
                inflyte_track_id=tid,
                release_id=rel_id,
                name=name,
                artist_name="Artist",
                duration=300.0,
                track_index=0,
                track_total=1,
                source="belter",
            )
        ],
    )


def test_belter_session_actions_route_download_and_pass():
    store = _FakeSessionStorage()
    belter_bridge = MagicMock()
    belter_bridge.download_track.return_value = {"delivery": "dropbox", "name": "Track.aiff", "format": "aiff"}

    p1 = _sample_belter_promo(301, 701, "Track A (Extended Mix)")
    p2 = _sample_belter_promo(302, 702, "Track B (Extended Mix)")

    sess = InflyteSession(
        [p1, p2],
        bridge=MagicMock(),
        trackstack_bridge=MagicMock(),
        belter_bridge=belter_bridge,
        storage=store,
        presets=None,
        settings=lambda: {},
    )
    try:
        act1 = sess.sort("b-701", "swipe", 2)
        assert act1.kind == "download"
        assert act1.rating is None
        assert act1.comment is None

        act2 = sess.sort("b-702", "swipe", 1)
        assert act2.kind == "dismiss"
        sess.flush()

        belter_bridge.download_track.assert_called_once()
        belter_bridge.pass_promo.assert_called_once_with(p2)
        assert [r[2] for r in store.reviews] == ["download", "pass"]
    finally:
        sess.close()


def test_belter_offline_sync_replays_active_track_and_dest_dir(tmp_path: Path):
    store = _FakeSessionStorage()
    promo = InflytePromo(
        release_id=400,
        name="Paired (Extended Mix)",
        sender_label="Label",
        release_date="2026-05-01",
        thumbnail_url="",
        full_image_url="",
        summary="",
        source="belter",
        submission_id="400:801",
        tracks=[
            InflyteTrack(id="b-801", inflyte_track_id=801, release_id=400, name="Paired (Extended Mix)", artist_name="DJ", duration=310.0, track_index=0, track_total=2, source="belter"),
            InflyteTrack(id="b-802", inflyte_track_id=802, release_id=400, name="Paired (Radio Edit)", artist_name="DJ", duration=180.0, track_index=1, track_total=2, source="belter"),
        ],
    )
    store.promo_cache[("belter", "400:801")] = promo.to_dict()
    store.offline.append(
        {
            "id": 1,
            "source": "belter",
            "promo_key": "400:801",
            "decision": "download",
            "release_id": 400,
            "rating": None,
            "comment": None,
            "favourite_track_id": 802,
            "promo_name": "Paired (Extended Mix)",
        }
    )

    belter_bridge = MagicMock()
    sess = InflyteSession(
        [],
        bridge=MagicMock(),
        trackstack_bridge=MagicMock(),
        belter_bridge=belter_bridge,
        storage=store,
        presets=None,
        settings=lambda: {"promo_download_dir": str(tmp_path)},
    )
    try:
        res = sess.sync_offline_reviews()
        assert res["synced"] == 1
        assert res["failed"] == 0
        _, kwargs = belter_bridge.download_track.call_args
        assert kwargs["active_track"].inflyte_track_id == 802
        assert kwargs["dest_dir"] == tmp_path
    finally:
        sess.close()


def test_backend_all_mode_surfaces_belter_auth_expired_notice(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("bakkis_sorter.config.config_dir", lambda: tmp_path)
    monkeypatch.setattr("bakkis_sorter.backend.save_settings", lambda s: s)
    backend = AppBackend()
    try:
        inf_promo = InflytePromo(
            release_id=1,
            name="Inflyte Release",
            sender_label="Label",
            release_date="2026-05-01",
            thumbnail_url="",
            full_image_url="",
            summary="",
            source="inflyte",
            tracks=[
                InflyteTrack(
                    id="inf-1",
                    inflyte_track_id=11,
                    release_id=1,
                    name="Track 1",
                    artist_name="Artist",
                    duration=240.0,
                    track_index=0,
                    track_total=1,
                    source="inflyte",
                )
            ],
        )
        backend.inflyte_bridge = MagicMock()
        backend.inflyte_bridge.check_auth_status.return_value = {"connected": True, "window_open": False}
        backend.inflyte_bridge.fetch_initial_promos.return_value = ([inf_promo], [])

        backend.trackstack_bridge = MagicMock()
        backend.trackstack_bridge.check_auth_status.return_value = {"connected": False, "window_open": False}

        backend.belter_bridge = MagicMock()
        backend.belter_bridge.check_auth_status.return_value = {"connected": True, "window_open": False}
        backend.belter_bridge.fetch_pending_promos.side_effect = BelterAuthExpiredError("Belter Promo session expired (HTTP 401)")

        backend.api_load_inflyte(source="all")
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if backend.session is not None and any("Belter session expired" in n["message"] for n in backend.session.notices):
                break
            time.sleep(0.05)

        assert backend.session is not None
        assert any("Belter session expired" in n["message"] for n in backend.session.notices)
    finally:
        backend.close()
