"""LinkedIn connects sent through Nooks (2026-11-30): each campaign picks
who sends its LinkedIn connects (the user, or Nooks with / without a note),
My Day tasks and GET /api/v1/tm/tasks carry that choice as li_nooks, and the
choice is written back to the campaign's own file."""
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import flowdrip_app as fa


def _camp(path, mode=None):
    c = {
        "name": "LI Test",
        "status": "active",
        "start_date": (date.today() - timedelta(days=1)).isoformat(),
        "contacts": [{"email": "a@x.com", "first_name": "Ann", "last_name": "Lee",
                      "company": "X Co", "linkedin": "linkedin.com/in/annlee"}],
        "emails": [
            {"touch_number": 1, "delay_days": 0, "step_type": fa.ST.LINKEDIN,
             "name": "LinkedIn connect"},
            {"touch_number": 2, "delay_days": 0, "step_type": fa.ST.CALL,
             "name": "Call"},
        ],
        "_path": str(path),
    }
    if mode is not None:
        c["li_nooks"] = mode
    return c


def _tasks(monkeypatch, camp):
    monkeypatch.setattr(fa, "load_campaigns", lambda: [camp])
    monkeypatch.setattr(fa, "load_responded", lambda: [])
    monkeypatch.setattr(fa, "load_outcomes", lambda: {})
    return fa.build_drip_tasks()


def test_modes_are_off_note_and_no_note():
    assert set(fa.LI_NOOKS_MODES) == {"off", "note", "no_note"}
    assert fa._li_nooks_mode({}, "") == ""
    assert fa._li_nooks_mode({"li_nooks": "note"}, "") == "note"
    assert fa._li_nooks_mode({"li_nooks": "bogus"}, "") == ""


def test_user_default_covers_campaigns_that_have_not_chosen():
    assert fa._li_nooks_default({"li_nooks_default": "note"}) == "note"
    assert fa._li_nooks_default({"li_nooks_default": "junk"}) == ""
    assert fa._li_nooks_mode({}, "note") == "note"
    assert fa._li_nooks_mode({"li_nooks": "off"}, "note") == ""
    assert fa._li_nooks_mode({"li_nooks": "no_note"}, "note") == "no_note"


def test_default_reaches_the_task_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(fa, "load_config", lambda: {"li_nooks_default": "note"})
    tasks = _tasks(monkeypatch, _camp(tmp_path / "c.json"))
    assert [t["li_nooks"] for t in tasks if t["channel"] == "li"] == ["note"]
    off = _tasks(monkeypatch, _camp(tmp_path / "c.json", "off"))
    assert [t["li_nooks"] for t in off if t["channel"] == "li"] == [""]


def test_linkedin_task_carries_the_campaign_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(fa, "load_config", lambda: {})
    tasks = _tasks(monkeypatch, _camp(tmp_path / "c.json", "no_note"))
    li = [t for t in tasks if t["channel"] == "li"]
    assert li and li[0]["li_nooks"] == "no_note"
    assert li[0]["linkedin"] == "linkedin.com/in/annlee"


def test_off_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(fa, "load_config", lambda: {})
    tasks = _tasks(monkeypatch, _camp(tmp_path / "c.json"))
    assert [t["li_nooks"] for t in tasks if t["channel"] == "li"] == [""]


def test_api_rows_keep_li_nooks():
    import inspect
    src = inspect.getsource(fa.api_tm_tasks)
    assert '"li_nooks"' in src


def test_set_mode_writes_the_same_file_and_keeps_newer_data(tmp_path, monkeypatch):
    p = tmp_path / "LI_Test_1130.json"
    on_disk = _camp(p)
    on_disk["contacts"].append({"email": "new@x.com"})  # newer than the cache
    p.write_text(json.dumps(on_disk), encoding="utf-8")
    cached = _camp(p)
    assert fa._set_campaign_li_nooks(cached, "note")
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert saved["li_nooks"] == "note"
    assert len(saved["contacts"]) == 2
    assert cached["li_nooks"] == "note"
    assert sorted(x.name for x in tmp_path.iterdir()) == ["LI_Test_1130.json"]


def test_set_mode_rejects_unknown_values(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(_camp(p)), encoding="utf-8")
    assert not fa._set_campaign_li_nooks(_camp(p), "always")
    assert "li_nooks" not in json.loads(p.read_text(encoding="utf-8"))
