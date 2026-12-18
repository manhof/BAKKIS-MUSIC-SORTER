"""Track comparison and field-diff engine for the Local Promo Metadata API."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from ..storage.catalog import normalize_match_text

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_MIX_PAREN_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]\s*")
_DURATION_TOLERANCE_SEC = 3.5


def _tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower()))


def _strip_mix(text: str) -> str:
    return _MIX_PAREN_RE.sub(" ", text or "").strip()


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if not inter:
        return 0.0
    return inter / float(len(a | b))


def _duration_close(d1: Optional[float], d2: Optional[float]) -> Optional[bool]:
    if not d1 or not d2 or d1 <= 0 or d2 <= 0:
        return None
    return abs(float(d1) - float(d2)) <= _DURATION_TOLERANCE_SEC


def _score_candidate(
    query: dict[str, Any],
    track: dict[str, Any],
    release: dict[str, Any],
) -> tuple[float, str, bool]:
    """Return ``(confidence, strategy, artist_title_swapped)`` for a single candidate track."""
    q_path = str(query.get("path") or "").strip()
    q_fname = Path(str(query.get("filename") or q_path or "")).name.lower()
    q_stem_norm = normalize_match_text(Path(q_fname).stem) if q_fname else ""
    q_artist = str(query.get("artist") or "").strip()
    q_title = str(query.get("title") or "").strip()
    q_dur = query.get("duration")

    t_dl_fname = str(track.get("downloaded_filename") or "").strip().lower()
    t_artist = str(track.get("artist_name") or "").strip()
    t_title = str(track.get("title") or "").strip()
    t_dur = track.get("duration")

    dl_paths = [str(p) for p in (release.get("downloaded_paths") or [])]
    if q_path and q_path in dl_paths:
        if not t_dl_fname or Path(q_path).name.lower() == t_dl_fname:
            return 1.0, "exact_download_path", False

    if q_fname and t_dl_fname and q_fname == t_dl_fname:
        return 1.0, "exact_filename", False

    # Also match stripped stem when Platinum Notes added `_PN` or changed extension (.wav -> .aiff)
    if q_stem_norm and t_dl_fname:
        t_dl_stem = normalize_match_text(Path(t_dl_fname).stem)
        q_stem_clean = re.sub(r"pn$", "", q_stem_norm)
        if t_dl_stem and (q_stem_norm == t_dl_stem or q_stem_clean == t_dl_stem):
            return 0.98, "exact_filename_stem", False

    q_na = normalize_match_text(q_artist)
    q_nt = normalize_match_text(q_title)
    q_nt_base = normalize_match_text(_strip_mix(q_title))
    t_na = track.get("norm_artist") or normalize_match_text(t_artist)
    t_nt = track.get("norm_title") or normalize_match_text(t_title)
    t_nt_base = normalize_match_text(_strip_mix(t_title))
    dur_ok = _duration_close(q_dur, t_dur)

    # Exact artist + title match
    if q_na and q_nt and t_na and t_nt:
        if q_na == t_na and (q_nt == t_nt or (q_nt_base and q_nt_base == t_nt_base)):
            conf = 0.96 if dur_ok is True else (0.94 if dur_ok is None else 0.85)
            return conf, "exact_artist_title", False

        # Swapped artist/title detection (e.g. local "Murda - PJAMA SAM (Extended Mix)")
        q_na_base = normalize_match_text(_strip_mix(q_artist))
        if (q_na == t_nt or (q_na_base and q_na_base == t_nt_base)) and (
            q_nt == t_na or (q_nt_base and q_nt_base == t_na)
        ):
            conf = 0.92 if dur_ok is not False else 0.84
            return conf, "swapped_artist_title", True

    # Fuzzy token similarity
    q_title_toks = _tokens(_strip_mix(q_title))
    t_title_toks = _tokens(_strip_mix(t_title))
    q_artist_toks = _tokens(q_artist)
    t_artist_toks = _tokens(t_artist)

    title_sim = _jaccard(q_title_toks, t_title_toks)
    artist_sim = _jaccard(q_artist_toks, t_artist_toks)
    if title_sim >= 0.75 and artist_sim >= 0.5:
        base = 0.75 + 0.15 * ((title_sim + artist_sim) / 2.0)
        if dur_ok is True:
            base = min(0.92, base + 0.05)
        elif dur_ok is False:
            base -= 0.10
        if base >= 0.72:
            return round(base, 3), "fuzzy_artist_title", False

    # Swapped fuzzy match (handles e.g. "Murda" vs "PJAMA SAM (Extended Mix)")
    swap_t_sim = _jaccard(_tokens(_strip_mix(q_artist)), t_title_toks)
    swap_a_sim = _jaccard(_tokens(_strip_mix(q_title)), t_artist_toks)
    if swap_t_sim >= 0.75 and swap_a_sim >= 0.75:
        base = 0.86 if dur_ok is not False else 0.76
        return round(base, 3), "swapped_artist_title", True

    # Title + close duration fallback when artist tag is blank/generic
    if title_sim >= 0.85 and dur_ok is True:
        return round(0.78 + 0.08 * title_sim, 3), "fuzzy_title_duration", False

    return 0.0, "", False


def _build_diffs(
    query: dict[str, Any],
    provided: dict[str, Any],
    swapped: bool,
) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []

    q_artist = str(query.get("artist") or "").strip()
    q_title = str(query.get("title") or "").strip()
    q_date = str(query.get("release_date") or "").strip()
    q_label = str(query.get("label") or "").strip()
    q_genre = str(query.get("genre") or "").strip()

    p_artist = str(provided.get("artist") or "").strip()
    p_title = str(provided.get("title") or "").strip()
    p_date = str(provided.get("release_date") or "").strip()
    p_label = str(provided.get("label") or "").strip()
    p_genre = str(provided.get("genre") or "").strip()

    if p_artist:
        if not q_artist:
            diffs.append({"field": "artist", "local_value": "", "promo_value": p_artist, "action": "fill_missing"})
        elif swapped or normalize_match_text(q_artist) != normalize_match_text(p_artist):
            diffs.append({"field": "artist", "local_value": q_artist, "promo_value": p_artist, "action": "flag_mismatch"})

    if p_title:
        if not q_title:
            diffs.append({"field": "title", "local_value": "", "promo_value": p_title, "action": "fill_missing"})
        elif swapped or normalize_match_text(_strip_mix(q_title)) != normalize_match_text(_strip_mix(p_title)):
            diffs.append({"field": "title", "local_value": q_title, "promo_value": p_title, "action": "flag_mismatch"})

    if p_date:
        if not q_date:
            diffs.append({"field": "release_date", "local_value": "", "promo_value": p_date, "action": "fill_missing"})
        elif q_date != p_date:
            diffs.append({"field": "release_date", "local_value": q_date, "promo_value": p_date, "action": "flag_mismatch"})

    if p_label:
        if not q_label:
            diffs.append({"field": "label", "local_value": "", "promo_value": p_label, "action": "fill_missing"})
        elif normalize_match_text(q_label) != normalize_match_text(p_label):
            diffs.append({"field": "label", "local_value": q_label, "promo_value": p_label, "action": "flag_mismatch"})

    if p_genre and not q_genre:
        diffs.append({"field": "genre", "local_value": "", "promo_value": p_genre, "action": "fill_missing"})

    return diffs


def compare_tracks(
    queries: list[dict[str, Any]],
    catalog_tracks: list[dict[str, Any]],
    catalog_releases: list[dict[str, Any]],
    *,
    min_confidence: float = 0.72,
) -> list[dict[str, Any]]:
    """Compare a batch of local audio file metadata dicts against catalog tracks/releases."""
    rel_map: dict[tuple[str, str], dict[str, Any]] = {
        (str(r.get("source") or ""), str(r.get("promo_key") or "")): r
        for r in catalog_releases
    }

    results: list[dict[str, Any]] = []
    for query in queries:
        best_score = 0.0
        best_strategy = ""
        best_swapped = False
        best_track: Optional[dict[str, Any]] = None
        best_release: Optional[dict[str, Any]] = None

        for tr in catalog_tracks:
            rel = rel_map.get((str(tr.get("source") or ""), str(tr.get("promo_key") or "")), {})
            score, strategy, swapped = _score_candidate(query, tr, rel)
            if score > best_score:
                best_score = score
                best_strategy = strategy
                best_swapped = swapped
                best_track = tr
                best_release = rel

        if best_track is None or best_score < min_confidence:
            results.append(
                {
                    "query": {
                        "filename": str(query.get("filename") or ""),
                        "artist": str(query.get("artist") or ""),
                        "title": str(query.get("title") or ""),
                    },
                    "matched": False,
                    "confidence": 0.0,
                    "match_strategy": "",
                    "artist_title_swapped": False,
                    "source": "",
                    "promo_key": "",
                    "decision": None,
                    "provided": None,
                    "diffs": [],
                }
            )
            continue

        rel = best_release or {}
        provided = {
            "artist": str(best_track.get("artist_name") or "").strip(),
            "title": str(best_track.get("title") or "").strip(),
            "album": str(rel.get("name") or "").strip(),
            "promo_name": str(rel.get("name") or "").strip(),
            "label": str(rel.get("sender_label") or "").strip(),
            "release_date": str(rel.get("release_date") or "").strip(),
            "release_date_raw": str(rel.get("release_date_raw") or "").strip(),
            "submitted_at": str(rel.get("submitted_at") or "").strip(),
            "genre": str(best_track.get("genre") or "").strip(),
            "bpm": best_track.get("bpm"),
            "duration": best_track.get("duration"),
            "downloaded_filename": str(best_track.get("downloaded_filename") or "").strip(),
        }
        diffs = _build_diffs(query, provided, best_swapped)
        results.append(
            {
                "query": {
                    "filename": str(query.get("filename") or ""),
                    "artist": str(query.get("artist") or ""),
                    "title": str(query.get("title") or ""),
                },
                "matched": True,
                "confidence": round(best_score, 3),
                "match_strategy": best_strategy,
                "artist_title_swapped": best_swapped,
                "source": str(best_track.get("source") or ""),
                "promo_key": str(best_track.get("promo_key") or ""),
                "decision": rel.get("decision"),
                "provided": provided,
                "diffs": diffs,
            }
        )

    return results
