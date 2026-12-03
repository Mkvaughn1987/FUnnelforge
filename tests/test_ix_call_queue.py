"""Call Queue (ix_call_queue): Start calling on My Day, one person at a time,
outcomes saved to the My Day outcomes file, call numbers on the Sales
Dashboard and through the connector."""
import ast
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

import flowdrip_app as fa
import ix_call_queue as cq

_ROOT = Path(__file__).resolve().parent.parent


def _t(i, email, n=1, overdue=False, ch="call", seq="Camp A", name=None, **kw):
    d = {"id": f"/d/{seq}.json::{email}::{n}", "channel": ch, "email": email,
         "name": name or email.split("@")[0], "company": "Co", "overdue": overdue,
         "sequence": seq, "camp_path": f"/d/{seq}.json", "phones": [],
         "touch": f"Touch {n} of 5"}
    d.update(kw)
    return d


# ── ordering ──────────────────────────────────────────────────────────────

def test_order_overdue_first_then_step_and_calls_only():
    tasks = [_t(1, "a@x.com", n=3), _t(2, "b@x.com", n=1),
             _t(3, "c@x.com", n=4, overdue=True), _t(4, "d@x.com", ch="li")]
    out = [t["email"] for t in cq.order_calls(tasks)]
    assert out == ["c@x.com", "b@x.com", "a@x.com"]


def test_order_one_row_per_person_and_skips_done():
    a1 = _t(1, "a@x.com", n=2, seq="Camp A")
    a2 = _t(2, "A@x.com", n=1, seq="Camp B")
    b = _t(3, "b@x.com")
    out = cq.order_calls([a1, a2, b], done_ids={b["id"]})
    assert len(out) == 1 and out[0] is a2  # earliest step wins, done left out


def test_two_numbers_stay_one_row():
    t = _t(1, "a@x.com", phones=[{"number": "1", "label": "Mobile"},
                                  {"number": "2", "label": "Office"}])
    assert cq.order_calls([t]) == [t]


# ── recording ─────────────────────────────────────────────────────────────

def test_record_saves_channel_time_note_and_runs_hooks(monkeypatch):
    store, saved, seen = {}, [], []
    monkeypatch.setattr(cq, "_call_outcome_hooks", [lambda t, r: seen.append((t["id"], r))])
    t = _t(1, "a@x.com")
    now = datetime(2026, 12, 4, 10, 30, 5, 123)
    rec = cq.record_call_outcome(t, "meeting", "  Tue 2pm ", outcomes=store,
                                 save=saved.append, now=now)
    assert rec == {"result": "meeting", "date": "2026-12-04",
                   "at": "2026-12-04T10:30:05", "channel": "call", "note": "Tue 2pm"}
    assert store[t["id"]] is rec and saved == [store] and seen == [(t["id"], rec)]


def test_a_failing_hook_never_loses_the_outcome(monkeypatch):
    def boom(t, r):
        raise RuntimeError("crm down")
    monkeypatch.setattr(cq, "_call_outcome_hooks", [boom])
    store = {}
    cq.record_call_outcome(_t(1, "a@x.com"), "vm", outcomes=store, save=lambda o: None)
    assert list(store.values())[0]["result"] == "vm"


def test_record_refuses_unknown_results():
    with pytest.raises(ValueError):
        cq.record_call_outcome(_t(1, "a@x.com"), "maybe", outcomes={}, save=lambda o: None)


def test_private_alias_is_the_recorder():
    assert cq._record_call_outcome is cq.record_call_outcome


# ── stats ─────────────────────────────────────────────────────────────────

