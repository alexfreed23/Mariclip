"""
In-memory clipboard history with lazy JSON persistence.

Design notes
------------
* Items live in a bounded ``deque`` — O(1) prepend, O(1) pop from the far
  end when the cap is hit. No SQLite, no WAL, no disk I/O on the hot path.
* Deduplication: a parallel dict ``hash → index`` lets us detect repeats
  in O(1) and reorder on repeat without a linear scan.
* Persistence is debounced: changes mark the file dirty, a background
  timer flushes at most once every few seconds. A dirty state flushes
  immediately on app shutdown.
* Only text items are stored. Images / binary clipboard formats are
  intentionally skipped — this is "fast clipboard manager", not
  "clipboard archive".
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import deque
from dataclasses import dataclass, asdict
from typing import Optional

from .logger import get
from .paths import history_path

log = get("hist")


# --------------------------------------------------------------------------- #
# Data class
# --------------------------------------------------------------------------- #
@dataclass
class Item:
    text: str
    ts: float
    digest: str

    @staticmethod
    def make(text: str) -> "Item":
        return Item(
            text=text,
            ts=time.time(),
            digest=hashlib.md5(text.encode("utf-8", "replace")).hexdigest(),
        )


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #
class History:
    """Thread-safe bounded clipboard history, persisted to JSON lazily."""

    _FLUSH_DELAY = 2.0  # seconds after last change before writing

    def __init__(self, max_items: int = 50, persist: bool = True) -> None:
        self._lock = threading.RLock()
        self.persist = persist
        self._max = max(5, min(max_items, 500))
        self._items: deque[Item] = deque(maxlen=self._max)
        self._by_digest: dict[str, Item] = {}
        self._path = history_path()
        self._dirty = False
        self._flush_timer: Optional[threading.Timer] = None
        self._load()

    # --------------------------------------------------------- public API
    def add(self, text: str) -> Optional[Item]:
        """
        Insert text at the top of the history. If an identical entry
        already exists, move it to the top instead. Returns the item
        actually stored (or None if the text was filtered out).
        """
        if not text or not text.strip():
            return None
        # Avoid pathologically large single entries — anything over 128 KB
        # is almost certainly a file dump someone didn't mean to log.
        if len(text) > 128 * 1024:
            return None

        item = Item.make(text)
        with self._lock:
            existing = self._by_digest.get(item.digest)
            if existing is not None:
                # Dedup: pull existing to the front, refresh timestamp.
                try:
                    self._items.remove(existing)
                except ValueError:
                    pass
                existing.ts = item.ts
                self._items.appendleft(existing)
                self._schedule_flush()
                return existing

            # Fresh item. deque with maxlen auto-drops from the right.
            dropped = None
            if len(self._items) >= self._max:
                dropped = self._items[-1]
            self._items.appendleft(item)
            self._by_digest[item.digest] = item
            if dropped is not None and dropped.digest != item.digest:
                self._by_digest.pop(dropped.digest, None)
            self._schedule_flush()
            return item

    def snapshot(self) -> list[Item]:
        """Return a defensive copy of the items, most recent first."""
        with self._lock:
            return list(self._items)

    def touch(self, digest: str) -> None:
        """Bump an existing item to the top (used after paste)."""
        with self._lock:
            it = self._by_digest.get(digest)
            if it is None:
                return
            try:
                self._items.remove(it)
            except ValueError:
                return
            it.ts = time.time()
            self._items.appendleft(it)
            self._schedule_flush()

    def remove(self, digest: str) -> None:
        with self._lock:
            it = self._by_digest.pop(digest, None)
            if it is None:
                return
            try:
                self._items.remove(it)
            except ValueError:
                pass
            self._schedule_flush()

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._by_digest.clear()
            self._schedule_flush()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    @property
    def max_items(self) -> int:
        return self._max

    def set_max(self, max_items: int) -> None:
        """Змінити розмір історії на льоту (зайві найстаріші записи відкидаються)."""
        with self._lock:
            self._max = max(5, min(max_items, 500))
            items = list(self._items)[: self._max]
            self._items = deque(items, maxlen=self._max)
            self._by_digest = {it.digest: it for it in items}
            self._schedule_flush()

    def set_persist(self, persist: bool) -> None:
        """Вимкнули збереження — файл на диску очищується (приватність)."""
        self.persist = persist
        with self._lock:
            self._dirty = True
        self.flush()

    def import_items(self, items: list[tuple[str, float]]) -> int:
        """Додати записи (текст, час) у кінець історії, без дублікатів. Повертає кількість доданих."""
        added = 0
        with self._lock:
            for text, ts in items:
                if len(self._items) >= self._max:
                    break
                if not text or not text.strip() or len(text) > 128 * 1024:
                    continue
                it = Item.make(text)
                if it.digest in self._by_digest:
                    continue
                it.ts = ts
                self._items.append(it)
                self._by_digest[it.digest] = it
                added += 1
            if added:
                self._schedule_flush()
        return added

    # --------------------------------------------------------- persistence
    def _schedule_flush(self) -> None:
        self._dirty = True
        if self._flush_timer is not None:
            self._flush_timer.cancel()
        t = threading.Timer(self._FLUSH_DELAY, self.flush)
        t.daemon = True
        self._flush_timer = t
        t.start()

    def flush(self) -> None:
        """Write the history to disk if it's dirty. Called on timer and shutdown."""
        with self._lock:
            if not self._dirty:
                return
            payload = [asdict(it) for it in self._items] if self.persist else []
            self._dirty = False
        tmp = self._path.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            tmp.replace(self._path)
        except Exception as exc:
            log.warning("history flush failed: %s", exc)

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            with self._path.open("r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except Exception as exc:
            log.warning("history load failed: %s; starting empty", exc)
            return
        if not isinstance(raw, list):
            return
        with self._lock:
            for entry in raw[: self._max]:
                try:
                    it = Item(text=entry["text"], ts=float(entry["ts"]),
                              digest=entry["digest"])
                    self._items.append(it)
                    self._by_digest[it.digest] = it
                except (KeyError, TypeError, ValueError):
                    continue


def read_legacy_db(db_path, limit: int) -> list[tuple[str, float]]:
    """
    Текстові записи зі старої версії MariClip (SQLite history.db): спершу закріплені,
    далі найновіші. Базу відкриваємо лише для читання — вона лишається недоторканою.
    """
    import sqlite3
    uri = "file:" + str(db_path).replace("\\", "/") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        rows = con.execute(
            "SELECT content, updated_at FROM items WHERE kind='text' AND content IS NOT NULL "
            "ORDER BY pinned DESC, updated_at DESC LIMIT ?", (int(limit),)).fetchall()
    finally:
        con.close()
    return [(str(t), float(ts)) for t, ts in rows]
