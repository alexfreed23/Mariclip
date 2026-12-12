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
* Text (optionally with HTML / RTF formatting), pictures (PNG files in
  ``images/``, encrypted the same way as the history) and file lists copied
  in Explorer.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from collections import deque
from dataclasses import dataclass, asdict
from typing import Optional

from .logger import get
from .paths import app_dir, history_path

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
    kind: str = "text"     # text | image | files
    html: str = ""         # форматування (CF_HTML), якщо було
    rtf: str = ""
    image: str = ""        # файл картинки в images/
    w: int = 0
    h: int = 0
    files: list = None     # шляхи для kind == "files"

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
        kind = str(entry.get("kind") or "text")
        if kind not in ("text", "image", "files"):
            raise ValueError(kind)
        files = entry.get("files") or None
        return Item(text=text, ts=float(entry["ts"]),
                    digest=str(entry.get("digest") or Item.make(text).digest),
                    pinned=bool(entry.get("pinned", False)), app=str(entry.get("app") or ""),
                    kind=kind, html=str(entry.get("html") or ""), rtf=str(entry.get("rtf") or ""),
                    image=str(entry.get("image") or ""), w=int(entry.get("w") or 0), h=int(entry.get("h") or 0),
                    files=[str(f) for f in files] if isinstance(files, list) else None)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("html", "rtf", "image", "files"):     # не роздувати JSON порожніми полями
            if not d.get(k):
                d.pop(k, None)
        for k in ("w", "h"):
            if not d.get(k):
                d.pop(k, None)
        if d.get("kind") == "text":
            d.pop("kind")
        return d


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
        self._img_dir = app_dir() / "images"
        self._mem_images: dict[str, bytes] = {}   # картинки, коли історія не зберігається на диск
        self._load()

    # --------------------------------------------------------- public API
    def add(self, text: str, app: str = "", html: str = "", rtf: str = "") -> Optional[Item]:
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
                if existing.kind == "text":
                    existing.html, existing.rtf = html or "", rtf or ""
                self._schedule_flush()
                return existing
            item.html, item.rtf = html or "", rtf or ""
            self._items.appendleft(item)
            self._by_digest[item.digest] = item
            self._trim()
            self._schedule_flush()
            return item

    def add_image(self, png: bytes, w: int, h: int, key: str, app: str = "") -> Optional[Item]:
        """Картинка: PNG у images/, у списку — «Картинка 1920×1080». key — відбиток вмісту."""
        if not png:
            return None
        digest = hashlib.md5(("img:" + key).encode()).hexdigest()
        with self._lock:
            existing = self._by_digest.get(digest)
            if existing is not None and self._has_image(existing):
                self._move_to_front(existing)
                self._schedule_flush()
                return existing
            if existing is not None:
                self._items.remove(existing)
            name = self._write_image(digest, png)
            if not name:
                return None
            it = Item(text=f"Картинка {w}×{h}", ts=time.time(), digest=digest, app=app or "",
                      kind="image", image=name, w=w, h=h)
            self._items.appendleft(it)
            self._by_digest[digest] = it
            self._trim()
            self._schedule_flush()
            return it

    def add_files(self, paths: list[str], app: str = "") -> Optional[Item]:
        paths = [str(p) for p in paths if str(p).strip()]
        if not paths:
            return None
        text = "\n".join(paths)
        digest = hashlib.md5(("files:" + text).encode("utf-8", "replace")).hexdigest()
        with self._lock:
            existing = self._by_digest.get(digest)
            if existing is not None:
                self._move_to_front(existing)
                self._schedule_flush()
                return existing
            it = Item(text=text, ts=time.time(), digest=digest, app=app or "", kind="files", files=paths)
            self._items.appendleft(it)
            self._by_digest[digest] = it
            self._trim()
            self._schedule_flush()
            return it

    def image_bytes(self, it: Item) -> Optional[bytes]:
        """PNG картинки запису (розшифрований) або None, якщо файл зник."""
        if it.kind == "image" and it.image.startswith("mem:"):
            return self._mem_images.get(it.image[4:])
        p = self._image_path(it)
        if p is None:
            return None
        try:
            raw = p.read_bytes()
            if p.suffix == ".dpapi":
                from .sysinfo import unprotect
                raw = unprotect(raw)
            return raw
        except Exception as exc:
            log.warning("image read failed: %s", exc)
            return None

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
            self._delete_image(it)
            self._schedule_flush()

    def clear(self, keep_pinned: bool = True) -> None:
        """Видалити всі записи; закріплені лишаються, якщо keep_pinned."""
        with self._lock:
            keep = [it for it in self._items if it.pinned] if keep_pinned else []
            for it in self._items:
                if it not in keep:
                    self._delete_image(it)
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
                self._delete_image(it)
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
        """Вимкнули збереження — файл на диску очищується, картинки переходять у пам'ять (приватність)."""
        with self._lock:
            images = [(it, self.image_bytes(it)) for it in self._items if it.kind == "image"]
            for it, _png in images:
                self._delete_image(it)
            self.persist = persist
            for it, png in images:
                it.image = self._write_image(it.digest, png) if png else ""
            self._dirty = True
        self.flush()

    def set_encrypt(self, encrypt: bool) -> None:
        """Увімкнути / вимкнути шифрування — історія й картинки одразу переписуються."""
        with self._lock:
            for it in self._items:
                if it.kind != "image":
                    continue
                png = self.image_bytes(it)
                old = self._image_path(it)
                if png is None:
                    continue
                self.encrypt = encrypt
                name = self._write_image(it.digest, png)
                if name and old is not None and old.name != name:
                    try:
                        old.unlink()
                    except OSError:
                        pass
                if name:
                    it.image = name
            self.encrypt = encrypt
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
                    if it.kind == "image":
                        png = base64.b64decode(raw.get("png_b64") or "", validate=True)
                        if not png or it.digest in self._by_digest:
                            continue
                        it.image = self._write_image(it.digest, png)
                        if not it.image:
                            continue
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
                "items": [self._export_item(it) for it in self.snapshot()]}

    def _export_item(self, it: Item) -> dict:
        d = it.to_dict()
        if it.kind == "image":
            png = self.image_bytes(it)
            d.pop("image", None)
            d["png_b64"] = base64.b64encode(png).decode("ascii") if png else ""
        return d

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
        return self.import_items([d for d in items if isinstance(d, dict)
                                  and (d.get("kind") != "image" or d.get("png_b64"))])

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
                self._delete_image(it)
                extra -= 1

    # --------------------------------------------------------- images
    def _has_image(self, it: Item) -> bool:
        if it.image.startswith("mem:"):
            return it.image[4:] in self._mem_images
        return self._image_path(it) is not None

    def _image_path(self, it: Item):
        if it.kind != "image" or not it.image or it.image.startswith("mem:") or "/" in it.image or "\\" in it.image:
            return None
        p = self._img_dir / it.image
        return p if p.exists() else None

    def _write_image(self, digest: str, png: bytes) -> str:
        if not self.persist:
            self._mem_images[digest] = png
            return "mem:" + digest
        try:
            self._img_dir.mkdir(parents=True, exist_ok=True)
            data, ext = png, ".png"
            if self.encrypt:
                from .sysinfo import protect
                data, ext = protect(png), ".dpapi"
            p = self._img_dir / (digest + ext)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(p)
            return p.name
        except Exception as exc:
            log.warning("image save failed: %s", exc)
            return ""

    def _delete_image(self, it: Item) -> None:
        if it.image.startswith("mem:"):
            self._mem_images.pop(it.image[4:], None)
            return
        p = self._image_path(it)
        if p is not None:
            try:
                p.unlink()
            except OSError:
                pass

    def _cleanup_orphan_images(self) -> None:
        if not self._img_dir.is_dir():
            return
        used = {it.image for it in self._items if it.kind == "image"}
        for f in self._img_dir.iterdir():
            if f.is_file() and f.name not in used:
                try:
                    f.unlink()
                except OSError:
                    pass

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
            payload = [it.to_dict() for it in self._items] if self.persist else []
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
                if it.kind == "image" and not self._has_image(it):
                    continue                       # картинку видалили з диска — запис без неї не потрібен
                self._items.append(it)
                self._by_digest[it.digest] = it
            self._trim()
            if self.persist:
                self._cleanup_orphan_images()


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
