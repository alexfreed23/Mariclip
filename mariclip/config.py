"""JSON-backed configuration. Thread-safe, atomic writes."""
from __future__ import annotations

import copy
import json
import re
import threading
from typing import Any

from .logger import get
from .paths import config_path

log = get("cfg")

DEFAULTS: dict[str, Any] = {
    "hotkey": "ctrl+alt+v",   # the one hotkey that matters
    "max_history": 50,        # keep the ring small — fast scan, small JSON
    "paste_on_select": True,  # auto-send Ctrl+V after copy
    "window_width": 480,
    "window_height": 420,
    "theme": "light",         # "light" or "dark"
    "language": "uk",         # "uk" or "en"
    "autostart": False,       # запуск разом з Windows
    "skip_private": True,     # поважати позначки менеджерів паролів
    "persist_history": True,  # зберігати історію між запусками
    "paused": False,          # тимчасово не записувати
    # шаблони (regex) тексту, який не записується: рядки з паролем, номери карток
    "ignored_patterns": [
        r"^\s*(password|пароль)\s*[:=]",
        r"^\s*\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\s*$",
    ],
    "migrated_from_db": False,
    "legacy_db_asked": False,      # чи вже питали про видалення старої history.db
    "window_pos": "caret",         # де з'являється вікно: "caret" (біля тексту), "mouse", "center"
    "encrypt_history": True,       # шифрувати history.json ключем користувача Windows (DPAPI)
    "autoclean_days": 0,           # видаляти незакріплені записи, старші за N днів (0 — ні)
    "check_updates": True,         # раз на тиждень дивитися новий реліз на GitHub
    "last_update_check": 0,
    "notified_version": "",
    # програми, з яких нічого не записується (ім'я exe, без різниці великих і малих літер)
    "excluded_apps": ["keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe"],
    "save_images": True,           # картинки (знімки екрана, скопійовані зображення)
    "image_max_mb": 10,            # більші картинки не зберігаються
    "save_formatting": True,       # HTML / RTF поруч із текстом — вставлення з форматуванням
}


def compile_patterns(patterns) -> list:
    """Шаблони приватності (regex) -> скомпільовані; неправильний шаблон пропускається з попередженням."""
    out = []
    for p in patterns or []:
        try:
            out.append(re.compile(p, re.IGNORECASE | re.MULTILINE))
        except (re.error, TypeError) as exc:
            log.warning("bad ignore pattern %r: %s", p, exc)
    return out


def is_excluded_app(app: str, excluded) -> bool:
    """Чи програма-джерело в списку виключень (порівняння імені exe без урахування регістру)."""
    a = (app or "").strip().lower()
    if not a:
        return False
    names = {str(x).strip().lower() for x in excluded or [] if str(x).strip()}
    return a in names or (a.endswith(".exe") and a[:-4] in names)


def is_ignored(text: str, compiled) -> bool:
    """Чи текст збігається з якимось шаблоном приватності (тоді в історію не записується)."""
    return any(p.search(text) for p in compiled)


class Config:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._path = config_path()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self._load()

    # ---- IO ----
    def _load(self) -> None:
        if not self._path.exists():
            self._save()
            return
        try:
            with self._path.open("r", encoding="utf-8") as fh:
                user = json.load(fh)
            merged = copy.deepcopy(DEFAULTS)
            if isinstance(user, dict):
                merged.update({k: v for k, v in user.items() if k in DEFAULTS})
                # налаштування попередньої версії MariClip (з базою history.db)
                if "max_history" not in user and isinstance(user.get("max_history_size"), int):
                    merged["max_history"] = max(5, min(500, user["max_history_size"]))
                hk = (user.get("hotkeys") or {}).get("open_history") if isinstance(user.get("hotkeys"), dict) else None
                if "hotkey" not in user and isinstance(hk, str):
                    merged["hotkey"] = hk.replace("<", "").replace(">", "").lower()
            self._data = merged
            if isinstance(user, dict) and set(user) - set(DEFAULTS):
                # файл від старої версії: зберегти копію, перш ніж нові налаштування його перезапишуть
                backup = self._path.with_name("config_old_version_backup.json")
                if not backup.exists():
                    try:
                        backup.write_bytes(self._path.read_bytes())
                        log.info("old config backed up to %s", backup)
                    except Exception as exc:
                        log.warning("config backup failed: %s", exc)
        except Exception as exc:
            log.warning("config load failed: %s; using defaults", exc)
            self._data = copy.deepcopy(DEFAULTS)
            self._save()

    def _save(self) -> None:
        tmp = self._path.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2, ensure_ascii=False)
            tmp.replace(self._path)
        except Exception as exc:
            log.warning("config save failed: %s", exc)

    # ---- accessors ----
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._save()

    def update(self, **kw: Any) -> None:
        with self._lock:
            self._data.update(kw)
            self._save()
