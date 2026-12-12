"""Тести працюють лише з тимчасовою папкою даних: APPDATA підміняється до імпорту mariclip,
тож справжні %APPDATA%\\MariClip\\history.json і config.json не зачіпаються."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="mariclip_test_")
os.environ["APPDATA"] = _TMP
os.environ["XDG_CONFIG_HOME"] = _TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def pytest_unconfigure(config):
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_data():
    from mariclip import paths
    assert str(paths.app_dir()).startswith(_TMP), "тести мають працювати в тимчасовій папці"
    for f in paths.app_dir().iterdir():
        if f.suffix in (".json", ".tmp"):
            f.unlink()
    yield