def test_call_stats_windows_and_legacy_records():
    today = date(2026, 12, 3)          # a Thursday; week starts Mon 11-30
    iso = lambda d: d.isoformat()
    o = {
        "1": {"result": "connected", "date": iso(today), "channel": "call"},
        "2": {"result": "meeting", "date": iso(today), "channel": "call"},
        "3": {"result": "no_answer", "date": iso(today), "channel": "call"},
        "4": {"result": "vm", "date": iso(today - timedelta(days=2))},  # legacy vm
        "5": {"result": "connected", "date": iso(today)},                # legacy, maybe LinkedIn
        "6": {"result": "connected", "date": iso(today), "channel": "li"},
        "7": {"result": "vm", "date": iso(today), "channel": "call", "bulk": True},
        "8": {"result": "wrong_number", "date": iso(today - timedelta(days=10)),
              "channel": "call"},
        "9": {"result": "skipped", "date": iso(today), "channel": "call"},
        "10": "done",
        "11": {"result": "vm", "date": iso(today - timedelta(days=40))},
    }
    st = cq.call_stats(o, today)
    assert st["today"]["dials"] == 3 and st["today"]["connects"] == 2
    assert st["today"]["meetings"] == 1 and st["today"]["connect_rate"] == round(2 / 3, 3)
    assert st["today"]["skipped"] == 1
    assert st["week"]["dials"] == 4 and st["week"]["voicemails"] == 1
    assert st["30_days"]["dials"] == 5 and st["30_days"]["wrong_number"] == 1
    assert cq.call_stats({}, today)["today"]["connect_rate"] is None


def test_session_summary():
    s = cq.session_summary({"a": "connected", "b": "vm", "c": "skipped", "d": "meeting"})
    assert (s["dials"], s["connects"], s["meetings"], s["voicemails"]) == (3, 2, 1, 1)


def test_previous_touches_newest_first():
    t = _t(1, "a@x.com", n=3)
    o = {"/d/Camp A.json::a@x.com::1": {"result": "vm", "date": "2026-11-28"},
         "/d/Camp A.json::a@x.com::4": {"result": "vm", "date": "2026-12-09"},
         "/d/Camp B.json::a@x.com::1": {"result": "vm", "date": "2026-11-20"}}
    q = [{"status": "sent", "to": "A@x.com", "campaign": "Camp A",
          "subject": "Hello", "sent_at": "2026-11-30T09:00:00"},
         {"status": "pending", "to": "a@x.com", "campaign": "Camp A", "subject": "Later"},
         {"status": "sent", "to": "a@x.com", "campaign": "Other", "subject": "No"}]
    out = cq.previous_touches(t, o, q)
    assert out == [("2026-11-30", "Email sent: Hello"),
                   ("2026-11-28", "Touch 1: Left voicemail")]


def test_start_session_snapshots_open_calls():
    class S:
        outcomes = {"/d/Camp A.json::b@x.com::1": {"result": "vm"}}
    s = S()
    n = cq.start_session(s, [_t(1, "a@x.com"), _t(2, "b@x.com"), _t(3, "c@x.com", ch="li")])
    assert n == 1 and cq.active(s) and s._callq["idx"] == 0
    s._callq = None
    assert not cq.active(s)


# ── app wiring ────────────────────────────────────────────────────────────

def test_task_results_accept_call_outcomes():
    for r in ("done", "connected", "vm", "skipped", "meeting", "no_answer", "wrong_number"):
        assert r in fa._TM_TASK_RESULTS


def test_bulk_outcome_is_flagged_and_not_a_dial():
    rec = fa._bulk_outcome("call", "vm")
    assert rec["bulk"] and rec["channel"] == "call" and rec["result"] == "vm"
    assert not cq.is_call_record(rec)


def test_call_card_click_logs_through_the_queue(monkeypatch):
    seen = []
    monkeypatch.setattr(cq, "_call_outcome_hooks", [lambda t, r: seen.append(r)])
    monkeypatch.setattr(fa, "save_outcomes", lambda o: None)

    class S:
        outcomes = {}
    s = S()
    t = _t(1, "a@x.com")
    fa._log_call_click(s, t, "vm")
    assert s.outcomes[t["id"]]["channel"] == "call" and seen


def test_my_day_page_offers_start_calling():
    src = (_ROOT / "flowdrip_app.py").read_text(encoding="utf-8")
    body = src[src.index("def p_today_combined"):src.index("def p_today_combined") + 6000]
    assert "_cq.render_session(s, rf)" in body and "Start calling" in body


def test_sales_dashboard_has_calls_section():
    src = (_ROOT / "sales_pages.py").read_text(encoding="utf-8")
    assert "def _calls_section" in src and "_calls_section(s, rf, C)" in src


def _tool_names():
    tree = ast.parse((_ROOT / "mcp_server/dripdrop_mcp.py").read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any((d.func if isinstance(d, ast.Call) else d).__dict__.get("attr") == "tool"
                    for d in n.decorator_list)}


