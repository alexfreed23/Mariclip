# -*- mode: python ; coding: utf-8 -*-
# Збірка в теку (швидкий старт для автозапуску): py -3.13 packaging\build.py
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
a = Analysis(
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[(os.path.join(ROOT, "resources", "icon.png"), "resources"),
           (os.path.join(ROOT, "resources", "icon.ico"), "resources")],
    hiddenimports=["pystray._win32", "PIL._tkinter_finder"],
    excludes=["matplotlib", "numpy", "pandas", "scipy", "PyQt5", "PyQt6", "PySide2", "PySide6",
              "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="MariClip",
    icon=os.path.join(ROOT, "resources", "icon.ico"),
    version=os.path.join(SPECPATH, "version_info.txt"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MariClip", upx=False)
