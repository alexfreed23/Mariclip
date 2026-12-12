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

import sys
import threading
import time
import tkinter as tk
from typing import Callable, Optional

from . import __version__
from .clipboard import ClipboardWatcher, signal_running_instance, write_clip
from . import sysinfo, updates
from .config import Config, compile_patterns, is_excluded_app, is_ignored
from .history import History, Item, read_legacy_db
from .hotkey import HotkeyManager, get_foreground_hwnd, restore_foreground, send_paste
from .i18n import set_language, tr
from .logger import get, setup
from .paths import app_dir
from .tray import Tray
from .textutil import one_line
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
                                persist=bool(self._cfg.get("persist_history", True)),
                                encrypt=self._want_encrypt())
        self._patterns = self._compile_patterns()
        self._watcher = ClipboardWatcher(
            self._on_clipboard_change,
            on_activate=lambda: self._dispatch(self._open_history_from_hotkey),
            skip_private=lambda: bool(self._cfg.get("skip_private", True)),
            on_rich=self._on_rich_clip,
            rich_options=lambda: (bool(self._cfg.get("save_formatting", True)),
                                  bool(self._cfg.get("save_images", True)),
                                  int(float(self._cfg.get("image_max_mb", 10) or 10) * 1024 * 1024)),
        )
        self._hotkey = HotkeyManager(str(self._cfg.get("hotkey", "ctrl+alt+v")), self._on_hotkey)
        self._hotkey.on_error = lambda hk: self._dispatch(lambda: self._warn(tr("bad_hotkey", hk=hk)))

        self._tk_root: Optional[tk.Tk] = None
        self._tk_ready = threading.Event()
        self._history_ui: Optional[HistoryWindow] = None
        self._settings_ui: Optional[SettingsDialog] = None
        self._target_hwnd: int = 0
        self._anchor: Optional[tuple[int, int]] = None

        self._tray = Tray(
            on_show=lambda: self._dispatch(self._open_history),
            on_clear=self._clear_history,
            on_settings=self._open_settings,
            on_quit=self._quit,
            on_pause=self._toggle_pause,
            is_paused=lambda: bool(self._cfg.get("paused", False)),
            on_export=lambda: self._dispatch(self._export_history),
            on_import=lambda: self._dispatch(self._import_history),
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
        self._dispatch(self._after_start)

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

    def _want_encrypt(self) -> bool:
        return bool(self._cfg.get("encrypt_history", True)) and sysinfo.can_encrypt()

    def _after_start(self) -> None:
        """Після появи Tk: попередження, питання про стару базу, автоочищення, перевірка оновлень."""
        if self._history.load_error:
            self._warn(tr("unreadable"))
        self._ask_remove_legacy_db()
        self._autoclean_tick()
        if self._tk_root is not None:
            self._tk_root.after(30_000, self._check_updates)

    def _ask_remove_legacy_db(self) -> None:
        db = app_dir() / "history.db"
        if self._cfg.get("legacy_db_asked", False) or not self._cfg.get("migrated_from_db", False) or not db.exists():
            return
        self._cfg.set("legacy_db_asked", True)
        from tkinter import messagebox
        mb = max(1, round(db.stat().st_size / 1024 / 1024))
        if messagebox.askyesno("MariClip", tr("legacy_q", mb=mb), parent=self._tk_root):
            ok = sysinfo.to_recycle_bin(db)
            log.info("legacy history.db moved to Recycle Bin: %s", ok)

    def _autoclean_tick(self) -> None:
        days = float(self._cfg.get("autoclean_days", 0) or 0)
        if days > 0:
            n = self._history.remove_older_than(days)
            if n:
                log.info("autoclean removed %s items", n)
                if self._history_ui is not None:
                    self._history_ui.mark_dirty()
        if self._tk_root is not None:
            self._tk_root.after(3600_000, self._autoclean_tick)

    def _check_updates(self) -> None:
        if not self._cfg.get("check_updates", True) or not updates.due(self._cfg.get("last_update_check", 0)):
            return

        def work():
            remote = updates.latest_version()
            self._cfg.set("last_update_check", time.time())
            if updates.should_notify(remote, __version__, str(self._cfg.get("notified_version", ""))):
                self._dispatch(lambda: self._notify_update(remote))
        threading.Thread(target=work, daemon=True, name="UpdateCheck").start()

    def _notify_update(self, remote: str) -> None:
        self._cfg.set("notified_version", remote)
        from tkinter import messagebox
        if messagebox.askyesno("MariClip", tr("update_q", v=remote, cur=__version__), parent=self._tk_root):
            import webbrowser
            webbrowser.open(updates.RELEASES_URL)

    def _export_history(self) -> None:
        from tkinter import filedialog, messagebox
        path = filedialog.asksaveasfilename(parent=self._tk_root, defaultextension=".json",
                                            initialfile=f"MariClip-{time.strftime('%Y-%m-%d')}.json",
                                            filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            n = self._history.export_file(path)
            messagebox.showinfo("MariClip", tr("export_done", n=n, path=path), parent=self._tk_root)
        except Exception as exc:
            messagebox.showerror("MariClip", tr("import_bad", err=exc), parent=self._tk_root)

    def _import_history(self) -> None:
        from tkinter import filedialog, messagebox
        path = filedialog.askopenfilename(parent=self._tk_root, filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            n = self._history.import_file(path)
        except Exception as exc:
            messagebox.showerror("MariClip", tr("import_bad", err=exc), parent=self._tk_root)
            return
        if self._history_ui is not None:
            self._history_ui.mark_dirty()
        messagebox.showinfo("MariClip", tr("import_done", n=n), parent=self._tk_root)

    # ------------------------------------------------------------------ Tk
    def _tk_mainloop(self) -> None:
        root = tk.Tk()
        root.withdraw()
        root.title("MariClip")
        root.report_callback_exception = lambda et, ev, tb: log.error(
            "Tk callback error", exc_info=(et, ev, tb))
        self._tk_root = root

        self._history_ui = HistoryWindow(
            root, self._history, self._cfg, on_pick=self._on_pick,
            on_pin_full=lambda: self._warn(tr("pin_full", n=History.MAX_PINNED)))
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
        return compile_patterns(self._cfg.get("ignored_patterns", []))

    def _on_clipboard_change(self, text: str) -> None:
        if self._cfg.get("paused", False):
            return
        if is_ignored(text, self._patterns):
            log.info("clipboard text matches an ignore pattern — skipped")
            return
        app = sysinfo.clipboard_source_app()
        if is_excluded_app(app, self._cfg.get("excluded_apps", [])):
            log.info("clipboard text from excluded app %s — skipped", app)
            return
        item = self._history.add(text, app=app)
        if item is not None and self._history_ui is not None:
            self._history_ui.mark_dirty()

    def _on_rich_clip(self, clip) -> None:
        """Картинка, файли або текст із форматуванням (потік слухача буфера)."""
        if self._cfg.get("paused", False):
            return
        if clip.kind == "text" and is_ignored(clip.text, self._patterns):
            log.info("clipboard text matches an ignore pattern — skipped")
            return
        app = sysinfo.clipboard_source_app()
        if is_excluded_app(app, self._cfg.get("excluded_apps", [])):
            log.info("clipboard content from excluded app %s — skipped", app)
            return
        item = None
        if clip.kind == "text":
            item = self._history.add(clip.text, app=app, html=clip.html, rtf=clip.rtf)
        elif clip.kind == "files":
            item = self._history.add_files(clip.files, app=app)
        elif clip.kind == "image":
            from .richclip import dib_to_png
            try:
                png, w, h = dib_to_png(clip.dib)
            except Exception as exc:
                log.warning("image conversion failed: %s", exc)
                return
            item = self._history.add_image(png, w, h, clip.key(), app=app)
        if item is not None and self._history_ui is not None:
            self._history_ui.mark_dirty()

    def _on_hotkey(self) -> None:
        # Snapshot target hwnd IMMEDIATELY on the hotkey thread; by the
        # time Tk shows us, the real foreground is already us.
        self._target_hwnd = get_foreground_hwnd()
        self._anchor = self._find_anchor(self._target_hwnd)
        self._dispatch(self._open_history)

    def _find_anchor(self, hwnd: int) -> Optional[tuple[int, int]]:
        """Точка, біля якої показати вікно: текстовий курсор / миша / None (центр)."""
        pos = str(self._cfg.get("window_pos", "caret"))
        if pos == "center":
            return None
        if pos == "caret":
            p = sysinfo.caret_pos(hwnd)
            if p is not None:
                return p
        return sysinfo.cursor_pos()

    def _open_history_from_hotkey(self) -> None:
        self._target_hwnd = get_foreground_hwnd()
        self._anchor = self._find_anchor(self._target_hwnd)
        self._open_history()

    def _open_history(self) -> None:
        if self._history_ui is None:
            return
        if self._target_hwnd == 0:
            self._target_hwnd = get_foreground_hwnd()
        anchor, self._anchor = self._anchor, None
        self._history_ui.show(anchor)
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

    def _on_pick(self, item: Item, mode: str = "") -> None:
        """mode: "" — як є (з форматуванням), "plain" — простим текстом, "line" — одним рядком."""
        """
        Called from the Tk thread when the user hits Enter / double-click.
        The clipboard write + paste run in a short-lived worker thread so Tk never blocks.
        """
        target = self._target_hwnd
        self._target_hwnd = 0
        auto_paste = bool(self._cfg.get("paste_on_select", True))

        from .richclip import Clip
        if mode is True:                               # сумісність: старий виклик «одним рядком»
            mode = "line"
        if item.kind == "image":
            png = self._history.image_bytes(item)
            if png is None:
                self._dispatch(lambda: self._warn(tr("image_missing")))
                return
            from .richclip import png_to_dib
            clip = Clip("image", dib=png_to_dib(png))
        elif item.kind == "files":
            import os
            files = [f for f in (item.files or []) if os.path.exists(f)]
            if not files:
                self._dispatch(lambda: self._warn(tr("files_missing")))
                return
            clip = Clip("files", files=files)
        elif mode == "line":
            clip = Clip("text", text=one_line(item.text))
        elif mode == "plain":
            clip = Clip("text", text=item.text)
        else:
            clip = Clip("text", text=item.text, html=item.html, rtf=item.rtf)

        def _work():
            # Tell the watcher to ignore the next change — it's us.
            self._watcher.ignore_next(clip.key())
            if not write_clip(clip):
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
        if self._want_encrypt() != self._history.encrypt:
            self._history.set_encrypt(self._want_encrypt())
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
