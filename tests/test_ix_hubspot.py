"""HubSpot connection (2026-12-03): pull contacts into a saved list, push
sent emails / replies / calls / LinkedIn to HubSpot timelines through an
idempotent ledger. No network: the transport is replaced by a fake."""
import json
import os
import sys
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qs

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ix_hubspot as hs

# Built at runtime so secret scanners do not flag this fake token.
TOKEN = "-".join(["pat", "na1", "11111111", "2222", "3333", "4444", "5555deadbeef"])


class FakeHubSpot:
    """Answers the handful of endpoints ix_hubspot uses."""

    def __init__(self, contacts=(), companies=None, owners=(), existing=()):
        self.contacts = list(contacts)
        self.companies = companies or {}
        self.owners = list(owners)
        self.existing = {e: str(i) for i, e in enumerate(existing, start=500)}
        self.calls = []
        self.created = []
        self.associations = []
        self.fail_429 = 0
        self.page_size = 2
        self._next = 9000

    def _id(self):
        self._next += 1
        return str(self._next)

    def __call__(self, method, url, headers, data, timeout):
        assert headers["Authorization"] == "Bearer " + TOKEN
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        body = json.loads(data) if data else None
        self.calls.append((method, u.path, q, body))
        if self.fail_429:
            self.fail_429 -= 1
            return 429, {"Retry-After": "3"}, b'{"message":"slow down"}'
        p = u.path
        if p == "/crm/v3/objects/contacts" and method == "GET":
            return self._page(self.contacts, q.get("after"))
        if p == "/crm/v3/objects/contacts/search":
            f = body["filterGroups"][0]["filters"][0]
            if f["propertyName"] == "email":
                cid = self.existing.get(f["value"])
                return self._ok({"results": [{"id": cid}] if cid else []})
            rows = [c for c in self.contacts
                    if c["properties"].get("hubspot_owner_id") == f["value"]]
            return self._page(rows, body.get("after"))
        if p == "/crm/v3/objects/contacts" and method == "POST":
            cid = self._id()
            self.existing[body["properties"]["email"]] = cid
            self.created.append(("contacts", body["properties"]))
            return self._ok({"id": cid})
        if p == "/crm/v3/objects/companies/batch/read":
            res = [{"id": i["id"], "properties": self.companies[i["id"]]}
                   for i in body["inputs"] if i["id"] in self.companies]
            return self._ok({"results": res})
        if p == "/crm/v3/owners":
            return self._ok({"results": self.owners})
        if p.startswith("/crm/v3/objects/") and method == "POST":
            obj = p.rsplit("/", 1)[1]
            self.created.append((obj, body["properties"]))
            return self._ok({"id": self._id()})
        if p.startswith("/crm/v4/objects/") and method == "PUT":
            self.associations.append(p)
            return self._ok({})
        return 404, {}, b'{"message":"nope"}'

    def _ok(self, payload):
        return 200, {}, json.dumps(payload).encode()

    def _page(self, rows, after):
        start = int(after or 0)
        chunk = rows[start:start + self.page_size]
        out = {"results": chunk}
        if start + self.page_size < len(rows):
            out["paging"] = {"next": {"after": str(start + self.page_size)}}
        return self._ok(out)


def _c(i, email, owner="1", company_id=None, **extra):
    props = {"email": email, "firstname": f"F{i}", "lastname": f"L{i}",
             "jobtitle": "Owner", "phone": "555-0100", "hubspot_owner_id": owner}
    if company_id:
        props["associatedcompanyid"] = company_id
    props.update(extra)
    return {"id": str(i), "properties": props}


@pytest.fixture
def fake(monkeypatch):
    f = FakeHubSpot()
    sleeps = []
    monkeypatch.setattr(hs, "_transport", f)
    monkeypatch.setattr(hs, "_sleep", lambda s: sleeps.append(s))
    f.sleeps = sleeps
    return f


@pytest.fixture
def ud(tmp_path):
    d = tmp_path / "users" / "mike_at_x_com"
    d.mkdir(parents=True)
    (d / "dripdrop_config.json").write_text(json.dumps({hs.K_TOKEN: TOKEN}))
    return d


# ── HTTP ──────────────────────────────────────────────────────────────────

