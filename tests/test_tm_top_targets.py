"""Top Targets (tm_top_targets.py): the pure parts.

The user's own list (at least ten companies before AI research runs), the
checks on what the research call returns, when a card is researched again,
and the "top" list living in tm_targets.json next to the suggested list's
state. No NiceGUI rendering, no live AI call.
"""
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 9, 0)


@pytest.fixture(scope="module")
def tt():
    from tests.test_tm_signals import _stub_nicegui
    _stub_nicegui()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import tm_top_targets
    return tm_top_targets


def _names(n):
    return [f"Company {i} Logistics" for i in range(n)]


def test_parse_names_one_per_line_keeps_commas(tt):
    text = "1. Ally Logistics, LLC\n- Beemac Trucking\n\n• Circle Freight; Delta Lines\n   \n***"
    assert tt.parse_names(text) == ["Ally Logistics, LLC", "Beemac Trucking",
                                    "Circle Freight", "Delta Lines"]


def test_parse_names_strips_markup_and_caps_length(tt):
    out = tt.parse_names("<b>Acme</b> Freight\n" + "x" * 300)
    assert out[0] == "b Acme /b Freight"
    assert len(out[1]) == 120


def test_ten_are_required_before_research_unlocks(tt):
    state = {}
    tt.add_top(state, _names(9), TODAY)
    assert tt.missing(state) == 1 and not tt.unlocked(state)
    tt.add_top(state, ["One More Co"], TODAY)
    assert tt.missing(state) == 0 and tt.unlocked(state)
    assert tt.MIN_TOP == 10


def test_add_skips_duplicates_and_stops_at_the_cap(tt):
    state = {}
    res = tt.add_top(state, ["Ally Logistics, LLC", "Ally Logistics", "ally logistics inc"], TODAY)
    assert res["added"] == ["Ally Logistics, LLC"]
    assert [why for _n, why in res["skipped"]] == ["already on your list"] * 2
    res = tt.add_top(state, _names(tt.MAX_TOP + 3), TODAY)
    assert len(state["top"]) == tt.MAX_TOP
    assert len(res["skipped"]) == 4
    assert state["top"][0] == {"key": "ally-logistics", "name": "Ally Logistics, LLC",
                               "added": "2026-12-07", "source": "typed"}


def test_remove_drops_below_ten_and_locks_again(tt):
    state = {}
    tt.add_top(state, _names(10), TODAY)
    assert tt.remove_top(state, state["top"][0]["key"])
    assert not tt.remove_top(state, "not-there")
    assert tt.missing(state) == 1


def test_needs_research_new_stale_and_failed(tt):
    def e(**r):
        return {"key": "a", "name": "A", "research": r} if r else {"key": "a", "name": "A"}
    iso = lambda dt: dt.isoformat(timespec="seconds")
    assert tt.needs_research(e(), NOW)
    assert not tt.needs_research(e(checked=iso(NOW - timedelta(days=2))), NOW)
    assert tt.needs_research(e(checked=iso(NOW - timedelta(days=tt.STALE_DAYS + 1))), NOW)
    assert not tt.needs_research(e(checked=iso(NOW - timedelta(minutes=10)), error="x"), NOW)
    assert tt.needs_research(e(checked=iso(NOW - timedelta(hours=2)), error="x"), NOW)


def test_checked_label(tt):
    e = {"research": {"checked": "2026-12-04T08:00:00"}}
    assert tt.checked_label(e, NOW) == "Checked 3 days ago"
    assert tt.checked_label({"research": {"checked": NOW.isoformat()}}, NOW) == "Checked today"
    assert tt.checked_label({}, NOW) == ""


def test_prompt_names_the_company_the_three_asks_and_the_signal_menu(tt):
    import tm_signals
    p = tt.research_prompt("Ally Logistics", TODAY, hint="Freight & 3PL; Grand Rapids, MI")
    assert "COMPANY: Ally Logistics" in p
    assert "WHAT WE ALREADY KNOW: Freight & 3PL; Grand Rapids, MI" in p
    for word in ("people:", "signals:", "changes:"):
        assert word in p
    for s in tm_signals.SIGNALS:
        assert f"- {s['id']}:" in p
    assert "WHAT WE ALREADY KNOW" not in tt.research_prompt("Ally", TODAY)


