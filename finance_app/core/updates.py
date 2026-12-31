"""App updates from GitHub.

The app looks for a new version by itself. When the person agrees, the app closes, ``main.py --update``
brings in the new version, and the app opens again. Records and settings (data/, config.json) are not in
git, so an update never touches them. Only the standard library is used here: this also runs while the
app's packages are being changed.
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import APP_DIR, DATA_DIR

BRANCH = "main"
REMOTE = f"refs/remotes/origin/{BRANCH}"
ASKED = DATA_DIR / "update-check.txt"            # the day of the last check
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class UpdateError(Exception):
    """An update problem, worded for the person."""


def git_path() -> str:
    """The Git that setup keeps for the app, or one installed on this computer."""
    own = Path(os.environ.get("LOCALAPPDATA") or "-") / "FinanceApp" / "git" / "cmd" / "git.exe"
    return str(own) if own.exists() else (shutil.which("git") or "")


def _run(cmd: list, folder: Path, timeout: int, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run([str(c) for c in cmd], cwd=folder, env={**os.environ, **(env or {})}, timeout=timeout,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, p.stdout.strip()


def _git(folder: Path, *args: str, timeout: int = 60, sign_in: bool = False) -> tuple[int, str]:
    env = {"GIT_TERMINAL_PROMPT": "0"}
    if not sign_in:
        env["GCM_INTERACTIVE"] = "never"        # a check in the background never opens a sign-in window
    windows = ["-c", "core.autocrlf=true"] if os.name == "nt" else []
    return _run([git_path(), *windows, "-c", "core.quotepath=false", "-c", "safe.directory=*", *args], folder, timeout, env)


def _must(folder: Path, *args: str) -> str:
    code, out = _git(folder, *args)
    if code:
        raise UpdateError("The update could not be read.\n" + out[-300:])
    return out


def check(folder: Path = APP_DIR, sign_in: bool = False) -> str:
    """The new version's id, or "" when this is the latest. Raises UpdateError if it cannot tell."""
    if not git_path() or not (folder / ".git").exists():
        raise UpdateError("This copy cannot update itself. Run the Finance App setup file once.")
    if _must(folder, "rev-parse", "--abbrev-ref", "HEAD") != BRANCH:
        raise UpdateError(f"This copy is not on the {BRANCH} version, so it does not update.")
    code, _ = _git(folder, "fetch", "--quiet", "origin", f"+refs/heads/{BRANCH}:{REMOTE}",
                   timeout=300 if sign_in else 60, sign_in=sign_in)
    if code:
        raise UpdateError("Could not check for updates. Check the internet connection and the GitHub sign-in.")
    if _must(folder, "rev-list", "--count", f"HEAD..{REMOTE}") == "0":
        return ""
    if _must(folder, "rev-list", "--count", f"{REMOTE}..HEAD") != "0":
        raise UpdateError("This copy has its own changes saved in git, so it does not update.")
    return _must(folder, "rev-parse", REMOTE)


def due() -> bool:
    """True until the check has been made, and any question answered, today."""
    try:
        return ASKED.read_text(encoding="utf-8").strip() != dt.date.today().isoformat()
    except OSError:
        return True


def done_today() -> None:
    try:
        ASKED.write_text(dt.date.today().isoformat(), encoding="utf-8")
    except OSError:
        pass


def _set_aside(folder: Path, backups: Path) -> list[tuple[Path, Path]]:
    """Copy files that were edited here and are also in the update, then put the originals back."""
    incoming = set(_must(folder, "diff", "--name-only", "--no-renames", "HEAD", REMOTE).splitlines())
    edited = set(_must(folder, "diff", "--name-only", "--no-renames", "HEAD").splitlines())
    tracked = set(_must(folder, "ls-files").splitlines())
    dest = backups / f"replaced-files-{dt.datetime.now():%Y%m%d-%H%M%S}"
    kept = []
    for name in sorted(incoming):
        here = folder / name
        if name not in edited and (name in tracked or not here.is_file()):
            continue
        if here.is_file():
            copy = dest / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(here, copy)
            kept.append((here, copy))
        if name in tracked:
            _must(folder, "checkout", "HEAD", "--", name)
        else:
            here.unlink()
    return kept


def console_python() -> str:
    exe = Path(sys.executable)
    other = exe.with_name("python.exe")
    return str(other if exe.name.lower() == "pythonw.exe" and other.exists() else exe)


def apply(folder: Path = APP_DIR, backups: Path | None = None) -> list[Path]:
    """Bring in the version ``check`` found. If it does not work here, the old version is put back.

    Returns the copies made of files that were edited on this computer and replaced by the update."""
    old = _must(folder, "rev-parse", "HEAD")
    kept: list[tuple[Path, Path]] = []
    try:
        kept = _set_aside(folder, backups or DATA_DIR / "backups")
        _must(folder, "merge", "--ff-only", "--quiet", REMOTE)
        py = console_python()
        if _must(folder, "diff", "--name-only", old, "HEAD", "--", "requirements.txt"):
            if _run([py, "-m", "pip", "install", "-r", "requirements.txt"], folder, 1800)[0]:
                raise UpdateError("The new version's packages did not install. Check the internet connection.")
        code, out = _run([py, "-c", "import finance_app.ui.app"], folder, 180)
        if code or _run([py, "-m", "compileall", "-q", "finance_app"], folder, 180)[0]:
            raise UpdateError("The new version does not start on this computer.\n" + out[-300:])
    except (UpdateError, OSError) as e:
        _git(folder, "reset", "--quiet", "--keep", old)
        for here, copy in kept:
            here.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(copy, here)
        raise UpdateError(f"{e}\n\nThe version already on this computer was kept.") from e
    return [copy for _here, copy in kept]


def start(*args: str) -> None:
    """Open the app (or, with --update, the updater) as a program of its own."""
    subprocess.Popen([sys.executable, str(APP_DIR / "main.py"), *args], cwd=APP_DIR, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_window() -> None:
    """``main.py --update``: a small window while the update goes in, then the app again."""
    import tkinter as tk
    from tkinter import messagebox, ttk
    root = tk.Tk()
    root.title("Finance App")
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", lambda: None)       # half an update is worse than a wait
    ttk.Label(root, text="Updating the Finance App...", padding=(40, 24, 40, 10)).pack()
    bar = ttk.Progressbar(root, mode="indeterminate", length=260)
    bar.pack(padx=40, pady=(0, 28))
    bar.start(12)
    root.eval("tk::PlaceWindow . center")
    result: dict = {}

    def work():
        try:
            time.sleep(2)                                 # let the app finish closing
            result["kept"] = apply()
        except Exception as e:  # noqa: BLE001
            result["error"] = str(e)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()

    def wait():
        if thread.is_alive():
            root.after(200, wait)
            return
        bar.stop()
        if "error" in result:
            messagebox.showerror("Update", result["error"], parent=root)
        elif result["kept"]:
            folder = os.path.commonpath([p.parent for p in result["kept"]])
            messagebox.showinfo("Update", "Updated. Some app files had been edited on this computer. "
                                f"Copies of them are in:\n{folder}", parent=root)
        root.destroy()

    root.after(200, wait)
    root.mainloop()
    start()
