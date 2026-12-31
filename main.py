"""Finance App entry point."""
import sys
import traceback


def _crash(text: str) -> None:
    try:
        from finance_app import LOG_DIR
        (LOG_DIR / "crash.log").write_text(text, encoding="utf-8")
    except Exception:
        pass
    try:  # the launcher uses pythonw (no console), so show the error in a box
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Finance App could not start", text[-1500:])
    except Exception:
        pass


if __name__ == "__main__":
    try:
        if "--update" in sys.argv:
            from finance_app.core.updates import run_window as main
        else:
            from finance_app.ui.app import main
        main()
    except Exception:  # noqa: BLE001
        _crash(traceback.format_exc())
        sys.exit(1)
