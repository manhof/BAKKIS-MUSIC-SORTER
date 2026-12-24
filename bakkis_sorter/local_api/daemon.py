"""Standalone Local API daemon server, discovery file (`local_api.json`), and macOS LaunchAgent manager."""

from __future__ import annotations

import hmac
import json
import os
import plistlib
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from .. import __version__
from ..config import config_dir, load_settings
from ..storage.catalog import ReadOnlyCatalogReader
from ..storage.crypto import DB_FILENAME
from .routes import API_VERSION, handle_v1_request

DAEMON_LABEL = "com.bakkis.music-sorter.api"
DEFAULT_LOCAL_API_PORT = 48625
LOCAL_API_JSON = "local_api.json"
MAX_BODY = 2 * 1024 * 1024


def discovery_path(cfg_dir: Optional[Path] = None) -> Path:
    return (Path(cfg_dir) if cfg_dir is not None else config_dir()) / LOCAL_API_JSON


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{DAEMON_LABEL}.plist"


def read_discovery_file(cfg_dir: Optional[Path] = None) -> Optional[dict[str, Any]]:
    p = discovery_path(cfg_dir)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_discovery_file(
    *,
    port: int,
    token: str,
    mode: str,
    cfg_dir: Optional[Path] = None,
) -> Path:
    """Atomically write ``local_api.json`` with ``0600`` permissions."""
    target = discovery_path(cfg_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "url": f"http://127.0.0.1:{int(port)}",
        "port": int(port),
        "token": str(token),
        "mode": str(mode),
        "pid": os.getpid(),
        "app_version": __version__,
        "api_version": API_VERSION,
        "updated_at": time.time(),
    }
    tmp = target.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(payload, indent=2))
    os.replace(tmp, target)
    return target


def clear_discovery_file(
    *,
    only_if_pid: Optional[int] = None,
    only_if_mode: Optional[str] = None,
    cfg_dir: Optional[Path] = None,
) -> bool:
    """Remove ``local_api.json`` if it matches optional pid/mode ownership filters."""
    p = discovery_path(cfg_dir)
    if not p.is_file():
        return False
    if only_if_pid is not None or only_if_mode is not None:
        cur = read_discovery_file(cfg_dir)
        if cur is not None:
            if only_if_pid is not None and int(cur.get("pid") or -1) != int(only_if_pid):
                return False
            if only_if_mode is not None and str(cur.get("mode") or "") != str(only_if_mode):
                return False
    try:
        p.unlink()
        return True
    except OSError:
        return False