def test_429_waits_for_retry_after_then_succeeds(fake):
    fake.fail_429 = 2
    fake.owners = [{"id": 7, "firstName": "Hunter", "lastName": "T", "email": "H@x.com"}]
    owners = hs.list_owners(TOKEN)
    assert owners == [{"id": "7", "name": "Hunter T", "email": "h@x.com"}]
    assert fake.sleeps == [3.0, 3.0]


def test_429_gives_up_after_retries(fake):
    fake.fail_429 = 99
    with pytest.raises(hs.HubSpotError) as e:
        hs.list_owners(TOKEN)
    assert e.value.status == 429
    assert len(fake.sleeps) == 4


def test_no_token_never_calls_hubspot(fake, tmp_path):
    with pytest.raises(hs.HubSpotError):
        hs._request("", "GET", "/crm/v3/owners")
    assert hs.test_connection("")["ok"] is False
    d = tmp_path / "u"
    d.mkdir()
    assert hs.sync_user(d) == {"skipped": "no token"}
    assert hs.queue_log(d, {"key": "call:1", "kind": "call", "email": "a@b.com"}) is False
    assert hs.log_call("a@b.com", "connected", user_dir=d, kick=False) is False
    assert fake.calls == []


def test_bad_token_message_never_contains_the_token(monkeypatch):
    monkeypatch.setattr(hs, "_transport", lambda *a: (
        401, {}, json.dumps({"message": "token " + TOKEN + " bad"}).encode()))
    with pytest.raises(hs.HubSpotError) as e:
        hs._request(TOKEN, "GET", "/x")
    assert TOKEN not in str(e.value)
    assert hs.test_connection(TOKEN)["ok"] is False


def test_mask_token():
    assert hs.mask_token(TOKEN) == "pat-…beef"
    assert hs.mask_token("") == ""


# ── Pull ──────────────────────────────────────────────────────────────────

def test_pull_pages_dedupes_and_skips_dnc(fake):
    fake.contacts = [
        _c(1, "Ann@Acme.com", company_id="11"),
        _c(2, "bob@acme.com", company_id="11"),
        _c(3, "ann@acme.com"),                       # duplicate email
        _c(4, ""),                                   # no email
        _c(5, "x@blocked.com"),
    ]
    fake.companies = {"11": {"name": "Acme Builders", "domain": "acme.com",
                             "industry": "CONSTRUCTION", "numberofemployees": "80"}}
    dnc = hs._dnc_checker([{"email": "@blocked.com"}])
    rows, stats = hs.pull_contacts(TOKEN, is_dnc=dnc)
    assert [r["email"] for r in rows] == ["ann@acme.com", "bob@acme.com"]
    assert stats == {"fetched": 5, "no_email": 1, "duplicate": 1, "dnc": 1,
                     "kept": 2, "companies": 1}
    a = rows[0]
    assert a["company"] == "Acme Builders" and a["company_domain"] == "acme.com"
    assert a["industry"] == "Construction" and a["company_id"] == "hs:11"
    assert a["phone_office"] == "555-0100"
    gets = [c for c in fake.calls if c[1] == "/crm/v3/objects/contacts"]
    assert len(gets) == 3                         # 5 rows, 2 per page


def test_pull_one_owner_uses_search(fake):
    fake.contacts = [_c(1, "a@x.com", owner="7"), _c(2, "b@x.com", owner="8")]
    rows, _ = hs.pull_contacts(TOKEN, owner_id="7")
    assert [r["email"] for r in rows] == ["a@x.com"]
    assert any(c[1] == "/crm/v3/objects/contacts/search" for c in fake.calls)


def test_pretty_industry_and_linkedin():
    assert hs.pretty_industry("STAFFING_AND_RECRUITING") == "Staffing and Recruiting"
    assert hs.pretty_industry("") == ""
    rec = hs.map_contact(_c(1, "a@x.com", hs_linkedin_url="https://linkedin.com/in/a"))
    assert rec["linkedin"] == "https://linkedin.com/in/a"
    assert hs.map_contact(_c(2, "a@x.com", linkedinbio="loves golf"))["linkedin"] == ""


