"""
Clipboard access + change detection.

Windows: ``AddClipboardFormatListener`` installs a WM_CLIPBOARDUPDATE
handler on a hidden message-only window. This is the native event-driven
API — zero CPU in idle, instant notification on any clipboard write.

Fallback (non-Windows or if the Win32 API fails): a lightweight polling thread.

Приватність: вміст, який менеджери паролів (KeePass, Bitwarden, 1Password …) позначають
як «не зберігати в історії», не потрапляє в історію MariClip.
"""
from __future__ import annotations

import ctypes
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
        return _win_read(check_private=False)[0]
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


def write_clip(clip) -> bool:
    """Покласти в буфер текст (з форматуванням), картинку або файли (richclip.Clip)."""
    if sys.platform == "win32" and (clip.kind != "text" or clip.html or clip.rtf):
        from .richclip import write_clip as _w
        return _w(clip, _open_clipboard)
    if clip.kind != "text":
        return False
    return write_text(clip.text)


# --------------------------------------------------------------------------- #
# Windows backend
# --------------------------------------------------------------------------- #
if sys.platform == "win32":
    from . import winapi as wa

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    # Формати-позначки, якими програми просять не записувати вміст в історію буфера
    _FMT_EXCLUDE = wa.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
    _FMT_VIEWER_IGNORE = wa.RegisterClipboardFormatW("Clipboard Viewer Ignore")
    _FMT_CAN_INCLUDE = wa.RegisterClipboardFormatW("CanIncludeInClipboardHistory")

    def _open_clipboard(budget: float = 0.6) -> bool:
        # Одразу після зміни буфер часто тримають інші програми: служба журналу буфера Windows,
        # хмарний буфер, сама програма-джерело (Office, браузери дописують HTML/RTF).
        # Раніше чекали лише 50 мс і мовчки здавалися — слово не потрапляло в історію.
        deadline = time.monotonic() + budget
        delay = 0.005
        while True:
            if wa.OpenClipboard(None):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(delay)
            delay = min(delay * 2, 0.05)

    def _is_private() -> bool:
        """Викликати при відкритому буфері."""
        if wa.IsClipboardFormatAvailable(_FMT_EXCLUDE) or wa.IsClipboardFormatAvailable(_FMT_VIEWER_IGNORE):
            return True
        if wa.IsClipboardFormatAvailable(_FMT_CAN_INCLUDE):
            h = wa.GetClipboardData(_FMT_CAN_INCLUDE)
            if h and wa.GlobalSize(h) >= 4:
                p = wa.GlobalLock(h)
                if p:
                    try:
                        return ctypes.c_uint32.from_address(p).value == 0
                    finally:
                        wa.GlobalUnlock(h)
        return False

    def _win_read(check_private: bool = True) -> tuple[str, bool]:
        """(текст, приватний?). Якщо буфер не вдалося відкрити — ("", False)."""
        if not _open_clipboard():
            log.warning("clipboard is busy (held by another program) — read failed")
            return "", False
        try:
            private = check_private and _is_private()
            handle = wa.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return "", private
            locked = wa.GlobalLock(handle)
            if not locked:
                return "", private
            try:
                # читаємо не більше за розмір блоку — без виходу за межі пам'яті
                max_chars = wa.GlobalSize(handle) // 2
                text = ctypes.wstring_at(locked, max_chars) if max_chars else ""
                return text.split("\0", 1)[0], private
            finally:
                wa.GlobalUnlock(handle)
        finally:
            wa.CloseClipboard()

    def _win_write_text(text: str) -> bool:
        data = (text + "\0").encode("utf-16-le")
        if not _open_clipboard():
            return False
        try:
            wa.EmptyClipboard()
            buf = wa.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not buf:
                return False
            locked = wa.GlobalLock(buf)
            if not locked:
                wa.GlobalFree(buf)
                return False
            ctypes.memmove(locked, data, len(data))
            wa.GlobalUnlock(buf)
            if not wa.SetClipboardData(CF_UNICODETEXT, buf):
                wa.GlobalFree(buf)  # якщо система не взяла пам'ять — звільняємо самі
                return False
            return True
        finally:
            wa.CloseClipboard()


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

    ``on_activate`` викликається, коли друга копія програми просить показати історію.
    """

    def __init__(self, callback: Callback, on_activate: Optional[Callable[[], None]] = None,
                 skip_private: Callable[[], bool] = lambda: True,
                 on_rich: Optional[Callable[[object], None]] = None,
                 rich_options: Callable[[], tuple] = lambda: (True, True, 10 * 1024 * 1024)) -> None:
        # on_rich(Clip) — для картинок, файлів і тексту з форматуванням; без нього — лише callback(text)
        # rich_options() → (зберігати форматування?, зберігати картинки?, ліміт картинки в байтах)
        self._cb = callback
        self._on_rich = on_rich
        self._rich_options = rich_options
        self._on_activate = on_activate
        self._skip_private = skip_private
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._tid = 0
        self._ignore_text: Optional[str] = None
        self._last_text: str = ""
        self.mode = "none"

    def start(self) -> None:
        if self._thread is not None:
            return
        target = self._run_win32 if sys.platform == "win32" else self._run_poll
        self._thread = threading.Thread(target=target, daemon=True, name="ClipWatch")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        # The Win32 thread blocks in GetMessage — post a quit to it.
        if sys.platform == "win32" and self._tid:
            try:
                wa.PostThreadMessageW(self._tid, wa.WM_QUIT, 0, 0)
            except Exception:
                pass

    def reset_last(self) -> None:
        """Після очищення історії той самий текст, скопійований знову, має записатися."""
        self._last_text = ""

    def ignore_next(self, text: str) -> None:
        """Tell the watcher to swallow the next change if it matches `text`."""
        self._ignore_text = text

    # ------------------------------------------------------------- platforms
    def _emit(self, text: str, clip=None) -> None:
        """text — ключ вмісту (для картинок і файлів — службовий рядок із Clip.key())."""
        if not text:
            return
        # спершу «свій» запис (вставлення з історії), інакше позначка могла залишитися
        # й проковтнути наступне справжнє копіювання того самого тексту
        if self._ignore_text is not None and text == self._ignore_text:
            self._ignore_text = None
            self._last_text = text
            return
        if text == self._last_text:
            return
        self._last_text = text
        try:
            if clip is not None and self._on_rich is not None:
                self._on_rich(clip)
            else:
                self._cb(text)
        except Exception:
            log.exception("clipboard callback failed")

    def _read_and_emit(self) -> None:
        if sys.platform == "win32":
            txt, private = _win_read(check_private=True)
            # буфер ще зайнятий або текст ще не готовий (відкладене формування) — кілька повторів
            for pause in (0.08, 0.2, 0.4):
                if txt or private or self._stop.is_set() or not self._text_available():
                    break
                time.sleep(pause)
                txt, private = _win_read(check_private=True)
            if private and self._skip_private():
                self._last_text = txt  # не реагувати й на повтор цього ж вмісту
                log.info("clipboard content marked private — skipped")
                return
            if self._on_rich is not None:
                clip = self._read_rich(txt)
                if clip is not None and (clip.kind != "text" or txt):
                    self._emit(clip.key(), clip)
                    return
        else:
            txt = read_text()
        if txt:
            self._emit(txt)

    def _read_rich(self, txt: str):
        from . import richclip
        try:
            want_fmt, want_img, limit = self._rich_options()
            if not _open_clipboard():
                return None
            try:
                clip = richclip.read_extras(want_fmt, want_img, limit)
            finally:
                wa.CloseClipboard()
            if clip.kind == "text":
                clip.text = txt
            return clip
        except Exception:
            log.exception("rich clipboard read failed")
            return None

    @staticmethod
    def _text_available() -> bool:
        try:
            return bool(wa.IsClipboardFormatAvailable(13))   # CF_UNICODETEXT
        except Exception:
            return True

    def _run_poll(self) -> None:
        self.mode = "poll"
        # Prime last_text so we don't fire on current contents at startup.
        self._last_text = read_text()
        while not self._stop.is_set():
            self._read_and_emit()
            self._stop.wait(0.4)

    def _run_win32(self) -> None:
        """Hidden message window + AddClipboardFormatListener."""
        self._tid = wa.GetCurrentThreadId()
        self._last_text = read_text()  # don't fire for existing contents

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == wa.WM_CLIPBOARDUPDATE:
                try:
                    self._read_and_emit()
                except Exception:
                    log.exception("clipboard update handling failed")
                return 0
            if msg == wa.WM_APP_ACTIVATE:
                if self._on_activate:
                    try:
                        self._on_activate()
                    except Exception:
                        log.exception("activate failed")
                return 0
            return wa.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wnd_proc_cb = wa.WNDPROC(wnd_proc)   # тримаємо посилання, щоб GC не зібрав

        h_inst = wa.GetModuleHandleW(None)
        wc = wa.WNDCLASSW()
        wc.lpfnWndProc = self._wnd_proc_cb
        wc.hInstance = h_inst
        wc.lpszClassName = wa.WATCHER_CLASS
        if not wa.RegisterClassW(ctypes.byref(wc)):
            log.warning("RegisterClassW failed (err=%s); falling back to polling", wa.last_error())
            self._run_poll()
            return

        hwnd = wa.CreateWindowExW(0, wa.WATCHER_CLASS, "MariClipWatcher", 0, 0, 0, 0, 0,
                                  wa.HWND_MESSAGE, None, h_inst, None)
        if not hwnd:
            log.warning("CreateWindowExW failed (err=%s); falling back to polling", wa.last_error())
            self._run_poll()
            return

        if not wa.AddClipboardFormatListener(hwnd):
            log.warning("AddClipboardFormatListener failed; polling instead")
            wa.DestroyWindow(hwnd)
            self._run_poll()
            return

        self.mode = "event"
        log.info("clipboard watcher: event-driven")
        msg = wa.W.MSG()
        while not self._stop.is_set():
            r = wa.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            wa.TranslateMessage(ctypes.byref(msg))
            wa.DispatchMessageW(ctypes.byref(msg))

        try:
            wa.RemoveClipboardFormatListener(hwnd)
            wa.DestroyWindow(hwnd)
        except Exception:
            pass


def signal_running_instance() -> bool:
    """Попросити вже запущену копію показати історію. True — якщо таку знайдено."""
    if sys.platform != "win32":
        return False
    hwnd = wa.FindWindowExW(wa.HWND_MESSAGE, None, wa.WATCHER_CLASS, None)
    if hwnd:
        wa.PostMessageW(hwnd, wa.WM_APP_ACTIVATE, 0, 0)
        return True
    return False
