"""Deliverability & Compliance page (PERFORMANCE): pure report logic, DNS
parsing with an injected lookup, and the wiring into the sidebar/router."""
import inspect
from datetime import datetime

import tm_deliverability as dc

NOW = datetime(2026, 12, 7, 9, 0, 0)
TODAY = "2026-12-07"


def _src(**over):
    base = {
        "email": "rep@acme.io", "name": "Rep",
        "sender": {"email": "rep@acme.io", "provider": "google", "connected": True},
        "address": "1 Main St, Denver, CO 80202",
        "cap": 250, "nl_cap": 100,
        "mailboxes": [{"email": "rep@acme.io", "cap_today": 250,
                       "full_cap": 250, "paused": False, "warming": False}],
        "queue": [], "dnc": [],
    }
    base.update(over)
    return base


def _sent(to, when="2026-12-05T10:00:00", **extra):
    return {"status": "sent", "to": to, "sent_at": when, "campaign": "C", **extra}


GOOD_AUTH = {"spf": True, "dkim": True, "dmarc": "quarantine"}


def _by_key(report):
    return {c["key"]: c for c in report["checks"]}


def test_healthy_user_is_good():
    q = [_sent(f"p{i}@x.com") for i in range(100)]
    r = dc.user_report(_src(queue=q), TODAY, GOOD_AUTH, NOW)
    assert r["status"] == dc.OK and not r["issues"]
    assert r["sent30"] == 100 and r["people30"] == 100
    assert _by_key(r)["address"]["status"] == dc.OK


def test_blank_address_needs_action():
    r = dc.user_report(_src(address="", queue=[_sent("a@x.com")]), TODAY, GOOD_AUTH, NOW)
    assert r["status"] == dc.BAD
    assert r["issues"][0]["key"] == "address"
    assert "Company Profile" in r["issues"][0]["fix"]


def test_bounce_and_optout_rates_count_people_in_window():
    q = [_sent(f"p{i}@x.com") for i in range(50)]
    q += [_sent("p0@x.com")]                       # second email, same person
    q += [_sent("old@x.com", when="2026-09-01T10:00:00")]   # outside 30 days
    dnc = [{"email": "p1@x.com", "reason": "Bounced: 550 5.1.1 no such user",
            "added_at": "2026-12-05T11:00:00"},
           {"email": "p2@x.com", "source": "auto-opt-out",
            "added_at": "2026-12-05T11:00:00"},
           {"email": "o@x.com", "reason": "Bounced: 550",
            "added_at": "2026-08-01T00:00:00"}]
    r = dc.user_report(_src(queue=q, dnc=dnc), TODAY, GOOD_AUTH, NOW)
    assert r["people30"] == 50 and r["sent30"] == 51
    assert r["bounces"] == 1 and r["optouts"] == 1 and r["dnc_total"] == 3
    assert r["bounce_rate"] == 0.02
    assert _by_key(r)["bounce"]["status"] == dc.WARN
    assert _by_key(r)["optout_rate"]["status"] == dc.WARN


def test_today_counts_split_newsletters_from_campaign_sends():
    q = [_sent("a@x.com", when="2026-12-07T08:00:00"),
         _sent("b@x.com", when="2026-12-07T08:01:00", nl_rolling=True),
         {"status": "pending", "to": "c@x.com", "send_dt": "2026-12-08T09:00:00"}]
    r = dc.user_report(_src(queue=q), TODAY, GOOD_AUTH, NOW)
    assert (r["sent_today"], r["nl_today"], r["pending"]) == (1, 1, 1)


def test_one_mailbox_over_the_line_is_a_watch_item():
    r = dc.user_report(_src(cap=500, nl_cap=500, queue=[_sent("a@x.com")]),
                       TODAY, GOOD_AUTH, NOW)
    assert _by_key(r)["volume"]["status"] == dc.WARN
    two = [{"email": "a", "paused": False}, {"email": "b", "paused": False}]
    r = dc.user_report(_src(cap=500, nl_cap=500, mailboxes=two,
                            queue=[_sent("a@x.com")]), TODAY, GOOD_AUTH, NOW)
    assert _by_key(r)["volume"]["status"] == dc.OK


