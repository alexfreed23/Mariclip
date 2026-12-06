# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec. Build: pyinstaller mariclip.spec --noconfirm --clean"""
from pathlib import Path

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "resources" / "icon.png"), "resources"),
    (str(ROOT / "resources" / "icon.ico"), "resources"),
]

hiddenimports = [
    "pystray._win32",
    "PIL._tkinter_finder",
]

excludes = [
    "matplotlib", "numpy", "pandas", "scipy",
    "PyQt5", "PyQt6", "PySide2", "PySide6",
    "IPython", "jupyter", "notebook", "pytest", "unittest",
    "test", "tests",
]

a = Analysis(
    [str(ROOT / "run.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MariClip",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,                  # tray-only app, no console flash
    icon=str(ROOT / "resources" / "icon.ico"),
)
