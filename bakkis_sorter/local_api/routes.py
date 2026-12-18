"""HTTP route handlers for ``/api/v1/*`` Local Promo Metadata API."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any, Optional

from .. import __version__
from .matcher import compare_tracks

API_VERSION = "1.0.0"


def _first(qs: dict[str, list[str]], key: str) -> Optional[str]:
    vals = qs.get(key)
    if not vals:
        return None
    v = str(vals[0]).strip()
    return v or None


def _parse_int(val: Optional[str], default: int, *, minimum: int = 0, maximum: int = 2000) -> int:
    if val is None:
        return default
    try:
        n = int(val)
    except ValueError:
        return default
    return max(minimum, min(maximum, n))


def _parse_float(val: Optional[str]) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def handle_v1_request(
    method: str,
    route: str,
    query: dict[str, list[str]],
    body: Optional[dict[str, Any]],
    catalog: Any,
    *,
    mode: str = "app",
) -> tuple[int, dict[str, Any]]:
    """Dispatch a ``/api/v1/*`` request and return ``(http_status, json_dict)``."""
    verb = method.upper()
    path = route.rstrip("/") or "/"
    if catalog is None:
        return int(HTTPStatus.SERVICE_UNAVAILABLE), {"error": "Promo catalog storage is unavailable"}

    if verb in ("GET", "HEAD") and path == "/api/v1/health":
        stats = catalog.get_catalog_stats()
        return int(HTTPStatus.OK), {
            "status": "ok",
            "app_version": __version__,
            "api_version": API_VERSION,
            "mode": mode,
            "sources": stats.get("sources", []),
            "release_count": stats.get("release_count", 0),
            "track_count": stats.get("track_count", 0),
        }

    if verb in ("GET", "HEAD") and path == "/api/v1/promos":
        releases = catalog.query_catalog_releases(
            source=_first(query, "source"),
            decision=_first(query, "decision"),
            since=_parse_float(_first(query, "since")),
            q=_first(query, "q"),
            limit=_parse_int(_first(query, "limit"), 100, minimum=1, maximum=1000),
            offset=_parse_int(_first(query, "offset"), 0, minimum=0, maximum=100000),
        )
        return int(HTTPStatus.OK), {"count": len(releases), "promos": releases}

    if verb in ("GET", "HEAD") and path == "/api/v1/tracks":
        tracks = catalog.query_catalog_tracks(
            source=_first(query, "source"),
            decision=_first(query, "decision"),
            artist=_first(query, "artist"),
            title=_first(query, "title"),
            filename=_first(query, "filename"),
            since=_parse_float(_first(query, "since")),
            limit=_parse_int(_first(query, "limit"), 250, minimum=1, maximum=2000),
            offset=_parse_int(_first(query, "offset"), 0, minimum=0, maximum=100000),
        )
        return int(HTTPStatus.OK), {"count": len(tracks), "tracks": tracks}

    if verb == "POST" and path == "/api/v1/promos/compare":
        payload = body if isinstance(body, dict) else {}
        queries = payload.get("tracks")
        if not isinstance(queries, list) or not all(isinstance(q, dict) for q in queries):
            return int(HTTPStatus.BAD_REQUEST), {"error": "Field 'tracks' must be a JSON array of objects"}
        source = payload.get("source")
        min_conf = payload.get("min_confidence", 0.72)
        try:
            min_conf_f = max(0.0, min(1.0, float(min_conf)))
        except (TypeError, ValueError):
            min_conf_f = 0.72

        cat_releases = catalog.query_catalog_releases(source=source, limit=0)
        cat_tracks = catalog.query_catalog_tracks(source=source, limit=0)
        results = compare_tracks(queries, cat_tracks, cat_releases, min_confidence=min_conf_f)
        matched_count = sum(1 for r in results if r.get("matched"))
        return int(HTTPStatus.OK), {
            "total": len(results),
            "matched": matched_count,
            "results": results,
        }

    return int(HTTPStatus.NOT_FOUND), {"error": f"Unknown endpoint: {verb} {path}"}