def test_user_with_no_mailbox_and_nothing_queued_is_not_sending():
    r = dc.user_report(_src(sender={"email": "", "provider": "", "connected": False},
                            address=""), TODAY, None, NOW)
    assert r["status"] == dc.UNKNOWN and not r["issues"]
    queued = [{"status": "pending", "to": "c@x.com"}]
    r = dc.user_report(_src(sender={"email": "", "provider": "", "connected": False},
                            queue=queued), TODAY, None, NOW)
    assert r["status"] == dc.BAD and r["issues"][0]["key"] == "mailbox"


def test_auth_checks_map_records_to_statuses():
    q = [_sent("a@x.com")]
    r = _by_key(dc.user_report(_src(queue=q), TODAY,
                               {"spf": False, "dkim": False, "dmarc": ""}, NOW))
    assert (r["spf"]["status"], r["dkim"]["status"], r["dmarc"]["status"]) == (
        dc.BAD, dc.WARN, dc.BAD)
    r = _by_key(dc.user_report(_src(queue=q), TODAY,
                               {"spf": True, "dkim": True, "dmarc": "none"}, NOW))
    assert r["dmarc"]["status"] == dc.WARN
    # A failed lookup is "could not check", never an accusation, and does
    # not drag an otherwise healthy user off Good.
    rep = dc.user_report(_src(queue=q), TODAY,
                         {"spf": None, "dkim": None, "dmarc": None}, NOW)
    assert _by_key(rep)["spf"]["status"] == dc.UNKNOWN
    assert rep["status"] == dc.OK


def test_personal_mailbox_is_flagged_and_never_looked_up():
    src = _src(sender={"email": "rep@gmail.com", "provider": "google", "connected": True},
               queue=[_sent("a@x.com")])
    assert dc.needs_lookup(src) is None
    r = dc.user_report(src, TODAY, None, NOW)
    assert _by_key(r)["domain"]["status"] == dc.WARN
    assert dc.needs_lookup(_src()) == ("acme.io", "google")


def test_dns_parsing_and_check_domain():
    assert dc.has_spf(['"v=spf1 include:_spf.google.com ~all"'])
    assert not dc.has_spf(['"google-site-verification=abc"'])
    assert dc.dmarc_policy(['"v=DMARC1; p=quarantine; rua=mailto:a@b.c"']) == "quarantine"
    assert dc.dmarc_policy(['"v=DMARC1"']) == "none"
    assert dc.dmarc_policy([]) == ""

    records = {"acme.io": ['"v=spf1 ~all"'],
               "_dmarc.acme.io": ['"v=DMARC1; p=reject"'],
               "google._domainkey.acme.io": ['"v=DKIM1; k=rsa; p=abc"']}
    asked = []

    def lookup(name):
        asked.append(name)
        return records.get(name, [])
    assert dc.check_domain("acme.io", "google", lookup) == {
        "spf": True, "dkim": True, "dmarc": "reject"}
    assert "selector1._domainkey.acme.io" not in asked
    assert dc.check_domain("acme.io", "microsoft", lookup)["dkim"] is False
    assert dc.check_domain("acme.io", "google", lambda n: None) == {
        "spf": None, "dkim": None, "dmarc": None}


def test_build_uses_the_cache_and_lists_missing_lookups():
    dc.clear_auth_cache()
    reports, missing = dc.build([_src(), _src(email="b@acme.io")], TODAY, NOW)
    assert missing == [("acme.io", "google")] and len(reports) == 2
    dc.fetch_auth("acme.io", "google", lambda n: ['"v=spf1"', '"v=DMARC1; p=reject"',
                                                  '"v=DKIM1; p=x"'])
    reports, missing = dc.build([_src(queue=[_sent("a@x.com")])], TODAY, NOW)
    assert missing == [] and reports[0]["auth_checked"]
    assert _by_key(reports[0])["spf"]["status"] == dc.OK
    dc.clear_auth_cache()


