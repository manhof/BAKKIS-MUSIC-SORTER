"""Local Promo Metadata API (v1) package for Music Sorter."""

from __future__ import annotations

from .daemon import (
    DAEMON_LABEL,
    DEFAULT_LOCAL_API_PORT,
    LOCAL_API_JSON,
    LocalApiDaemonServer,
    clear_discovery_file,
    daemon_status,
    install_daemon,
    read_discovery_file,
    run_daemon_forever,
    sync_daemon_state,
    uninstall_daemon,
    write_discovery_file,
)
from .matcher import compare_tracks
from .routes import API_VERSION, handle_v1_request

__all__ = [
    "API_VERSION",
    "DAEMON_LABEL",
    "DEFAULT_LOCAL_API_PORT",
    "LOCAL_API_JSON",
    "LocalApiDaemonServer",
    "clear_discovery_file",
    "compare_tracks",
    "daemon_status",
    "handle_v1_request",
    "install_daemon",
    "read_discovery_file",
    "run_daemon_forever",
    "sync_daemon_state",
    "uninstall_daemon",
    "write_discovery_file",
]
