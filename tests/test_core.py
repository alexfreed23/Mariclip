"""Історія, шаблони приватності, налаштування, читання буфера, коли його тримає інша програма,
ignore_next / reset_last."""
import json
import sqlite3
import sys

import pytest

from mariclip import clipboard, config, paths
from mariclip.history import History, read_legacy_db


def _texts(h):
    return [it.text for it in h.snapshot()]


# ── історія ──
def test_add_newest_first_and_skip_empty_or_huge():
    h = History(persist=False)
    h.add("перший")
    h.add("другий")
    assert h.add("   ") is None and h.add("") is None and h.add("x" * (128 * 1024 + 1)) is None
    assert _texts(h) == ["другий", "перший"]


def test_dedup_moves_existing_to_top():
    h = History(persist=False)
    for t in ("a", "b", "c"):
        h.add(t)
    first = h.snapshot()[-1]
    again = h.add("a")
    assert again is first and _texts(h) == ["a", "c", "b"] and len(h) == 3


def test_limit_drops_oldest_and_keeps_index_consistent():
    h = History(max_items=5, persist=False)
    for i in range(8):
        h.add(f"t{i}")
    assert _texts(h) == ["t7", "t6", "t5", "t4", "t3"]
    assert h.add("t0") is not None and len(h) == 5  # викинутий запис додається знову як новий
    h.set_max(10)
    for i in range(8, 12):
        h.add(f"t{i}")
    assert len(h) == 9
    h.set_max(3)  # менше за 5 не буває — лишаються 5 найновіших
    assert _texts(h) == ["t11", "t10", "t9", "t8", "t0"]
    assert History(max_items=1, persist=False).max_items == 5  # межі 5…500


def test_touch_remove_clear():
    h = History(persist=False)
    a = h.add("a")
    h.add("b")
    h.touch(a.digest)
    assert _texts(h) == ["a", "b"]
    h.remove(a.digest)
    assert _texts(h) == ["b"]
    h.clear()
    assert len(h) == 0 and h.add("b") is not None


def test_persistence_roundtrip_and_disable_wipes_file():
    h = History()
    h.add("зберегти")
    h.flush()
    assert _texts(History()) == ["зберегти"]
    h.set_persist(False)
    assert json.loads(paths.history_path().read_text("utf-8")) == []


def test_corrupted_history_file_starts_empty():
    paths.history_path().write_text("{не json", "utf-8")
    assert len(History()) == 0
    paths.history_path().write_text(json.dumps([{"text": "ok", "ts": 1, "digest": "d"}, {"bad": 1}]), "utf-8")
    assert _texts(History()) == ["ok"]


def test_import_from_legacy_db(tmp_path):
    db = tmp_path / "history.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE items (kind TEXT, content TEXT, pinned INT, updated_at REAL)")
    con.executemany("INSERT INTO items VALUES (?,?,?,?)", [
        ("text", "старий", 0, 1.0), ("text", "закріплений", 1, 0.5), ("image", None, 0, 3.0), ("text", "новий", 0, 2.0)])
    con.commit()
    con.close()
    rows = read_legacy_db(db, 10)
    assert [t for t, _ in rows] == ["закріплений", "новий", "старий"]
    h = History(persist=False)
    h.add("новий")
    assert h.import_items(rows) == 2 and _texts(h) == ["новий", "закріплений", "старий"]


# ── шаблони приватності ──
def test_default_privacy_patterns():
    pats = config.compile_patterns(config.DEFAULTS["ignored_patterns"])
    assert config.is_ignored("Пароль: qwerty", pats)
    assert config.is_ignored("логін\npassword = 123", pats)  # MULTILINE — будь-який рядок
    assert config.is_ignored("4111 1111 1111 1111", pats) and config.is_ignored("4111-1111-1111-1111", pats)
    assert not config.is_ignored("Мій пароль ніхто не знає", pats)
    assert not config.is_ignored("Телефон 0501234567", pats)


def test_bad_pattern_is_skipped():
    pats = config.compile_patterns(["(", r"секрет", None])
    assert len(pats) == 1 and config.is_ignored("це СЕКРЕТ", pats)


