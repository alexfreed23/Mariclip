# MariClip 2.3 — Fast Clipboard Manager

Tiny, fast, tray-only clipboard manager for Windows. **Ctrl+Alt+V → pick → Enter → pasted.**

## How it works

1. **Copy anything** — text (with its formatting), pictures, files in Explorer — it lands in MariClip's history
   (with the program it came from).
2. **Press `Ctrl+Alt+V`** — the history window pops up next to your text cursor (or mouse, or centered).
3. **↑ / ↓** to navigate, **type to filter**. The search ignores the keyboard layout
   (`ghbdsn` finds «привіт»), and `@chrome` shows only items copied from Chrome.
4. **Enter**, **double-click** or **1–9** — the item is written to the clipboard **and pasted** into
   the window you were just using — formatted text keeps its formatting, pictures paste as pictures, files as files.
   **Shift+Enter** pastes plain text, **Ctrl+Shift+Enter** — a single line.
5. **Ctrl+P** pins an item: pinned items stay on top, are never pushed out by the limit and survive «Clear».
6. Right-click an item for the menu; the panel under the list shows the full text, its length and source.
7. **Esc** hides the window. MariClip keeps running in the system tray.

## Privacy

- Content marked private by password managers (KeePass, Bitwarden, 1Password…) is never recorded.
- Nothing is recorded from programs in the exclusion list, or text matching your patterns
  (lines like `password: …`, card numbers).
- History on disk is **encrypted with your Windows account key (DPAPI)** — another account or a copied
  file can't read it. You can also keep history in memory only, pause recording or auto-delete old items.
- The only network request is the weekly update check (an anonymous GET to the GitHub API); it can be
  turned off.

## What's fast about it

- **Event-driven clipboard watcher** on Windows (`AddClipboardFormatListener`) — zero CPU in idle, no polling.
- **In-memory history** (default 50 items, up to 500 + up to 200 pinned) — no database, no disk I/O on hot paths.
- **JSON persistence debounced** — history flushed to disk 2 s after the last change, not per event.
- **Pre-built UI** — window created once at startup, `show()` is just `deiconify()`.
- **Native Win32 hotkey** (`RegisterHotKey`) and **`SendInput`** for Ctrl+V.

## Install

Download `MariClip_Setup_<version>.exe` from [Releases](https://github.com/alexfreed23/Mariclip/releases)
(no admin rights needed). From source:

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

Runs the tests, then produces `dist\MariClip\MariClip.exe` and `installer_output\MariClip_Setup_<version>.exe`.

## Settings

Tray menu → **Settings**:
- **Global hotkey** — `ctrl+alt+v`, `ctrl+shift+space`, `f9`, …
- **Max history items** — 5 to 500 (default 50); pinned items don't count.
- **Theme** (light / dark), **language** (Ukrainian / English), **where to show the window**.
- **Auto-paste after selection**, **start with Windows**, **skip password-manager content**,
  **keep history on disk**, **encrypt history**, **weekly update check**.
- **Delete items older than N days**, **ignore patterns** (regex), **excluded programs** (exe names).

Tray menu also has **Export / Import history** (JSON, e.g. to move to another PC — the export file is
not encrypted), **Pause**, **Clear history** (pinned items stay) and **About** (version, data folder,
log file, GitHub page).

## Files

| Path                                      | What                                  |
|-------------------------------------------|---------------------------------------|
| `%APPDATA%\MariClip\config.json`          | Settings                              |
| `%APPDATA%\MariClip\history.json`         | History (DPAPI-encrypted by default)  |
| `%APPDATA%\MariClip\images\`              | Pictures (encrypted like the history) |
| `%APPDATA%\MariClip\mariclip.log`         | Rotating log (512 KB)                 |

## License

MIT © 2026 Oleksii Horbachevskyi

---

## MariClip 2.3 — що нового (українською)

- **Картинки** (знімки екрана, скопійовані зображення) — з мініатюрою; вставляються як зображення.
- **Файли з Провідника** — вставляються як файли.
- **Форматування** (HTML / RTF) зберігається: у Word і пошту текст вставляється як був;
  `Shift+Enter` — простим текстом, `Ctrl+Shift+Enter` — одним рядком.

## MariClip 2.2 — що нового (українською)

- **Закріплені записи** (`Ctrl+P` або меню запису): завжди зверху, не витісняються лімітом,
  не стираються «Очистити історію».
- **Швидкий вибір цифрою**: `1`–`9` у списку (`Alt+1`…`9` з поля пошуку) — вставити запис.
- **Вставити одним рядком** (`Shift+Enter` або меню) — без переносів і табуляцій.
- **Повний текст** вибраного запису під списком, кількість символів і рядків.
- **Пошук без урахування розкладки**: «ghbdsn» знаходить «привіт»; `@chrome` — лише записи з Chrome.
- **Звідки скопійовано**: назва програми біля запису, фільтр за нею; **список програм-виключень**
  (KeePass, Bitwarden… — з них нічого не записується).
- **Вікно біля текстового курсора** або миші (налаштування), на тому моніторі, де ви працюєте.
- **Шифрування історії** ключем облікового запису Windows (DPAPI), **автоочищення** старих записів,
  **експорт / імпорт** історії.
- **Перевірка оновлень** раз на тиждень (вимикається), пропозиція перемістити стару `history.db` у Кошик.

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

`packaging\build.py` сам підставляє версію у властивості exe, в інсталятор і в назву файлу.
Версію видно в підказці іконки в треї та в заголовку вікна налаштувань.

```cmd
py -3.13 packaging\build.py --bump patch    :: 2.1.1 -> 2.1.2 і зібрати
py -3.13 packaging\build.py --bump minor    :: 2.1.1 -> 2.2.0 і зібрати
build.bat                                     :: зібрати поточну версію
```

Випуск: зібрати → допис у `CHANGELOG.md` → коміт → `git tag v<версія>` → `git push --follow-tags`.
Інсталятор у git не зберігається — його можна прикласти до GitHub Release з тим самим тегом.
