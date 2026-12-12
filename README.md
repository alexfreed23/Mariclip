# MariClip 2.0 — Fast Clipboard Manager

Tiny, fast, tray-only clipboard manager. **Ctrl+Alt+V → pick → Enter → pasted.**

## How it works

1. **Copy anything** anywhere — it lands in MariClip's in-memory history.
2. **Press `Ctrl+Alt+V`** — the history window pops up on top of your current app.
3. **↑ / ↓** to navigate, **type to filter**.
4. **Enter** or **double-click** — selected text is written to the clipboard **and pasted** into the window you were just using.
5. **Esc** hides the window. MariClip keeps running in the system tray.

## What's fast about it

- **Event-driven clipboard watcher** on Windows (`AddClipboardFormatListener`) — zero CPU in idle, no polling.
- **In-memory ring buffer** (default 50 items) — no SQLite, no disk I/O on hot paths.
- **JSON persistence debounced** — history flushed to disk 2 s after the last change, not per event.
- **Pre-built UI** — window created once at startup, `show()` is just `deiconify()`.
- **Native Win32 hotkey** (`RegisterHotKey`) — more reliable than pynput hooks, instant registration.
- **Native `SendInput`** for Ctrl+V — ~100× faster than `pynput.Controller`.
- **AttachThreadInput** focus trick — the window always appears on top; the paste always lands in the right app.

## Install (from source)

```cmd
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

## Build a Windows .exe

```cmd
build.bat
```

Produces `dist\MariClip\MariClip.exe` and `installer_output\MariClip_Setup_<version>.exe`
(see «Збірка програми та інсталятора» below).

## Settings

Tray menu → **About** shows the version and opens the data folder, the log file and the GitHub page.

Right-click the tray icon → **Settings**:
- **Global hotkey** — anything parseable (`ctrl+alt+v`, `ctrl+shift+space`, `win+v`, `f9`, …).
- **Max history items** — 5 to 200. Default 50.
- **Theme** — light / dark.
- **Auto-paste after selection** — turn off if you only want copy, no paste.

## Files

| Path                                      | What                     |
|-------------------------------------------|--------------------------|
| `%APPDATA%\MariClip\config.json`          | Settings                 |
| `%APPDATA%\MariClip\history.json`         | Clipboard history dump   |
| `%APPDATA%\MariClip\mariclip.log`         | Rotating log (512 KB)    |

## License

MIT © 2026 Oleksii Horbachevskyi

---

## MariClip 2.1 — що змінилося (українською)

**Виправлено критичне:**
- **Програма падала при першому читанні буфера** (`access violation`): виклики Windows API не мали
  описаних типів, і на 64-бітній Windows вказівники обрізались до 32 біт. Тепер усі виклики
  типізовані (`mariclip/winapi.py`).
- Меню трею більше не звертається до вікна з чужого потоку (могло «вішати» програму).
- Зміна гарячої клавіші в налаштуваннях більше не «губить» її (стара звільняється до реєстрації нової).

**Повернуто та додано:**
- **Українська мова** інтерфейсу (перемикач у налаштуваннях).
- **Автозапуск з Windows**.
- **Приватність:** паролі з менеджерів паролів (KeePass, Bitwarden, 1Password…) не записуються;
  фільтр за шаблонами (рядки «пароль: …», номери карток) — редагується в налаштуваннях;
  опція «не зберігати історію на диску»; **пауза** запису з меню трею.
- **Перенесення історії зі старої версії** (`history.db`): одноразово, база лишається недоторканою;
  стара `config.json` зберігається як `config_old_version_backup.json`.
- **Одна копія:** повторний запуск відкриває історію у вже запущеній програмі.
- Історія до 500 записів.

## Збірка програми та інсталятора

Подвійний клік по **`build.bat`** (або `py -3.13 packaging\build.py`) → `dist\MariClip\` та
`installer_output\MariClip_Setup_<версія>.exe` (українською, без прав адміністратора;
закриває запущену MariClip перед оновленням; під час видалення прибирає автозапуск і питає,
чи видаляти історію).

### Версії

Версія задається **в одному місці** — `mariclip/__init__.py` (`__version__`), формат `X.Y.Z`:
- **Z** (patch) — виправлення без нових можливостей;
- **Y** (minor) — нові можливості;
- **X** (major) — великі зміни (новий формат історії, інший інтерфейс).

`packaginguild.py` сам підставляє версію у властивості exe, в інсталятор і в назву файлу.
Версію видно в підказці іконки в треї та в заголовку вікна налаштувань.

```cmd
py -3.13 packaginguild.py --bump patch    :: 2.1.1 -> 2.1.2 і зібрати
py -3.13 packaginguild.py --bump minor    :: 2.1.1 -> 2.2.0 і зібрати
build.bat                                     :: зібрати поточну версію
```

Випуск: зібрати → допис у `CHANGELOG.md` → коміт → `git tag v<версія>` → `git push --follow-tags`.
Інсталятор у git не зберігається — його можна прикласти до GitHub Release з тим самим тегом.
