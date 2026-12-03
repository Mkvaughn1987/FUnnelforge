"""Referrals (tm_referrals, ThriveModal 2026-12-03): who sent whom, the warm
intro, the $200 thank-you on My Day, and no reward ever written into
outreach."""
import inspect
from datetime import date

import pytest

import tm_referrals as tf
import tm_working as tw


def _raw(**kw):
    r = {"referrer": {"name": "Jane Client", "company": "Acme Freight",
                      "email": "jane@acme.com"},
         "prospect": {"name": "Bob Lee", "title": "COO", "company": "Lee Logistics",
                      "email": "Bob@LeeLogistics.com"},
         "note": "Jane mentioned us at lunch"}
    r.update(kw)
    return r


# ── The record ───────────────────────────────────────────────────────────

def test_clean_splits_names_and_needs_both_people():
    r, err = tf.clean(_raw())
    assert err == ""
    assert r["prospect"]["first_name"] == "Bob" and r["prospect"]["last_name"] == "Lee"
    assert r["prospect"]["email"] == "bob@leelogistics.com"
    assert r["status"] == "new" and r["good"] is False
    assert r["thanks"] == {"status": "none", "amount": 200, "how": "Gift card",
                           "sent_on": ""}
    assert r["date"] == date.today().isoformat()
    assert tf.clean(_raw(referrer={}))[1] == "Add who referred them."
    assert "name or email" in tf.clean(_raw(prospect={"title": "COO"}))[1]
    assert "doesn't look like an email" in tf.clean(
        _raw(prospect={"name": "Bob", "email": "nope"}))[1]
    assert tf.clean(_raw(status="bogus"))[0]["status"] == "new"


def test_thanks_owed_for_a_good_one_meeting_or_client_not_otherwise():
    for kw, owed in ((dict(good=True), True), (dict(status="meeting"), True),
                     (dict(status="client"), True), (dict(status="talking"), False),
                     (dict(status="not_fit"), False)):
        r, _ = tf.clean(_raw(**kw))
        assert (r["thanks"]["status"] == "owed") is owed, kw


@pytest.fixture
def ref_env(isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    return fa


def test_add_files_the_prospect_on_the_referrals_list(ref_env):
    fa = ref_env
    r, err = tf.add(None, _raw())
    assert err == "" and tf.load()[0]["id"] == r["id"]
    lists = fa.list_saved_contact_lists()
    assert "Referrals" in lists
    rows = fa.load_contacts(lists["Referrals"])
    assert [c["email"] for c in rows] == ["bob@leelogistics.com"]
    tf.add(None, _raw())                       # same person again: not duplicated
    assert len(fa.load_contacts(lists["Referrals"])) == 1


def test_update_status_owes_then_thank_then_undo(ref_env):
    r, _ = tf.add(None, _raw())
    r, err = tf.update(None, r["id"], {"status": "meeting"})
    assert err == "" and r["thanks"]["status"] == "owed"
    assert tf.update(None, r["id"], {"status": "nope"})[1].startswith("status must be")
    assert tf.update(None, "ref_missing", {"good": True})[1] == "no referral with that id"
    r, _ = tf.mark_thanked(None, r["id"])
    assert r["thanks"]["status"] == "sent" and r["thanks"]["amount"] == 200
    assert r["thanks"]["sent_on"] == date.today().isoformat()
    # Sent stays sent even if the status later drops.
    r, _ = tf.update(None, r["id"], {"status": "not_fit"})
    assert r["thanks"]["status"] == "sent"
    r, _ = tf.mark_thanked(None, r["id"], undo=True)
    assert r["thanks"]["status"] == "none"
    t = tf.totals(tf.load())
    assert t["referrals"] == 1 and t["thanks_sent"] == 0


# ── My Day ───────────────────────────────────────────────────────────────

def test_my_day_shows_the_thank_you_until_it_is_ticked(ref_env):
    fa = ref_env
    r, _ = tf.add(None, _raw(good=True))
    tasks = [t for t in fa.build_drip_tasks() if t["id"].startswith("referral::")]
    assert len(tasks) == 1
    t = tasks[0]
    assert t["channel"] == "task" and t["sequence"] == "Referral thank-yous"
    assert t["name"] == "Thank Jane Client personally"
    assert "$200 gift card" in t["company"] and "Bob Lee" in t["role"]
    assert fa.build_drip_tasks(target_date=date(2099, 1, 2)) == [] or not any(
        x["id"].startswith("referral::") for x in fa.build_drip_tasks(date(2099, 1, 2)))
    # Ticked on My Day -> recorded as sent on the referral itself.
    fa.save_outcomes({t["id"]: {"result": "done", "date": date.today().isoformat()}})
    assert not [x for x in fa.build_drip_tasks() if x["id"].startswith("referral::")]
    assert tf.find(None, r["id"])["thanks"]["status"] == "sent"
    # Undo on the Referrals page clears the tick so it comes back.
    tf.mark_thanked(None, r["id"], undo=True)
    assert t["id"] not in fa.load_outcomes()
    assert [x["id"] for x in fa.build_drip_tasks() if x["id"].startswith("referral::")] == [t["id"]]


def test_no_referral_tasks_outside_thrivemodal(ref_env, monkeypatch):
    fa = ref_env
    tf.add(None, _raw(good=True))
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: False)
    assert not [x for x in fa.build_drip_tasks() if x["id"].startswith("referral::")]


