"""
History window + settings dialog.

Design: both are built ONCE at startup (hidden). ``show()`` is just
``deiconify + lift + focus`` — no widget creation, no DB reads, no
layout work on the hot path. The listbox is updated in-place when the
history actually changes (dirty flag).

The listbox is Tk's native ``Listbox``, which is far cheaper than
custom-drawn card widgets: Tk only renders what's visible.
"""
from __future__ import annotations

import sys
import time
import tkinter as tk
from tkinter import ttk, messagebox
from typing import Callable, Optional

from . import __version__
from .config import Config
from .history import History, Item
from .hotkey import _parse, force_window_foreground
from .i18n import tr
from .logger import get
from .textutil import matches, parse_query

PIN_MARK = "★"

log = get("ui")

# ---------- Themes ----------
LIGHT = {
    "bg":   "#f6f6f8",
    "bg2":  "#ffffff",
    "fg":   "#1c1c1e",
    "muted":"#6a6a76",
    "sel":  "#5b6cff",
    "selfg":"#ffffff",
    "border":"#dcdce3",
}
DARK = {
    "bg":   "#1f2024",
    "bg2":  "#2a2b30",
    "fg":   "#eaeaf0",
    "muted":"#9a9aaa",
    "sel":  "#7a8bff",
    "selfg":"#0d1024",
    "border":"#3a3b42",
}


def _palette(name: str) -> dict:
    return DARK if name == "dark" else LIGHT


