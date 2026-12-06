"""Cross-platform application-data paths and small helpers."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME


def app_dir() -> Path:
    """Per-user data directory (created on first access)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        p = Path(base) / APP_NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        p = (Path(xdg) if xdg else Path.home() / ".config") / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def resources_dir() -> Path:
    """Where bundled resources live (works in dev and in PyInstaller onefile)."""
    # PyInstaller sets _MEIPASS to the temp extraction dir.
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "resources"
    return Path(__file__).resolve().parent.parent / "resources"


def config_path() -> Path:
    return app_dir() / "config.json"


def history_path() -> Path:
    return app_dir() / "history.json"


def log_path() -> Path:
    return app_dir() / "mariclip.log"
