"""Перевірка нової версії: раз на тиждень — останній реліз на GitHub. Без збору даних:
один анонімний GET до api.github.com, нічого не надсилається."""
from __future__ import annotations

import json
import time
import urllib.request
from typing import Optional

from . import __version__
from .logger import get
from .textutil import is_newer

log = get("upd")

API_URL = "https://api.github.com/repos/alexfreed23/Mariclip/releases/latest"
RELEASES_URL = "https://github.com/alexfreed23/Mariclip/releases/latest"
WEEK = 7 * 86400


def due(last_check: float, now: Optional[float] = None) -> bool:
    return (now if now is not None else time.time()) - float(last_check or 0) >= WEEK


def latest_version(timeout: float = 8.0) -> Optional[str]:
    req = urllib.request.Request(API_URL, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": f"MariClip/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — фіксована https-адреса
            data = json.loads(r.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").strip()
        return tag.lstrip("vV") or None
    except Exception as exc:
        log.info("update check failed: %s", exc)
        return None


def should_notify(remote: Optional[str], current: str, already_notified: str) -> bool:
    """Показати повідомлення лише про новішу версію і лише раз для кожної версії."""
    return bool(remote) and is_newer(remote, current) and remote != already_notified