def test_connector_has_call_stats_tool_and_client_method():
    assert "tm_call_stats" in _tool_names()
    src = (_ROOT / "mcp_server/dripdrop_client.py").read_text(encoding="utf-8")
    assert "async def tm_call_stats" in src and '"calls/stats"' in src


# ── API ───────────────────────────────────────────────────────────────────

@pytest.fixture
def api(tmp_path, monkeypatch):
    keys = tmp_path / "api_keys.json"
    monkeypatch.setattr(fa, "_api_keys_path", lambda: keys)
    monkeypatch.setattr(fa, "_switch_to_user_paths", lambda *a, **k: None)
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    app = FastAPI()
    app.post("/api/v1/tm/tasks/done")(fa.api_tm_task_done)
    app.get("/api/v1/tm/calls/stats")(fa.api_tm_call_stats)
    client = TestClient(app)
    key = fa._mint_api_key("rep@thrivemodal.com")
    store = {}
    monkeypatch.setattr(fa, "load_outcomes", lambda: dict(store))
    monkeypatch.setattr(fa, "save_outcomes", lambda o: (store.clear(), store.update(o)))
    return {"client": client, "h": {"X-API-Key": key}, "store": store}


def test_api_logs_a_meeting_with_note(api, monkeypatch):
    t = _t(1, "a@x.com")
    monkeypatch.setattr(fa, "build_drip_tasks", lambda d=None: [dict(t)])
    r = api["client"].post("/api/v1/tm/tasks/done", headers=api["h"],
                           json={"task_id": t["id"], "result": "meeting", "note": "Tue"})
    assert r.status_code == 200
    rec = api["store"][t["id"]]
    assert rec["result"] == "meeting" and rec["channel"] == "call" and rec["note"] == "Tue"


def test_api_rejects_unknown_result(api, monkeypatch):
    monkeypatch.setattr(fa, "build_drip_tasks", lambda d=None: [_t(1, "a@x.com")])
    r = api["client"].post("/api/v1/tm/tasks/done", headers=api["h"],
                           json={"task_id": "/d/Camp A.json::a@x.com::1", "result": "maybe"})
    assert r.status_code == 400 and "no_answer" in r.json()["error"]


def test_api_bulk_marks_are_flagged(api, monkeypatch):
    monkeypatch.setattr(fa, "build_drip_tasks", lambda d=None: [_t(1, "a@x.com")])
    r = api["client"].post("/api/v1/tm/tasks/done", headers=api["h"],
                           json={"channel": "call"})
    assert r.status_code == 200
    assert list(api["store"].values())[0]["bulk"] is True


def test_api_call_stats(api, monkeypatch):
    today = date(2026, 12, 3)
    monkeypatch.setattr(fa, "_user_today", lambda: today)
    api["store"]["x"] = {"result": "connected", "date": today.isoformat(), "channel": "call"}
    r = api["client"].get("/api/v1/tm/calls/stats", headers=api["h"])
    assert r.status_code == 200
    j = r.json()
    assert j["date"] == "2026-12-03" and j["today"]["connects"] == 1
    assert set(j) == {"date", "today", "week", "30_days"}


def test_api_call_stats_needs_key_and_gate(api, monkeypatch):
    assert api["client"].get("/api/v1/tm/calls/stats").status_code == 401
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: False)
    assert api["client"].get("/api/v1/tm/calls/stats", headers=api["h"]).status_code == 404


def test_hubspot_hook_registered_and_logs_call(monkeypatch):
    import ix_call_queue as cq
    import ix_hubspot
    assert cq._hubspot_call_hook in cq._call_outcome_hooks
    calls = []
    monkeypatch.setattr(ix_hubspot, "log_call",
                        lambda *a, **k: calls.append((a, k)) or True)
    cq._hubspot_call_hook({"id": "t1", "email": "a@b.com", "sequence": "S"},
                          {"result": "meeting", "note": "Tue 2pm"})
    assert calls == [(("a@b.com", "meeting", "Tue 2pm"),
                      {"task_id": "t1", "campaign": "S"})]
    calls.clear()
    cq._hubspot_call_hook({"id": "t2", "email": ""}, {"result": "vm"})
    assert calls == []
