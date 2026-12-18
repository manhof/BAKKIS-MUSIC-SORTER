"""Backwards-compatibility shim for bakkis_sorter.belter -> bakkis_sorter.promos.belter."""

from .promos.belter import (
    BELTER_API_BASE_URL,
    BELTER_APP_URL,
    BELTER_DEFAULT_FORMAT,
    BELTER_VALID_FORMATS,
    BelterAuthExpiredError,
    BelterBridge,
    group_belter_tracks,
    is_radio_variant,
    normalize_belter_pair_key,
)

__all__ = [
    "BELTER_API_BASE_URL",
    "BELTER_APP_URL",
    "BELTER_DEFAULT_FORMAT",
    "BELTER_VALID_FORMATS",
    "BelterAuthExpiredError",
    "BelterBridge",
    "group_belter_tracks",
    "is_radio_variant",
    "normalize_belter_pair_key",
]