def _format_ts(ts: float) -> str:
    now = time.time()
    delta = now - ts
    if delta < 60:
        return tr("just_now")
    if delta < 3600:
        return tr("min_ago", n=int(delta // 60))
    if delta < 86400:
        return tr("h_ago", n=int(delta // 3600))
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def label_for(it: Item) -> str:
    """Підпис картинки / набору файлів для списку й панелі."""
    if it.kind == "image":
        return tr("img_label", w=it.w, h=it.h)
    if it.kind == "files":
        import os
        names = [os.path.basename(f.rstrip("\\/")) or f for f in (it.files or [])]
        return tr("files_label", n=len(names), names=", ".join(names[:3]) + ("…" if len(names) > 3 else ""))
    return it.text


def row_text(i: int, it: Item) -> str:
    """Рядок списку: номер 1–9 для швидкого вибору, ★ для закріплених, текст в один рядок, час."""
    num = f"{i + 1}  " if i < 9 else "    "
    mark = PIN_MARK + " " if it.pinned else ""
    kind = {"image": "▣ ", "files": "▤ "}.get(it.kind, "")
    preview = kind + " ".join(label_for(it).split())
    if len(preview) > 100:
        preview = preview[:99] + "…"
    return f"{num}{mark}{preview}    ·  {_format_ts(it.ts)}"


def place_near(anchor: tuple[int, int], size: tuple[int, int], screen: tuple[int, int, int, int],
               gap: int = 8) -> tuple[int, int]:
    """Ліва верхня точка вікна size=(w, h) під точкою anchor; якщо не влазить — над нею / лівіше.
    screen = (x, y, ширина, висота) віртуального екрана."""
    ax, ay = anchor
    w, h = size
    sx, sy, sw, sh = screen
    x = ax
    y = ay + gap
    if y + h > sy + sh:
        y = ay - h - gap * 3          # над курсором
    x = min(max(sx, x), sx + sw - w)
    y = min(max(sy, y), sy + sh - h)
    return x, y


# --------------------------------------------------------------------------- #
# History window
# --------------------------------------------------------------------------- #
class HistoryWindow:
    """
    Pre-built, long-lived Toplevel. ``show()`` only toggles visibility.
    The on-screen list is refreshed only when ``mark_dirty()`` has been
    called since the last show — zero work on repeat opens.
    """

    def __init__(
        self,
        root: tk.Tk,
        history: History,
        config: Config,
        on_pick: Callable[[Item, str], None],
        on_pin_full: Callable[[], None] = lambda: None,
    ) -> None:
        self._root = root
        self._history = history
        self._cfg = config
        self._on_pick = on_pick          # (запис, режим: "" / "plain" / "line")
        self._thumb = None               # посилання на мініатюру, щоб Tk її не втратив
        self._on_pin_full = on_pin_full

        self._pal = _palette(str(config.get("theme", "light")))
        self._items: list[Item] = []        # order matches listbox rows
        self._dirty = True
        self._filter: str = ""

        self._win: Optional[tk.Toplevel] = None
        self._listbox: Optional[tk.Listbox] = None
        self._search_var: Optional[tk.StringVar] = None
        self._count_var: Optional[tk.StringVar] = None
        self._info_var: Optional[tk.StringVar] = None
        self._preview: Optional[tk.Text] = None
        self._menu: Optional[tk.Menu] = None

        self._build()
        self._refresh()
        self._dirty = False
        # Hide — show() will reveal.
        self._win.withdraw()

    # --------------------------------------------------- public
    def show(self, anchor: Optional[tuple[int, int]] = None) -> None:
        """anchor — точка на екрані (текстовий курсор або миша), біля якої з'являється вікно;
        None — у центрі."""
        if self._win is None:
            return
        if self._dirty:
            self._refresh()
            self._dirty = False
        self._win.deiconify()
        self._win.lift()
        self._win.attributes("-topmost", True)
        self._place(anchor)
        if sys.platform == "win32":
            try:
                hwnd = int(self._win.wm_frame(), 16)
                force_window_foreground(hwnd)
            except Exception:
                pass
        self._win.focus_force()
        # Pre-select first row.
        if self._listbox is not None and self._listbox.size() > 0:
            self._listbox.selection_clear(0, "end")
            self._listbox.selection_set(0)
            self._listbox.activate(0)
            self._listbox.see(0)
            self._listbox.focus_set()
        self._update_preview()
        # Drop topmost so other apps can cover us normally.
        self._win.after(200, lambda: self._safe_topmost_off())

    def hide(self) -> None:
        if self._win is not None:
            self._win.withdraw()

    def mark_dirty(self) -> None:
        self._dirty = True

    # --------------------------------------------------- build
    def _build(self) -> None:
        win = tk.Toplevel(self._root)
        win.title(tr("hist_title"))
        w = int(self._cfg.get("window_width", 480))
        h = int(self._cfg.get("window_height", 420))
        win.geometry(f"{w}x{h}")
        win.minsize(360, 280)
        win.configure(bg=self._pal["bg"])
        win.protocol("WM_DELETE_WINDOW", self.hide)

        # Search bar on top.
        top = tk.Frame(win, bg=self._pal["bg"])
        top.pack(fill="x", padx=10, pady=(10, 6))

        self._search_var = tk.StringVar()
        entry = tk.Entry(
            top,
            textvariable=self._search_var,
            bg=self._pal["bg2"],
            fg=self._pal["fg"],
            insertbackground=self._pal["fg"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=self._pal["border"],
            highlightcolor=self._pal["sel"],
            font=("Segoe UI", 10),
        )
        entry.pack(fill="x", ipady=4)

        # Debounced search: setup once, triggered via trace.
        self._search_after: Optional[str] = None

        def _on_search_write(*_):
            if self._search_after is not None:
                try:
                    win.after_cancel(self._search_after)
                except tk.TclError:
                    pass
            self._search_after = win.after(120, _apply_search)

        def _apply_search():
            self._search_after = None
            new_filter = (self._search_var.get() or "").strip().lower()
            if new_filter != self._filter:
                self._filter = new_filter
                self._refresh()
                if self._listbox is not None and self._listbox.size() > 0:
                    self._listbox.selection_clear(0, "end")
                    self._listbox.selection_set(0)
                    self._listbox.activate(0)

        self._search_var.trace_add("write", _on_search_write)

        # Listbox — native, fast, with built-in scrollbar.
        mid = tk.Frame(win, bg=self._pal["bg"])
        mid.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        scrollbar = tk.Scrollbar(mid, orient="vertical")
        scrollbar.pack(side="right", fill="y")

        lb = tk.Listbox(
            mid,
            bg=self._pal["bg2"],
            fg=self._pal["fg"],
            selectbackground=self._pal["sel"],
            selectforeground=self._pal["selfg"],
            activestyle="none",
            relief="flat",
            highlightthickness=1,
            highlightbackground=self._pal["border"],
            font=("Segoe UI", 10),
            yscrollcommand=scrollbar.set,
            exportselection=False,
        )
        lb.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=lb.yview)
        self._listbox = lb

        # Повний текст вибраного запису + лічильник символів і програма-джерело.
        pv = tk.Text(win, height=4, wrap="word", bg=self._pal["bg2"], fg=self._pal["fg"],
                     relief="flat", highlightthickness=1, highlightbackground=self._pal["border"],
                     font=("Segoe UI", 9), padx=6, pady=4, takefocus=0, cursor="arrow")
        pv.pack(fill="x", padx=10, pady=(0, 4))
        pv.configure(state="disabled")
        self._preview = pv

        self._info_var = tk.StringVar(value="")
        self._count_var = tk.StringVar(value=tr("items", n=0))
        footer = tk.Frame(win, bg=self._pal["bg"])
        footer.pack(fill="x", padx=10, pady=(0, 2))
        tk.Label(footer, textvariable=self._count_var, bg=self._pal["bg"],
                 fg=self._pal["muted"], font=("Segoe UI", 8)).pack(side="left")
        tk.Label(footer, textvariable=self._info_var, bg=self._pal["bg"],
                 fg=self._pal["muted"], font=("Segoe UI", 8)).pack(side="right")
        for key in ("hint", "hint2"):
            tk.Label(win, text=tr(key), bg=self._pal["bg"], fg=self._pal["muted"], font=("Segoe UI", 8),
                     anchor="w").pack(fill="x", padx=10, pady=(0, 6 if key == "hint2" else 0))

        menu = tk.Menu(win, tearoff=0)
        self._menu = menu

        # ---- bindings ----
        def _activate(_e=None):
            self._pick_selected()
            return "break"

        def _activate_line(_e=None):
            self._pick_selected("line")
            return "break"

        def _activate_plain(_e=None):
            self._pick_selected("plain")
            return "break"

        def _pin(_e=None):
            self._toggle_pin()
            return "break"

        def _digit(e):
            idx = int(e.char) - 1
            if 0 <= idx < lb.size():
                self._select(idx)
                self._pick_selected()
            return "break"

        def _menu_at(e=None):
            if e is not None and getattr(e, "y", None) is not None and e.widget is lb and e.type == tk.EventType.ButtonPress:
                idx = lb.nearest(e.y)
                if idx >= 0:
                    self._select(idx)
            self._show_menu(e)
            return "break"

        def _delete(_e=None):
            self._remove_selected()
            return "break"

        def _focus_entry(_e=None):
            entry.focus_set()
            entry.icursor("end")
            return "break"

        # Listbox: Enter / double-click = paste; Del = remove.
        lb.bind("<Return>", _activate)
        lb.bind("<KP_Enter>", _activate)
        lb.bind("<Double-Button-1>", _activate)
        lb.bind("<Delete>", _delete)
        lb.bind("<Control-f>", _focus_entry)
        lb.bind("<Shift-Return>", _activate_plain)
        lb.bind("<Control-Shift-Return>", _activate_line)
        lb.bind("<Control-p>", _pin)
        lb.bind("<Button-3>", _menu_at)
        lb.bind("<App>", _menu_at)
        lb.bind("<Shift-F10>", _menu_at)
        lb.bind("<<ListboxSelect>>", lambda e: self._update_preview())
        for d in "123456789":
            lb.bind(d, _digit)
            lb.bind(f"<KP_{d}>", lambda e, d=d: _digit(type("E", (), {"char": d})()))

        # Entry: Enter also pastes; ↑/↓ move list selection; typing filters.
        entry.bind("<Return>", _activate)
        entry.bind("<KP_Enter>", _activate)
        entry.bind("<Shift-Return>", _activate_plain)
        entry.bind("<Control-Shift-Return>", _activate_line)
        entry.bind("<Control-p>", _pin)
        entry.bind("<Down>", lambda e: (self._move_sel(+1), "break"))
        entry.bind("<Up>", lambda e: (self._move_sel(-1), "break"))
        # у полі пошуку цифри — це текст; Alt+1…9 вставляє запис
        for d in "123456789":
            entry.bind(f"<Alt-Key-{d}>", lambda e, d=d: _digit(type("E", (), {"char": d})()))

        # Window-level: Esc hides.
        win.bind("<Escape>", lambda e: self.hide())

        self._win = win

    # --------------------------------------------------- helpers
    def _safe_topmost_off(self) -> None:
        try:
            if self._win is not None and self._win.winfo_exists():
                self._win.attributes("-topmost", False)
        except tk.TclError:
            pass

    def _place(self, anchor: Optional[tuple[int, int]] = None) -> None:
        if self._win is None:
            return
        try:
            self._win.update_idletasks()
            w = self._win.winfo_width() or int(self._cfg.get("window_width", 480))
            h = self._win.winfo_height() or int(self._cfg.get("window_height", 420))
            if anchor is None:
                sw0, sh0 = self._win.winfo_screenwidth(), self._win.winfo_screenheight()
                x, y = max(0, (sw0 - w) // 2), max(0, (sh0 - h) // 3)
            else:
                from .sysinfo import work_area
                # межі монітора, на якому курсор (може мати від'ємні координати)
                area = work_area(anchor) or (0, 0, self._win.winfo_screenwidth(), self._win.winfo_screenheight())
                x, y = place_near(anchor, (w, h), area)
            self._win.geometry(f"+{x}+{y}")   # «+-330» — від'ємна координата (монітор зліва / згори)
        except tk.TclError:
            pass

    def _select(self, idx: int) -> None:
        lb = self._listbox
        if lb is None or not (0 <= idx < lb.size()):
            return
        lb.selection_clear(0, "end")
        lb.selection_set(idx)
        lb.activate(idx)
        lb.see(idx)
        self._update_preview()

    def _current(self) -> Optional[Item]:
        lb = self._listbox
        if lb is None:
            return None
        cur = lb.curselection()
        if not cur and lb.size() > 0:
            cur = (0,)
        if not cur or cur[0] >= len(self._items):
            return None
        return self._items[cur[0]]

    def _update_preview(self) -> None:
        pv, it = self._preview, self._current()
        if pv is None:
            return
        pv.configure(state="normal", height=4)
        pv.delete("1.0", "end")
        info = ""
        self._thumb = None
        if it is not None and it.kind == "image":
            self._show_thumb(pv, it)
            parts = [label_for(it)]
            if it.app:
                parts.append(tr("from_app", app=it.app))
            info = " · ".join(parts)
        elif it is not None and it.kind == "files":
            import os
            pv.insert("1.0", "\n".join(("" if os.path.exists(f) else "✕ ") + f for f in (it.files or [])))
            info = " · ".join([label_for(it)] + ([tr("from_app", app=it.app)] if it.app else []))
        elif it is not None:
            pv.insert("1.0", it.text[:5000] + ("…" if len(it.text) > 5000 else ""))
            parts = [tr("chars", n=len(it.text))]
            nl = it.text.count("\n") + 1
            if nl > 1:
                parts.append(tr("lines", n=nl))
            if it.html or it.rtf:
                parts.append(tr("formatted"))
            if it.app:
                parts.append(tr("from_app", app=it.app))
            info = " · ".join(parts)
        pv.configure(state="disabled")
        if self._info_var is not None:
            self._info_var.set(info)

    def _show_thumb(self, pv, it: Item) -> None:
        png = self._history.image_bytes(it)
        if not png:
            pv.insert("1.0", tr("image_missing"))
            return
        try:
            import io
            from PIL import Image, ImageTk
            img = Image.open(io.BytesIO(png))
            img.thumbnail((max(120, pv.winfo_width() - 20), 140))
            self._thumb = ImageTk.PhotoImage(img, master=pv)
            pv.configure(height=9)
            pv.image_create("1.0", image=self._thumb)
        except Exception:
            log.debug("thumbnail failed", exc_info=True)
            pv.insert("1.0", label_for(it))

    def _show_menu(self, e=None) -> None:
        menu, it, lb = self._menu, self._current(), self._listbox
        if menu is None or it is None or lb is None:
            return
        menu.delete(0, "end")
        menu.add_command(label=tr("m_paste"), command=self._pick_selected)
        if it.kind == "text":
            if it.html or it.rtf:
                menu.add_command(label=tr("m_paste_plain"), command=lambda: self._pick_selected("plain"))
            menu.add_command(label=tr("m_paste_line"), command=lambda: self._pick_selected("line"))
        menu.add_separator()
        menu.add_command(label=tr("m_unpin") if it.pinned else tr("m_pin"), command=self._toggle_pin)
        if it.app:
            menu.add_command(label=tr("m_filter_app", app=it.app),
                             command=lambda: self._search_var.set("@" + it.app.rsplit(".", 1)[0]))
        menu.add_separator()
        menu.add_command(label=tr("m_delete"), command=self._remove_selected)
        try:
            if e is not None and getattr(e, "x_root", None):
                x, y = e.x_root, e.y_root
            else:
                cur = lb.curselection()
                bbox = lb.bbox(cur[0]) if cur else None
                x = lb.winfo_rootx() + (bbox[0] + 20 if bbox else 20)
                y = lb.winfo_rooty() + (bbox[1] + bbox[3] if bbox else 20)
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _toggle_pin(self) -> None:
        it = self._current()
        lb = self._listbox
        if it is None or lb is None:
            return
        if not self._history.set_pinned(it.digest, not it.pinned):
            self._on_pin_full()
            return
        self._refresh()
        self._dirty = False
        # курсор лишається на тому самому записі
        for i, x in enumerate(self._items):
            if x.digest == it.digest:
                self._select(i)
                break

    def _move_sel(self, delta: int) -> None:
        lb = self._listbox
        if lb is None or lb.size() == 0:
            return
        cur = lb.curselection()
        idx = cur[0] if cur else -1
        new_idx = max(0, min(lb.size() - 1, idx + delta))
        if idx == -1:
            new_idx = 0
        lb.selection_clear(0, "end")
        lb.selection_set(new_idx)
        lb.activate(new_idx)
        lb.see(new_idx)

    def _refresh(self) -> None:
        lb = self._listbox
        if lb is None:
            return
        snapshot = self._history.snapshot()
        if self._filter:
            variants, app = parse_query(self._filter)
            snapshot = [it for it in snapshot if matches(it.text, it.app, variants, app)]
        self._items = snapshot

        lb.delete(0, "end")
        for i, it in enumerate(snapshot):
            lb.insert("end", row_text(i, it))
        self._update_preview()

        if self._count_var is not None:
            self._count_var.set(tr("items", n=len(snapshot)))

    def _pick_selected(self, mode: str = "") -> None:
        item = self._current()
        if item is None:
            return
        # Hide first so focus returns to the previous foreground window
        # before we write the clipboard + send Ctrl+V.
        self.hide()
        self._on_pick(item, mode)

    def _remove_selected(self) -> None:
        lb = self._listbox
        if lb is None:
            return
        cur = lb.curselection()
        if not cur:
            return
        idx = cur[0]
        if idx >= len(self._items):
            return
        digest = self._items[idx].digest
        self._history.remove(digest)
        self.mark_dirty()
        self._refresh()
        self._dirty = False
        if lb.size() > 0:
            self._select(min(idx, lb.size() - 1))
        else:
            self._update_preview()

    def apply_theme(self, theme_name: str) -> None:
        self._pal = _palette(theme_name)
        if self._win is None:
            return
        # Re-apply only on next build; simpler than hot-swapping colours
        # across every widget — the user can just restart.
        self._win.destroy()
        self._win = None
        self._listbox = None
        self._search_var = None
        self._count_var = None
        self._info_var = None
        self._preview = None
        self._menu = None
        self._build()
        self._refresh()
        self._dirty = False
        self._win.withdraw()


# --------------------------------------------------------------------------- #
# Settings dialog
# --------------------------------------------------------------------------- #
class SettingsDialog:
    def __init__(
        self,
        root: tk.Tk,
        config: Config,
        on_saved: Callable[[], None],
    ) -> None:
        self._root = root
        self._cfg = config
        self._on_saved = on_saved
        self._win: Optional[tk.Toplevel] = None

    def show(self) -> None:
        if self._win is not None and self._win.winfo_exists():
            try:
                self._win.deiconify()
                self._win.lift()
                self._win.focus_force()
                return
            except tk.TclError:
                self._win = None
        self._build()

    def _build(self) -> None:
        pal = _palette(str(self._cfg.get("theme", "light")))
        win = tk.Toplevel(self._root)
        win.title(f'{tr("set_title")}  ·  {__version__}')
        win.configure(bg=pal["bg"])
        win.resizable(False, False)
        self._win = win

        pad = {"padx": 14, "pady": (8, 2)}
        common = dict(bg=pal["bg"], fg=pal["fg"], selectcolor=pal["bg2"],
                      activebackground=pal["bg"], activeforeground=pal["fg"], font=("Segoe UI", 10))

        def label(text):
            tk.Label(win, text=text, bg=pal["bg"], fg=pal["fg"],
                     font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", **pad)

        def entry(var):
            tk.Entry(win, textvariable=var, bg=pal["bg2"], fg=pal["fg"],
                     insertbackground=pal["fg"], relief="flat",
                     highlightthickness=1, highlightbackground=pal["border"],
                     font=("Segoe UI", 10)).pack(fill="x", padx=14, ipady=4)

        label(tr("set_hotkey"))
        hk_var = tk.StringVar(value=str(self._cfg.get("hotkey", "ctrl+alt+v")))
        entry(hk_var)
        tk.Label(win, text=tr("set_hotkey_ex"), bg=pal["bg"], fg=pal["muted"],
                 font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=14)

        row = tk.Frame(win, bg=pal["bg"])
        row.pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(row, text=tr("set_max"), bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        max_var = tk.IntVar(value=int(self._cfg.get("max_history", 50)))
        tk.Spinbox(row, from_=5, to=500, increment=5, textvariable=max_var,
                   bg=pal["bg2"], fg=pal["fg"], relief="flat",
                   width=6, font=("Segoe UI", 10)).pack(side="right")

        row = tk.Frame(win, bg=pal["bg"])
        row.pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(row, text=tr("set_theme"), bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        theme_var = tk.StringVar(value=str(self._cfg.get("theme", "light")))
        tk.Radiobutton(row, text=tr("dark"), variable=theme_var, value="dark", **common).pack(side="right")
        tk.Radiobutton(row, text=tr("light"), variable=theme_var, value="light", **common).pack(side="right")

        row = tk.Frame(win, bg=pal["bg"])
        row.pack(fill="x", padx=14, pady=(6, 0))
        tk.Label(row, text=tr("set_lang"), bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        lang_var = tk.StringVar(value=str(self._cfg.get("language", "uk")))
        tk.Radiobutton(row, text="English", variable=lang_var, value="en", **common).pack(side="right")
        tk.Radiobutton(row, text="Українська", variable=lang_var, value="uk", **common).pack(side="right")

        row = tk.Frame(win, bg=pal["bg"])
        row.pack(fill="x", padx=14, pady=(6, 0))
        tk.Label(row, text=tr("set_pos"), bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        pos_var = tk.StringVar(value=str(self._cfg.get("window_pos", "caret")))
        for val in ("center", "mouse", "caret"):
            tk.Radiobutton(row, text=tr("pos_" + val), variable=pos_var, value=val, **common).pack(side="right")

        row = tk.Frame(win, bg=pal["bg"])
        row.pack(fill="x", padx=14, pady=(6, 0))
        tk.Label(row, text=tr("set_autoclean"), bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        clean_var = tk.IntVar(value=int(self._cfg.get("autoclean_days", 0) or 0))
        tk.Spinbox(row, from_=0, to=3650, increment=1, textvariable=clean_var,
                   bg=pal["bg2"], fg=pal["fg"], relief="flat",
                   width=6, font=("Segoe UI", 10)).pack(side="right")

        flags = {}
        keys = [("paste_on_select", tr("set_paste")), ("autostart", tr("set_autostart")),
                ("skip_private", tr("set_private")), ("persist_history", tr("set_persist"))]
        if sys.platform == "win32":
            keys.append(("encrypt_history", tr("set_encrypt")))
            keys.append(("save_images", tr("set_images", mb=int(self._cfg.get("image_max_mb", 10) or 10))))
            keys.append(("save_formatting", tr("set_formatting")))
        keys.append(("check_updates", tr("set_updates")))
        for key, text in keys:
            flags[key] = tk.BooleanVar(value=bool(self._cfg.get(key, True)))
            tk.Checkbutton(win, text=text, variable=flags[key], anchor="w", **common
                           ).pack(fill="x", padx=10, pady=(4, 0))

        label(tr("set_excluded"))
        app_box = tk.Text(win, height=3, width=46, bg=pal["bg2"], fg=pal["fg"], relief="flat",
                          insertbackground=pal["fg"], highlightthickness=1,
                          highlightbackground=pal["border"], font=("Consolas", 9))
        app_box.insert("1.0", "\n".join(self._cfg.get("excluded_apps", []) or []))
        app_box.pack(fill="x", padx=14)

        label(tr("set_patterns"))
        pat_box = tk.Text(win, height=3, width=46, bg=pal["bg2"], fg=pal["fg"], relief="flat",
                          insertbackground=pal["fg"], highlightthickness=1,
                          highlightbackground=pal["border"], font=("Consolas", 9))
        pat_box.insert("1.0", "\n".join(self._cfg.get("ignored_patterns", []) or []))
        pat_box.pack(fill="x", padx=14)

        btns = tk.Frame(win, bg=pal["bg"])
        btns.pack(fill="x", padx=14, pady=14, side="bottom")

        def close():
            if self._win is not None:
                self._win.destroy()
            self._win = None

        def save():
            new_hotkey = hk_var.get().strip().lower() or "ctrl+alt+v"
            try:
                _parse(new_hotkey)
            except ValueError:
                messagebox.showerror("MariClip", tr("bad_hotkey", hk=new_hotkey), parent=win)
                return
            patterns = [ln.strip() for ln in pat_box.get("1.0", "end").splitlines() if ln.strip()]
            import re
            for p in patterns:
                try:
                    re.compile(p)
                except re.error as exc:
                    messagebox.showerror("MariClip", tr("bad_pattern", p=p, err=exc), parent=win)
                    return
            try:
                max_items = max(5, min(500, int(max_var.get())))
            except (tk.TclError, ValueError):
                max_items = 50
            try:
                clean_days = max(0, min(3650, int(clean_var.get())))
            except (tk.TclError, ValueError):
                clean_days = 0
            apps = [ln.strip() for ln in app_box.get("1.0", "end").splitlines() if ln.strip()]
            self._cfg.update(
                hotkey=new_hotkey,
                max_history=max_items,
                window_pos=pos_var.get(),
                autoclean_days=clean_days,
                excluded_apps=apps,
                theme=theme_var.get(),
                language=lang_var.get(),
                ignored_patterns=patterns,
                **{k: bool(v.get()) for k, v in flags.items()},
            )
            close()
            try:
                self._on_saved()
            except Exception:
                log.exception("on_saved failed")

        tk.Button(btns, text=tr("cancel"), relief="flat",
                  bg=pal["bg2"], fg=pal["fg"], activebackground=pal["border"],
                  padx=12, pady=4, command=close).pack(side="right")
        tk.Button(btns, text=tr("save"), relief="flat",
                  bg=pal["sel"], fg=pal["selfg"], activebackground=pal["sel"],
                  padx=14, pady=4, command=save).pack(side="right", padx=(0, 8))

        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())
        win.focus_force()