def test_import_writes_a_merged_hubspot_list(fake, with_user, monkeypatch):
    import flowdrip_app as fa
    ud = fa._user_dir()
    ud.mkdir(parents=True, exist_ok=True)
    (ud / "dripdrop_config.json").write_text(json.dumps({hs.K_TOKEN: TOKEN}))
    monkeypatch.setattr(fa, "load_dnc", lambda: [{"email": "no@x.com"}])
    fake.owners = [{"id": "7", "firstName": "Mike", "lastName": "V", "email": "m@x.com"}]
    fake.contacts = [_c(1, "a@x.com", owner="7"), _c(2, "no@x.com", owner="7")]
    res = hs.import_contacts(ud, owner="Mike V")
    assert res["list"] == "HubSpot - Mike V" and res["added"] == 1 and res["dnc"] == 1
    fake.contacts.append(_c(3, "b@x.com", owner="7"))
    res = hs.import_contacts(ud, owner="m@x.com")
    assert res["added"] == 1 and res["updated"] == 0
    rows = fa.load_contacts(fa.list_saved_contact_lists()["HubSpot - Mike V"])
    assert [r["email"] for r in rows] == ["a@x.com", "b@x.com"]
    assert hs.load_state(ud)["contact_ids"]["a@x.com"] == "1"
    assert "error" in hs.import_contacts(ud, owner="nobody")


# ── Push ──────────────────────────────────────────────────────────────────

def _sent(ud, items):
    (ud / "scheduled_queue.json").write_text(json.dumps(items))


def test_sync_logs_sent_emails_once(fake, ud):
    fake.existing = {"a@x.com": "500"}
    now = datetime.now().isoformat()
    _sent(ud, [
        {"id": "q1", "status": "sent", "sent_at": now, "to": "a@x.com",
         "subject": "Hi", "body": "<p>Hello</p>", "campaign": "C"},
        {"id": "q2", "status": "pending", "to": "a@x.com"},
        {"id": "q3", "status": "sent", "sent_at": now, "to": "nobody@x.com",
         "subject": "Hi", "body": "plain"},
    ])
    r = hs.sync_user(ud)
    assert r["logged"]["email"] == 1 and r["not_in_hubspot"] == 1
    assert fake.created == [("emails", fake.created[0][1])]
    props = fake.created[0][1]
    assert props["hs_email_direction"] == "EMAIL" and props["hs_email_html"] == "<p>Hello</p>"
    assert fake.associations == ["/crm/v4/objects/emails/9001/associations/default/contacts/500"]
    n = len(fake.calls)
    r2 = hs.sync_user(ud)
    assert r2["logged"]["email"] == 0
    # The miss is cached: the second pass makes no HubSpot calls at all.
    assert len(fake.calls) == n


def test_old_sends_before_the_backfill_window_are_left_alone(fake, ud):
    fake.existing = {"a@x.com": "500"}
    old = (datetime.now() - timedelta(days=60)).isoformat()
    _sent(ud, [{"id": "q1", "status": "sent", "sent_at": old, "to": "a@x.com"}])
    assert hs.sync_user(ud)["logged"]["email"] == 0
    assert fake.created == []


def test_replies_log_as_incoming(fake, ud):
    fake.existing = {"r@x.com": "501"}
    (ud / "Campaigns").mkdir()
    (ud / "Campaigns" / "responded.json").write_text(json.dumps([
        {"email": "r@x.com", "subject": "Hi", "reply_body": "Sure, call me",
         "replied_at": datetime.now().isoformat(timespec="seconds")}]))
    assert hs.sync_user(ud)["logged"]["reply"] == 1
    assert fake.created[0][1]["hs_email_direction"] == "INCOMING_EMAIL"
    assert hs.sync_user(ud)["logged"]["reply"] == 0


