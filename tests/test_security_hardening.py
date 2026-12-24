"""Security regression tests for URL/SSRF guards, CSP headers, download safety, and Keychain migration."""

from __future__ import annotations

import io
import subprocess
import urllib.request
from pathlib import Path

import pytest

from bakkis_sorter.api import AppBackend
from bakkis_sorter.promos.trackstack.downloader import download_presigned_file, unique_download_dest
from bakkis_sorter.server import AppServer
from bakkis_sorter.url_safety import is_public_http_url, redact_url_for_log


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,hi",
        "http://cdn.example.com/track.wav",
        "https://localhost/secret",
        "https://127.0.0.1/secret",
        "https://[::1]/secret",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/internal",
        "https://192.168.1.1/router",
        "https://172.16.0.1/internal",
        "https://my-mac.local/file.wav",
        "https://service.internal/file.wav",
        "https://cdn.example.com/track.wav\r\nX-Injected: 1",
    ],
)
def test_is_public_http_url_rejects_unsafe_targets(bad_url: str) -> None:
    assert is_public_http_url(bad_url, require_https=True) is False


@pytest.mark.parametrize(
    "good_url",
    [
        "https://stream.trackstack-tech.app/tracks/abc.aac",
        "https://d1234.cloudfront.net/promo.wav?Expires=123&Signature=abc",
        "https://cdn.belter.promo/audio/track.aiff",
    ],
)
def test_is_public_http_url_accepts_public_https(good_url: str) -> None:
    assert is_public_http_url(good_url, require_https=True) is True


def test_redact_url_for_log_strips_query_and_fragment() -> None:
    signed = "https://s3.eu-west-1.amazonaws.com/bucket/track.wav?X-Amz-Signature=deadbeef&X-Amz-Credential=abc#frag"
    redacted = redact_url_for_log(signed)
    assert redacted == "https://s3.eu-west-1.amazonaws.com/bucket/track.wav"
    assert "deadbeef" not in redacted
    assert "X-Amz-Signature" not in redacted


def test_download_presigned_file_rejects_file_and_private_urls_and_enforces_size_cap(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "track.wav"
    with pytest.raises(ValueError, match="Refusing non-HTTPS or private download URL"):
        download_presigned_file("file:///etc/passwd", dest)
    with pytest.raises(ValueError, match="Refusing non-HTTPS or private download URL"):
        download_presigned_file("https://127.0.0.1/internal.wav", dest)

    class _BigResponse:
        def __init__(self) -> None:
            self._stream = io.BytesIO(b"A" * 1024)

        def read(self, n: int = -1) -> bytes:
            return self._stream.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=120: _BigResponse())
    with pytest.raises(ValueError, match="safety limit"):
        download_presigned_file("https://cdn.example.com/big.wav", dest, max_bytes=128)
    assert not dest.exists()


def test_unique_download_dest_strips_control_chars_and_stays_in_folder(tmp_path: Path) -> None:
    dest = unique_download_dest(tmp_path, "../../evil\r\nname\x07.wav")
    assert dest.resolve().is_relative_to(tmp_path.resolve())
    assert "\r" not in dest.name and "\n" not in dest.name and "\x07" not in dest.name


def test_server_sends_strict_csp_header(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MUSIC_SORTER_CONFIG_DIR", str(tmp_path / "cfg"))
    backend = AppBackend()
    server = AppServer(backend).start()
    try:
        with urllib.request.urlopen(server.url, timeout=5) as resp:
            csp = resp.headers.get("Content-Security-Policy") or ""
            assert "default-src 'self'" in csp
            assert "script-src 'self'" in csp
            assert "object-src 'none'" in csp
            assert "frame-ancestors 'none'" in csp
            assert resp.headers.get("X-Content-Type-Options") == "nosniff"
            assert resp.headers.get("Referrer-Policy") == "no-referrer"
    finally:
        server.stop()
        backend.close()


def test_keychain_non_interactive_and_frozen_auto_migration(monkeypatch) -> None:
    from bakkis_sorter.storage import keychain

    interaction_calls: list[bool] = []
    added: list[tuple[bytes, bytes, bytes]] = []
    cli_calls: list[list[str]] = []

    class FakeSec:
        def SecKeychainSetUserInteractionAllowed(self, allowed: bool) -> int:
            interaction_calls.append(bool(allowed))
            return 0

        def SecKeychainFindGenericPassword(self, *args):
            return keychain._ERR_SEC_INTERACTION_NOT_ALLOWED

        def SecKeychainAddGenericPassword(self, kc, svc_len, svc, acc_len, acc, pwd_len, pwd, item_ref):
            added.append((svc, acc, bytes(pwd)))
            return keychain._ERR_SEC_SUCCESS

    def fake_run(cmd, **kwargs):
        cli_calls.append(cmd)
        if cmd[:2] == ["/usr/bin/security", "find-generic-password"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="legacy-secret\n", stderr="")
        if cmd[:2] == ["/usr/bin/security", "delete-generic-password"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected subprocess call: {cmd}")

    monkeypatch.setattr(keychain, "_get_security_libs", lambda: (FakeSec(), None))
    monkeypatch.setattr(keychain.subprocess, "run", fake_run)

    # 1. Dev mode (not frozen): reads legacy item without migrating ACL to python3
    monkeypatch.setattr(keychain.sys, "frozen", False, raising=False)
    assert keychain.read_generic_password("com.musicsorter.app", "db-master-key") == "legacy-secret"
    assert interaction_calls == [False, True]
    assert added == []
    assert len(cli_calls) == 1

    # 2. Frozen .app bundle: reads legacy item, deletes via secret-free CLI, recreates natively
    interaction_calls.clear()
    cli_calls.clear()
    monkeypatch.setattr(keychain.sys, "frozen", True, raising=False)
    assert keychain.read_generic_password("com.musicsorter.app", "db-master-key") == "legacy-secret"
    assert interaction_calls == [False, True]
    assert cli_calls[1][:2] == ["/usr/bin/security", "delete-generic-password"]
    assert added == [(b"com.musicsorter.app", b"db-master-key", b"legacy-secret")]
