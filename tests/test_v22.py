"""2.2: закріплені записи, програма-джерело, автоочищення, експорт / імпорт, шифрування,
пошук без урахування розкладки, «одним рядком», перевірка оновлень, розташування вікна."""
import json
import sys
import time

import pytest

from mariclip import config, paths, textutil, updates
from mariclip.history import History, Item


def _texts(h):
    return [it.text for it in h.snapshot()]


# ── закріплені ──
def test_pinned_on_top_not_evicted_and_survive_clear():
    h = History(max_items=5, persist=False)
    h.add("важливе")
    assert h.set_pinned(h.snapshot()[0].digest, True)
    for i in range(10):
        h.add(f"t{i}")
    assert _texts(h)[0] == "важливе"                    # зверху
    assert len(h) == 6 and h.pinned_count() == 1        # ліміт 5 — лише для незакріплених
    h.clear()
    assert _texts(h) == ["важливе"]
    h.clear(keep_pinned=False)
    assert len(h) == 0


def test_unpin_returns_item_to_limit():
    h = History(max_items=5, persist=False)
    for i in range(5):
        h.add(f"t{i}")
    d = h.snapshot()[-1].digest                          # найстаріший «t0»
    h.set_pinned(d, True)
    h.add("new")
    assert "t0" in _texts(h) and len(h) == 6
    h.set_pinned(d, False)                               # відкріпили — знову діє ліміт
    assert len(h) == 5 and "t0" not in _texts(h)


def test_pinned_limit(monkeypatch):
    monkeypatch.setattr(History, "MAX_PINNED", 2)
    h = History(persist=False)
    for t in ("a", "b", "c"):
        h.add(t)
    ds = [it.digest for it in h.snapshot()]
    assert h.set_pinned(ds[0], True) and h.set_pinned(ds[1], True)
    assert not h.set_pinned(ds[2], True)


def test_source_app_kept_and_updated_on_repeat():
    h = History(persist=False)
    h.add("текст", app="chrome.exe")
    h.add("текст", app="")
    assert h.snapshot()[0].app == "chrome.exe"
    h.add("текст", app="WINWORD.EXE")
    assert h.snapshot()[0].app == "WINWORD.EXE" and len(h) == 1


# ── автоочищення ──
def test_remove_older_than_keeps_pinned_and_recent():
    h = History(persist=False)
    for t in ("old", "old-pinned", "fresh"):
        h.add(t)
    now = time.time()
    for it in h.snapshot():
        if it.text.startswith("old"):
            it.ts = now - 40 * 86400
    h.set_pinned(next(it for it in h.snapshot() if it.text == "old-pinned").digest, True)
    assert h.remove_older_than(30, now=now) == 1
    assert sorted(_texts(h)) == ["fresh", "old-pinned"]
    assert h.remove_older_than(0) == 0


# ── збереження, старий формат, експорт / імпорт ──
def test_old_format_without_pinned_and_app_loads():
    paths.history_path().write_text(json.dumps([{"text": "з 2.1", "ts": 1.0, "digest": "x"}]), encoding="utf-8")
    h = History(persist=True)
    it = h.snapshot()[0]
    assert it.text == "з 2.1" and it.pinned is False and it.app == ""


def test_pins_and_app_persist():
    h = History(persist=True, encrypt=False)
    h.add("a", app="notepad.exe")
    h.set_pinned(h.snapshot()[0].digest, True)
    h.flush()
    h2 = History(persist=True)
    it = h2.snapshot()[0]
    assert it.pinned and it.app == "notepad.exe"


def test_export_import_roundtrip(tmp_path):
    h = History(persist=False)
    h.add("перший", app="a.exe")
    h.add("другий")
    h.set_pinned(h.snapshot()[1].digest, True)
    f = tmp_path / "export.json"
    assert h.export_file(f) == 2
    h2 = History(persist=False)
    h2.add("другий")                                    # дубль не додається вдруге
    assert h2.import_file(f) == 1
    pinned = [it for it in h2.snapshot() if it.pinned]
    assert [it.text for it in pinned] == ["перший"] and pinned[0].app == "a.exe"


def test_import_rejects_garbage(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text('{"items": 5}', encoding="utf-8")
    with pytest.raises(ValueError):
        History(persist=False).import_file(f)


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI лише у Windows")
def test_encrypted_file_is_not_plain_and_reads_back():
    h = History(persist=True, encrypt=True)
    h.add("секретний рядок")
    h.flush()
    raw = paths.history_path().read_bytes()
    assert raw.startswith(b"MARICLIP-DPAPI1") and "секретний".encode() not in raw
    assert _texts(History(persist=True)) == ["секретний рядок"]
    h.set_encrypt(False)                                # вимкнули — файл знову відкритий
    assert "секретний".encode() in paths.history_path().read_bytes()


def test_unreadable_history_is_set_aside_not_overwritten():
    paths.history_path().write_bytes(b"MARICLIP-DPAPI1\nnot-a-dpapi-blob")
    h = History(persist=True)
    assert len(h) == 0 and h.load_error
    assert not paths.history_path().exists()
    leftovers = list(paths.app_dir().glob("history.unreadable-*.json"))
    assert leftovers
    for f in leftovers:
        f.unlink()


# ── виключені програми ──
def test_excluded_apps():
    lst = ["KeePass.exe", "bitwarden"]
    assert config.is_excluded_app("keepass.exe", lst)
    assert config.is_excluded_app("Bitwarden.exe", lst)
    assert not config.is_excluded_app("chrome.exe", lst)
    assert not config.is_excluded_app("", lst)


# ── пошук і текст ──
def test_layout_insensitive_search():
    assert "привіт" in textutil.layout_variants("ghbdsn")
    assert "hello" in textutil.layout_variants("руддщ")
    v, app = textutil.parse_query("ghbdsn")
    assert textutil.matches("Привіт, світ", "", v, app)


def test_app_filter_in_query():
    v, app = textutil.parse_query("@chrome звіт")
    assert app == "chrome"
    assert textutil.matches("Звіт за грудень", "chrome.exe", v, app)
    assert not textutil.matches("Звіт за грудень", "WINWORD.EXE", v, app)
    v, app = textutil.parse_query("@word")
    assert v == [] and textutil.matches("будь-що", "WINWORD.EXE", v, app)


def test_one_line():
    assert textutil.one_line("  a\r\n b\tc\n\n") == "a b c"


def test_version_compare_and_update_rules():
    assert textutil.is_newer("2.10.0", "2.9.9") and not textutil.is_newer("v2.2.0", "2.2.0")
    assert updates.should_notify("2.3.0", "2.2.0", "")
    assert not updates.should_notify("2.3.0", "2.2.0", "2.3.0")   # уже казали
    assert not updates.should_notify(None, "2.2.0", "")
    assert updates.due(0) and not updates.due(time.time() - 3600)


# ── вікно: рядок списку й розташування ──
def test_row_text_numbers_and_pin_mark():
    from mariclip.ui import row_text
    it = Item.make("рядок\nдругий")
    it.pinned = True
    r = row_text(0, it)
    assert r.startswith("1  ★ рядок другий")
    assert row_text(9, Item.make("x")).startswith("    x")


def test_place_near_stays_on_screen():
    from mariclip.ui import place_near
    screen = (0, 0, 1920, 1080)
    assert place_near((100, 100), (480, 420), screen) == (100, 108)
    x, y = place_near((1900, 1000), (480, 420), screen)       # правий нижній кут — вікно над курсором і лівіше
    assert x == 1920 - 480 and y + 420 <= 1000
    assert place_near((-500, -500), (480, 420), screen) == (0, 0)
