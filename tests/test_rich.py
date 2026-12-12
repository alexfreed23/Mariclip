"""2.3: картинки, файли з Провідника, форматований текст — перетворення, історія, слухач буфера.
Справжній буфер обміну не чіпаємо (щоб не затерти вміст користувача)."""
import io
import struct
import sys

import pytest
from PIL import Image

from mariclip import clipboard, paths, richclip
from mariclip.history import History


def _png(w=40, h=30, color=(200, 30, 60)):
    b = io.BytesIO()
    img = Image.new("RGB", (w, h), color)
    img.putpixel((0, 0), (0, 255, 0))
    img.save(b, "PNG")
    return b.getvalue()


# ── перетворення ──
def test_png_dib_roundtrip_keeps_pixels():
    dib = richclip.png_to_dib(_png())
    png, w, h = richclip.dib_to_png(dib)
    img = Image.open(io.BytesIO(png)).convert("RGB")
    assert (w, h) == (40, 30) and img.getpixel((0, 0)) == (0, 255, 0) and img.getpixel((5, 5)) == (200, 30, 60)


def test_32bit_bitfields_dib():
    """Так кладуть картинки браузери й «Ножиці»: 32 біти, BI_BITFIELDS, маски після заголовка."""
    w, h = 4, 2
    hdr = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 32, 3, w * h * 4, 0, 0, 0, 0)
    masks = struct.pack("<III", 0x00FF0000, 0x0000FF00, 0x000000FF)
    pixels = bytes([10, 20, 30, 0]) * (w * h)            # BGRA, альфа 0
    png, pw, ph = richclip.dib_to_png(hdr + masks + pixels)
    img = Image.open(io.BytesIO(png))
    assert (pw, ph) == (w, h) and img.convert("RGB").getpixel((0, 0)) == (30, 20, 10)


def test_dropfiles_roundtrip():
    files = [r"C:\Users\Тест\Документ.docx", r"D:\фото 1.jpg"]
    assert richclip.parse_dropfiles(richclip.build_dropfiles(files)) == files
    assert richclip.parse_dropfiles(b"short") == []


def test_html_fragment_and_labels():
    cf = "Version:0.9\r\nStartHTML:1\r\n<html><body><!--StartFragment--><b>жирний</b><!--EndFragment--></body></html>"
    assert richclip.html_fragment(cf) == "<b>жирний</b>"
    assert richclip.Clip("files", files=["a", "b"]).key() == "\0files:a\nb"
    assert richclip.Clip("image", dib=b"x").key().startswith("\0img:")


# ── історія ──
def test_formatted_text_kept_and_updated():
    h = History(persist=False)
    h.add("Звіт", html="<b>Звіт</b>", rtf=r"{\rtf1 Звіт}")
    it = h.snapshot()[0]
    assert it.html == "<b>Звіт</b>" and it.rtf
    h.add("Звіт")                                         # той самий текст з Блокнота — без форматування
    assert h.snapshot()[0].html == "" and len(h) == 1


def test_image_saved_listed_and_deleted_with_item():
    h = History(persist=True, encrypt=False)
    it = h.add_image(_png(), 40, 30, "k1", app="SnippingTool.exe")
    f = paths.app_dir() / "images" / it.image
    assert f.exists() and it.kind == "image" and h.image_bytes(it)[:8] == b"\x89PNG\r\n\x1a\n"
    assert h.add_image(_png(), 40, 30, "k1") is it and len(h) == 1     # повтор — той самий запис
    h.remove(it.digest)
    assert not f.exists()


def test_image_survives_restart_and_orphans_removed():
    h = History(persist=True, encrypt=False)
    it = h.add_image(_png(), 40, 30, "k2")
    h.flush()
    orphan = paths.app_dir() / "images" / "zzz.png"
    orphan.write_bytes(b"x")
    h2 = History(persist=True)
    it2 = h2.snapshot()[0]
    assert it2.kind == "image" and (it2.w, it2.h) == (40, 30) and h2.image_bytes(it2)
    assert not orphan.exists()
    h2.clear(keep_pinned=False)
    assert not list((paths.app_dir() / "images").glob(it.digest + "*"))


def test_limit_and_clear_delete_image_files():
    h = History(max_items=5, persist=True, encrypt=False)
    h.add_image(_png(), 40, 30, "old")
    for i in range(6):
        h.add(f"t{i}")
    assert not list((paths.app_dir() / "images").iterdir())


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI лише у Windows")
def test_image_encrypted_on_disk():
    h = History(persist=True, encrypt=True)
    it = h.add_image(_png(), 40, 30, "k3")
    f = paths.app_dir() / "images" / it.image
    assert f.suffix == ".dpapi" and not f.read_bytes().startswith(b"\x89PNG")
    assert h.image_bytes(it)[:4] == b"\x89PNG"
    h.set_encrypt(False)
    assert h.snapshot()[0].image.endswith(".png") and not f.exists()
    h.clear(keep_pinned=False)


def test_memory_only_history_keeps_images_off_disk():
    h = History(persist=False)
    it = h.add_image(_png(), 40, 30, "k4")
    assert it.image.startswith("mem:") and h.image_bytes(it)
    assert not (paths.app_dir() / "images").exists() or not list((paths.app_dir() / "images").iterdir())


def test_files_item():
    h = History(persist=False)
    it = h.add_files([r"C:\a.txt", r"C:\b.txt"], app="explorer.exe")
    assert it.kind == "files" and it.files == [r"C:\a.txt", r"C:\b.txt"]
    assert h.add_files([r"C:\a.txt", r"C:\b.txt"]) is it


def test_export_import_with_image(tmp_path):
    h = History(persist=False)
    h.add_image(_png(), 40, 30, "k5")
    h.add_files([r"C:\x.txt"])
    f = tmp_path / "e.json"
    h.export_file(f)
    h2 = History(persist=False)
    assert h2.import_file(f) == 2
    img = next(it for it in h2.snapshot() if it.kind == "image")
    assert Image.open(io.BytesIO(h2.image_bytes(img))).size == (40, 30)


# ── слухач буфера ──
@pytest.mark.skipif(sys.platform != "win32", reason="Windows-буфер")
def test_watcher_emits_rich_clip(monkeypatch):
    got = []
    w = clipboard.ClipboardWatcher(lambda t: got.append(("text", t)), on_rich=lambda c: got.append((c.kind, c.key())))
    monkeypatch.setattr(clipboard, "_win_read", lambda check_private=True: ("", False))
    monkeypatch.setattr(clipboard.ClipboardWatcher, "_text_available", staticmethod(lambda: False))
    monkeypatch.setattr(w, "_read_rich", lambda txt: richclip.Clip("image", dib=b"abc"))
    w._read_and_emit()
    w._read_and_emit()                                      # повтор того самого — не записується
    assert [k for k, _ in got] == ["image"]
    w.ignore_next(richclip.Clip("image", dib=b"new").key())  # наша власна вставка
    monkeypatch.setattr(w, "_read_rich", lambda txt: richclip.Clip("image", dib=b"new"))
    w._read_and_emit()
    assert len(got) == 1