def test_calls_and_linkedin_queue_then_log_once(fake, ud):
    fake.existing = {"a@x.com": "500"}
    assert hs.log_call("A@x.com", "vm", note="left msg", task_id="t1",
                       user_dir=ud, kick=False)
    assert hs.log_call("a@x.com", "vm", task_id="t1", user_dir=ud, kick=False)  # dup
    assert hs.log_linkedin("a@x.com", "connect", task_id="t2", user_dir=ud, kick=False)
    assert len(hs.load_state(ud)["pending"]) == 2
    r = hs.sync_user(ud)
    assert r["logged"] == {"email": 0, "reply": 0, "call": 1, "linkedin": 1}
    kinds = [k for k, _ in fake.created]
    assert kinds == ["calls", "notes"]
    call = fake.created[0][1]
    assert call["hs_call_title"] == "Call: Left voicemail"
    assert "left msg" in call["hs_call_body"]
    st = hs.load_state(ud)
    assert st["pending"] == [] and set(st["logged"]) == {"call:t1", "linkedin:t2"}
    # Logged already: queueing it again does nothing.
    hs.log_call("a@x.com", "vm", task_id="t1", user_dir=ud, kick=False)
    assert hs.load_state(ud)["pending"] == []


def test_missing_contact_created_only_when_switched_on(fake, ud):
    hs.log_call("new@x.com", "connected", task_id="t9", user_dir=ud, kick=False)
    assert hs.sync_user(ud)["not_in_hubspot"] == 1
    assert hs.load_state(ud)["pending"]                       # still waiting
    cfg = json.loads((ud / "dripdrop_config.json").read_text())
    cfg[hs.K_CREATE] = True
    (ud / "dripdrop_config.json").write_text(json.dumps(cfg))
    assert hs.sync_user(ud)["logged"]["call"] == 1
    assert ("contacts", {"email": "new@x.com", "firstname": "", "lastname": ""}) in fake.created


def test_logging_switched_off_is_respected(fake, ud):
    cfg = {hs.K_TOKEN: TOKEN, hs.K_LOG["email"]: False, hs.K_LOG["call"]: False}
    (ud / "dripdrop_config.json").write_text(json.dumps(cfg))
    _sent(ud, [{"id": "q1", "status": "sent", "sent_at": datetime.now().isoformat(),
                "to": "a@x.com"}])
    assert hs.log_call("a@x.com", "vm", user_dir=ud, kick=False) is False
    hs.sync_user(ud)
    assert fake.created == []


def test_a_hubspot_failure_is_recorded_and_retried(fake, ud, monkeypatch):
    fake.existing = {"a@x.com": "500"}
    hs.log_call("a@x.com", "vm", task_id="t1", user_dir=ud, kick=False)
    real = fake.__call__

    def broken(method, url, headers, data, timeout):
        if "/objects/calls" in url:
            return 400, {}, b'{"message":"bad property"}'
        return real(method, url, headers, data, timeout)
    monkeypatch.setattr(hs, "_transport", broken)
    r = hs.sync_user(ud)
    assert r["failed"] == 1
    st = hs.load_state(ud)
    assert st["pending"][0]["attempts"] == 1 and "bad property" in st["errors"][0]["error"]
    monkeypatch.setattr(hs, "_transport", fake)
    assert hs.sync_user(ud)["logged"]["call"] == 1


def test_status_never_carries_the_token(ud):
    st = hs.status(ud)
    assert st["connected"] is True and st["token_hint"] == "pat-…beef"
    assert TOKEN not in json.dumps(st)


# ── API + connector ───────────────────────────────────────────────────────

@pytest.fixture
def api(isolated_appdata, with_user, monkeypatch, tmp_path, fake):
    import flowdrip_app as fa
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    monkeypatch.setattr(fa, "_api_keys_path", lambda: tmp_path / "keys.json")
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    monkeypatch.setattr(fa, "_switch_to_user_paths", lambda *a, **k: None)
    app = FastAPI()
    app.get("/api/v1/tm/hubspot")(fa.api_tm_hubspot)
    app.post("/api/v1/tm/hubspot")(fa.api_tm_hubspot_action)
    key = fa._mint_api_key("tester@example.com")
    return {"c": TestClient(app), "h": {"X-API-Key": key}, "fa": fa}