# ── налаштування ──
def test_config_defaults_save_and_reload():
    c = config.Config()
    assert c.get("hotkey") == "ctrl+alt+v" and paths.config_path().exists()
    c.update(max_history=100, theme="dark")
    c2 = config.Config()
    assert c2.get("max_history") == 100 and c2.get("theme") == "dark"


def test_config_migrates_old_version_and_keeps_backup():
    paths.config_path().write_text(json.dumps(
        {"max_history_size": 1000, "hotkeys": {"open_history": "<ctrl>+<shift>+V"}, "old_key": 1}), "utf-8")
    c = config.Config()
    assert c.get("max_history") == 500 and c.get("hotkey") == "ctrl+shift+v"
    assert paths.config_path().with_name("config_old_version_backup.json").exists()


def test_config_corrupted_gives_defaults():
    paths.config_path().write_text("{{{", "utf-8")
    assert config.Config().get("max_history") == 50


# ── спостерігач буфера ──
def _watcher():
    got = []
    w = clipboard.ClipboardWatcher(got.append)
    return w, got


def test_ignore_next_swallows_own_paste_once():
    w, got = _watcher()
    w.ignore_next("з історії")
    w._emit("з історії")
    assert got == []
    w._emit("інше")
    w._emit("з історії")  # справжнє копіювання того самого тексту згодом — записується
    assert got == ["інше", "з історії"]


def test_repeat_is_ignored_until_reset_last():
    w, got = _watcher()
    w._emit("a")
    w._emit("a")
    assert got == ["a"]
    w.reset_last()  # після очищення історії
    w._emit("a")
    assert got == ["a", "a"]


def test_callback_error_does_not_break_watcher():
    w = clipboard.ClipboardWatcher(lambda t: 1 / 0)
    w._emit("x")  # виняток залоговано, не прокинуто


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-буфер")
def test_busy_clipboard_is_retried(monkeypatch):
    """Сценарій 2.1.2: буфер ще тримає інша програма — чекаємо, а не здаємося одразу."""
    calls = {"n": 0}

    def busy_then_free(_):
        calls["n"] += 1
        return calls["n"] > 4

    monkeypatch.setattr(clipboard.wa, "OpenClipboard", busy_then_free)
    assert clipboard._open_clipboard(budget=1.0) is True and calls["n"] == 5


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-буфер")
def test_clipboard_held_too_long_gives_up(monkeypatch):
    monkeypatch.setattr(clipboard.wa, "OpenClipboard", lambda _: False)
    assert clipboard._open_clipboard(budget=0.05) is False
    assert clipboard._win_read() == ("", False)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-буфер")
def test_watcher_retries_until_text_ready(monkeypatch):
    seq = iter([("", False), ("", False), ("готово", False)])
    monkeypatch.setattr(clipboard, "_win_read", lambda check_private=True: next(seq))
    monkeypatch.setattr(clipboard.ClipboardWatcher, "_text_available", staticmethod(lambda: True))
    monkeypatch.setattr(clipboard.time, "sleep", lambda s: None)
    w, got = _watcher()
    w._read_and_emit()
    assert got == ["готово"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-буфер")
def test_private_content_skipped(monkeypatch):
    monkeypatch.setattr(clipboard, "_win_read", lambda check_private=True: ("пароль з KeePass", True))
    w, got = _watcher()
    w._read_and_emit()
    w._read_and_emit()
    assert got == []


# ── «Про програму» в треї ──
def test_about_menu_items(monkeypatch):
    from mariclip import __version__, i18n, tray
    opened = []
    monkeypatch.setattr(tray, "open_path", lambda p: opened.append(str(p)))
    monkeypatch.setattr(tray.webbrowser, "open", lambda u: opened.append(u))
    items = tray.about_items()
    assert items[0] == (f"MariClip {__version__}", None)          # версія — неактивний рядок
    for _text, act in items[1:]:
        act()
    assert opened[0] == str(paths.app_dir()) and opened[-1] == tray.GITHUB_URL
    assert len(tray._about_menu().items) == 4
    i18n.set_language("en")
    try:
        assert tray.about_items()[1][0] == "Open data folder"
    finally:
        i18n.set_language("uk")
