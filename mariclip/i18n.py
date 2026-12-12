"""Тексти інтерфейсу українською та англійською."""
from __future__ import annotations

_lang = "uk"

TEXTS = {
    "uk": {
        "tray_open": "Відкрити історію",
        "tray_settings": "Налаштування",
        "tray_pause": "Пауза (не записувати)",
        "tray_clear": "Очистити історію",
        "tray_quit": "Вийти",
        "tray_about": "Про програму",
        "about_version": "MariClip {v}",
        "about_data": "Відкрити папку з даними",
        "about_log": "Відкрити журнал",
        "about_github": "Сторінка на GitHub",
        "tray_tip": "MariClip — історія буфера обміну",
        "tray_tip_paused": "MariClip — на паузі",
        "clear_title": "Очистити історію",
        "clear_q": "Видалити всю історію буфера обміну?",
        "hist_title": "MariClip — історія буфера обміну",
        "hint": "↑/↓ вибір · Enter / подвійний клік — вставити · Del — видалити · Esc — сховати",
        "items": "записів: {n}",
        "just_now": "щойно",
        "min_ago": "{n} хв тому",
        "h_ago": "{n} год тому",
        "set_title": "MariClip — налаштування",
        "set_hotkey": "Глобальна гаряча клавіша",
        "set_hotkey_ex": "Наприклад: ctrl+alt+v, ctrl+shift+space, f9",
        "set_max": "Скільки записів зберігати (5–500)",
        "set_theme": "Тема",
        "light": "Світла",
        "dark": "Темна",
        "set_lang": "Мова",
        "set_paste": "Одразу вставляти вибране (Ctrl+V)",
        "set_autostart": "Запускати разом з Windows",
        "set_private": "Не записувати паролі з менеджерів паролів",
        "set_patterns": "Не записувати текст, що збігається з шаблонами (по одному на рядок, regex)",
        "set_persist": "Зберігати історію на диску між запусками",
        "save": "Зберегти",
        "cancel": "Скасувати",
        "bad_hotkey": "Не вдалося зареєструвати гарячу клавішу «{hk}».\n"
                      "Можливо, її вже використовує інша програма. Оберіть іншу в налаштуваннях.",
        "bad_pattern": "Помилковий шаблон:\n{p}\n\n{err}",
        "already_running": "MariClip вже працює — дивіться іконку в треї.",
        "imported": "Перенесено записів зі старої версії: {n}",
    },
    "en": {
        "tray_open": "Open history",
        "tray_settings": "Settings",
        "tray_pause": "Pause (don't record)",
        "tray_clear": "Clear history",
        "tray_quit": "Quit",
        "tray_about": "About",
        "about_version": "MariClip {v}",
        "about_data": "Open data folder",
        "about_log": "Open log file",
        "about_github": "GitHub page",
        "tray_tip": "MariClip — clipboard history",
        "tray_tip_paused": "MariClip — paused",
        "clear_title": "Clear history",
        "clear_q": "Delete all clipboard history?",
        "hist_title": "MariClip — Clipboard History",
        "hint": "↑/↓ navigate · Enter / dblclick paste · Del remove · Esc hide",
        "items": "{n} items",
        "just_now": "just now",
        "min_ago": "{n}m ago",
        "h_ago": "{n}h ago",
        "set_title": "MariClip — Settings",
        "set_hotkey": "Global hotkey",
        "set_hotkey_ex": "Example: ctrl+alt+v, ctrl+shift+space, f9",
        "set_max": "Max history items (5–500)",
        "set_theme": "Theme",
        "light": "Light",
        "dark": "Dark",
        "set_lang": "Language",
        "set_paste": "Auto-paste after selection (send Ctrl+V)",
        "set_autostart": "Start with Windows",
        "set_private": "Skip passwords from password managers",
        "set_patterns": "Skip text matching these patterns (one regex per line)",
        "set_persist": "Keep history on disk between runs",
        "save": "Save",
        "cancel": "Cancel",
        "bad_hotkey": "Could not register hotkey “{hk}”.\nAnother program may be using it. Pick another in Settings.",
        "bad_pattern": "Invalid pattern:\n{p}\n\n{err}",
        "already_running": "MariClip is already running — see the tray icon.",
        "imported": "Imported from the old version: {n} items",
    },
}


def set_language(lang: str) -> None:
    global _lang
    _lang = lang if lang in TEXTS else "uk"


def tr(key: str, **kw) -> str:
    s = TEXTS.get(_lang, TEXTS["uk"]).get(key) or TEXTS["en"].get(key, key)
    return s.format(**kw) if kw else s