def _answer(**kw):
    base = {
        "hq": "Grand Rapids, MI", "about": "A freight broker with about 200 staff.",
        "offshore_history": "",
        "people": [
            {"name": "Dana Cole", "title": "COO", "why": "Runs dispatch",
             "source_url": "https://linkedin.com/in/x"},
            {"name": "Dana Cole", "title": "Chief Operating Officer"},      # repeat
            {"name": "No Title"},                                            # dropped
            {"name": "Sam Roe", "title": "CFO", "source_url": "javascript:alert(1)"},
        ],
        "signals": [
            {"signal": "pe", "headline": "Bought by a fund", "date": "2026-11-20",
             "why_now": "New owners cut cost.", "source_url": "https://prnewswire.com/a"},
            {"signal": "made_up", "headline": "x", "date": "2026-11-20",
             "source_url": "https://prnewswire.com/b"},                      # unknown id
            {"signal": "pe", "headline": "Old deal", "date": "2026-03-01",
             "source_url": "https://prnewswire.com/c"},                      # too old
            {"signal": "pe", "headline": "No source", "date": "2026-11-25"},  # no url
        ],
        "changes": [
            {"what": "Opened a Dallas office.", "date": "2026-09-01",
             "source_url": "https://freightwaves.com/a"},
            {"what": "Named a new CEO.", "date": ""},
            {"what": "Ancient news.", "date": "2023-01-01"},                 # too old
            {"what": "", "date": "2026-10-01"},                              # empty
        ],
    }
    base.update(kw)
    return "Here you go:\n```json\n" + json.dumps(base) + "\n```"


def test_parse_research_keeps_only_what_checks_out(tt):
    out = tt.parse_research(_answer(), TODAY)
    assert out["hq"] == "Grand Rapids, MI"
    assert [(p["name"], p["title"], p["source_url"]) for p in out["people"]] == [
        ("Dana Cole", "COO", "https://linkedin.com/in/x"), ("Sam Roe", "CFO", "")]
    assert [s["headline"] for s in out["signals"]] == ["Bought by a fund"]
    assert [c["what"] for c in out["changes"]] == ["Opened a Dallas office.", "Named a new CEO."]


def test_parse_research_empty_lists_are_fine_and_no_json_is_none(tt):
    out = tt.parse_research(_answer(people=[], signals="nope", changes=None), TODAY)
    assert out["people"] == [] and out["signals"] == [] and out["changes"] == []
    assert tt.parse_research("I could not find this company.", TODAY) is None
    assert tt.parse_research("[1, 2]", TODAY) is None


def test_top_list_round_trips_in_the_targets_file(tt, tmp_path):
    import tm_targets
    state = tm_targets.load_state(tmp_path)
    assert state["top"] == []
    state["status"]["ally-logistics"] = "working"
    tt.add_top(state, _names(10), TODAY)
    tm_targets.save_state(state, tmp_path)
    key = state["top"][3]["key"]
    assert tt.store_research(tmp_path, key, {"checked": NOW.isoformat(), "people": []})
    assert not tt.store_research(tmp_path, "removed-meanwhile", {"checked": "x"})
    again = tm_targets.load_state(tmp_path)
    assert len(again["top"]) == 10
    assert again["top"][3]["research"]["checked"] == NOW.isoformat()
    assert again["status"] == {"ally-logistics": "working"}


def test_start_research_does_nothing_below_ten(tt, tmp_path, monkeypatch):
    import tm_targets

    class FF:
        ANTHROPIC_API_KEY = "k"

        @staticmethod
        def _run_as_user(*a, **k):
            raise AssertionError("research must not start below ten")
    monkeypatch.setattr(tt, "_ff", lambda: FF)
    state = tm_targets.load_state(tmp_path)
    tt.add_top(state, _names(9), TODAY)
    tm_targets.save_state(state, tmp_path)
    assert tt.start_research("u@example.com", tmp_path) == 0
    assert not tt.is_running("u@example.com")


