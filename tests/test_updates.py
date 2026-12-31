"""The updater, against real git repositories in a temporary folder."""
import subprocess

import pytest

from finance_app.core import updates


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=folder, check=True,
                   capture_output=True)


def write(folder, **files):
    for name, text in files.items():
        p = folder / name.replace("__", "/").replace("_py", ".py").replace("_txt", ".txt")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def push(folder, **files):
    write(folder, **files)
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "change")


@pytest.fixture
def repos(tmp_path):
    """(what is on GitHub, the copy on this computer)"""
    hub, here = tmp_path / "hub", tmp_path / "here"
    hub.mkdir()
    git(hub, "init", "-qb", "main")
    (hub / ".gitignore").write_text("data/\nconfig.json\n__pycache__/\n")
    push(hub, finance_app____init___py="", finance_app__ui____init___py="", finance_app__ui__app_py="A = 1\n",
         form_txt="old form", requirements_txt="")
    git(tmp_path, "clone", "-q", str(hub), str(here))
    (here / "config.json").write_text("settings")
    return hub, here


def test_latest_then_update(repos, tmp_path):
    hub, here = repos
    assert updates.check(here) == ""
    push(hub, finance_app__ui__app_py="A = 2\n")
    assert updates.check(here)
    assert updates.apply(here, tmp_path / "b") == []
    assert "A = 2" in (here / "finance_app/ui/app.py").read_text()
    assert (here / "config.json").read_text() == "settings"
    assert updates.check(here) == ""


def test_edited_files_are_copied_first(repos, tmp_path):
    hub, here = repos
    push(hub, form_txt="new form", extra_txt="theirs")
    (here / "form.txt").write_text("my form")
    (here / "extra.txt").write_text("mine")
    updates.check(here)
    kept = updates.apply(here, tmp_path / "b")
    assert sorted(p.read_text() for p in kept) == ["mine", "my form"]
    assert (here / "form.txt").read_text() == "new form"
    assert (here / "extra.txt").read_text() == "theirs"


def test_edits_outside_the_update_stay(repos, tmp_path):
    hub, here = repos
    push(hub, finance_app__ui__app_py="A = 2\n")
    (here / "form.txt").write_text("my form")
    updates.check(here)
    assert updates.apply(here, tmp_path / "b") == []
    assert (here / "form.txt").read_text() == "my form"


def test_broken_version_is_undone(repos, tmp_path):
    hub, here = repos
    push(hub, finance_app__ui__app_py="import nothing_like_this\n", form_txt="new form")
    (here / "form.txt").write_text("my form")
    updates.check(here)
    with pytest.raises(updates.UpdateError, match="was kept"):
        updates.apply(here, tmp_path / "b")
    assert "A = 1" in (here / "finance_app/ui/app.py").read_text()
    assert (here / "form.txt").read_text() == "my form"


def test_copies_that_do_not_update(repos, tmp_path):
    hub, here = repos
    with pytest.raises(updates.UpdateError, match="setup file"):
        updates.check(tmp_path)
    git(here, "switch", "-qc", "work")
    with pytest.raises(updates.UpdateError, match="not on the main"):
        updates.check(here)
    git(here, "switch", "-q", "main")
    push(here, form_txt="saved here")
    push(hub, finance_app__ui__app_py="A = 2\n")
    with pytest.raises(updates.UpdateError, match="its own changes"):
        updates.check(here)


def test_once_a_day(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "ASKED", tmp_path / "day.txt")
    assert updates.due()
    updates.done_today()
    assert not updates.due()
    (tmp_path / "day.txt").write_text("2026-01-01")
    assert updates.due()
