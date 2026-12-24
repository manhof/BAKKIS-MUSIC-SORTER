"""Safe filesystem primitives: macOS Trash, SHA-256 equality, and atomic writes."""

from __future__ import annotations

import hashlib
import hmac
import os
import subprocess
import uuid
from pathlib import Path
from typing import Optional

_CHUNK_BYTES = 128 * 1024


def move_to_trash(path: Path) -> bool:
    """Move ``path`` to the macOS Trash instead of permanently unlinking it.

    Uses PyObjC ``NSFileManager.trashItemAtURL_resultingItemURL_error_`` first,
    falling back to Finder via ``osascript``. Returns ``True`` if the item was
    trashed (or did not exist), ``False`` if trashing failed.
    """
    target = Path(path)
    if not os.path.lexists(target):
        return True

    # 1. Native PyObjC Foundation NSFileManager
    try:
        from Foundation import NSFileManager, NSURL  # type: ignore[import-untyped]

        url = NSURL.fileURLWithPath_(str(target.resolve()))
        ok, _resulting, _err = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
            url, None, None
        )
        if ok:
            return True
    except Exception:  # noqa: BLE001 - fall back to osascript if PyObjC unavailable or fails
        pass

    # 2. Fallback: macOS Finder via osascript (passing path via argv avoids AppleScript injection)
    try:
        res = subprocess.run(
            [
                "/usr/bin/osascript",
                "-e",
                "on run argv",
                "-e",
                'tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)',
                "-e",
                "end run",
                "--",
                str(target.resolve()),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode == 0 and not os.path.lexists(target):
            return True
    except (subprocess.SubprocessError, OSError):
        pass

    return False


def _sha256_file(path: Path) -> bytes:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_CHUNK_BYTES)
            if not chunk:
                break
            h.update(chunk)
    return h.digest()


def files_identical_sha256(a: Path, b: Path) -> bool:
    """Return True iff ``a`` and ``b`` are both readable files with identical size and SHA-256."""
    pa, pb = Path(a), Path(b)
    try:
        sa, sb = pa.stat(), pb.stat()
    except OSError:
        return False
    if sa.st_size != sb.st_size:
        return False
    try:
        return hmac.compare_digest(_sha256_file(pa), _sha256_file(pb))
    except OSError:
        return False


def atomic_write_text(path: Path, content: str, *, mode: Optional[int] = None, encoding: str = "utf-8") -> None:
    """Atomically write ``content`` to ``path`` via sibling temp file + ``os.replace``.

    If ``mode`` is provided (e.g. ``0o600``), the temp file is created with that exact
    permission mask via ``os.open`` so there is zero world-readable window.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.tmp")
    data = content.encode(encoding)
    try:
        if mode is not None:
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            fd_owned = True
            try:
                os.fchmod(fd, mode)
                f = os.fdopen(fd, "wb")
                fd_owned = False
                with f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
            except Exception:
                if fd_owned:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                raise
        else:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
