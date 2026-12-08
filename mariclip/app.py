"""
Main orchestrator.

Threads
-------
* Main thread:          pystray.Icon.run() (pystray wants main on Windows).
* "TkMain" thread:      Tk mainloop + all UI work.
* "ClipWatch" thread:   Windows message-only window / polling watcher.
* "HotkeyThread":       Win32 RegisterHotKey + GetMessage loop.
* "Paste":              short-lived worker for each copy+paste action.

All cross-thread UI calls go through ``_dispatch`` which uses
``tk_root.after(0, fn)`` — Tk guarantees it runs on the Tk thread.
Жоден інший потік (трей, гаряча клавіша, слухач буфера) не чіпає Tk напряму.
"""
from __future__ import annotations

import re
import sys
import threading
import time
import tkinter as tk
from typing import Callable, Optional

from . import __version__
from .clipboard import ClipboardWatcher, signal_running_instance, write_text
from .config import Config
from .history import History, Item, read_legacy_db
from .hotkey import HotkeyManager, get_foreground_hwnd, restore_foreground, send_paste
from .i18n import set_language, tr
from .logger import get, setup
from .paths import app_dir
from .tray import Tray
from .ui import HistoryWindow, SettingsDialog

log = get("app")

APP_ID = "MariClip"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


# --------------------------------------------------------------------------- #
# Автозапуск і одна копія
# --------------------------------------------------------------------------- #
def autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    from pathlib import Path
    run_py = Path(__file__).resolve().parent.parent / "run.py"
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else sys.executable}" "{run_py}"'


def set_autostart(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_ID)
                except FileNotFoundError:
                    pass
        return True
    except OSError as exc:
        log.warning("autostart: %s", exc)
        return False


_mutex_handle = None


def acquire_single_instance() -> bool:
    """True — ми єдина копія. Інакше просимо запущену копію показати історію."""
    global _mutex_handle
    if sys.platform != "win32":
        return True
    from . import winapi as wa
    _mutex_handle = wa.CreateMutexW(None, False, "Local\\MariClip.SingleInstance")
    if wa.last_error() == wa.ERROR_ALREADY_EXISTS:
        for _ in range(20):                    # перша копія могла ще не створити вікно-слухач
            if signal_running_instance():
                break
            time.sleep(0.1)
        return False
    return True


