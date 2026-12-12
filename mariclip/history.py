"""
In-memory clipboard history with lazy JSON persistence.

Design notes
------------
* Items live in a ``deque``, newest first. The size limit applies only to
  unpinned items: pinned ones are never evicted by the limit and survive
  «Очистити історію»; the UI shows them on top.
* Deduplication: a parallel dict ``hash → item`` detects repeats in O(1).
* Persistence is debounced: changes mark the file dirty, a background
  timer flushes at most once every few seconds; shutdown flushes at once.
* On Windows the file can be encrypted with the user's DPAPI key: another
  Windows account or a copied file cannot read the history.
* Only text items are stored.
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

MAX_TEXT = 128 * 1024
_ENC_MAGIC = b"MARICLIP-DPAPI1\n"


# --------------------------------------------------------------------------- #
# Data class
# --------------------------------------------------------------------------- #
@dataclass
class Item:
    text: str
    ts: float
    digest: str
    pinned: bool = False
    app: str = ""          # програма-джерело, напр. «chrome.exe»

    @staticmethod
    def make(text: str, app: str = "") -> "Item":
        return Item(
            text=text,
            ts=time.time(),
            digest=hashlib.md5(text.encode("utf-8", "replace")).hexdigest(),
            app=app or "",
        )

    @staticmethod
    def from_dict(entry: dict) -> "Item":
        text = str(entry["text"])
        return Item(text=text, ts=float(entry["ts"]),
                    digest=str(entry.get("digest") or Item.make(text).digest),
                    pinned=bool(entry.get("pinned", False)), app=str(entry.get("app") or ""))


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #
class History:
    """Thread-safe bounded clipboard history, persisted to JSON lazily."""

    _FLUSH_DELAY = 2.0  # seconds after last change before writing
    MAX_PINNED = 200

    def __init__(self, max_items: int = 50, persist: bool = True, encrypt: bool = False) -> None:
        self._lock = threading.RLock()
        self.persist = persist
        self.encrypt = encrypt
        self._max = max(5, min(max_items, 500))
        self._items: deque[Item] = deque()
        self._by_digest: dict[str, Item] = {}
        self._path = history_path()
        self._dirty = False
        self._flush_timer: Optional[threading.Timer] = None
        self.load_error = ""
        self._load()

    # --------------------------------------------------------- public API
    def add(self, text: str, app: str = "") -> Optional[Item]:
        """
        Insert text at the top of the history. If an identical entry
        already exists, move it to the top instead. Returns the item
        actually stored (or None if the text was filtered out).
        """
        if not text or not text.strip():
            return None
        # Avoid pathologically large single entries — anything over 128 KB
        # is almost certainly a file dump someone didn't mean to log.
        if len(text) > MAX_TEXT:
            return None

        item = Item.make(text, app)
        with self._lock:
            existing = self._by_digest.get(item.digest)
            if existing is not None:
                # Dedup: pull existing to the front, refresh timestamp.
                self._move_to_front(existing)
                if app:
                    existing.app = app
                self._schedule_flush()
                return existing
            self._items.appendleft(item)
            self._by_digest[item.digest] = item
            self._trim()
            self._schedule_flush()
            return item

    def snapshot(self) -> list[Item]:
        """Copy of the items: pinned first, then the rest; each group most recent first."""
        with self._lock:
            items = list(self._items)
        return [it for it in items if it.pinned] + [it for it in items if not it.pinned]

    def get(self, digest: str) -> Optional[Item]:
        with self._lock:
            return self._by_digest.get(digest)

    def touch(self, digest: str) -> None:
        """Bump an existing item to the top (used after paste)."""
        with self._lock:
            it = self._by_digest.get(digest)
            if it is None:
                return
            self._move_to_front(it)
            self._schedule_flush()

    def set_pinned(self, digest: str, pinned: bool) -> bool:
        """Закріпити / відкріпити. False — не вдалося (немає запису або забагато закріплених)."""
        with self._lock:
            it = self._by_digest.get(digest)
            if it is None:
                return False
            if pinned and not it.pinned and self.pinned_count() >= self.MAX_PINNED:
                return False
            it.pinned = pinned
            self._trim()
            self._schedule_flush()
            return True

    def pinned_count(self) -> int:
        with self._lock:
            return sum(1 for it in self._items if it.pinned)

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

    def clear(self, keep_pinned: bool = True) -> None:
        """Видалити всі записи; закріплені лишаються, якщо keep_pinned."""
        with self._lock:
            keep = [it for it in self._items if it.pinned] if keep_pinned else []
            self._items = deque(keep)
            self._by_digest = {it.digest: it for it in keep}
            self._schedule_flush()

    def remove_older_than(self, days: float, now: Optional[float] = None) -> int:
        """Автоочищення: видалити незакріплені записи, старші за `days` днів. Повертає кількість."""
        if days <= 0:
            return 0
        limit = (now if now is not None else time.time()) - days * 86400
        with self._lock:
            old = [it for it in self._items if not it.pinned and it.ts < limit]
            for it in old:
                self._items.remove(it)
                self._by_digest.pop(it.digest, None)
            if old:
                self._schedule_flush()
            return len(old)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    @property
    def max_items(self) -> int:
        return self._max

    def set_max(self, max_items: int) -> None:
        """Змінити розмір історії на льоту (зайві найстаріші незакріплені записи відкидаються)."""
        with self._lock:
            self._max = max(5, min(max_items, 500))
            self._trim()
            self._schedule_flush()

    def set_persist(self, persist: bool) -> None:
        """Вимкнули збереження — файл на диску очищується (приватність)."""
        self.persist = persist
        with self._lock:
            self._dirty = True
        self.flush()

    def set_encrypt(self, encrypt: bool) -> None:
        """Увімкнути / вимкнути шифрування — файл одразу переписується."""
        self.encrypt = encrypt
        with self._lock:
            self._dirty = True
        self.flush()

    def import_items(self, items, pinned: bool = False) -> int:
        """Додати записи в кінець історії, без дублікатів. Приймає (текст, час) або словники
        з експорту. Повертає кількість доданих."""
        added = 0
        with self._lock:
            for raw in items:
                try:
                    it = Item.from_dict(raw) if isinstance(raw, dict) else Item.make(str(raw[0]))
                    if not isinstance(raw, dict):
                        it.ts = float(raw[1])
                        it.pinned = pinned
                except (KeyError, TypeError, ValueError, IndexError):
                    continue
                if not it.text or not it.text.strip() or len(it.text) > MAX_TEXT:
                    continue
                if it.digest in self._by_digest:
                    continue
                if not it.pinned and self._unpinned_count() >= self._max:
                    continue
                if it.pinned and self.pinned_count() >= self.MAX_PINNED:
                    continue
                self._items.append(it)
                self._by_digest[it.digest] = it
                added += 1
            if added:
                self._schedule_flush()
        return added

    def export_data(self) -> dict:
        """Уся історія (із закріпленими) для файлу експорту."""
        from . import __version__
        return {"app": "MariClip", "version": __version__, "exported": time.time(),
                "items": [asdict(it) for it in self.snapshot()]}

    def export_file(self, path) -> int:
        data = self.export_data()
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        return len(data["items"])

    def import_file(self, path) -> int:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        items = data.get("items") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError("no items")
        return self.import_items([d for d in items if isinstance(d, dict)])

    # --------------------------------------------------------- internals
    def _move_to_front(self, it: Item) -> None:
        try:
            self._items.remove(it)
        except ValueError:
            pass
        it.ts = time.time()
        self._items.appendleft(it)

    def _unpinned_count(self) -> int:
        return sum(1 for it in self._items if not it.pinned)

    def _trim(self) -> None:
        """Ліміт — лише для незакріплених: викинути найстаріші зайві."""
        extra = self._unpinned_count() - self._max
        if extra <= 0:
            return
        for it in reversed(list(self._items)):
            if extra <= 0:
                break
            if not it.pinned:
                self._items.remove(it)
                self._by_digest.pop(it.digest, None)
                extra -= 1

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
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if self.encrypt and payload:
            try:
                from .sysinfo import protect
                raw = _ENC_MAGIC + protect(raw)
            except Exception as exc:
                # без шифрування не пишемо: краще втратити зміни, ніж відкрито покласти текст
                log.warning("history encryption failed, not saved: %s", exc)
                return
        tmp = self._path.with_suffix(".tmp")
        try:
            tmp.write_bytes(raw)
            tmp.replace(self._path)
        except Exception as exc:
            log.warning("history flush failed: %s", exc)

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = self._path.read_bytes()
            if raw.startswith(_ENC_MAGIC):
                from .sysinfo import unprotect
                raw = unprotect(raw[len(_ENC_MAGIC):])
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            # файл іншого користувача Windows або пошкоджений — не перезаписуємо, а відкладаємо
            log.warning("history load failed: %s; starting empty", exc)
            self.load_error = str(exc)
            try:
                self._path.replace(self._path.with_name(f"history.unreadable-{int(time.time())}.json"))
            except OSError:
                pass
            return
        if not isinstance(data, list):
            return
        with self._lock:
            for entry in data:
                try:
                    it = Item.from_dict(entry)
                except (KeyError, TypeError, ValueError):
                    continue
                if it.digest in self._by_digest:
                    continue
                self._items.append(it)
                self._by_digest[it.digest] = it
            self._trim()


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