# ── Warm intro ───────────────────────────────────────────────────────────

def test_referral_sequence_is_hidden_from_the_picker():
    assert "referral" not in tw.keys()
    assert "referral" not in [q["key"] for q in tw.load_sequences()]
    assert tw.resolve_key("referral") == ""
    seq = tw.sequence("referral")
    assert seq and seq["hidden"] and seq["draft"]
    emails = [s for s in seq["steps"] if s["type"] == "email"]
    assert emails[0]["subject"] == "{ReferredBy} suggested I reach out"
    assert emails[0]["body"].startswith("Hi {{first_name}},\n\n{ReferredBy} suggested I reach out")
    for st in seq["steps"]:
        assert not tw.mentions_referral_reward(st.get("body") or "")


def test_intro_campaign_names_the_referrer_and_ignores_saved_edits(ref_env, monkeypatch):
    monkeypatch.setattr(tw, "saved_emails", lambda: {"referral": {"1": {
        "subject": "Ann suggested I reach out", "body": "Hi {FirstName}, Ann said hi."}}})
    r, _ = tf.add(None, _raw())
    camp = tf.intro_campaign("tester@example.com", r, date.today())
    assert camp["name"] == "Referral - Bob Lee (from Jane)"
    em = [s for s in camp["emails"] if s.get("channel") == "email"]
    assert em[0]["subject"] == "Jane suggested I reach out"
    assert "Jane suggested I reach out" in em[0]["body"]
    assert "{FirstName}" in em[0]["body"]
    assert not any("{ReferredBy}" in (s.get("subject", "") + s.get("body", ""))
                   for s in camp["emails"])
    assert "Ann" not in em[0]["body"]


def test_start_intro_holds_every_email_for_approval(ref_env, monkeypatch):
    fa = ref_env
    captured = {"items": None}

    class _StubFFC:
        def add_to_queue(self, items, queue_path=None):
            captured["items"] = (captured["items"] or []) + list(items)
    monkeypatch.setattr(fa, "_FUNNELFORGE_OK", True)
    monkeypatch.setattr(fa, "_ffc", _StubFFC())
    monkeypatch.setattr(fa, "load_dnc", lambda: [])
    monkeypatch.setattr(fa, "load_responded", lambda: [])
    monkeypatch.setattr(fa, "load_client_blocklist", lambda: [])
    monkeypatch.setattr(fa, "_load_company_profile", lambda: {})
    monkeypatch.setattr(fa, "_load_signature_text", lambda: "Mike")
    monkeypatch.setattr(fa, "validate_contact_emails", lambda c: (c, []))
    monkeypatch.setattr(fa, "is_on_dnc", lambda e: False)
    monkeypatch.setattr(tw, "start_line_worker", lambda o: None)
    r, _ = tf.add(None, _raw())
    name, n, err = tf.start_intro("tester@example.com", r["id"])
    assert err == "" and n == 3 and captured["items"] is None
    assert [w["subject"] for w in tw.waiting()][0] == "Jane suggested I reach out"
    got = tf.find(None, r["id"])
    assert got["campaign"] == name and got["status"] == "talking"
    assert "already started" in tf.start_intro("tester@example.com", r["id"])[2]
    r2, _ = tf.add(None, _raw(prospect={"name": "No Email"}))
    assert "email" in tf.start_intro("tester@example.com", r2["id"])[2]


# ── Never a reward in outreach ───────────────────────────────────────────

