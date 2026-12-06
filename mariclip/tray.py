"""System tray icon with a small menu."""
from __future__ import annotations

from typing import Callable, Optional

import pystray
from PIL import Image, ImageDraw, ImageFont

from .logger import get
from .paths import resources_dir

log = get("tray")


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
    ) -> None:
        self._icon: Optional[pystray.Icon] = None
        menu = pystray.Menu(
            pystray.MenuItem("Open history", lambda *_: on_show(), default=True),
            pystray.MenuItem("Settings", lambda *_: on_settings()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Clear history", lambda *_: on_clear()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda *_: on_quit()),
        )
        self._icon = pystray.Icon(
            "MariClip", icon=_load_icon(), title="MariClip", menu=menu
        )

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