def test_api_connect_status_and_no_token_leak(api, fake):
    c, h = api["c"], api["h"]
    assert c.get("/api/v1/tm/hubspot").status_code == 401
    assert c.get("/api/v1/tm/hubspot", headers=h).json()["connected"] is False
    assert c.post("/api/v1/tm/hubspot", headers=h,
                  json={"action": "sync"}).status_code == 400
    r = c.post("/api/v1/tm/hubspot", headers=h, json={"action": "connect", "token": TOKEN})
    assert r.status_code == 200 and TOKEN not in r.text
    st = c.get("/api/v1/tm/hubspot", headers=h)
    assert st.json()["connected"] is True and TOKEN not in st.text
    r = c.post("/api/v1/tm/hubspot", headers=h,
               json={"action": "settings", "create_missing": True, "log_emails": False})
    assert r.json()["create_missing"] is True and r.json()["email"] is False
    assert c.post("/api/v1/tm/hubspot", headers=h,
                  json={"action": "settings", "bogus": 1}).status_code == 400
    assert c.post("/api/v1/tm/hubspot", headers=h, json={"action": "sync"}).status_code == 200
    assert c.post("/api/v1/tm/hubspot", headers=h,
                  json={"action": "disconnect"}).json() == {"connected": False}
    assert c.post("/api/v1/tm/hubspot", headers=h,
                  json={"action": "explode"}).status_code == 400


def test_api_off_thrivemodal_is_404(api, monkeypatch):
    monkeypatch.setattr(api["fa"], "_is_thrivemodal", lambda cfg=None: False)
    assert api["c"].get("/api/v1/tm/hubspot", headers=api["h"]).status_code == 404


def test_mcp_tool_and_client_method_exist():
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    src = (root / "mcp_server/dripdrop_mcp.py").read_text(encoding="utf-8")
    names = [n.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.AsyncFunctionDef)]
    assert "tm_hubspot" in names
    client = (root / "mcp_server/dripdrop_client.py").read_text(encoding="utf-8")
    assert "async def tm_hubspot" in client and '_tm_post("hubspot"' in client


def test_scheduler_and_settings_card_are_wired():
    import inspect
    import flowdrip_app as fa
    assert "_ixh.scheduler_tick()" in inspect.getsource(fa._start_server_scheduler)
    assert "_ixh.render_card(s, rf)" in inspect.getsource(fa.p_ai_settings)


def test_scheduler_tick_only_runs_connected_thrivemodal_users(tmp_path, monkeypatch):
    import flowdrip_app as fa
    base = tmp_path / "base"
    for name, cfg in (("a_at_x_com", {hs.K_TOKEN: TOKEN}), ("b_at_x_com", {}),
                      ("c_at_x_com", {hs.K_TOKEN: TOKEN, "arena": True})):
        d = base / "users" / name
        d.mkdir(parents=True)
        (d / "dripdrop_config.json").write_text(json.dumps(cfg))
    ran = []
    monkeypatch.setattr(fa, "_BASE_DATA_DIR", base)
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: not (cfg or {}).get("arena"))
    monkeypatch.setattr(fa, "_run_as_user", lambda email, fn, name=None: ran.append(email))
    assert hs.scheduler_tick(force=True) == 1
    assert ran == ["a@x.com"]


# ── Claude as the go-between (outbox + ack, no token) ─────────────────────

@pytest.fixture
def cud(tmp_path):
    d = tmp_path / "users" / "claude_at_x_com"
    d.mkdir(parents=True)
    (d / "dripdrop_config.json").write_text(json.dumps({hs.K_VIA_CLAUDE: True}))
    return d


def test_outbox_off_without_token_or_bridge(tmp_path):
    d = tmp_path / "u"
    d.mkdir()
    assert "error" in hs.outbox(d)
    assert hs.log_call("a@x.com", "vm", user_dir=d) is False


