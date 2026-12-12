"""Не лише текст: картинки (CF_DIB), файли з Провідника (CF_HDROP) і форматований текст
(HTML Format, Rich Text Format). Перетворення — чисті функції (тестуються без буфера),
читання й запис — Win32 при відкритому буфері."""
from __future__ import annotations

import ctypes
import hashlib
import io
import struct
import sys
from dataclasses import dataclass, field
from typing import Optional

from .logger import get

log = get("rich")

CF_UNICODETEXT = 13
CF_DIB = 8
CF_HDROP = 15
MAX_FORMAT_BYTES = 512 * 1024          # HTML / RTF більші за це не зберігаємо (лише текст)


@dataclass
class Clip:
    kind: str                           # text | image | files
    text: str = ""
    html: str = ""                      # повний фрагмент CF_HTML (з заголовком)
    rtf: str = ""
    dib: bytes = b""
    files: list = field(default_factory=list)

    def key(self) -> str:
        """Ключ для «це той самий вміст?» у слухачі буфера."""
        if self.kind == "image":
            return "\0img:" + hashlib.md5(self.dib).hexdigest()
        if self.kind == "files":
            return "\0files:" + "\n".join(self.files)
        return self.text


# ── перетворення ──
def dib_to_png(dib: bytes) -> tuple[bytes, int, int]:
    """CF_DIB (BITMAPINFO + пікселі) → PNG. Додаємо 14-байтний заголовок BMP і віддаємо Pillow."""
    from PIL import Image
    if len(dib) < 40:
        raise ValueError("DIB закороткий")
    hdr_size, width, height, _planes, bpp, compression, _sz, _x, _y, clr_used = struct.unpack_from("<IiiHHIIiiI", dib, 0)
    colors = clr_used or (1 << bpp if bpp <= 8 else 0)
    masks = 12 if compression == 3 and hdr_size == 40 else 0          # BI_BITFIELDS після заголовка
    offset = 14 + hdr_size + masks + colors * 4
    bmp = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, offset) + dib
    img = Image.open(io.BytesIO(bmp))
    img.load()
    if img.mode == "RGBA" and img.getextrema()[3] == (0, 0):            # «прозора» 32-бітна картинка без альфи
        img = img.convert("RGB")
    out = io.BytesIO()
    img.save(out, "PNG", optimize=False)
    return out.getvalue(), img.width, img.height


def png_to_dib(png: bytes) -> bytes:
    """PNG → CF_DIB (BMP без 14-байтного заголовка файлу)."""
    from PIL import Image
    img = Image.open(io.BytesIO(png))
    img = img.convert("RGB")                       # 24-бітний DIB розуміють усі програми
    out = io.BytesIO()
    img.save(out, "BMP")
    return out.getvalue()[14:]


def build_dropfiles(paths: list[str]) -> bytes:
    """Структура DROPFILES + список шляхів UTF-16, кожен із \\0, наприкінці ще \\0."""
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)       # pFiles=20, pt=(0,0), fNC=0, fWide=1
    body = "".join(p + "\0" for p in paths) + "\0"
    return header + body.encode("utf-16-le")


def parse_dropfiles(data: bytes) -> list[str]:
    if len(data) < 20:
        return []
    p_files, _x, _y, _nc, wide = struct.unpack_from("<IiiII", data, 0)
    raw = data[p_files:]
    text = raw.decode("utf-16-le", "replace") if wide else raw.decode("mbcs" if sys.platform == "win32" else "latin-1", "replace")
    return [p for p in text.split("\0") if p]


def html_fragment(cf_html: str) -> str:
    """Лише фрагмент між <!--StartFragment--> і <!--EndFragment--> (для перевірок і пошуку)."""
    s, e = cf_html.find("<!--StartFragment-->"), cf_html.find("<!--EndFragment-->")
    if s >= 0 and e > s:
        return cf_html[s + len("<!--StartFragment-->"):e]
    return cf_html


def files_label(paths: list[str]) -> str:
    import os
    names = [os.path.basename(p.rstrip("\\/")) or p for p in paths]
    head = ", ".join(names[:3]) + ("…" if len(names) > 3 else "")
    return f"{len(paths)} × {head}"


# ── Windows: читання й запис при відкритому буфері ──
if sys.platform == "win32":
    from . import winapi as wa

    CF_HTML = wa.RegisterClipboardFormatW("HTML Format")
    CF_RTF = wa.RegisterClipboardFormatW("Rich Text Format")
    CF_DROPEFFECT = wa.RegisterClipboardFormatW("Preferred DropEffect")
    GMEM_MOVEABLE = 0x0002

    def _get_bytes(fmt: int, limit: int) -> bytes:
        if not wa.IsClipboardFormatAvailable(fmt):
            return b""
        h = wa.GetClipboardData(fmt)
        if not h:
            return b""
        size = wa.GlobalSize(h)
        if not size or size > limit:
            return b""
        p = wa.GlobalLock(h)
        if not p:
            return b""
        try:
            return ctypes.string_at(p, size)
        finally:
            wa.GlobalUnlock(h)

    def read_extras(want_formats: bool, want_images: bool, image_limit: int) -> Clip:
        """Викликати при ВІДКРИТОМУ буфері. Файли → kind=files; інакше HTML/RTF; інакше картинка."""
        files_raw = _get_bytes(CF_HDROP, 4 * 1024 * 1024)
        if files_raw:
            files = parse_dropfiles(files_raw)
            if files:
                return Clip("files", text="\n".join(files), files=files)
        clip = Clip("text")
        if want_formats:
            html = _get_bytes(CF_HTML, MAX_FORMAT_BYTES)
            if html:
                clip.html = html.split(b"\0", 1)[0].decode("utf-8", "replace")
            rtf = _get_bytes(CF_RTF, MAX_FORMAT_BYTES)
            if rtf:
                clip.rtf = rtf.split(b"\0", 1)[0].decode("latin-1")
        if want_images and not wa.IsClipboardFormatAvailable(CF_UNICODETEXT):
            dib = _get_bytes(CF_DIB, image_limit)
            if dib:
                return Clip("image", dib=dib)
        return clip

    def _put(fmt: int, data: bytes) -> bool:
        buf = wa.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not buf:
            return False
        p = wa.GlobalLock(buf)
        if not p:
            wa.GlobalFree(buf)
            return False
        ctypes.memmove(p, data, len(data))
        wa.GlobalUnlock(buf)
        if not wa.SetClipboardData(fmt, buf):
            wa.GlobalFree(buf)
            return False
        return True

    def write_clip(clip: Clip, open_clipboard) -> bool:
        """Покласти вміст у буфер. open_clipboard — функція з clipboard.py (з повторами)."""
        if not open_clipboard():
            return False
        try:
            wa.EmptyClipboard()
            if clip.kind == "image":
                return _put(CF_DIB, clip.dib)
            if clip.kind == "files":
                ok = _put(CF_HDROP, build_dropfiles(clip.files))
                _put(CF_DROPEFFECT, struct.pack("<I", 1))        # DROPEFFECT_COPY — копіювати, не переносити
                return ok
            ok = _put(CF_UNICODETEXT, (clip.text + "\0").encode("utf-16-le"))
            if clip.html:
                _put(CF_HTML, clip.html.encode("utf-8") + b"\0")
            if clip.rtf:
                _put(CF_RTF, clip.rtf.encode("latin-1", "replace") + b"\0")
            return ok
        finally:
            wa.CloseClipboard()
