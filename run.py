"""MariClip — fast clipboard manager. Entry point."""
import sys
from pathlib import Path

# Allow running from any cwd.
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

if __name__ == "__main__":
    try:
        from mariclip.app import run
        run()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(
                "MariClip — startup failed",
                f"{type(exc).__name__}: {exc}\n\n"
                f"See logs in %APPDATA%\\MariClip\\mariclip.log",
            )
            r.destroy()
        except Exception:
            pass
        sys.exit(1)
