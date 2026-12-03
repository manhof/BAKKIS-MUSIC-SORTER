"""Tests for safe filesystem operations, defaults, MIT/tinytag compliance, and trademark cleanup."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from bakkis_sorter import history, library, listen, safe_fs
from bakkis_sorter.config import PresetStore, default_settings
from bakkis_sorter.promos.trackstack.downloader import unique_download_dest
from bakkis_sorter.session import Journal, Session
from bakkis_sorter.storage.crypto import get_or_create_master_key


REPO_ROOT = Path(__file__).resolve().parent.parent


def test_defaults_are_safe_and_opt_in(tmp_path: Path, monkeypatch):
    from bakkis_sorter import updates
    from bakkis_sorter.api import AppBackend

    s = default_settings()
    assert s["cleanup_empty_source_folders_after_sort"] is False
    assert s["check_for_updates"] is False

    monkeypatch.setenv("MUSIC_SORTER_CONFIG_DIR", str(tmp_path))
    called = []
    monkeypatch.setattr(updates, "check", lambda: called.append(1) or {"current": "2.0.0", "latest": "2.0.0", "newer": False})
    backend = AppBackend()
    try:
        # Startup check respects check_for_updates=False (zero outbound network calls)
        res_disabled = backend.api_check_update()
        assert res_disabled["error"] == "disabled"
        assert called == []

        # Manual button check (force=True) runs even when startup auto-check is off
        res_forced = backend.api_check_update(force=True)
        assert res_forced["newer"] is False
        assert called == [1]
    finally:
        backend.close()


def test_files_identical_sha256(tmp_path: Path):
    a = tmp_path / "a.bin"
    b = tmp_path / "b.bin"
    c = tmp_path / "c.bin"
    a.write_bytes(b"hello world 1234")
    b.write_bytes(b"hello world 1234")
    c.write_bytes(b"hello world 9999")  # same size, different content

    assert safe_fs.files_identical_sha256(a, b) is True
    assert safe_fs.files_identical_sha256(a, c) is False
    assert safe_fs.files_identical_sha256(a, tmp_path / "missing.bin") is False


def test_move_to_trash_handles_missing_and_real_file(tmp_path: Path):
    missing = tmp_path / "does_not_exist.txt"
    assert safe_fs.move_to_trash(missing) is True

    f = tmp_path / "trash_me_test.txt"
    f.write_text("safe trash test", encoding="utf-8")
    assert safe_fs.move_to_trash(f) is True
    assert not f.exists()


def test_copy_undo_checks_sha256_and_uses_trash(tmp_path: Path, monkeypatch):
    music = tmp_path / "music"
    music.mkdir()
    src = music / "track.mp3"
    src.write_bytes(b"ORIGINAL_AUDIO_BYTES_123456")

    settings = default_settings()
    settings["file_operation"] = "copy"
    presets = PresetStore(tmp_path / "presets.json")
    journal = Journal(tmp_path / "journal")
    sess = Session(music, [src], presets=presets, settings=lambda: settings, journal=journal)
    try:
        t = sess.queue[0]
        action = sess.sort(t.id, "swipe", 0)
        sess.flush()
        assert action.dest is not None and action.dest.exists()

        # Tamper with the copy using the EXACT same byte length: SHA-256 must refuse deletion!
        action.dest.write_bytes(b"MODIFIED_AUDIO_BYTES_123456")
        assert action.dest.stat().st_size == src.stat().st_size

        sess.undo_last()
        sess.flush()
        assert action.dest.exists(), "Modified copy of equal size must NOT be deleted"

        # Restore identical bytes and verify undo sends copy to Trash via move_to_trash
        action.dest.write_bytes(b"ORIGINAL_AUDIO_BYTES_123456")
        trashed: list[Path] = []

        def fake_trash(p: Path) -> bool:
            trashed.append(Path(p))
            Path(p).unlink()
            return True

        monkeypatch.setattr(safe_fs, "move_to_trash", fake_trash)
        sess.undo_last()
        sess.flush()
        assert not action.dest.exists()
        assert trashed == [action.dest]
    finally:
        sess.close()


def test_history_put_back_checks_sha256_and_uses_trash(tmp_path: Path, monkeypatch):
    music = tmp_path / "music"
    music.mkdir()
    src = music / "song.wav"
    src.write_bytes(b"RIFF_ORIGINAL_DATA")

    sorted_dir = library.copies_root(music) / "Quick Sort" / "Keep"
    sorted_dir.mkdir(parents=True)
    dest = sorted_dir / "song.wav"
    dest.write_bytes(b"RIFF_MODIFIED_DATA")  # exact same size, different SHA-256

    journal = Journal(tmp_path / "journal")
    journal.append(
        {
            "event": "sort",
            "session": "s1",
            "root": str(music),
            "op": "copy",
            "mode": "swipe",
            "preset": "Quick Sort",
            "label": "Keep",
            "slot": 0,
            "src": str(src),
            "dest": str(dest),
        }
    )
    sessions = history.load(journal)
    eid = sessions[0]["items"][0]["id"]

    # Equal-size modified copy must be preserved
    res = history.restore(journal, [eid])
    assert res[0]["ok"] is False
    assert dest.exists()

    # Identical copy is sent to Trash
    dest.write_bytes(b"RIFF_ORIGINAL_DATA")
    trashed: list[Path] = []

    def fake_trash(p: Path) -> bool:
        trashed.append(Path(p))
        Path(p).unlink()
        return True

    monkeypatch.setattr(safe_fs, "move_to_trash", fake_trash)
    res2 = history.restore(journal, [eid])
    assert res2[0]["ok"] is True
    assert not dest.exists()
    assert trashed == [dest]


def test_unique_download_dest_uses_o_excl_reservation(tmp_path: Path):
    dl = tmp_path / "downloads"
    p1 = unique_download_dest(dl, "Artist - Track.wav")
    # Even before writing bytes, p1 is atomically reserved on disk via O_EXCL
    assert p1.exists()
    p2 = unique_download_dest(dl, "Artist - Track.wav")
    assert p1 != p2
    assert p1.name == "Artist - Track.wav"
    assert p2.name == "Artist - Track (2).wav"


def test_master_key_created_with_0600_permissions(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("MUSIC_SORTER_MASTER_KEY", raising=False)
    monkeypatch.delenv("BAKKIS_MASTER_KEY", raising=False)
    key = get_or_create_master_key(db_dir=tmp_path)
    assert len(key) == 32
    key_file = tmp_path / ".master_key"
    assert key_file.is_file()
    mode = stat.S_IMODE(os.stat(key_file).st_mode)
    assert mode == 0o600


def test_atomic_write_text_roundtrip(tmp_path: Path):
    target = tmp_path / "sub" / "promo_comments.txt"
    safe_fs.atomic_write_text(target, "[5/5]\nGreat track\n")
    assert target.read_text(encoding="utf-8") == "[5/5]\nGreat track\n"
    # No leftover .tmp files
    assert list(target.parent.glob("*.tmp")) == []


def test_compliance_no_bakkis_logos_and_licenses_present():
    img_dir = REPO_ROOT / "bakkis_sorter" / "web" / "img"
    assert not (img_dir / "logo-boxed.png").exists()
    assert not (img_dir / "logo-wordmark.png").exists()
    assert not (REPO_ROOT / ".github" / "FUNDING.yml").exists()

    lic = REPO_ROOT / "LICENSE"
    tp = REPO_ROOT / "THIRD_PARTY_LICENSES.txt"
    assert lic.is_file()
    assert tp.is_file()
    tp_text = tp.read_text(encoding="utf-8")
    for token in ("libsonare", "Apache", "NOTICE", "tinytag", "pywebview", "numpy", "Andreas Bakketeig"):
        assert token in tp_text, f"Missing {token!r} in THIRD_PARTY_LICENSES.txt"

    # Zero runtime mutagen imports in bakkis_sorter/
    for py_file in (REPO_ROOT / "bakkis_sorter").rglob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "import mutagen" not in src and "from mutagen" not in src, f"Runtime mutagen import in {py_file}"