class App:
    def __init__(self) -> None:
        self._cfg = Config()
        set_language(str(self._cfg.get("language", "uk")))
        self._history = History(max_items=int(self._cfg.get("max_history", 50)),
                                persist=bool(self._cfg.get("persist_history", True)))
        self._patterns = self._compile_patterns()
        self._watcher = ClipboardWatcher(
            self._on_clipboard_change,
            on_activate=lambda: self._dispatch(self._open_history_from_hotkey),
            skip_private=lambda: bool(self._cfg.get("skip_private", True)),
        )
        self._hotkey = HotkeyManager(str(self._cfg.get("hotkey", "ctrl+alt+v")), self._on_hotkey)
        self._hotkey.on_error = lambda hk: self._dispatch(lambda: self._warn(tr("bad_hotkey", hk=hk)))

        self._tk_root: Optional[tk.Tk] = None
        self._tk_ready = threading.Event()
        self._history_ui: Optional[HistoryWindow] = None
        self._settings_ui: Optional[SettingsDialog] = None
        self._target_hwnd: int = 0

        self._tray = Tray(
            on_show=lambda: self._dispatch(self._open_history),
            on_clear=self._clear_history,
            on_settings=self._open_settings,
            on_quit=self._quit,
            on_pause=self._toggle_pause,
            is_paused=lambda: bool(self._cfg.get("paused", False)),
        )
        self._shutting_down = threading.Event()

    # ------------------------------------------------------------------ run
    def run(self) -> None:
        log.info("MariClip %s starting (frozen=%s)", __version__, getattr(sys, "frozen", False))
        self._import_legacy_history()
        if self._cfg.get("autostart", False):
            set_autostart(True)   # оновити шлях, якщо програму перевстановили в іншу теку

        # Tk on its own thread so pystray can own main.
        tk_thread = threading.Thread(target=self._tk_mainloop, daemon=True, name="TkMain")
        tk_thread.start()
        if not self._tk_ready.wait(timeout=5.0):
            log.error("Tk failed to start")
            return

        self._watcher.start()
        self._hotkey.start()

        try:
            self._tray.run()        # blocks main thread
        except KeyboardInterrupt:
            pass
        finally:
            self._quit()

    def _quit(self) -> None:
        if self._shutting_down.is_set():
            return
        self._shutting_down.set()
        log.info("shutting down")
        for fn in (self._hotkey.stop, self._watcher.stop, self._history.flush, self._tray.stop):
            try:
                fn()
            except Exception:
                pass
        if self._tk_root is not None:
            try:
                self._tk_root.after(0, self._tk_root.destroy)
            except Exception:
                pass

    # ------------------------------------------------------------------ old version
    def _import_legacy_history(self) -> None:
        """Одноразово переносить текстові записи зі старої версії (history.db)."""
        if self._cfg.get("migrated_from_db", False):
            return
        db = app_dir() / "history.db"
        if db.exists():
            try:
                rows = read_legacy_db(db, self._history.max_items)
                n = self._history.import_items(rows)
                self._history.flush()
                log.info("imported %s items from legacy history.db", n)
            except Exception:
                log.exception("legacy import failed")
        self._cfg.set("migrated_from_db", True)

    # ------------------------------------------------------------------ Tk
    def _tk_mainloop(self) -> None:
        root = tk.Tk()
        root.withdraw()
        root.title("MariClip")
        root.report_callback_exception = lambda et, ev, tb: log.error(
            "Tk callback error", exc_info=(et, ev, tb))
        self._tk_root = root

        self._history_ui = HistoryWindow(root, self._history, self._cfg, on_pick=self._on_pick)
        self._settings_ui = SettingsDialog(root, self._cfg, on_saved=self._on_settings_saved)

        self._tk_ready.set()
        try:
            root.mainloop()
        except Exception:
            log.exception("tk crashed")

    def _dispatch(self, fn: Callable[[], None]) -> None:
        root = self._tk_root
        if root is None:
            return
        try:
            root.after(0, fn)
        except Exception:
            log.exception("dispatch failed")

    def _warn(self, text: str) -> None:
        from tkinter import messagebox
        messagebox.showwarning("MariClip", text, parent=self._tk_root)

    # ------------------------------------------------------------------ events
    def _compile_patterns(self) -> list:
        out = []
        for p in self._cfg.get("ignored_patterns", []) or []:
            try:
                out.append(re.compile(p, re.IGNORECASE | re.MULTILINE))
            except re.error as exc:
                log.warning("bad ignore pattern %r: %s", p, exc)
        return out

    def _on_clipboard_change(self, text: str) -> None:
        if self._cfg.get("paused", False):
            return
        if any(p.search(text) for p in self._patterns):
            log.info("clipboard text matches an ignore pattern — skipped")
            return
        item = self._history.add(text)
        if item is not None and self._history_ui is not None:
            self._history_ui.mark_dirty()

    def _on_hotkey(self) -> None:
        # Snapshot target hwnd IMMEDIATELY on the hotkey thread; by the
        # time Tk shows us, the real foreground is already us.
        self._target_hwnd = get_foreground_hwnd()
        self._dispatch(self._open_history)

    def _open_history_from_hotkey(self) -> None:
        self._target_hwnd = get_foreground_hwnd()
        self._open_history()

    def _open_history(self) -> None:
        if self._history_ui is None:
            return
        if self._target_hwnd == 0:
            self._target_hwnd = get_foreground_hwnd()
        self._history_ui.show()
        log.info("history window shown (%s items)", len(self._history))

    def _open_settings(self) -> None:
        if self._settings_ui is None:
            return
        self._dispatch(self._settings_ui.show)

    def _toggle_pause(self) -> None:
        self._cfg.set("paused", not bool(self._cfg.get("paused", False)))
        self._tray.refresh()

    def _clear_history(self) -> None:
        def _do():
            if self._tk_root is None:
                return
            from tkinter import messagebox
            if messagebox.askyesno(tr("clear_title"), tr("clear_q"), parent=self._tk_root):
                self._history.clear()
                self._watcher.reset_last()
                if self._history_ui is not None:
                    self._history_ui.mark_dirty()
        self._dispatch(_do)

    def _on_pick(self, item: Item) -> None:
        """
        Called from the Tk thread when the user hits Enter / double-click.
        The clipboard write + paste run in a short-lived worker thread so Tk never blocks.
        """
        target = self._target_hwnd
        self._target_hwnd = 0
        auto_paste = bool(self._cfg.get("paste_on_select", True))

        def _work():
            # Tell the watcher to ignore the next change — it's us.
            self._watcher.ignore_next(item.text)
            if not write_text(item.text):
                log.warning("clipboard write failed")
                return
            self._history.touch(item.digest)
            if self._history_ui is not None:
                self._history_ui.mark_dirty()

            if auto_paste:
                if sys.platform == "win32" and target:
                    restore_foreground(target)
                # Tiny settle for focus to actually land.
                time.sleep(0.03)
                send_paste()

        threading.Thread(target=_work, daemon=True, name="Paste").start()

    def _on_settings_saved(self) -> None:
        # гаряча клавіша, розмір історії, тема, мова — без перезапуску
        new_hotkey = str(self._cfg.get("hotkey", "ctrl+alt+v"))
        self._hotkey.change(new_hotkey)

        new_max = int(self._cfg.get("max_history", 50))
        if new_max != self._history.max_items:
            self._history.set_max(new_max)
        persist = bool(self._cfg.get("persist_history", True))
        if persist != self._history.persist:
            self._history.set_persist(persist)
        self._patterns = self._compile_patterns()
        set_autostart(bool(self._cfg.get("autostart", False)))
        set_language(str(self._cfg.get("language", "uk")))
        self._tray.refresh()

        if self._history_ui is not None:
            self._history_ui.apply_theme(str(self._cfg.get("theme", "light")))


# --------------------------------------------------------------------------- #
def run() -> None:
    setup()
    if not acquire_single_instance():
        log.info("another instance is running — asked it to show history")
        return
    App().run()
