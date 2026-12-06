"""
Global hotkey + fast paste simulation.

Windows: ``RegisterHotKey`` with a dedicated message-pump thread.
This is the official OS-level API — far more reliable (and faster to
register) than user-space hooks like pynput's keyboard listener.

Elsewhere: fall back to pynput.
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable, Optional

from .logger import get

log = get("hk")

Action = Callable[[], None]


# --------------------------------------------------------------------------- #
# Hotkey string parsing
# --------------------------------------------------------------------------- #
def _parse(combo: str) -> tuple[int, int]:
    """
    Parse "ctrl+alt+v" → (modifier_flags, virtual_key_code) for Win32
    RegisterHotKey. Case-insensitive.
    """
    MOD_ALT = 0x0001
    MOD_CTRL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_WIN = 0x0008
    MOD_NOREPEAT = 0x4000

    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    mods = MOD_NOREPEAT
    vk: Optional[int] = None

    MODMAP = {
        "ctrl": MOD_CTRL, "control": MOD_CTRL,
        "alt": MOD_ALT, "shift": MOD_SHIFT,
        "win": MOD_WIN, "cmd": MOD_WIN, "super": MOD_WIN,
    }

    for p in parts:
        if p in MODMAP:
            mods |= MODMAP[p]
            continue
        # Letter / digit / F-key / common names.
        if len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
            continue
        if p.startswith("f") and p[1:].isdigit():
            n = int(p[1:])
            if 1 <= n <= 24:
                vk = 0x6F + n   # VK_F1..VK_F24
                continue
        if p == "space":
            vk = 0x20
        elif p == "tab":
            vk = 0x09
        elif p == "enter" or p == "return":
            vk = 0x0D
        elif p == "esc" or p == "escape":
            vk = 0x1B
        elif p == "insert":
            vk = 0x2D
        elif p == "delete" or p == "del":
            vk = 0x2E
        elif p == "home":
            vk = 0x24
        elif p == "end":
            vk = 0x23
        elif p == "pageup" or p == "pgup":
            vk = 0x21
        elif p == "pagedown" or p == "pgdn":
            vk = 0x22

    if vk is None:
        raise ValueError(f"could not parse hotkey: {combo!r}")
    return mods, vk


# --------------------------------------------------------------------------- #
# Hotkey manager
# --------------------------------------------------------------------------- #
class HotkeyManager:
    """
    Owns a message-pump thread that owns the hotkey registration.
    (Win32 requires the registration and the message loop to live in the
    same thread.) Public API: ``register`` and ``start`` / ``stop``.
    """

    HOTKEY_ID = 1

    def __init__(self, combo: str, action: Action) -> None:
        self._combo = combo
        self._action = action
        self._thread: Optional[threading.Thread] = None
        self._tid: int = 0
        self._stop = threading.Event()
        self._pynput_listener = None
        self._registered = False
        self.on_error: Optional[Callable[[str], None]] = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        if sys.platform == "win32":
            self._thread = threading.Thread(
                target=self._run_win32, daemon=True, name="HotkeyThread"
            )
        else:
            self._thread = threading.Thread(
                target=self._run_pynput, daemon=True, name="HotkeyThread"
            )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if sys.platform == "win32" and self._tid:
            try:
                from . import winapi as wa
                wa.PostThreadMessageW(self._tid, wa.WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._pynput_listener is not None:
            try:
                self._pynput_listener.stop()
            except Exception:
                pass

    def change(self, combo: str) -> None:
        """Re-register the hotkey with a new combination."""
        self._combo = combo
        old = self._thread
        self.stop()
        # дочекатися, поки старий потік зніме реєстрацію, інакше нова може не вдатися
        if old is not None and old is not threading.current_thread():
            old.join(timeout=2.0)
        self._thread = None
        self._tid = 0
        self.start()

    @property
    def registered(self) -> bool:
        return self._registered

    # ----------------------------------------------------------------- Win32
    def _run_win32(self) -> None:
        import ctypes
        from . import winapi as wa

        self._stop.clear()
        self._tid = wa.GetCurrentThreadId()
        self._registered = False

        try:
            mods, vk = _parse(self._combo)
        except ValueError as exc:
            log.error("%s; hotkey disabled", exc)
            if self.on_error:
                self.on_error(self._combo)
            return

        if not wa.RegisterHotKey(None, self.HOTKEY_ID, mods, vk):
            log.error("RegisterHotKey failed (err=%s) for %r", wa.last_error(), self._combo)
            if self.on_error:   # 1409 = комбінацію вже зайняла інша програма
                self.on_error(self._combo)
            return
        self._registered = True
        log.info("Hotkey registered: %s", self._combo)

        msg = wa.W.MSG()
        try:
            while not self._stop.is_set():
                r = wa.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0 or r == -1:
                    break
                if msg.message == wa.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    try:
                        self._action()
                    except Exception:
                        log.exception("hotkey action failed")
                else:
                    wa.TranslateMessage(ctypes.byref(msg))
                    wa.DispatchMessageW(ctypes.byref(msg))
        finally:
            wa.UnregisterHotKey(None, self.HOTKEY_ID)
            self._registered = False

    # ----------------------------------------------------------------- pynput
    def _run_pynput(self) -> None:
        try:
            from pynput import keyboard
        except Exception as exc:
            log.error("pynput unavailable: %s", exc)
            return

        pyn_combo = "+".join(
            f"<{p}>" if p.lower() in ("ctrl", "alt", "shift", "cmd", "win") else p
            for p in self._combo.split("+")
        ).lower()

        try:
            self._pynput_listener = keyboard.GlobalHotKeys({pyn_combo: self._action})
            self._pynput_listener.daemon = True
            self._pynput_listener.start()
            self._pynput_listener.wait()
            log.info("Hotkey registered (pynput): %s", pyn_combo)
        except Exception:
            log.exception("pynput hotkey start failed")


# --------------------------------------------------------------------------- #
# Paste simulation
# --------------------------------------------------------------------------- #
def send_paste() -> None:
    """
    Simulate Ctrl+V (Cmd+V on macOS) in the currently focused window.
    Uses raw ``SendInput`` on Windows — much faster than pynput and
    survives being called from any thread.
    """
    if sys.platform == "win32":
        _win_send_paste()
        return
    # Fallback for Linux / macOS.
    try:
        from pynput.keyboard import Controller, Key
        kbd = Controller()
        mod = Key.cmd if sys.platform == "darwin" else Key.ctrl
        kbd.press(mod)
        kbd.press("v")
        kbd.release("v")
        kbd.release(mod)
    except Exception:
        log.exception("send_paste fallback failed")


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    from . import winapi as _wa

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11
    VK_V = 0x56

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("padding", ctypes.c_ubyte * 32)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]

    def _make_input(vk: int, up: bool) -> _INPUT:
        inp = _INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki.wVk = vk
        inp.u.ki.wScan = 0
        inp.u.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
        inp.u.ki.time = 0
        inp.u.ki.dwExtraInfo = None
        return inp

    def _win_send_paste() -> None:
        # Press Ctrl, press V, release V, release Ctrl.
        inputs = (_INPUT * 4)(
            _make_input(VK_CONTROL, False),
            _make_input(VK_V, False),
            _make_input(VK_V, True),
            _make_input(VK_CONTROL, True),
        )
        _wa.SendInput(4, inputs, ctypes.sizeof(_INPUT))


# --------------------------------------------------------------------------- #
# Focus helpers (Windows)
# --------------------------------------------------------------------------- #
def get_foreground_hwnd() -> int:
    if sys.platform != "win32":
        return 0
    try:
        from . import winapi as wa
        hwnd = wa.GetForegroundWindow()
        return int(hwnd) if hwnd else 0
    except Exception:
        return 0


def restore_foreground(hwnd: int) -> None:
    """Bring the given window back to the foreground (AttachThreadInput trick)."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        from . import winapi as wa
        user32 = wa       # ті самі назви функцій, але з правильними типами
        kernel32 = wa

        SW_RESTORE = 9
        if not wa.IsWindow(hwnd):
            return
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)

        cur_fg = user32.GetForegroundWindow() or 0
        if cur_fg == hwnd:
            return

        fg_thread = user32.GetWindowThreadProcessId(cur_fg, None) if cur_fg else 0
        tgt_thread = user32.GetWindowThreadProcessId(hwnd, None)
        cur_thread = kernel32.GetCurrentThreadId()

        attached_fg = attached_tgt = False
        try:
            if fg_thread and fg_thread != cur_thread:
                attached_fg = bool(user32.AttachThreadInput(fg_thread, cur_thread, True))
            if tgt_thread and tgt_thread != cur_thread and tgt_thread != fg_thread:
                attached_tgt = bool(user32.AttachThreadInput(tgt_thread, cur_thread, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_fg:
                user32.AttachThreadInput(fg_thread, cur_thread, False)
            if attached_tgt:
                user32.AttachThreadInput(tgt_thread, cur_thread, False)
    except Exception:
        log.debug("restore_foreground failed", exc_info=True)


def force_window_foreground(hwnd: int) -> None:
    """Same trick, used to bring OUR window to front."""
    restore_foreground(hwnd)
