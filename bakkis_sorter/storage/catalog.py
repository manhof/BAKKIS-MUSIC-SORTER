"""Persistent, source-agnostic promo catalog storage (`promo_catalog_releases` & `promo_catalog_tracks`).

Stores non-secret promo metadata (release dates, labels, artists, titles, durations,
BPM, genres, review decisions, and downloaded file paths) in plaintext SQLite tables
so local consumers and the Local API can verify tracks even after `promo_cache` is purged.
"""

from __future__ import annotations

import datetime
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T\s].*)?$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%Y/%m/%d",
    "%d-%m-%Y",
)


def normalize_match_text(text: str) -> str:
    """Lowercase alphanumeric normalization for resilient SQLite index matching."""
    return _NON_ALNUM_RE.sub("", (text or "").lower())


def normalize_release_date(raw: Optional[str]) -> str:
    """Normalize common promo date strings into strict ``YYYY-MM-DD`` or ``""``."""
    s = (raw or "").strip()
    if not s:
        return ""
    m = _ISO_DATE_RE.match(s)
    if m:
        try:
            datetime.date.fromisoformat(m.group(1))
            return m.group(1)
        except ValueError:
            return ""
    # Strip ordinal suffixes like "16th Dec 2026" -> "16 Dec 2026"
    cleaned = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def init_catalog_schema(conn: sqlite3.Connection) -> None:
    """Create persistent promo catalog tables and indexes if absent."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS promo_catalog_releases (
            source TEXT NOT NULL,
            promo_key TEXT NOT NULL,
            release_id INTEGER NOT NULL DEFAULT 0,
            name TEXT NOT NULL DEFAULT '',
            sender_label TEXT NOT NULL DEFAULT '',
            release_date TEXT NOT NULL DEFAULT '',
            release_date_raw TEXT NOT NULL DEFAULT '',
            submitted_at TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            decision TEXT,
            rating INTEGER,
            comment TEXT NOT NULL DEFAULT '',
            downloaded_paths_json TEXT NOT NULL DEFAULT '[]',
            first_seen_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            reviewed_at REAL,
            PRIMARY KEY (source, promo_key)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS promo_catalog_tracks (
            source TEXT NOT NULL,
            promo_key TEXT NOT NULL,
            track_key TEXT NOT NULL,
            artist_name TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            norm_artist TEXT NOT NULL DEFAULT '',
            norm_title TEXT NOT NULL DEFAULT '',
            duration REAL NOT NULL DEFAULT 0.0,
            bpm REAL,
            genre TEXT NOT NULL DEFAULT '',
            track_index INTEGER NOT NULL DEFAULT 0,
            track_total INTEGER NOT NULL DEFAULT 1,
            downloaded_filename TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL,
            PRIMARY KEY (source, promo_key, track_key)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cat_rel_source_dec ON promo_catalog_releases(source, decision)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cat_rel_updated ON promo_catalog_releases(updated_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cat_trk_norm ON promo_catalog_tracks(norm_artist, norm_title)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cat_trk_dl ON promo_catalog_tracks(downloaded_filename)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cat_trk_updated ON promo_catalog_tracks(updated_at DESC)")


def _track_key(tr: Any, idx: int) -> str:
    sub_tid = getattr(tr, "submission_track_id", None)
    if sub_tid:
        return str(sub_tid)
    inf_tid = getattr(tr, "inflyte_track_id", None)
    if inf_tid:
        return str(inf_tid)
    return f"idx_{idx}"


def _match_downloaded_filename(tr: Any, downloaded_paths: list[str], total_tracks: int) -> str:
    if not downloaded_paths:
        return ""
    if total_tracks == 1 and len(downloaded_paths) == 1:
        return Path(downloaded_paths[0]).name
    norm_title = normalize_match_text(getattr(tr, "name", ""))
    norm_artist = normalize_match_text(getattr(tr, "artist_name", ""))
    for p in downloaded_paths:
        fname = Path(p).name
        norm_fn = normalize_match_text(Path(p).stem)
        if norm_title and norm_title in norm_fn:
            if not norm_artist or norm_artist in norm_fn or len(downloaded_paths) == total_tracks:
                return fname
    idx = int(getattr(tr, "track_index", 0) or 0)
    if len(downloaded_paths) == total_tracks and 0 <= idx < len(downloaded_paths):
        return Path(downloaded_paths[idx]).name
    return ""


def _row_to_release(row: tuple) -> dict[str, Any]:
    try:
        dl = json.loads(row[12] or "[]")
        if not isinstance(dl, list):
            dl = []
    except ValueError:
        dl = []
    return {
        "source": row[0],
        "promo_key": row[1],
        "release_id": row[2],
        "name": row[3],
        "sender_label": row[4],
        "release_date": row[5],
        "release_date_raw": row[6],
        "submitted_at": row[7],
        "summary": row[8],
        "decision": row[9],
        "rating": row[10],
        "comment": row[11],
        "downloaded_paths": dl,
        "first_seen_at": row[13],
        "updated_at": row[14],
        "reviewed_at": row[15],
    }


def _row_to_track(row: tuple) -> dict[str, Any]:
    return {
        "source": row[0],
        "promo_key": row[1],
        "track_key": row[2],
        "artist_name": row[3],
        "title": row[4],
        "norm_artist": row[5],
        "norm_title": row[6],
        "duration": row[7],
        "bpm": row[8],
        "genre": row[9],
        "track_index": row[10],
        "track_total": row[11],
        "downloaded_filename": row[12],
        "updated_at": row[13],
    }


def _query_releases_on_conn(
    conn: sqlite3.Connection,
    *,
    source: Optional[str] = None,
    decision: Optional[str] = None,
    since: Optional[float] = None,
    q: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT source, promo_key, release_id, name, sender_label, release_date, "
        "release_date_raw, submitted_at, summary, decision, rating, comment, "
        "downloaded_paths_json, first_seen_at, updated_at, reviewed_at "
        "FROM promo_catalog_releases"
    )
    conds: list[str] = []
    params: list[Any] = []
    if source and source.strip().lower() not in ("all", ""):
        conds.append("source = ?")
        params.append(source.strip().lower())
    if decision and decision.strip().lower() not in ("all", ""):
        conds.append("decision = ?")
        params.append(decision.strip().lower())
    if since is not None:
        conds.append("updated_at >= ?")
        params.append(float(since))
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        conds.append("(lower(name) LIKE ? OR lower(sender_label) LIKE ? OR lower(summary) LIKE ?)")
        params.extend([like, like, like])
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY updated_at DESC"
    if limit > 0:
        sql += " LIMIT ? OFFSET ?"
        params.extend([int(limit), max(0, int(offset))])
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_row_to_release(r) for r in rows]


def _query_tracks_on_conn(
    conn: sqlite3.Connection,
    *,
    source: Optional[str] = None,
    decision: Optional[str] = None,
    artist: Optional[str] = None,
    title: Optional[str] = None,
    filename: Optional[str] = None,
    since: Optional[float] = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT t.source, t.promo_key, t.track_key, t.artist_name, t.title, "
        "t.norm_artist, t.norm_title, t.duration, t.bpm, t.genre, "
        "t.track_index, t.track_total, t.downloaded_filename, t.updated_at "
        "FROM promo_catalog_tracks t "
        "LEFT JOIN promo_catalog_releases r "
        "ON t.source = r.source AND t.promo_key = r.promo_key"
    )
    conds: list[str] = []
    params: list[Any] = []
    if source and source.strip().lower() not in ("all", ""):
        conds.append("t.source = ?")
        params.append(source.strip().lower())
    if decision and decision.strip().lower() not in ("all", ""):
        conds.append("r.decision = ?")
        params.append(decision.strip().lower())
    if artist and artist.strip():
        conds.append("t.norm_artist LIKE ?")
        params.append(f"%{normalize_match_text(artist)}%")
    if title and title.strip():
        conds.append("t.norm_title LIKE ?")
        params.append(f"%{normalize_match_text(title)}%")
    if filename and filename.strip():
        conds.append("lower(t.downloaded_filename) = ?")
        params.append(Path(filename.strip()).name.lower())
    if since is not None:
        conds.append("t.updated_at >= ?")
        params.append(float(since))
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY t.updated_at DESC"
    if limit > 0:
        sql += " LIMIT ? OFFSET ?"
        params.extend([int(limit), max(0, int(offset))])
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_row_to_track(r) for r in rows]


def _stats_on_conn(conn: sqlite3.Connection) -> dict[str, Any]:
    rel_count = int(conn.execute("SELECT COUNT(*) FROM promo_catalog_releases").fetchone()[0])
    trk_count = int(conn.execute("SELECT COUNT(*) FROM promo_catalog_tracks").fetchone()[0])
    src_rows = conn.execute(
        "SELECT DISTINCT source FROM promo_catalog_releases ORDER BY source"
    ).fetchall()
    return {
        "sources": [str(r[0]) for r in src_rows],
        "release_count": rel_count,
        "track_count": trk_count,
    }


class CatalogStorageMixin:
    """Storage mixin for persistent promo catalog releases and tracks."""

    def upsert_promo_catalog(
        self,
        release: Any,
        *,
        decision: Optional[str] = None,
        rating: Optional[int] = None,
        comment: Optional[str] = None,
        downloaded_paths: Optional[list[str | Path]] = None,
        reviewed_at: Optional[float] = None,
    ) -> None:
        """Persist or update a PromoRelease and all of its PromoTracks without losing review fields."""
        source = str(getattr(release, "source", "inflyte") or "inflyte").strip().lower()
        promo_key = str(getattr(release, "promo_key", "") or getattr(release, "release_id", "")).strip()
        if not promo_key:
            return

        now = time.time()
        raw_date = str(getattr(release, "release_date", "") or "").strip()
        norm_date = normalize_release_date(raw_date)
        submitted_at = str(getattr(release, "submitted_at", "") or "").strip()
        dl_list = [str(p) for p in (downloaded_paths or []) if p]

        with self._lock:
            existing = self._conn.execute(
                "SELECT decision, rating, comment, downloaded_paths_json, first_seen_at, reviewed_at "
                "FROM promo_catalog_releases WHERE source = ? AND promo_key = ?",
                (source, promo_key),
            ).fetchone()

            eff_decision = decision if decision is not None else (existing[0] if existing else None)
            eff_rating = rating if rating is not None else (existing[1] if existing else None)
            eff_comment = comment if comment is not None else (existing[2] if existing else "")
            if dl_list:
                eff_dl_json = json.dumps(dl_list)
            elif existing:
                eff_dl_json = existing[3] or "[]"
                try:
                    dl_list = json.loads(eff_dl_json)
                except ValueError:
                    dl_list = []
            else:
                eff_dl_json = "[]"
            first_seen = existing[4] if existing else now
            eff_reviewed = reviewed_at if reviewed_at is not None else (
                now if decision is not None else (existing[5] if existing else None)
            )

            self._conn.execute(
                """
                INSERT INTO promo_catalog_releases (
                    source, promo_key, release_id, name, sender_label,
                    release_date, release_date_raw, submitted_at, summary,
                    decision, rating, comment, downloaded_paths_json,
                    first_seen_at, updated_at, reviewed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, promo_key) DO UPDATE SET
                    release_id = excluded.release_id,
                    name = CASE WHEN excluded.name != '' THEN excluded.name ELSE promo_catalog_releases.name END,
                    sender_label = CASE WHEN excluded.sender_label != '' THEN excluded.sender_label ELSE promo_catalog_releases.sender_label END,
                    release_date = CASE WHEN excluded.release_date != '' THEN excluded.release_date ELSE promo_catalog_releases.release_date END,
                    release_date_raw = CASE WHEN excluded.release_date_raw != '' THEN excluded.release_date_raw ELSE promo_catalog_releases.release_date_raw END,
                    submitted_at = CASE WHEN excluded.submitted_at != '' THEN excluded.submitted_at ELSE promo_catalog_releases.submitted_at END,
                    summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE promo_catalog_releases.summary END,
                    decision = excluded.decision,
                    rating = excluded.rating,
                    comment = excluded.comment,
                    downloaded_paths_json = excluded.downloaded_paths_json,
                    updated_at = excluded.updated_at,
                    reviewed_at = excluded.reviewed_at
                """,
                (
                    source,
                    promo_key,
                    int(getattr(release, "release_id", 0) or 0),
                    str(getattr(release, "name", "") or "").strip(),
                    str(getattr(release, "sender_label", "") or "").strip(),
                    norm_date,
                    raw_date,
                    submitted_at,
                    str(getattr(release, "summary", "") or "").strip(),
                    eff_decision,
                    eff_rating,
                    eff_comment or "",
                    eff_dl_json,
                    first_seen,
                    now,
                    eff_reviewed,
                ),
            )

            tracks = list(getattr(release, "tracks", []) or [])
            total = len(tracks) or 1
            for idx, tr in enumerate(tracks):
                tkey = _track_key(tr, idx)
                artist_name = str(getattr(tr, "artist_name", "") or "").strip()
                title = str(getattr(tr, "name", "") or "").strip()
                dl_name = _match_downloaded_filename(tr, dl_list, total)
                self._conn.execute(
                    """
                    INSERT INTO promo_catalog_tracks (
                        source, promo_key, track_key, artist_name, title,
                        norm_artist, norm_title, duration, bpm, genre,
                        track_index, track_total, downloaded_filename, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source, promo_key, track_key) DO UPDATE SET
                        artist_name = excluded.artist_name,
                        title = excluded.title,
                        norm_artist = excluded.norm_artist,
                        norm_title = excluded.norm_title,
                        duration = excluded.duration,
                        bpm = COALESCE(excluded.bpm, promo_catalog_tracks.bpm),
                        genre = CASE WHEN excluded.genre != '' THEN excluded.genre ELSE promo_catalog_tracks.genre END,
                        track_index = excluded.track_index,
                        track_total = excluded.track_total,
                        downloaded_filename = CASE
                            WHEN excluded.downloaded_filename != '' THEN excluded.downloaded_filename
                            ELSE promo_catalog_tracks.downloaded_filename
                        END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        source,
                        promo_key,
                        tkey,
                        artist_name,
                        title,
                        normalize_match_text(artist_name),
                        normalize_match_text(title),
                        float(getattr(tr, "duration", 0.0) or 0.0),
                        getattr(tr, "bpm", None),
                        str(getattr(tr, "genre", "") or "").strip(),
                        int(getattr(tr, "track_index", idx) or 0),
                        int(getattr(tr, "track_total", total) or total),
                        dl_name,
                        now,
                    ),
                )
            self._conn.commit()

    def query_catalog_releases(self, **kwargs: Any) -> list[dict[str, Any]]:
        with self._lock:
            return _query_releases_on_conn(self._conn, **kwargs)

    def query_catalog_tracks(self, **kwargs: Any) -> list[dict[str, Any]]:
        with self._lock:
            return _query_tracks_on_conn(self._conn, **kwargs)

    def get_catalog_stats(self) -> dict[str, Any]:
        with self._lock:
            return _stats_on_conn(self._conn)