def test_start_research_runs_each_card_once_and_stores_it(tt, tmp_path, monkeypatch):
    import tm_targets
    calls = []

    class FF:
        ANTHROPIC_API_KEY = "k"

        @staticmethod
        def _run_as_user(email, target, name=None):
            target()          # run inline
    monkeypatch.setattr(tt, "_ff", lambda: FF)

    def fake(client, name, today, hint=""):
        calls.append((name, hint))
        if name.startswith("Company 2 "):
            raise RuntimeError("boom")
        return {"hq": "X", "about": "", "offshore_history": "", "people": [],
                "signals": [], "changes": []}
    monkeypatch.setattr(tt, "research_one", fake)
    monkeypatch.setitem(sys.modules, "anthropic",
                        type("A", (), {"Anthropic": staticmethod(lambda **k: object())}))
    state = tm_targets.load_state(tmp_path)
    tt.add_top(state, _names(10), TODAY)
    tm_targets.save_state(state, tmp_path)
    k0 = state["top"][0]["key"]
    assert tt.start_research("u@example.com", tmp_path, hints={k0: "Freight"}) == 10
    assert len(calls) == 10 and ("Company 0 Logistics", "Freight") in calls
    assert not tt.is_running("u@example.com")
    top = tm_targets.load_state(tmp_path)["top"]
    assert all(t["research"]["checked"] for t in top)
    assert [bool(t["research"]["error"]) for t in top] == [i == 2 for i in range(10)]
    # Fresh cards are left alone; the failed one waits out its hour.
    assert tt.start_research("u@example.com", tmp_path) == 0
    # A forced refresh of one card runs just that card.
    assert tt.start_research("u@example.com", tmp_path, keys={k0}) == 1
    assert len(calls) == 11


# ── Saved details: decision makers with contact info ─────────────────────

def _top(tt, n=10):
    state = {}
    tt.add_top(state, _names(n), TODAY)
    return state


def _person(**kw):
    p = {"name": "Dana Reyes", "title": "CEO", "why": "Owns cost decisions",
         "email": "Dana.Reyes@company0.com", "phone": "(212) 555-0101 x12",
         "mobile": "+1 646-555-0199", "mobile_dnc": True,
         "linkedin": "https://www.linkedin.com/in/danareyes"}
    p.update(kw)
    return p


def test_save_details_keeps_contact_info_on_the_named_card(tt):
    state = _top(tt)
    res = tt.save_details(state, [{"name": "company 0 logistics", "people": [_person()]}], TODAY)
    assert res["saved"] == [{"name": "Company 0 Logistics", "people": 1}]
    p = state["top"][0]["saved"]["people"][0]
    assert p["email"] == "dana.reyes@company0.com"
    assert p["phone"] == "(212) 555-0101 x12" and p["mobile"] == "+1 646-555-0199"
    assert p["mobile_dnc"] is True and p["phone_dnc"] is False
    assert p["linkedin"].startswith("https://www.linkedin.com/") and p["source"] == "ZoomInfo"
    assert state["top"][0]["saved"]["at"] == TODAY.isoformat()


def test_save_details_drops_bad_contact_fields_not_the_person(tt):
    state = _top(tt)
    bad = _person(email="not an email", phone="call me", mobile="",
                  linkedin="https://evil.example/in/x")
    tt.save_details(state, [{"name": "Company 0 Logistics",
                             "people": [bad, {"name": "No Title"}, _person()]}], TODAY)
    people = state["top"][0]["saved"]["people"]
    assert len(people) == 1                      # no title dropped, duplicate name dropped
    assert people[0]["email"] == "" and people[0]["phone"] == "" and people[0]["linkedin"] == ""


def test_save_details_skips_companies_not_on_the_list_and_caps_people(tt):
    state = _top(tt)
    many = [_person(name=f"Person {i}") for i in range(9)]
    res = tt.save_details(state, [{"name": "Stranger Inc", "people": many},
                                  {"name": "Company 1 Logistics", "people": many},
                                  {"name": "Company 2 Logistics"}], TODAY)
    assert ("Stranger Inc", "not on your top targets") in res["skipped"]
    assert ("Company 2 Logistics", "no people, signals or changes given") in res["skipped"]
    assert len(state["top"][1]["saved"]["people"]) == tt.SAVED_PEOPLE
    assert "saved" not in state["top"][2]


