r"""
Повна збірка MariClip: exe + інсталятор.

    py -3.13 packaging\build.py                 зібрати поточну версію
    py -3.13 packaging\build.py --bump patch    2.1.1 -> 2.1.2 (виправлення)
    py -3.13 packaging\build.py --bump minor    2.1.1 -> 2.2.0 (нові можливості)
    py -3.13 packaging\build.py --bump major    2.1.1 -> 3.0.0
    py -3.13 packaging\build.py --set 2.3.0     задати версію вручну
    (або подвійний клік по build.bat)

Єдине джерело версії — mariclip/__init__.py (__version__). Звідти вона потрапляє
у властивості exe (version_info.txt генерується тут), в інсталятор (/DAppVersion)
і в назву файлу installer_output\MariClip_Setup_<версія>.exe. Після збирання допишіть
CHANGELOG.md і поставте тег: git tag v<версія>.

Кроки: окреме середовище .venv-build -> залежності -> PyInstaller -> Inno Setup.
"""
import argparse
import os
import re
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
INIT = ROOT / "mariclip" / "__init__.py"
VER_RE = re.compile(r'^__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"', re.M)

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=({a}, {b}, {c}, 0), prodvers=({a}, {b}, {c}, 0), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('042204B0', [
      StringStruct('CompanyName', 'Oleksii Horbachevskyi'),
      StringStruct('FileDescription', 'MariClip — історія буфера обміну'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', 'MariClip'),
      StringStruct('LegalCopyright', 'MIT License'),
      StringStruct('OriginalFilename', 'MariClip.exe'),
      StringStruct('ProductName', 'MariClip'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [0x0422, 1200])])
  ]
)
"""


def run(cmd):
    print(">>", " ".join(map(str, cmd)), flush=True)
    subprocess.run(list(map(str, cmd)), check=True, cwd=ROOT)


def read_version() -> tuple[int, int, int]:
    m = VER_RE.search(INIT.read_text("utf-8"))
    if not m:
        sys.exit(f"Не знайдено __version__ у {INIT}")
    return tuple(map(int, m.groups()))


def write_version(v: tuple[int, int, int]):
    text = INIT.read_text("utf-8")
    INIT.write_text(VER_RE.sub(f'__version__ = "{v[0]}.{v[1]}.{v[2]}"', text, count=1), "utf-8", newline="")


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
    ap = argparse.ArgumentParser(description="Збірка MariClip")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--bump", choices=("patch", "minor", "major"), help="підняти версію перед збиранням")
    g.add_argument("--set", metavar="X.Y.Z", help="задати версію перед збиранням")
    args = ap.parse_args()

    v = read_version()
    if args.bump:
        a, b, c = v
        v = {"patch": (a, b, c + 1), "minor": (a, b + 1, 0), "major": (a + 1, 0, 0)}[args.bump]
        write_version(v)
    elif args.set:
        if not re.fullmatch(r"\d+\.\d+\.\d+", args.set):
            sys.exit("Версія має бути у форматі X.Y.Z, наприклад 2.3.0")
        v = tuple(map(int, args.set.split(".")))
        write_version(v)
    ver = "{}.{}.{}".format(*v)
    print(f"== MariClip {ver}", flush=True)
    (HERE / "version_info.txt").write_text(VERSION_INFO.format(a=v[0], b=v[1], c=v[2], v=ver), "utf-8")

    if not PY.exists():
        run([sys.executable, "-m", "venv", VENV])
    run([PY, "-m", "pip", "install", "-q", "--upgrade", "pip"])
    run([PY, "-m", "pip", "install", "-q", *DEPS])
    run([PY, "-m", "pip", "install", "-q", "pytest"])
    run([PY, "-m", "pytest", "-q", ROOT / "tests"])  # не збираємо, якщо тести не пройшли
    run([PY, "-m", "PyInstaller", HERE / f"{APP}.spec", "--noconfirm", "--clean",
         "--distpath", ROOT / "dist", "--workpath", ROOT / "build"])
    print("exe:", ROOT / "dist" / APP / f"{APP}.exe")
    iscc = find_iscc()
    if not iscc:
        print("\n[!] Inno Setup не знайдено — інсталятор не створено. https://jrsoftware.org/isdl.php")
        return
    run([iscc, "/Q", f"/DAppVersion={ver}", HERE / f"{APP}.iss"])
    out = ROOT / "installer_output" / f"{APP}_Setup_{ver}.exe"
    if not out.exists():
        sys.exit(f"Інсталятор не з'явився: {out}")
    print(f"Інсталятор: {out}  ({out.stat().st_size / 1048576:.1f} МБ)")
    print(f"Далі: запис у CHANGELOG.md, git commit, git tag v{ver}, git push --tags")


if __name__ == "__main__":
    main()
