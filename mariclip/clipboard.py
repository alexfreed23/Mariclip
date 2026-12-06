"""
Clipboard access + change detection.

Windows: ``AddClipboardFormatListener`` installs a WM_CLIPBOARDUPDATE
handler on a hidden message-only window. This is the native event-driven
API — zero CPU in idle, instant notification on any clipboard write.

Fallback (non-Windows or if the Win32 API fails): a lightweight polling
thread that compares ``GetClipboardSequenceNumber`` style tokens.
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable, Optional

from .logger import get

log = get("clip")

Callback = Callable[[str], None]  # receives new clipboard text


# --------------------------------------------------------------------------- #
# Primitive read / write
# --------------------------------------------------------------------------- #
def read_text() -> str:
    """Return the current clipboard text, or empty string on failure."""
    if sys.platform == "win32":
        return _win_read_text()
    try:
        import pyperclip
        return pyperclip.paste() or ""
    except Exception:
        return ""


def write_text(text: str) -> bool:
    """Place text on the clipboard. Returns True on success."""
    if sys.platform == "win32":
        return _win_write_text(text)
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Windows backend
# --------------------------------------------------------------------------- #
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    def _win_read_text() -> str:
        # OpenClipboard can briefly fail if another process is holding it.
        # Retry a few times with tiny sleeps — total worst case ~30 ms.
        for _ in range(5):
            if _user32.OpenClipboard(None):
                break
            time.sleep(0.005)
        else:
            return ""
        try:
            handle = _user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            locked = _kernel32.GlobalLock(handle)
            if not locked:
                return ""
            try:
                return ctypes.wstring_at(locked)
            finally:
                _kernel32.GlobalUnlock(handle)
        finally:
            _user32.CloseClipboard()

    def _win_write_text(text: str) -> bool:
        data = (text + "\0").encode("utf-16-le")
        for _ in range(5):
            if _user32.OpenClipboard(None):
                break
            time.sleep(0.005)
        else:
            return False
        try:
            _user32.EmptyClipboard()
            buf = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not buf:
                return False
            locked = _kernel32.GlobalLock(buf)
            if not locked:
                return False
            ctypes.memmove(locked, data, len(data))
            _kernel32.GlobalUnlock(buf)
            _user32.SetClipboardData(CF_UNICODETEXT, buf)
            return True
        finally:
            _user32.CloseClipboard()


# --------------------------------------------------------------------------- #
# Watcher
# --------------------------------------------------------------------------- #
class ClipboardWatcher:
    """
    Fire ``callback(text)`` whenever the clipboard changes.

    Prefers Windows' event-driven listener; falls back to polling on other
    platforms. Programmatic writes made via ``write_text`` can be ignored
    by calling ``ignore_next(text)`` first — otherwise the app's own
    paste-triggering writes would show up as new history entries.
    """

    def __init__(self, callback: Callback) -> None:
        self._cb = callback
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ignore_text: Optional[str] = None
        self._last_text: str = ""

    def start(self) -> None:
        if self._thread is not None:
            return
        if sys.platform == "win32":
            self._thread = threading.Thread(
                target=self._run_win32, daemon=True, name="ClipWatch"
            )
        else:
            self._thread = threading.Thread(
                target=self._run_poll, daemon=True, name="ClipWatch"
            )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        # The Win32 thread blocks in GetMessage — post a quit to it.
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.user32.PostThreadMessageW(
                    self._thread.ident if self._thread else 0, 0x0012, 0, 0
                )  # WM_QUIT
            except Exception:
                pass

    def ignore_next(self, text: str) -> None:
        """Tell the watcher to swallow the next change if it matches `text`."""
        self._ignore_text = text

    # ------------------------------------------------------------- platforms
    def _emit(self, text: str) -> None:
        if not text:
            return
        if text == self._last_text:
            return
        self._last_text = text
        if self._ignore_text is not None and text == self._ignore_text:
            self._ignore_text = None
            return
        try:
            self._cb(text)
        except Exception:
            log.exception("clipboard callback failed")

    def _run_poll(self) -> None:
        # Prime last_text so we don't fire on current contents at startup.
        self._last_text = read_text()
        while not self._stop.is_set():
            txt = read_text()
            if txt and txt != self._last_text:
                self._emit(txt)
            self._stop.wait(0.4)

    def _run_win32(self) -> None:
        """Hidden message window + AddClipboardFormatListener."""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        WM_CLIPBOARDUPDATE = 0x031D
        WM_DESTROY = 0x0002
        HWND_MESSAGE = -3
        WNDPROC = ctypes.WINFUNCTYPE(
            ctypes.c_long, wintypes.HWND, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM,
        )

        self._last_text = read_text()  # don't fire for existing contents

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_CLIPBOARDUPDATE:
                # Read is cheap and happens off the UI thread of other apps.
                txt = read_text()
                if txt:
                    self._emit(txt)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        wnd_proc_cb = WNDPROC(wnd_proc)

        class WNDCLASS(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        hInst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASS()
        wc.lpfnWndProc = wnd_proc_cb
        wc.hInstance = hInst
        wc.lpszClassName = "MariClipWatcherWnd"
        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            log.warning("RegisterClassW failed; falling back to polling")
            self._run_poll()
            return

        hwnd = user32.CreateWindowExW(
            0, wc.lpszClassName, "MariClipWatcher",
            0, 0, 0, 0, 0, HWND_MESSAGE, None, hInst, None,
        )
        if not hwnd:
            log.warning("CreateWindowExW failed; falling back to polling")
            self._run_poll()
            return

        if not user32.AddClipboardFormatListener(hwnd):
            log.warning("AddClipboardFormatListener failed; polling instead")
            user32.DestroyWindow(hwnd)
            self._run_poll()
            return

        msg = wintypes.MSG()
        while not self._stop.is_set():
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        try:
            user32.RemoveClipboardFormatListener(hwnd)
            user32.DestroyWindow(hwnd)
        except Exception:
            pass