def test_saved_signals_need_known_id_and_recent_date_url_optional(tt):
    state = _top(tt)
    ok = {"signal": "hiring", "headline": "Recruiting coordinator posting open",
          "date": (TODAY - timedelta(days=20)).isoformat(), "source": "Indeed"}
    rows = [ok, dict(ok, signal="made_up"),
            dict(ok, headline="Old one", date=(TODAY - timedelta(days=200)).isoformat()),
            dict(ok, headline="No date", date="")]
    tt.save_details(state, [{"name": "Company 0 Logistics", "signals": rows}], TODAY)
    got = state["top"][0]["saved"]["signals"]
    assert [x["headline"] for x in got] == ["Recruiting coordinator posting open"]
    assert got[0]["source_url"] == "" and got[0]["source"] == "Indeed"


def test_a_people_save_leaves_saved_signals_alone(tt):
    state = _top(tt)
    sg = {"signal": "pe", "headline": "New investor", "date": TODAY.isoformat()}
    tt.save_details(state, [{"name": "Company 0 Logistics", "signals": [sg]}], TODAY)
    tt.save_details(state, [{"name": "Company 0 Logistics", "people": [_person()]}], TODAY)
    saved = state["top"][0]["saved"]
    assert len(saved["signals"]) == 1 and len(saved["people"]) == 1


def test_card_people_puts_saved_first_and_drops_the_ai_duplicate(tt):
    entry = {"saved": {"people": [{"name": "Dana Reyes", "title": "CEO", "email": "d@x.com"}]},
             "research": {"people": [{"name": "dana reyes", "title": "Chief Executive"},
                                     {"name": "Lee Park", "title": "COO"}]}}
    assert [p["name"] for p in tt.card_people(entry)] == ["Dana Reyes", "Lee Park"]


def test_card_signals_heavy_first_and_saved_ones_expire(tt):
    old = (TODAY - timedelta(days=tt.SIGNAL_DAYS + 5)).isoformat()
    entry = {"saved": {"signals": [
                 {"signal": "hiring", "headline": "Posting", "date": TODAY.isoformat()},
                 {"signal": "pe", "headline": "Expired deal", "date": old}]},
             "research": {"signals": [
                 {"signal": "exec", "headline": "New CFO",
                  "date": (TODAY - timedelta(days=30)).isoformat()},
                 {"signal": "hiring", "headline": "posting", "date": TODAY.isoformat()}]}}
    assert [x["headline"] for x in tt.card_signals(entry, TODAY)] == ["New CFO", "Posting"]
    assert tt.strength(entry, TODAY) == 2
    assert tt.strength({"saved": {"signals": entry["saved"]["signals"]}}, TODAY) == 1
    assert tt.strength({}, TODAY) == 0


def test_research_never_overwrites_saved_details(tt, tmp_path):
    state = _top(tt)
    tt.save_details(state, [{"name": "Company 0 Logistics", "people": [_person()]}], TODAY)
    from tm_targets import load_state, save_state
    save_state(state, tmp_path)
    key = state["top"][0]["key"]
    assert tt.store_research(tmp_path, key, {"people": [], "checked": NOW.isoformat()})
    back = load_state(tmp_path)["top"][0]
    assert back["saved"]["people"][0]["name"] == "Dana Reyes"
    assert tt.top_detail(load_state(tmp_path))[0]["saved"]["people"][0]["email"]


def test_research_prompt_asks_for_heavy_signals_and_own_postings(tt):
    p = tt.research_prompt("Acme Staffing", TODAY)
    assert "heavy ones" in p and "own open job postings" in p


def test_contact_line_links_email_phone_and_flags_do_not_call(tt):
    html = tt._contact_line(tt.clean_saved({"people": [_person()]}, TODAY)["people"][0])
    assert 'href="mailto:dana.reyes@company0.com"' in html
    assert 'href="tel:2125550101"' in html and "do not call" in html
    assert tt._contact_line({"name": "X", "title": "Y"}) == ""


def test_connector_and_api_know_the_top_actions():
    api = (ROOT / "flowdrip_app.py").read_text(encoding="utf-8")
    mcp = (ROOT / "mcp_server" / "dripdrop_mcp.py").read_text(encoding="utf-8")
    assert 'action in ("top", "top_save")' in api and "save_details(" in api
    assert "action='top_save'" in mcp and '"action": "top_save"' in mcp