def test_outbox_lists_then_ack_clears(fake, cud):
    now = datetime.now().isoformat()
    _sent(cud, [
        {"id": "q1", "status": "sent", "sent_at": now, "to": "a@x.com",
         "subject": "Hi", "body": "<p>Hello <b>there</b></p>", "campaign": "C"},
        {"id": "q2", "status": "sent", "sent_at": now, "to": "b@x.com",
         "subject": "Yo", "body": "plain"},
    ])
    assert hs.log_call("a@x.com", "meeting", "Tue 2pm", task_id="t1", user_dir=cud)
    assert hs.status(cud)["via_claude"] is True
    ob = hs.outbox(cud)
    assert ob["waiting_total"] == 3 and not fake.calls  # never touches HubSpot itself
    by = {i["kind"]: i for i in ob["items"]}
    assert by["call"]["text"].startswith("Call: Meeting booked - Tue 2pm")
    email_a = next(i for i in ob["items"] if i["email"] == "a@x.com" and i["kind"] == "email")
    assert email_a["body"] == "Hello there" and "campaign: C" in email_a["text"]
    keys = {i["email"] + i["kind"]: i["key"] for i in ob["items"]}
    r = hs.ack(cud, [{"key": keys["a@x.comemail"], "status": "logged", "hubspot_id": "77"},
                     {"key": keys["b@x.comemail"], "status": "not_in_hubspot"},
                     {"key": keys["a@x.comcall"], "status": "failed", "error": "boom"},
                     {"key": "", "status": "logged"}])
    assert r["logged"] == 1 and r["not_in_hubspot"] == 1 and r["failed"] == 1
    assert r["ignored"]
    ob2 = hs.outbox(cud)
    assert [i["kind"] for i in ob2["items"]] == ["call"]  # failed comes back
    hs.ack(cud, [{"key": keys["a@x.comcall"], "status": "logged"}])
    assert hs.outbox(cud)["items"] == []
    st = hs.status(cud)
    assert st["logged_total"]["email"] == 1 and st["logged_total"]["call"] == 1
    assert st["outbox_waiting"] == 0


def test_bridge_never_runs_the_token_scheduler(tmp_path, monkeypatch, cud):
    assert hs.via_claude({hs.K_VIA_CLAUDE: True}) is True
    assert hs.via_claude({hs.K_VIA_CLAUDE: True, hs.K_TOKEN: "x"}) is False
    assert hs.is_active({}) is False


def test_api_via_claude_outbox_ack(api, fake):
    c, h = api["c"], api["h"]
    assert c.post("/api/v1/tm/hubspot", headers=h,
                  json={"action": "outbox"}).status_code == 400
    r = c.post("/api/v1/tm/hubspot", headers=h, json={"action": "via_claude", "on": True})
    assert r.json()["via_claude"] is True and r.json()["connected"] is True
    ob = c.post("/api/v1/tm/hubspot", headers=h, json={"action": "outbox", "limit": 5})
    assert ob.status_code == 200 and ob.json()["items"] == []
    assert c.post("/api/v1/tm/hubspot", headers=h,
                  json={"action": "ack", "results": []}).status_code == 400
    r = c.post("/api/v1/tm/hubspot", headers=h, json={"action": "via_claude", "on": False})
    assert r.json()["via_claude"] is False


def test_outbox_carries_contact_details_and_create_flag(fake, cud):
    (cud / "Contacts").mkdir()
    (cud / "Contacts" / "TM - Construction.csv").write_text(
        "Email,FirstName,LastName,Company,JobTitle,MobilePhone,WorkPhone,LinkedInPage\n"
        "a@x.com,Ann,Lee,Acme,COO,,555-1,https://linkedin.com/in/ann\n", encoding="utf-8")
    _sent(cud, [{"id": "q1", "status": "sent", "sent_at": datetime.now().isoformat(),
                 "to": "A@x.com", "subject": "Hi", "body": "x"}])
    ob = hs.outbox(cud)
    assert ob["create_missing_contacts"] is False and "do NOT create" in ob["how"]
    assert ob["items"][0]["contact"] == {"first_name": "Ann", "last_name": "Lee",
                                         "company": "Acme", "title": "COO",
                                         "phone": "555-1",
                                         "linkedin": "https://linkedin.com/in/ann"}
    cfg = json.loads((cud / "dripdrop_config.json").read_text())
    cfg[hs.K_CREATE] = True
    (cud / "dripdrop_config.json").write_text(json.dumps(cfg))
    ob = hs.outbox(cud)
    assert ob["create_missing_contacts"] is True and "CREATE it first" in ob["how"]


def test_outbox_kinds_filter(fake, cud):
    _sent(cud, [{"id": "q1", "status": "sent", "sent_at": datetime.now().isoformat(),
                 "to": "a@x.com", "subject": "Hi", "body": "x"}])
    hs.log_call("a@x.com", "connected", task_id="t9", user_dir=cud)
    assert hs.outbox(cud)["waiting_total"] == 2
    ob = hs.outbox(cud, kinds=["call"])
    assert [i["kind"] for i in ob["items"]] == ["call"] and ob["waiting_total"] == 1