class ReadOnlyCatalogReader:
    """Read-only SQLite reader for the standalone Local API daemon (no master key required)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> Optional[sqlite3.Connection]:
        if not self.db_path.is_file():
            return None
        uri = f"file:{quote(str(self.db_path), safe='/')}?mode=ro"
        try:
            return sqlite3.connect(uri, uri=True, timeout=5.0)
        except sqlite3.Error:
            return None

    def _has_catalog_tables(self, conn: sqlite3.Connection) -> bool:
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='promo_catalog_releases'"
            ).fetchone()
            return row is not None
        except sqlite3.Error:
            return False

    def query_catalog_releases(self, **kwargs: Any) -> list[dict[str, Any]]:
        conn = self._connect()
        if conn is None:
            return []
        try:
            if not self._has_catalog_tables(conn):
                return []
            return _query_releases_on_conn(conn, **kwargs)
        finally:
            conn.close()

    def query_catalog_tracks(self, **kwargs: Any) -> list[dict[str, Any]]:
        conn = self._connect()
        if conn is None:
            return []
        try:
            if not self._has_catalog_tables(conn):
                return []
            return _query_tracks_on_conn(conn, **kwargs)
        finally:
            conn.close()

    def get_catalog_stats(self) -> dict[str, Any]:
        conn = self._connect()
        if conn is None:
            return {"sources": [], "release_count": 0, "track_count": 0}
        try:
            if not self._has_catalog_tables(conn):
                return {"sources": [], "release_count": 0, "track_count": 0}
            return _stats_on_conn(conn)
        finally:
            conn.close()
