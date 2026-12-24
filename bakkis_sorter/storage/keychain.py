"""Native macOS Security.framework Keychain Services bridge via ctypes.

Reads and writes generic password items in-process without spawning ``/usr/bin/security``
for writes, preventing secret exposure in process arguments (``ps aux``) and binding new
Keychain ACLs directly to the host executable rather than ``/usr/bin/security``.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import subprocess
import sys
import threading
from typing import Any, Iterator, Optional

_ERR_SEC_SUCCESS = 0
_ERR_SEC_DUPLICATE_ITEM = -25299
_ERR_SEC_AUTH_FAILED = -25293
_ERR_SEC_INTERACTION_NOT_ALLOWED = -25308

_SEC_LOCK = threading.Lock()
_INTERACTION_LOCK = threading.Lock()
_SEC_LIB: Optional[Any] = None
_CF_LIB: Optional[Any] = None


def _load_security_framework() -> tuple[Any, Any]:
    sec_path = ctypes.util.find_library("Security") or "/System/Library/Frameworks/Security.framework/Security"
    cf_path = ctypes.util.find_library("CoreFoundation") or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    sec = ctypes.CDLL(sec_path)
    cf = ctypes.CDLL(cf_path)

    sec.SecKeychainFindGenericPassword.argtypes = [
        ctypes.c_void_p,  # keychainOrArray
        ctypes.c_uint32,  # serviceNameLength
        ctypes.c_char_p,  # serviceName
        ctypes.c_uint32,  # accountNameLength
        ctypes.c_char_p,  # accountName
        ctypes.POINTER(ctypes.c_uint32),  # passwordLength
        ctypes.POINTER(ctypes.c_void_p),  # passwordData
        ctypes.POINTER(ctypes.c_void_p),  # itemRef
    ]
    sec.SecKeychainFindGenericPassword.restype = ctypes.c_int32

    sec.SecKeychainAddGenericPassword.argtypes = [
        ctypes.c_void_p,  # keychain
        ctypes.c_uint32,  # serviceNameLength
        ctypes.c_char_p,  # serviceName
        ctypes.c_uint32,  # accountNameLength
        ctypes.c_char_p,  # accountName
        ctypes.c_uint32,  # passwordLength
        ctypes.c_void_p,  # passwordData
        ctypes.POINTER(ctypes.c_void_p),  # itemRef
    ]
    sec.SecKeychainAddGenericPassword.restype = ctypes.c_int32

    sec.SecKeychainItemModifyAttributesAndData.argtypes = [
        ctypes.c_void_p,  # itemRef
        ctypes.c_void_p,  # attrList
        ctypes.c_uint32,  # length
        ctypes.c_void_p,  # data
    ]
    sec.SecKeychainItemModifyAttributesAndData.restype = ctypes.c_int32

    sec.SecKeychainItemFreeContent.argtypes = [
        ctypes.c_void_p,  # attrList
        ctypes.c_void_p,  # data
    ]
    sec.SecKeychainItemFreeContent.restype = ctypes.c_int32

    if hasattr(sec, "SecKeychainSetUserInteractionAllowed"):
        sec.SecKeychainSetUserInteractionAllowed.argtypes = [ctypes.c_bool]
        sec.SecKeychainSetUserInteractionAllowed.restype = ctypes.c_int32

    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None
    return sec, cf


def _get_security_libs() -> tuple[Optional[Any], Optional[Any]]:
    global _SEC_LIB, _CF_LIB
    if _SEC_LIB is None:
        with _SEC_LOCK:
            if _SEC_LIB is None:
                try:
                    _SEC_LIB, _CF_LIB = _load_security_framework()
                except (OSError, AttributeError):
                    return None, None
    return _SEC_LIB, _CF_LIB


@contextlib.contextmanager
def _non_interactive_keychain(sec: Any) -> Iterator[None]:
    """Suppress macOS Keychain password prompts during native probes of legacy items."""
    setter = getattr(sec, "SecKeychainSetUserInteractionAllowed", None)
    if setter is None:
        yield
        return
    with _INTERACTION_LOCK:
        try:
            setter(False)
        except Exception:  # noqa: BLE001
            pass
        try:
            yield
        finally:
            try:
                setter(True)
            except Exception:  # noqa: BLE001
                pass


def _legacy_cli_read(service: str, account: str) -> Optional[str]:
    """Read-only fallback for legacy items originally created by ``/usr/bin/security``."""
    try:
        res = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        pass
    return None


def _legacy_cli_delete(service: str, account: str) -> bool:
    """Secret-free removal of a legacy ``/usr/bin/security``-owned item before native recreation."""
    try:
        res = subprocess.run(
            ["/usr/bin/security", "delete-generic-password", "-s", service, "-a", account],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def read_generic_password(service: str, account: str) -> Optional[str]:
    """Read a generic password item from macOS Keychain via ``Security.framework``."""
    sec, _ = _get_security_libs()
    if sec is None:
        return None
    svc_b = service.encode("utf-8")
    acc_b = account.encode("utf-8")
    pwd_len = ctypes.c_uint32(0)
    pwd_ptr = ctypes.c_void_p(None)
    with _non_interactive_keychain(sec):
        status = sec.SecKeychainFindGenericPassword(
            None,
            len(svc_b),
            svc_b,
            len(acc_b),
            acc_b,
            ctypes.byref(pwd_len),
            ctypes.byref(pwd_ptr),
            None,
        )
    if status == _ERR_SEC_SUCCESS and pwd_ptr.value:
        try:
            raw = ctypes.string_at(pwd_ptr.value, pwd_len.value)
            return raw.decode("utf-8").strip() or None
        except UnicodeDecodeError:
            return None
        finally:
            sec.SecKeychainItemFreeContent(None, pwd_ptr)
    if status in (_ERR_SEC_AUTH_FAILED, _ERR_SEC_INTERACTION_NOT_ALLOWED):
        legacy_val = _legacy_cli_read(service, account)
        # Only auto-migrate when running inside the packaged/signed .app bundle (never dev python3)
        if legacy_val and getattr(sys, "frozen", False):
            if _legacy_cli_delete(service, account):
                write_generic_password(service, account, legacy_val)
        return legacy_val
    return None


def write_generic_password(service: str, account: str, secret: str) -> bool:
    """Create or update a generic password item in macOS Keychain via ``Security.framework``.

    Never shells out to ``/usr/bin/security`` with secrets, ensuring they never appear in ``argv``.
    """
    sec, cf = _get_security_libs()
    if sec is None:
        return False
    svc_b = service.encode("utf-8")
    acc_b = account.encode("utf-8")
    sec_b = secret.encode("utf-8")
    status = sec.SecKeychainAddGenericPassword(
        None,
        len(svc_b),
        svc_b,
        len(acc_b),
        acc_b,
        len(sec_b),
        sec_b,
        None,
    )
    if status == _ERR_SEC_SUCCESS:
        return True
    if status != _ERR_SEC_DUPLICATE_ITEM:
        return False

    item_ref = ctypes.c_void_p(None)
    with _non_interactive_keychain(sec):
        find_status = sec.SecKeychainFindGenericPassword(
            None,
            len(svc_b),
            svc_b,
            len(acc_b),
            acc_b,
            None,
            None,
            ctypes.byref(item_ref),
        )
    if find_status in (_ERR_SEC_AUTH_FAILED, _ERR_SEC_INTERACTION_NOT_ALLOWED):
        if _legacy_cli_delete(service, account):
            retry_status = sec.SecKeychainAddGenericPassword(
                None,
                len(svc_b),
                svc_b,
                len(acc_b),
                acc_b,
                len(sec_b),
                sec_b,
                None,
            )
            return retry_status == _ERR_SEC_SUCCESS
        return False
    if find_status != _ERR_SEC_SUCCESS or not item_ref.value:
        return False
    try:
        with _non_interactive_keychain(sec):
            mod_status = sec.SecKeychainItemModifyAttributesAndData(
                item_ref,
                None,
                len(sec_b),
                sec_b,
            )
        return mod_status == _ERR_SEC_SUCCESS
    finally:
        if cf is not None:
            cf.CFRelease(item_ref)
