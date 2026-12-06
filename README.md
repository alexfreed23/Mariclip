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
build_windows.bat
```

Produces `dist\MariClip.exe` (~15 MB, self-contained, no Python needed to run).

## Settings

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
