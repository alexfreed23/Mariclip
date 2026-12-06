"""JSON-backed configuration. Thread-safe, atomic writes."""
from __future__ import annotations

import copy
import json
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
}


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
            self._data = merged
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
