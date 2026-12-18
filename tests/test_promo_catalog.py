"""Tests for persistent promo catalog storage (`promo_catalog_releases` & `promo_catalog_tracks`)."""

from __future__ import annotations

import secrets
from pathlib import Path

from bakkis_sorter.promos.models import PromoRelease, PromoTrack
from bakkis_sorter.storage import EncryptedStorage, ReadOnlyCatalogReader
from bakkis_sorter.storage.catalog import normalize_release_date


def _make_storage(tmp_path: Path) -> EncryptedStorage:
    return EncryptedStorage(db_path=tmp_path / "music_sorter.db", master_key=secrets.token_bytes(32))


def test_normalize_release_date_formats() -> None:
    assert normalize_release_date("2026-12-18") == "2026-12-18"
    assert normalize_release_date("2026-12-18T00:00:00Z") == "2026-12-18"
    assert normalize_release_date("18 Dec 2026") == "2026-12-18"
    assert normalize_release_date("18th December 2026") == "2026-12-18"
    assert normalize_release_date("not a date") == ""
    assert normalize_release_date("") == ""


def test_catalog_upsert_survives_record_review(tmp_path: Path) -> None:
    st = _make_storage(tmp_path)
    try:
        release = PromoRelease(
            release_id=9001,
            name="House Is My Drug",
            sender_label="Data Transmission",
            release_date="2027-01-08",
            thumbnail_url="",
            full_image_url="",
            summary="Promo summary",
            source="inflyte",
            tracks=[
                PromoTrack(
                    id="1001",
                    inflyte_track_id=501,
                    release_id=9001,
                    name="House Is My Drug (Extended Mix)",
                    artist_name="Rauq",
                    duration=312.5,
                    track_index=0,
                    track_total=2,
                    source="inflyte",
                ),
                PromoTrack(
                    id="1002",
                    inflyte_track_id=502,
                    release_id=9001,
                    name="House Is My Drug (Radio Edit)",
                    artist_name="Rauq",
                    duration=180.0,
                    track_index=1,
                    track_total=2,
                    source="inflyte",
                ),
            ],
        )

        st.upsert_promo_catalog(release)
        # Simulate review purging promo_cache and updating catalog with decision
        st.record_review("inflyte", release.promo_key, "rate_5", {"promo_name": release.name, "rating": 5})
        st.upsert_promo_catalog(release, decision="rate_5", rating=5, comment="Banger!")

        releases = st.query_catalog_releases(source="inflyte")
        assert len(releases) == 1
        assert releases[0]["release_date"] == "2027-01-08"
        assert releases[0]["sender_label"] == "Data Transmission"
        assert releases[0]["decision"] == "rate_5"
        assert releases[0]["rating"] == 5

        tracks = st.query_catalog_tracks(source="inflyte")
        assert len(tracks) == 2
        assert {t["title"] for t in tracks} == {
            "House Is My Drug (Extended Mix)",
            "House Is My Drug (Radio Edit)",
        }

        # Verify ReadOnlyCatalogReader works without master key
        reader = ReadOnlyCatalogReader(tmp_path / "music_sorter.db")
        stats = reader.get_catalog_stats()
        assert stats == {"sources": ["inflyte"], "release_count": 1, "track_count": 2}
        assert len(reader.query_catalog_tracks(artist="Rauq")) == 2
    finally:
        st.close()


def test_trackstack_submitted_at_not_mistaken_for_release_date(tmp_path: Path) -> None:
    st = _make_storage(tmp_path)
    try:
        release = PromoRelease(
            release_id=123456,
            name="Murda (Extended Mix)",
            sender_label="PJAMA SAM",
            release_date="",
            submitted_at="2026-12-16T17:49:00Z",
            thumbnail_url="",
            full_image_url="",
            summary="PJAMA SAM",
            source="trackstack",
            submission_id="sub_abc",
            tracks=[
                PromoTrack(
                    id="2001",
                    inflyte_track_id=888,
                    release_id=123456,
                    name="Murda (Extended Mix)",
                    artist_name="PJAMA SAM",
                    duration=238.15,
                    track_index=0,
                    track_total=1,
                    source="trackstack",
                    submission_track_id="st_1",
                    bpm=130.0,
                    genre="Tech House",
                )
            ],
        )
        st.upsert_promo_catalog(
            release,
            decision="rate_5",
            downloaded_paths=["~/Downloads/Murda - PJAMA SAM (Extended Mix).wav"],
        )
        rels = st.query_catalog_releases(source="trackstack")
        assert len(rels) == 1
        assert rels[0]["release_date"] == ""
        assert rels[0]["submitted_at"] == "2026-12-16T17:49:00Z"

        trks = st.query_catalog_tracks(filename="Murda - PJAMA SAM (Extended Mix).wav")
        assert len(trks) == 1
        assert trks[0]["artist_name"] == "PJAMA SAM"
        assert trks[0]["title"] == "Murda (Extended Mix)"
        assert trks[0]["bpm"] == 130.0
    finally:
        st.close()
