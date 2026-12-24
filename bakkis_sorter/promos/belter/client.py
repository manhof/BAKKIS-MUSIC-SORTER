"""Belter Promo REST API client helpers, JS scripts, and Radio/Extended mix grouping."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

BELTER_APP_URL = "https://dj.belter.promo"
BELTER_API_BASE_URL = "https://api.belter.promo"
BELTER_DEFAULT_FORMAT = "aiff"
BELTER_VALID_FORMATS = frozenset({"aiff", "wav", "mp3_320", "mp3_192", "flac"})

# Matches standalone trailing mix-length qualifiers like "(Radio Edit)", "(Extended Mix)", "(Extended)", "(Original Mix)"
_STANDALONE_MIX_QUALIFIER_RE = re.compile(
    r"\s*[\(\[]\s*(?:"
    r"radio\s+(?:edit|mix|version)|"
    r"short\s+(?:edit|mix|version)|"
    r"extended\s+(?:club\s+)?(?:mix|version|edit)|"
    r"extended|"
    r"original\s+mix"
    r")\s*[\)\]]\s*$",
    re.IGNORECASE,
)

# Matches the word "extended" inside a remix/version parenthetical like "(Artist Extended Remix)" or "(Extended Instrumental)"
_PAREN_GROUP_RE = re.compile(r"[\(\[]([^\)\]]+)[\)\]]")
_EXTENDED_WORD_RE = re.compile(r"\bextended\b", re.IGNORECASE)
_RADIO_WORD_RE = re.compile(r"\bradio\s*(?:edit|mix|version)?\b|\bshort\s+edit\b", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")

# Injected into https://dj.belter.promo WKWebView to inspect JWT auth & expiration without network calls
_INTERCEPTOR_JS = """
(function() {
    let rawToken = null;
    try {
        rawToken = localStorage.getItem('jwt_access_token') || null;
    } catch (_) {}

    const decodeJwtPayload = (tok) => {
        if (!tok || typeof tok !== 'string') return null;
        const clean = tok.replace(/^Bearer\\s+/i, '').trim();
        const parts = clean.split('.');
        if (parts.length !== 3) return null;
        try {
            let b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
            while (b64.length % 4) b64 += '=';
            return JSON.parse(atob(b64));
        } catch (_) {
            return null;
        }
    };

    const payload = decodeJwtPayload(rawToken);
    const nowSec = Math.floor(Date.now() / 1000);
    const exp = payload && typeof payload.exp === 'number' ? payload.exp : null;
    const tokenExpired = exp !== null && exp <= (nowSec + 30);
    const userId = payload && payload.sub != null ? Number(payload.sub) : null;

    const href = String(location.href || '');
    const isLogin = /\\/(?:sign-in|login|auth|register|invite)/i.test(href);
    let hasRefreshHint = false;
    try {
        for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i) || '';
            if (/(?:refresh|session|remember)/i.test(k) && localStorage.getItem(k)) {
                hasRefreshHint = true;
                break;
            }
        }
    } catch (_) {}
    const hasAuth = !!rawToken && !tokenExpired;
    const ready = hasAuth && !isLogin && (Number.isFinite(userId) && userId > 0);

    return {
        href,
        isLogin,
        hasAuth,
        tokenExpired,
        hasRefreshHint,
        ready,
        userId: Number.isFinite(userId) ? userId : null
    };
})();
"""


def build_belter_async_fetch_js(
    *,
    api_base_url: str,
    method: str,
    path: str,
    payload: Any = None,
) -> str:
    """Build an async JS body for ``WKWebView.callAsyncJavaScript`` that calls ``api.belter.promo``."""
    url = f"{api_base_url.rstrip('/')}/{path.lstrip('/')}"
    method_upper = method.upper()
    url_json = json.dumps(url)
    method_json = json.dumps(method_upper)
    body_json = json.dumps(json.dumps(payload)) if payload is not None else "null"
    return f"""
