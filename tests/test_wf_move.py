"""A transaction filed under the wrong mission is handed to the right one from Review."""
import pytest

from finance_app.core.config import Config
from finance_app.tasks import wf_cloud
from finance_app.ui.tabs import wf_review
from tests.test_wf_tabs_v2 import add_doc, app, mongo, pump  # noqa: F401 - fixtures and helpers


def source(tmp_path, mongo, mission):  # noqa: F811
    cfg = Config(path=tmp_path / f"{mission}.json", use_keyring=False)
    cfg.set("mission.cloud_key", mission)
    return wf_cloud.MongoSource(cfg, client=mongo)


def test_move_and_undo(app, mongo, tmp_path, monkeypatch):  # noqa: F811
    add_doc(mongo)
    north = source(tmp_path, mongo, "north")
    offered = []
    monkeypatch.setattr(wf_review, "choose", lambda parent, prompt, options, title: offered.extend(options) or "North")
    app.show_tab("wf_review")
    t = app.tabs["wf_review"]
    t.refresh()
    assert pump(app, lambda: t.cur is not None)
    t.move_btn.invoke()
    assert pump(app, lambda: t.cur is None and not t.queue)
    assert offered == ["East", "North"]
    theirs = north.fetch()
    assert len(theirs) == 1 and theirs[0].moved_from == "south" and theirs[0].receipt_main and theirs[0].signature
    assert app.store.count("transactions") == 0
    t.undo_last()
    assert pump(app, lambda: t.cur is not None)
    assert north.fetch() == [] and "movedFrom" not in mongo["workingfund"]["transactions"].find_one()


def test_only_waiting_ones_move(mongo, tmp_path):  # noqa: F811
    add_doc(mongo)
    south, north = source(tmp_path, mongo, "south"), source(tmp_path, mongo, "north")
    tx = south.fetch()[0]
    for bad in ("south", "west"):
        with pytest.raises(ValueError):
            south.move(tx, bad)
    south.move(tx, "north")
    with pytest.raises(RuntimeError, match="no longer waiting"):         # a second computer with an old list
        south.move(tx, "east")
    north.mark(north.fetch()[0], "approved")
    with pytest.raises(RuntimeError, match="already handled"):
        south.move_back(tx)
    assert mongo["workingfund"]["transactions"].find_one()["mission"] == "north"
