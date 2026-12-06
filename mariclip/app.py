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
``tk_root.after(0, fn)`` — Tk guarantees it runs on the Tk thread on
the very next idle slot (sub-millisecond scheduling latency).
"""
from __future__ import annotations

import sys
import threading
import time
import tkinter as tk
from typing import Callable, Optional

from . import __version__
from .clipboard import ClipboardWatcher, read_text, write_text
from .config import Config
from .history import History, Item
from .hotkey import HotkeyManager, get_foreground_hwnd, restore_foreground, send_paste
from .logger import get, setup
from .tray import Tray
from .ui import HistoryWindow, SettingsDialog

log = get("app")


class App:
    def __init__(self) -> None:
        self._cfg = Config()
        self._history = History(max_items=int(self._cfg.get("max_history", 50)))
        self._watcher = ClipboardWatcher(self._on_clipboard_change)
        self._hotkey = HotkeyManager(
            str(self._cfg.get("hotkey", "ctrl+alt+v")),
            self._on_hotkey,
        )

        self._tk_root: Optional[tk.Tk] = None
        self._tk_ready = threading.Event()
        self._history_ui: Optional[HistoryWindow] = None
        self._settings_ui: Optional[SettingsDialog] = None
        self._target_hwnd: int = 0

        self._tray = Tray(
            on_show=self._open_history,
            on_clear=self._clear_history,
            on_settings=self._open_settings,
            on_quit=self._quit,
        )
        self._shutting_down = threading.Event()

    # ------------------------------------------------------------------ run
    def run(self) -> None:
        log.info("MariClip %s starting", __version__)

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
        try: self._hotkey.stop()
        except Exception: pass
        try: self._watcher.stop()
        except Exception: pass
        try: self._history.flush()
        except Exception: pass
        try: self._tray.stop()
        except Exception: pass
        if self._tk_root is not None:
            try:
                self._tk_root.after(0, self._tk_root.destroy)
            except Exception:
                pass

    # ------------------------------------------------------------------ Tk
    def _tk_mainloop(self) -> None:
        root = tk.Tk()
        root.withdraw()
        root.title("MariClip")
        self._tk_root = root

        self._history_ui = HistoryWindow(
            root, self._history, self._cfg, on_pick=self._on_pick
        )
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

    # ------------------------------------------------------------------ events
    def _on_clipboard_change(self, text: str) -> None:
        item = self._history.add(text)
        if item is not None and self._history_ui is not None:
            self._history_ui.mark_dirty()

    def _on_hotkey(self) -> None:
        # Snapshot target hwnd IMMEDIATELY on the hotkey thread; by the
        # time Tk shows us, the real foreground is already us.
        self._target_hwnd = get_foreground_hwnd()
        self._dispatch(self._open_history)

    def _open_history(self) -> None:
        if self._history_ui is None:
            return
        if self._target_hwnd == 0:
            self._target_hwnd = get_foreground_hwnd()
        self._history_ui.show()

    def _open_settings(self) -> None:
        if self._settings_ui is None:
            return
        self._dispatch(self._settings_ui.show)

    def _clear_history(self) -> None:
        def _do():
            if self._tk_root is None:
                return
            from tkinter import messagebox
            if messagebox.askyesno("Clear history", "Delete all history?",
                                   parent=self._tk_root):
                self._history.clear()
                if self._history_ui is not None:
                    self._history_ui.mark_dirty()
        self._dispatch(_do)

    def _on_pick(self, item: Item) -> None:
        """
        Called from the Tk thread when the user hits Enter / double-click.
        We punt the actual clipboard write + paste to a short-lived worker
        thread so Tk never blocks on it (even cheap win32 clipboard calls
        can hiccup for 10ms when another app is holding the clipboard).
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
            # Move the item to the top of history so the next open shows
            # it first (classic MRU behaviour).
            self._history.touch(item.digest)
            if self._history_ui is not None:
                self._history_ui.mark_dirty()

            if auto_paste:
                if sys.platform == "win32" and target:
                    restore_foreground(target)
                # Tiny settle for focus to actually land. Needed on Windows
                # because SetForegroundWindow completes synchronously but
                # the WM_SETFOCUS the target app receives is a posted
                # message — a few ms late.
                time.sleep(0.02)
                send_paste()

        threading.Thread(target=_work, daemon=True, name="Paste").start()

    def _on_settings_saved(self) -> None:
        # Re-apply hotkey and theme without restart.
        new_hotkey = str(self._cfg.get("hotkey", "ctrl+alt+v"))
        self._hotkey.change(new_hotkey)

        # History cap — rebuild the deque if changed. We swap in a new
        # History with the existing items re-added up to the new cap;
        # the clipboard watcher itself doesn't need to be touched (it
        # holds a reference to our callback, not to the history object).
        new_max = int(self._cfg.get("max_history", 50))
        if new_max != self._history._max:
            snap = self._history.snapshot()
            self._history = History(max_items=new_max)
            # Re-add oldest first so the newest ends up on top.
            for it in reversed(snap[:new_max]):
                self._history.add(it.text)
            if self._history_ui is not None:
                self._history_ui._history = self._history
                self._history_ui.mark_dirty()

        # Theme — rebuild history window on next show.
        if self._history_ui is not None:
            self._history_ui.apply_theme(str(self._cfg.get("theme", "light")))


# --------------------------------------------------------------------------- #
def run() -> None:
    setup()
    App().run()
