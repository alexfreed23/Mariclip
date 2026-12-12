"""Windows-довідки для інтерфейсу: програма-джерело буфера, позиція курсора миші й текстового
курсора, переміщення файлу в Кошик, шифрування DPAPI. Поза Windows — безпечні заглушки."""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes as W
from typing import Optional

from .logger import get

log = get("sys")

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    def _fn(dll, name, restype, *argtypes):
        f = getattr(dll, name)
        f.restype = restype
        f.argtypes = argtypes
        return f

    class RECT(ctypes.Structure):
        _fields_ = [("left", W.LONG), ("top", W.LONG), ("right", W.LONG), ("bottom", W.LONG)]

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                    ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND),
                    ("hwndCaret", W.HWND), ("rcCaret", RECT)]

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", W.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", W.HWND), ("wFunc", W.UINT), ("pFrom", W.LPCWSTR), ("pTo", W.LPCWSTR),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", W.BOOL),
                    ("hNameMappings", W.LPVOID), ("lpszProgressTitle", W.LPCWSTR)]

    _GetClipboardOwner = _fn(_user32, "GetClipboardOwner", W.HWND)
    _GetForegroundWindow = _fn(_user32, "GetForegroundWindow", W.HWND)
    _GetWindowThreadProcessId = _fn(_user32, "GetWindowThreadProcessId", W.DWORD, W.HWND, W.LPDWORD)
    _GetCursorPos = _fn(_user32, "GetCursorPos", W.BOOL, ctypes.POINTER(W.POINT))
    _GetGUIThreadInfo = _fn(_user32, "GetGUIThreadInfo", W.BOOL, W.DWORD, ctypes.POINTER(GUITHREADINFO))
    _ClientToScreen = _fn(_user32, "ClientToScreen", W.BOOL, W.HWND, ctypes.POINTER(W.POINT))
    _OpenProcess = _fn(_kernel32, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
    _CloseHandle = _fn(_kernel32, "CloseHandle", W.BOOL, W.HANDLE)
    _QueryFullProcessImageNameW = _fn(_kernel32, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD,
                                      W.LPWSTR, ctypes.POINTER(W.DWORD))
    _LocalFree = _fn(_kernel32, "LocalFree", W.HLOCAL, W.HLOCAL)
    _CryptProtectData = _fn(_crypt32, "CryptProtectData", W.BOOL, ctypes.POINTER(DATA_BLOB), W.LPCWSTR,
                            ctypes.POINTER(DATA_BLOB), W.LPVOID, W.LPVOID, W.DWORD, ctypes.POINTER(DATA_BLOB))
    _CryptUnprotectData = _fn(_crypt32, "CryptUnprotectData", W.BOOL, ctypes.POINTER(DATA_BLOB),
                              ctypes.POINTER(W.LPWSTR), ctypes.POINTER(DATA_BLOB), W.LPVOID, W.LPVOID,
                              W.DWORD, ctypes.POINTER(DATA_BLOB))
    _SHFileOperationW = _fn(_shell32, "SHFileOperationW", ctypes.c_int, ctypes.POINTER(SHFILEOPSTRUCTW))

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _process_name(hwnd) -> str:
    if not hwnd:
        return ""
    pid = W.DWORD(0)
    _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value or pid.value == os.getpid():
        return ""
    h = _OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = W.DWORD(len(buf))
        if _QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        _CloseHandle(h)


def clipboard_source_app() -> str:
    """Ім'я exe програми, що поклала текст у буфер («chrome.exe»); «» — невідомо."""
    if sys.platform != "win32":
        return ""
    try:
        return _process_name(_GetClipboardOwner()) or _process_name(_GetForegroundWindow())
    except Exception:
        log.debug("source app lookup failed", exc_info=True)
        return ""


def cursor_pos() -> Optional[tuple[int, int]]:
    if sys.platform != "win32":
        return None
    pt = W.POINT()
    return (pt.x, pt.y) if _GetCursorPos(ctypes.byref(pt)) else None


def caret_pos(hwnd: int) -> Optional[tuple[int, int]]:
    """Нижній лівий кут текстового курсора у вікні hwnd (екранні координати) або None.
    Працює для звичайних полів Windows; браузери й Office часто не повідомляють курсор."""
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        tid = _GetWindowThreadProcessId(hwnd, None)
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if not tid or not _GetGUIThreadInfo(tid, ctypes.byref(info)) or not info.hwndCaret:
            return None
        pt = W.POINT(info.rcCaret.left, info.rcCaret.bottom)
        if not _ClientToScreen(info.hwndCaret, ctypes.byref(pt)):
            return None
        return pt.x, pt.y
    except Exception:
        return None


def work_area(point: tuple[int, int]) -> Optional[tuple[int, int, int, int]]:
    """Робоча область (без панелі задач) монітора, на якому точка: (x, y, ширина, висота)."""
    if sys.platform != "win32":
        return None
    try:
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", W.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", W.DWORD)]
        mfp = _user32.MonitorFromPoint
        mfp.restype, mfp.argtypes = W.HMONITOR, [W.POINT, W.DWORD]
        gmi = _user32.GetMonitorInfoW
        gmi.restype, gmi.argtypes = W.BOOL, [W.HMONITOR, ctypes.POINTER(MONITORINFO)]
        hmon = mfp(W.POINT(*point), 2)            # MONITOR_DEFAULTTONEAREST
        mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if not hmon or not gmi(hmon, ctypes.byref(mi)):
            return None
        r = mi.rcWork
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        return None


def to_recycle_bin(path) -> bool:
    """Перемістити файл у Кошик (можна відновити). True — вдалося."""
    if sys.platform != "win32":
        return False
    op = SHFILEOPSTRUCTW(wFunc=3, pFrom=str(path) + "\0", fFlags=0x0040 | 0x0010 | 0x0400 | 0x0004)
    # FO_DELETE=3; FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    return _SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted


def protect(data: bytes) -> bytes:
    """Зашифрувати ключем поточного користувача Windows (DPAPI)."""
    src = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    out = DATA_BLOB()
    if not _CryptProtectData(ctypes.byref(src), "MariClip", None, None, None, _CRYPTPROTECT_UI_FORBIDDEN,
                             ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), "CryptProtectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _LocalFree(ctypes.cast(out.pbData, W.HLOCAL))


def unprotect(data: bytes) -> bytes:
    src = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    out = DATA_BLOB()
    if not _CryptUnprotectData(ctypes.byref(src), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN,
                               ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _LocalFree(ctypes.cast(out.pbData, W.HLOCAL))


def can_encrypt() -> bool:
    return sys.platform == "win32"