@pytest.mark.parametrize("text, bad", [
    ("We pay a referral bonus for every intro.", True),
    ("Refer a friend and get a $200 gift card!", True),
    ("Ask about our referral program.", True),
    ("We'll pay a finder's fee.", True),
    ("We pay you for every referral you send.", True),
    ("Jane suggested I reach out.", False),
    ("Most of our clients come to us by referral.", False),
    ("Who handles takeoffs on your team right now?", False),
])
def test_referral_reward_pattern(text, bad):
    assert tw.mentions_referral_reward(text) is bad


def test_ai_line_with_a_reward_falls_back():
    line, state = tw.check_line("Ask about our referral bonus for clients", 30,
                                fallback="Fallback line.")
    assert (line, state) == ("Fallback line.", tw.LINE_FALLBACK)


def test_tm_ai_emails_drop_reward_lines():
    import flowdrip_app as fa
    body = ("Hi {FirstName},<br><br>We place great people.<br><br>"
            "Refer a friend and we'll send you a gift card.<br><br>Mike")
    out = fa._tm_drop_unbacked_lines(body, has_attachment=False)
    assert "gift card" not in out and "We place great people." in out


def test_rule_is_in_the_playbook_and_prompts():
    import flowdrip_app as fa
    import tm_prompts as tp
    assert "referral reward" in fa._TM_DEF_FORBIDDEN
    assert any("referral reward" in r for r in tp.STANDING_RULES)
    assert "referral" in tw._SYSTEM


# ── Wiring ───────────────────────────────────────────────────────────────

def test_sidebar_row_is_thrivemodal_only():
    import flowdrip_app as fa
    assert fa._TM_NAV_PAGES["referrals"] == "tm_referrals"
    assert fa.SIDEBAR_PAGE_ROW["tm_referrals"] == "referrals"
    assert fa.SIDEBAR_TITLES["tm_referrals"] == "Referrals"
    assert "referrals" in fa._SIDEBAR_ICONS
    router = inspect.getsource(fa.render_page)
    assert 'elif page == "tm_referrals" and _is_thrivemodal():' in router


def test_mcp_tool_and_client_method_exist():
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    src = (root / "mcp_server/dripdrop_mcp.py").read_text(encoding="utf-8")
    names = [n.name for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.AsyncFunctionDef)]
    assert "tm_referrals" in names
    assert '"never offers a reward up front' in src
    client = (root / "mcp_server/dripdrop_client.py").read_text(encoding="utf-8")
    assert '_tm_get("referrals"' in client and '_tm_post("referrals"' in client


@pytest.fixture
def rapi(ref_env, monkeypatch, tmp_path):
    fa = ref_env
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    monkeypatch.setattr(fa, "_api_keys_path", lambda: tmp_path / "keys.json")
    app = FastAPI()
    app.get("/api/v1/tm/referrals")(fa.api_tm_referrals)
    app.post("/api/v1/tm/referrals")(fa.api_tm_referrals_update)
    key = fa._mint_api_key("tester@example.com")
    return TestClient(app), {"X-API-Key": key}


def test_api_add_update_thank_list_delete(rapi):
    c, h = rapi
    assert c.get("/api/v1/tm/referrals").status_code == 401
    r = c.post("/api/v1/tm/referrals", headers=h, json=dict(_raw(), action="add"))
    assert r.status_code == 200, r.text
    rid = r.json()["referral"]["id"]
    r = c.post("/api/v1/tm/referrals", headers=h,
               json={"action": "update", "id": rid, "status": "client"})
    assert r.json()["referral"]["thanks"]["status"] == "owed"
    d = c.get("/api/v1/tm/referrals?status=owed", headers=h).json()
    assert d["count"] == 1 and d["totals"]["thanks_owed"] == 1
    r = c.post("/api/v1/tm/referrals", headers=h,
               json={"action": "thank", "id": rid, "amount": 200})
    assert r.json()["referral"]["thanks"]["status"] == "sent"
    d = c.get("/api/v1/tm/referrals", headers=h).json()
    assert d["totals"]["thanks_sent"] == 1 and d["totals"]["thanks_sent_amount"] == 200
    assert c.post("/api/v1/tm/referrals", headers=h,
                  json={"action": "explode"}).status_code == 400
    assert c.post("/api/v1/tm/referrals", headers=h,
                  json={"action": "update", "id": "ref_x", "good": True}).status_code == 404
    assert c.post("/api/v1/tm/referrals", headers=h,
                  json={"action": "delete", "id": rid}).status_code == 400
    assert c.post("/api/v1/tm/referrals", headers=h,
                  json={"action": "delete", "id": rid, "confirm": True}).status_code == 200
    assert c.get("/api/v1/tm/referrals", headers=h).json()["count"] == 0
