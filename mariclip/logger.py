"""Minimal rotating logger. One file, 512 KB cap, no console in windowed mode."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from .paths import log_path

_READY = False


def setup() -> logging.Logger:
    """Idempotent setup; returns the root MariClip logger."""
    global _READY
    log = logging.getLogger("mariclip")
    if _READY:
        return log

    log.setLevel(logging.INFO)
    log.propagate = False

    fmt = logging.Formatter(
        "%(asctime)s %(levelname).1s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    fh = RotatingFileHandler(log_path(), maxBytes=512_000, backupCount=1, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)

    # Console only if stderr exists (not in PyInstaller --noconsole).
    if sys.stderr is not None:
        try:
            sh = logging.StreamHandler()
            sh.setFormatter(fmt)
            log.addHandler(sh)
        except Exception:
            pass

    _READY = True
    return log


def get(name: str = "") -> logging.Logger:
    base = "mariclip"
    return logging.getLogger(f"{base}.{name}") if name else logging.getLogger(base)
