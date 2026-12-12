"""System tray icon with a small menu."""
from __future__ import annotations

import os
import sys
import webbrowser
from typing import Callable, Optional

import pystray
from PIL import Image, ImageDraw, ImageFont

from . import __version__
from .i18n import tr
from .logger import get
from .paths import app_dir, log_path, resources_dir

log = get("tray")

GITHUB_URL = "https://github.com/alexfreed23/Mariclip"


def open_path(path) -> None:
    """Відкрити папку / файл у програмі за замовчуванням (Провідник, Блокнот)."""
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # noqa: S606
        else:
            import subprocess
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    except Exception:
        log.exception("cannot open %s", path)


def about_items() -> list:
    """Пункти підменю «Про програму»: (текст, дія або None для неактивного рядка)."""
    lp = log_path()
    return [
        (tr("about_version", v=__version__), None),
        (tr("about_data"), lambda: open_path(app_dir())),
        (tr("about_log"), lambda: open_path(lp if lp.exists() else app_dir())),
        (tr("about_github"), lambda: webbrowser.open(GITHUB_URL)),
    ]


def _about_menu() -> "pystray.Menu":
    def item(i):
        def text(_i):
            return about_items()[i][0]

        def act(*_):
            fn = about_items()[i][1]
            if fn:
                fn()
        return pystray.MenuItem(text, act, enabled=about_items()[i][1] is not None)
    return pystray.Menu(*(item(i) for i in range(len(about_items()))))


def _default_icon(size: int = 64) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = size // 5
    d.rounded_rectangle([(0, 0), (size - 1, size - 1)], radius=r, fill="#5b6cff")
    try:
        font = ImageFont.truetype("arialbd.ttf", int(size * 0.6))
    except Exception:
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", int(size * 0.6))
        except Exception:
            font = ImageFont.load_default()
    text = "M"
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]),
           text, font=font, fill="#ffffff")
    return img


def _load_icon() -> Image.Image:
    p = resources_dir() / "icon.png"
    if p.exists():
        try:
            return Image.open(p).convert("RGBA")
        except Exception:
            pass
    return _default_icon()


class Tray:
    def __init__(
        self,
        *,
        on_show: Callable[[], None],
        on_clear: Callable[[], None],
        on_settings: Callable[[], None],
        on_quit: Callable[[], None],
        on_pause: Callable[[], None] = lambda: None,
        is_paused: Callable[[], bool] = lambda: False,
        on_export: Callable[[], None] = lambda: None,
        on_import: Callable[[], None] = lambda: None,
    ) -> None:
        self._icon: Optional[pystray.Icon] = None
        self._is_paused = is_paused
        self._base_icon = _load_icon()
        # тексти — функції: меню перекладається на льоту після зміни мови
        menu = pystray.Menu(
            pystray.MenuItem(lambda _i: tr("tray_open"), lambda *_: on_show(), default=True),
            pystray.MenuItem(lambda _i: tr("tray_settings"), lambda *_: on_settings()),
            pystray.MenuItem(lambda _i: tr("tray_pause"), lambda *_: on_pause(),
                             checked=lambda _i: is_paused()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: tr("tray_export"), lambda *_: on_export()),
            pystray.MenuItem(lambda _i: tr("tray_import"), lambda *_: on_import()),
            pystray.MenuItem(lambda _i: tr("tray_clear"), lambda *_: on_clear()),
            pystray.MenuItem(lambda _i: tr("tray_about"), _about_menu()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: tr("tray_quit"), lambda *_: on_quit()),
        )
        self._icon = pystray.Icon("MariClip", icon=self._current_icon(), title=self._title(), menu=menu)

    def _title(self) -> str:
        return (tr("tray_tip_paused") if self._is_paused() else tr("tray_tip")).replace("MariClip", f"MariClip {__version__}", 1)

    def _current_icon(self) -> Image.Image:
        if not self._is_paused():
            return self._base_icon
        img = self._base_icon.copy().convert("RGBA")   # на паузі — сіра іконка
        gray = img.convert("LA").convert("RGBA")
        gray.putalpha(img.getchannel("A").point(lambda a: int(a * 0.7)))
        return gray

    def refresh(self) -> None:
        """Оновити підказку, іконку та тексти меню (пауза, мова)."""
        if self._icon is None:
            return
        try:
            self._icon.icon = self._current_icon()
            self._icon.title = self._title()
            self._icon.update_menu()
        except Exception:
            log.debug("tray refresh failed", exc_info=True)

    def run(self) -> None:
        """Blocks the caller — pystray wants to own the main thread on Windows."""
        if self._icon is not None:
            self._icon.run()

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
