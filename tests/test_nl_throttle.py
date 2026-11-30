"""Throttled, rolling newsletter enrolment (Mike, 2026-11-30: "send the
emails over a full week so we don't overload anything - please throttle
them"; start Dec 1 and roll at the daily cap)."""
import json
from datetime import date

import flowdrip_app as fa


def _nl(n_issues=3):
    dates = ["2026-12-01", "2027-01-01", "2027-02-01"][:n_issues]
    return {"name": "ThriveModal Construction Note", "evergreen_only": True,
            "market_analysis": True, "status": "active", "contacts": [],
            "start_date": "2026-12-01",
            "emails": [{"name": f"Issue {i+1}", "subject": f"S{i+1}", "body": "<p>x</p>",
                        "fixed_date": d, "time": "9:00 AM", "step_type": "email_auto"}
                       for i, d in enumerate(dates)]}


def test_plan_fills_each_day_up_to_the_cap():
    base = date(2026, 12, 1)                      # a Tuesday
    load = {base: 8, date(2026, 12, 2): 10}
    off = fa._nl_plan_offsets(base, [f"p{i}@x.com" for i in range(14)],
                              load=load, cap=10)
    # Tue has 2 seats, Wed is full, Thu and Fri take 10 and 2.
    assert [off[f"p{i}@x.com"] for i in range(14)] == [0, 0] + [2] * 10 + [3, 3]


def test_plan_skips_weekends():
    base = date(2026, 12, 4)                      # a Friday
    off = fa._nl_plan_offsets(base, ["a@x.com", "b@x.com"], load={}, cap=1)
    assert off == {"a@x.com": 0, "b@x.com": 1}
    assert fa._add_business_days(base, 1) == date(2026, 12, 7)   # Monday


def test_bulk_enroll_skips_and_queues_one_issue_throttled(monkeypatch):
    nl = _nl()
    nl["contacts"] = [{"email": "old@x.com"}]
    saved, queued = [], []
    monkeypatch.setattr(fa, "is_on_dnc", lambda e: e == "dnc@x.com")
    monkeypatch.setattr(fa, "_emails_mid_campaign", lambda: {"busy@x.com"})
    monkeypatch.setattr(fa, "save_campaign", lambda c: saved.append(len(c["contacts"])))
    monkeypatch.setattr(fa, "_user_today", lambda cfg=None: date(2026, 11, 30))
    monkeypatch.setattr(fa, "_nl_day_load", lambda: {})
    monkeypatch.setattr(fa, "_nl_daily_cap", lambda: 2)
    monkeypatch.setattr(fa, "_invalidate_queue_cache", lambda: None)

    def _q(camp, start_step=0, only_step=None, day_offsets=None, extra=None):
        queued.append((start_step, only_step, dict(day_offsets), extra,
                       [c["email"] for c in camp["contacts"]]))
        return len(camp["contacts"])
    monkeypatch.setattr(fa, "queue_campaign_emails", _q)
    people = [{"email": e} for e in ("A@x.com", "b@x.com", "c@x.com", "old@x.com",
                                    "dnc@x.com", "busy@x.com", "", "a@x.com")]
    t = fa.enroll_contacts_in_newsletter(people, nl)
    assert t["enrolled"] == 3 and t["queued"] == 3
    assert t["skipped_dnc"] == 1 and t["skipped_in_campaign"] == 1
    assert t["skipped_duplicate"] == 2 and t["skipped_no_email"] == 1
    assert saved == [4]                                   # one save
    step, only, offs, extra, who = queued[0]
    assert step == only == 0 and extra == {"nl_rolling": True}
    assert offs == {"a@x.com": 0, "b@x.com": 0, "c@x.com": 1}
    assert t["first_send_day"] == "2026-12-01" and t["last_send_day"] == "2026-12-02"


def test_queue_only_step_and_offsets(monkeypatch, tmp_path):
    nl = _nl()
    nl["contacts"] = [{"email": "a@x.com", "first_name": "A"},
                      {"email": "b@x.com", "first_name": "B"}]
    qp = tmp_path / "q.json"
    monkeypatch.setattr(fa, "_user_queue_path", lambda: qp)
    monkeypatch.setattr(fa, "_FUNNELFORGE_OK", False)
    monkeypatch.setattr(fa, "validate_contact_emails", lambda cs: (cs, []))
    monkeypatch.setattr(fa, "load_dnc", lambda: [])
    monkeypatch.setattr(fa, "load_client_blocklist", lambda: [])
    monkeypatch.setattr(fa, "_load_signature_text", lambda: "")
    monkeypatch.setattr(fa, "_roll_past_send_forward", lambda d, h, m, tz: (d, ""))
    n = fa.queue_campaign_emails(nl, start_step=1, only_step=1,
                                 day_offsets={"b@x.com": 3}, extra={"nl_rolling": True})
    items = json.loads(qp.read_text(encoding="utf-8"))
    assert n == 2 and {i["_step_idx"] for i in items} == {1}
    by = {i["to"]: i for i in items}
    assert by["a@x.com"]["send_dt"].startswith("2027-01-01")
    assert by["b@x.com"]["send_dt"].startswith("2027-01-06")     # +3 business days
    assert by["b@x.com"]["nl_offset"] == 3 and by["a@x.com"]["nl_rolling"] is True


def test_roll_next_issue_keeps_the_offset(monkeypatch):
    nl = _nl()
    nl["contacts"] = [{"email": "a@x.com"}, {"email": "gone@x.com", "removed": True}]
    calls = []
    monkeypatch.setattr(fa, "is_on_dnc", lambda e: False)
    monkeypatch.setattr(fa, "_invalidate_queue_cache", lambda: None)
    monkeypatch.setattr(fa, "queue_campaign_emails",
                        lambda camp, **k: calls.append(([c["email"] for c in camp["contacts"]], k)))
    fa._nl_roll_next_issue({"to": "a@x.com", "_step_idx": 0, "nl_rolling": True,
                            "nl_offset": 4}, nl)
    assert calls == [(["a@x.com"], {"start_step": 1, "only_step": 1,
                                     "day_offsets": {"a@x.com": 4},
                                     "extra": {"nl_rolling": True}})]
    calls.clear()
    fa._nl_roll_next_issue({"to": "a@x.com", "_step_idx": 2, "nl_rolling": True}, nl)
    fa._nl_roll_next_issue({"to": "gone@x.com", "_step_idx": 0, "nl_rolling": True}, nl)
    fa._nl_roll_next_issue({"to": "a@x.com", "_step_idx": 0}, nl)     # not rolling
    assert calls == []


def test_list_names_with_ampersand_resolve(monkeypatch, tmp_path):
    monkeypatch.setattr(fa, "_user_contacts_dir", lambda: tmp_path)
    assert fa._tm_zi_list_path("TM - Staffing & Recruiting").name == \
        "TM - Staffing & Recruiting.csv"
    assert fa._tm_zi_list_path("../../etc/passwd").parent == tmp_path