const url = {url_json};
const method = {method_json};
const bodyStr = {body_json};
const headers = {{ 'Accept': 'application/json' }};
if (bodyStr !== null) {{
    headers['Content-Type'] = 'application/json';
}}
try {{
    const tok = localStorage.getItem('jwt_access_token');
    if (tok) headers['Authorization'] = tok.startsWith('Bearer ') ? tok : ('Bearer ' + tok);
}} catch (_) {{}}
const opts = {{ method, headers, cache: 'no-store' }};
if (bodyStr !== null) opts.body = bodyStr;
const resp = await fetch(url, opts);
const retryAfter = resp.headers.get('retry-after');
let data = null;
const text = await resp.text();
try {{
    data = text ? JSON.parse(text) : null;
}} catch (_) {{
    data = text;
}}
return JSON.stringify({{ status: resp.status, data, retryAfter: retryAfter ? parseFloat(retryAfter) : null }});
"""


def build_belter_sync_request_js(
    *,
    api_base_url: str,
    method: str,
    path: str,
    payload: Any = None,
) -> str:
    """Synchronous XHR fallback for ``_eval_async_js`` if async evaluation is unavailable."""
    url = f"{api_base_url.rstrip('/')}/{path.lstrip('/')}"
    method_upper = method.upper()
    url_json = json.dumps(url)
    method_json = json.dumps(method_upper)
    body_json = json.dumps(json.dumps(payload)) if payload is not None else "null"
    return f"""
(function() {{
    const url = {url_json};
    const method = {method_json};
    const bodyStr = {body_json};
    const xhr = new XMLHttpRequest();
    xhr.open(method, url, false);
    xhr.setRequestHeader('Accept', 'application/json');
    if (bodyStr !== null) xhr.setRequestHeader('Content-Type', 'application/json');
    try {{
        const tok = localStorage.getItem('jwt_access_token');
        if (tok) xhr.setRequestHeader('Authorization', tok.startsWith('Bearer ') ? tok : ('Bearer ' + tok));
    }} catch (_) {{}}
    xhr.send(bodyStr);
    const retryAfter = xhr.getResponseHeader('retry-after');
    let data = null;
    try {{
        data = xhr.responseText ? JSON.parse(xhr.responseText) : null;
    }} catch (_) {{
        data = xhr.responseText;
    }}
    return {{ status: xhr.status, data, retryAfter }};
}})();
"""


def is_radio_variant(raw_track: dict[str, Any]) -> bool:
    """Return True if a Belter track represents a Radio Edit / short radio version."""
    if bool(raw_track.get("radio")):
        return True
    title = str(raw_track.get("track") or "")
    return bool(_RADIO_WORD_RE.search(title))


def normalize_belter_pair_key(raw_track: dict[str, Any]) -> tuple[int, str]:
    """Compute a deduplication key pairing Radio/Original and Extended versions of the same mix.

    Distinct remixes (e.g. different remixers) retain their remixer name in the key so they
    stay separate cards, while ``(Radio Edit)`` + ``(Extended Mix)`` and
    ``(Foo Extended Remix)`` + ``(Foo Remix)`` collapse into one key.
    """
    campaign_id = int(raw_track.get("campaign_id") or 0)
    title = _WHITESPACE_RE.sub(" ", str(raw_track.get("track") or "").strip())

    # 1. Strip standalone trailing Radio / Extended / Original Mix qualifiers
    stripped = _STANDALONE_MIX_QUALIFIER_RE.sub("", title).strip()

    # 2. Within any remaining parenthetical (e.g. "(Artist Extended Remix)"), remove the word "extended"
    def _clean_paren(match: re.Match[str]) -> str:
        inner = _EXTENDED_WORD_RE.sub("", match.group(1))
        inner = _WHITESPACE_RE.sub(" ", inner).strip(" -–")
        return f"({inner})" if inner else ""

    normalized = _PAREN_GROUP_RE.sub(_clean_paren, stripped)
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip().lower()
    return (campaign_id, normalized)


def group_belter_tracks(raw_tracks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group Belter inbox tracks per-track while collapsing Radio/Extended pairs into one card.

    Preserves inbox ordering of first appearance. Within each combined group, orders the
    DJ / Extended (non-radio) mix first and the Radio Edit last.
    """
    grouped: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    order: list[tuple[int, str]] = []

    for item in raw_tracks:
        if not isinstance(item, dict):
            continue
        key = normalize_belter_pair_key(item)
        if key not in grouped:
            order.append(key)
        grouped[key].append(item)

    result: list[list[dict[str, Any]]] = []
    for key in order:
        items = grouped[key]
        if len(items) > 1:
            items.sort(
                key=lambda tr: (
                    1 if is_radio_variant(tr) else 0,
                    0 if _EXTENDED_WORD_RE.search(str(tr.get("track") or "")) else 1,
                    -float(tr.get("duration") or 0),
                )
            )
        result.append(items)
    return result
