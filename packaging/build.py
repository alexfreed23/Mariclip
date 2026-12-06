r"""
Повна збірка MariClip: exe + інсталятор.

    py -3.13 packaging\build.py          (або подвійний клік по build.bat)

Кроки: окреме середовище .venv-build -> залежності -> PyInstaller
-> інсталятор Inno Setup (якщо встановлено). Результат: dist\MariClip\ та installer_output\*.exe
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

APP = "MariClip"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VENV = ROOT / ".venv-build"
PY = VENV / "Scripts" / "python.exe"
DEPS = ["-r", str(ROOT / "requirements.txt"), "pyinstaller>=6.10"]


def run(cmd):
    print(">>", " ".join(map(str, cmd)), flush=True)
    subprocess.run(list(map(str, cmd)), check=True, cwd=ROOT)


def find_iscc():
    for base in (os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("ProgramFiles(x86)", ""),
                 os.environ.get("ProgramFiles", "")):
        for name in ("Inno Setup 7", "Inno Setup 6"):
            p = Path(base) / name / "ISCC.exe"
            if base and p.exists():
                return p
    w = shutil.which("ISCC")
    return Path(w) if w else None


def main():
    if not PY.exists():
        run([sys.executable, "-m", "venv", VENV])
    run([PY, "-m", "pip", "install", "-q", "--upgrade", "pip"])
    run([PY, "-m", "pip", "install", "-q", *DEPS])
    run([PY, "-m", "PyInstaller", HERE / f"{APP}.spec", "--noconfirm", "--clean",
         "--distpath", ROOT / "dist", "--workpath", ROOT / "build"])
    print("exe:", ROOT / "dist" / APP / f"{APP}.exe")
    iscc = find_iscc()
    if not iscc:
        print("\n[!] Inno Setup не знайдено — інсталятор не створено. https://jrsoftware.org/isdl.php")
        return
    run([iscc, "/Q", HERE / f"{APP}.iss"])
    print("Інсталятор:", *sorted((ROOT / "installer_output").glob("*.exe")), sep="\n  ")


if __name__ == "__main__":
    main()