def _is_loopback_http(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "http" and (parts.hostname or "").lower() in ("127.0.0.1", "localhost")


def probe_local_api(cfg_dir: Optional[Path] = None, timeout: float = 0.8) -> Optional[dict[str, Any]]:
    """Probe the currently discovered Local API health endpoint; return payload if alive."""
    info = read_discovery_file(cfg_dir)
    if not info:
        return None
    url = str(info.get("url") or "").rstrip("/")
    token = str(info.get("token") or "")
    if not url or not token or not _is_loopback_http(url):
        return None
    req = urllib.request.Request(
        f"{url}/api/v1/health",
        headers={"X-Bakkis-Token": token},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return {**info, "health": data}
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return None


def _daemon_program_arguments() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--local-api-daemon"]
    return [sys.executable, "-m", "bakkis_sorter.local_api", "--serve"]


def build_launch_agent_plist(*, cfg_dir: Optional[Path] = None) -> dict[str, Any]:
    log_dir = (Path(cfg_dir) if cfg_dir is not None else config_dir()) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return {
        "Label": DAEMON_LABEL,
        "ProgramArguments": _daemon_program_arguments(),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Background",
        "StandardOutPath": str(log_dir / "local_api_daemon.log"),
        "StandardErrorPath": str(log_dir / "local_api_daemon.err.log"),
    }


def _launchctl_domain() -> str:
    return f"gui/{os.getuid()}"


def install_daemon(*, cfg_dir: Optional[Path] = None, run_launchctl: bool = True) -> dict[str, Any]:
    """Write and load the macOS user LaunchAgent plist for the standalone Local API daemon."""
    target = plist_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_launch_agent_plist(cfg_dir=cfg_dir)
    with open(target, "wb") as f:
        plistlib.dump(payload, f)
    if run_launchctl and sys.platform == "darwin":
        domain = _launchctl_domain()
        subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{DAEMON_LABEL}"], capture_output=True, check=False)
        res = subprocess.run(["/bin/launchctl", "bootstrap", domain, str(target)], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            return {"installed": True, "loaded": False, "error": (res.stderr or res.stdout).strip(), "plist": str(target)}
    return {"installed": True, "loaded": True, "plist": str(target)}


def uninstall_daemon(*, cfg_dir: Optional[Path] = None, run_launchctl: bool = True) -> dict[str, Any]:
    """Unload and remove the macOS user LaunchAgent plist."""
    target = plist_path()
    if run_launchctl and sys.platform == "darwin":
        domain = _launchctl_domain()
        subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{DAEMON_LABEL}"], capture_output=True, check=False)
    removed = False
    if target.exists():
        try:
            target.unlink()
            removed = True
        except OSError:
            pass
    clear_discovery_file(only_if_mode="daemon", cfg_dir=cfg_dir)
    return {"installed": False, "removed": removed, "plist": str(target)}


def daemon_status(*, cfg_dir: Optional[Path] = None) -> dict[str, Any]:
    """Return live status of the Local API (app vs daemon vs off)."""
    installed = plist_path().is_file()
    live = probe_local_api(cfg_dir=cfg_dir)
    mode = str(live.get("mode") or "off") if live else "off"
    return {
        "running": live is not None,
        "mode": mode,
        "port": int(live["port"]) if live and live.get("port") else None,
        "daemon_installed": installed,
        "health": live.get("health") if live else None,
    }


def sync_daemon_state(
    *,
    local_api_enabled: bool,
    local_api_daemon_enabled: bool,
    app_port: Optional[int] = None,
    app_token: Optional[str] = None,
    cfg_dir: Optional[Path] = None,
    run_launchctl: bool = True,
) -> dict[str, Any]:
    """Reconcile LaunchAgent and ``local_api.json`` whenever Local API settings change."""
    if not local_api_enabled:
        uninstall_daemon(cfg_dir=cfg_dir, run_launchctl=run_launchctl)
        clear_discovery_file(cfg_dir=cfg_dir)
        return daemon_status(cfg_dir=cfg_dir)

    if local_api_daemon_enabled:
        install_daemon(cfg_dir=cfg_dir, run_launchctl=run_launchctl)
    else:
        uninstall_daemon(cfg_dir=cfg_dir, run_launchctl=run_launchctl)
        if app_port and app_token:
            write_discovery_file(port=app_port, token=app_token, mode="app", cfg_dir=cfg_dir)
    return daemon_status(cfg_dir=cfg_dir)


class _DaemonHandler(BaseHTTPRequestHandler):
    server: "LocalApiDaemonServer"
    protocol_version = "HTTP/1.1"
    timeout = 15

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in self.server.allowed_hosts

    def _token_ok(self) -> bool:
        val = self.headers.get("X-Bakkis-Token")
        return bool(val) and hmac.compare_digest(str(val), self.server.token)

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _dispatch(self, body: Optional[dict[str, Any]]) -> None:
        if not self._host_ok():
            return self._send_json(int(HTTPStatus.FORBIDDEN), {"error": "Forbidden host"})
        if not self._token_ok():
            return self._send_json(int(HTTPStatus.FORBIDDEN), {"error": "Invalid token"})
        parts = urlsplit(self.path)
        route = unquote(parts.path)
        qs = parse_qs(parts.query)
        status, payload = handle_v1_request(self.command, route, qs, body, self.server.catalog, mode="daemon")
        self._send_json(status, payload)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch(None)

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch(None)

    def do_POST(self) -> None:  # noqa: N802
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return self._send_json(int(HTTPStatus.BAD_REQUEST), {"error": "Invalid Content-Length"})
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            return self._send_json(int(HTTPStatus.REQUEST_ENTITY_TOO_LARGE), {"error": "Body too large"})
        raw = self.rfile.read(length) if length else b""
        if not self._host_ok():
            return self._send_json(int(HTTPStatus.FORBIDDEN), {"error": "Forbidden host"})
        if not self._token_ok():
            return self._send_json(int(HTTPStatus.FORBIDDEN), {"error": "Invalid token"})
        try:
            parsed = json.loads(raw or b"{}")
        except ValueError:
            return self._send_json(int(HTTPStatus.BAD_REQUEST), {"error": "Invalid JSON"})
        if not isinstance(parsed, dict):
            return self._send_json(int(HTTPStatus.BAD_REQUEST), {"error": "Body must be a JSON object"})
        self._dispatch(parsed)


class LocalApiDaemonServer(ThreadingHTTPServer):
    """Standalone read-only Local API HTTP server bound strictly to 127.0.0.1."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        catalog: ReadOnlyCatalogReader,
        *,
        port: int = DEFAULT_LOCAL_API_PORT,
        token: Optional[str] = None,
    ) -> None:
        super().__init__(("127.0.0.1", int(port)), _DaemonHandler)
        self.catalog = catalog
        self.token = token or secrets.token_urlsafe(24)
        p = int(self.server_address[1])
        self.allowed_hosts = frozenset({f"127.0.0.1:{p}", f"localhost:{p}"})
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def start(self) -> "LocalApiDaemonServer":
        self._thread = threading.Thread(
            target=self.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="bakkis-local-api-daemon",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()


def run_daemon_forever(*, cfg_dir: Optional[Path] = None) -> int:
    """Run the standalone Local API daemon until SIGTERM/SIGINT."""
    base_dir = Path(cfg_dir) if cfg_dir is not None else config_dir()
    settings = load_settings(path=base_dir / "settings.json") if cfg_dir is not None else load_settings()
    if not settings.get("local_api_enabled", True):
        clear_discovery_file(only_if_mode="daemon", cfg_dir=base_dir)
        return 0
    port = int(settings.get("local_api_port") or DEFAULT_LOCAL_API_PORT)
    reader = ReadOnlyCatalogReader(base_dir / DB_FILENAME)
    server = LocalApiDaemonServer(reader, port=port)
    write_discovery_file(port=server.port, token=server.token, mode="daemon", cfg_dir=base_dir)

    stop_event = threading.Event()

    def _on_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    server.start()
    try:
        while not stop_event.is_set():
            stop_event.wait(0.5)
    finally:
        server.stop()
        clear_discovery_file(only_if_pid=os.getpid(), cfg_dir=base_dir)
    return 0