def test_page_is_wired_under_performance_for_thrivemodal_only():
    import flowdrip_app as fa
    rows = dict(fa.SIDEBAR_NAV)["PERFORMANCE"]
    assert ("deliverability", "Email Compliance", None) in rows
    assert fa._TM_NAV_PAGES["deliverability"] == "tm_deliverability"
    assert fa.SIDEBAR_PAGE_ROW["tm_deliverability"] == "deliverability"
    assert fa.SIDEBAR_TITLES["tm_deliverability"] == "Deliverability & Compliance"
    assert "deliverability" in fa._SIDEBAR_ICONS
    router = inspect.getsource(fa.render_page)
    assert 'elif page == "tm_deliverability" and _is_thrivemodal():' in router
    page = inspect.getsource(fa.p_tm_deliverability)
    assert "_is_tenant_admin(me)" in page and "_tenant_users(me)" in page
    # Teammates' files are read by path; the current user is never rebound.
    loader = inspect.getsource(fa._tm_deliv_source)
    assert "_resolve_user_root(email)" in loader
    assert "_CURRENT_USER_EMAIL.set" not in loader


def test_source_loader_reads_one_users_files(tmp_path, monkeypatch):
    import json
    import flowdrip_app as fa
    monkeypatch.setattr(fa, "_resolve_user_root", lambda email=None: tmp_path)
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    (tmp_path / "dripdrop_config.json").write_text(json.dumps({
        "gmail_refresh_token": "t", "gmail_email": "rep@acme.io",
        "company_address": "1 Main St", "daily_send_limit": 300}), encoding="utf-8")
    (tmp_path / "scheduled_queue.json").write_text(json.dumps(
        [{"status": "sent", "to": "a@x.com"}]), encoding="utf-8")
    src = fa._tm_deliv_source("rep@acme.io", "Rep")
    assert src["sender"] == {"email": "rep@acme.io", "provider": "google",
                             "connected": True}
    assert src["address"] == "1 Main St" and src["cap"] == 300
    assert len(src["queue"]) == 1 and src["dnc"] == []
    assert src["mailboxes"][0]["paused"] is False


def test_render_draws_team_table_for_admin_and_own_checklist_otherwise():
    from types import SimpleNamespace

    class _El:
        def __init__(self, log): self.log = log
        def style(self, *_a): return self
        def classes(self, *_a): return self
        def on(self, _evt, fn): return self
        def __enter__(self): return self
        def __exit__(self, *_a): return False

    class _FakeUI:
        def __init__(self): self.labels = []
        def element(self, _tag): return _El(self)
        def label(self, text=""):
            self.labels.append(str(text))
            return _El(self)

    _C = {k: "#000" for k in ("muted", "text_l", "card", "border", "surface",
                              "good", "teal", "warn", "danger")}
    dc.clear_auth_cache()
    me = _src(queue=[_sent("a@x.com")], address="")
    mate = _src(email="b@acme.io", name="Bea",
                sender={"email": "", "provider": "", "connected": False})
    asked = []

    def _draw(admin):
        ui, s = _FakeUI(), SimpleNamespace()
        dc.render(ui, _C, s, lambda: None, lambda: [me, mate], TODAY,
                  is_admin=admin, run_lookups=lambda pairs, done: asked.append(pairs))
        return " | ".join(ui.labels)

    text = _draw(True)
    assert "Everyone on the team" in text and "Bea" in text
    assert "Postal address in the footer" in text and "Needs action" in text
    assert asked and asked[0] == [("acme.io", "google")]
    text = _draw(False)
    assert "Everyone on the team" not in text
    assert "How every email is protected" in text
    for head, body in dc.SAFEGUARDS:
        assert head in text and body in text
    assert "Postal address in the footer" in text


def test_total_cap_is_the_limit_shown():
    r = dc.user_report(_src(cap=250, nl_cap=125, total_cap=250), TODAY, GOOD_AUTH, NOW)
    assert r["limit"] == 250
    r = dc.user_report(_src(cap=250, nl_cap=100), TODAY, GOOD_AUTH, NOW)
    assert r["limit"] == 350
