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
    monkeypatch.setattr(fa, "_load_queue", lambda: [
        {"campaign": nl["name"], "to": "old@x.com", "status": "pending",
         "send_dt": "2026-12-02T09:00:00"}])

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
    # Jan 1 is a holiday: the issue starts Mon Jan 4, offsets count from there.
    assert by["a@x.com"]["send_dt"].startswith("2027-01-04")
    assert by["b@x.com"]["send_dt"].startswith("2027-01-07")     # +3 business days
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



def test_enroll_requeues_lost_and_replans_holiday(monkeypatch):
    nl = _nl()
    nl["contacts"] = [{"email": "lost@x.com"}, {"email": "xmas@x.com"},
                      {"email": "ok@x.com"}]
    queued, written = [], []
    xmas = {"id": "x1", "campaign": nl["name"], "to": "xmas@x.com", "status": "pending",
            "nl_rolling": True, "_step_idx": 0, "send_dt": "2026-12-25T09:10:00"}
    monkeypatch.setattr(fa, "is_on_dnc", lambda e: False)
    monkeypatch.setattr(fa, "_emails_mid_campaign", lambda: set())
    monkeypatch.setattr(fa, "save_campaign", lambda c: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(fa, "_user_today", lambda cfg=None: date(2026, 11, 30))
    monkeypatch.setattr(fa, "_nl_day_load", lambda: {date(2026, 12, 25): 1})
    monkeypatch.setattr(fa, "_nl_daily_cap", lambda: 100)
    monkeypatch.setattr(fa, "_invalidate_queue_cache", lambda: None)
    monkeypatch.setattr(fa, "_user_queue_path", lambda: None)
    monkeypatch.setattr(fa, "_queue_write_back",
                        lambda qp, touched, fb: written.extend(dict(t) for t in touched))
    monkeypatch.setattr(fa, "_load_queue", lambda: [
        xmas,
        {"id": "x2", "campaign": nl["name"], "to": "ok@x.com", "status": "sent",
         "send_dt": "2026-12-01T09:10:00"},
        {"id": "x3", "campaign": nl["name"], "to": "lost@x.com", "status": "cancelled",
         "send_dt": "2026-12-01T09:10:00"}])
    monkeypatch.setattr(fa, "queue_campaign_emails",
                        lambda camp, **k: queued.append(sorted(c["email"] for c in camp["contacts"]))
                        or len(camp["contacts"]))
    t = fa.enroll_contacts_in_newsletter(nl["contacts"], nl)
    # The Christmas send keeps its id and moves to Dec 1 (room there), same time.
    assert [w["id"] for w in written] == ["x1"]
    assert written[0]["send_dt"] == "2026-12-01T09:10:00"
    assert t["replanned_off_holiday"] == 1
    # Only the lost one is queued again; xmas and ok are live.
    assert queued == [["lost@x.com"]] and t["requeued"] == 1
    assert t["skipped_duplicate"] == 2 and "enrolled" not in t


def test_holidays():
    for d in (date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 31),
              date(2027, 1, 1), date(2027, 7, 4),
              date(2026, 11, 26), date(2027, 5, 31), date(2027, 9, 6)):
        assert fa._nl_is_holiday(d), d
    assert not fa._nl_is_holiday(date(2026, 12, 23))
    assert fa._nl_next_open_day(date(2026, 12, 24)) == date(2026, 12, 28)
    off = fa._nl_plan_offsets(date(2026, 12, 23), ["a", "b", "c"], load={}, cap=1)
    assert off == {"a": 0, "b": 3, "c": 4}       # Dec 23, then Dec 28, Dec 29


def test_write_back_keeps_items_added_meanwhile(tmp_path, monkeypatch):
    qp = tmp_path / "q.json"
    snapshot = [{"id": "a", "status": "pending"}, {"id": "b", "status": "pending"}]
    # Someone queues "c" while the send loop works on its snapshot.
    qp.write_text(json.dumps(snapshot + [{"id": "c", "status": "pending"}]), encoding="utf-8")
    snapshot[0]["status"] = "sent"
    monkeypatch.setattr(fa, "_FUNNELFORGE_OK", False)
    fa._queue_write_back(qp, [snapshot[0]], snapshot)
    got = {i["id"]: i["status"] for i in json.loads(qp.read_text(encoding="utf-8"))}
    assert got == {"a": "sent", "b": "pending", "c": "pending"}


# ── Newsletters have their own daily budget (Mike, 2026-11-30) ──────────

def test_day_load_counts_only_newsletter_items(monkeypatch):
    q = [{"status": "pending", "send_dt": "2026-12-01T09:00:00", "nl_rolling": True},
         {"status": "pending", "send_dt": "2026-12-01T09:00:00"},          # campaign
         {"status": "sent", "send_dt": "2026-12-01T09:00:00", "nl_rolling": True}]
    assert fa._nl_day_load(q) == {date(2026, 12, 1): 1}


def test_newsletter_limit_defaults_to_500_and_ignores_campaign_cap():
    assert fa._nl_limit_from_cfg({"daily_send_limit": 50}) == 500
    assert fa._nl_limit_from_cfg({"newsletter_daily_limit": 300}) == 300


def test_send_minute_is_inside_the_day_window_and_stable():
    mins = [fa._nl_send_minute(f"p{i}@x.com") for i in range(500)]
    assert all(0 <= m < 24 * 60 for m in mins)
    assert fa._nl_send_minute("A@x.com ") == fa._nl_send_minute("a@x.com")
    assert len({m // 60 for m in mins}) == 24          # around the clock


def test_respread_packs_500_a_day_spread_through_the_day():
    q = [{"id": f"n{i}", "to": f"p{i}@x.com", "status": "pending", "nl_rolling": True,
          "send_dt": "2026-12-02T09:30:00"} for i in range(1200)]
    q.append({"id": "c1", "to": "c@x.com", "status": "pending",
              "send_dt": "2026-12-01T09:00:00"})          # campaign: untouched
    moved = fa._nl_respread(q, date(2026, 11, 30), 500)
    assert len(moved) >= 1190            # a few may already sit on their slot
    per_day = {}
    for it in q[:-1]:
        d = it["send_dt"][:10]
        per_day[d] = per_day.get(d, 0) + 1
    assert per_day == {"2026-11-30": 500, "2026-12-01": 500, "2026-12-02": 200}
    assert q[-1]["send_dt"] == "2026-12-01T09:00:00"
    assert fa._nl_respread(q, date(2026, 11, 30), 500) == []      # idempotent


def test_thrivemodal_daily_limit_is_a_total_cap(monkeypatch):
    # Mike, 2026-12-07: one ceiling over campaign + newsletter emails.
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    assert fa._tm_total_send_cap({"daily_send_limit": 250}) == 250
    assert fa._tm_total_send_cap({}) == 250
    # Newsletters take at most half of the total.
    assert fa._nl_limit_from_cfg({"daily_send_limit": 250}) == 125
    assert fa._nl_limit_from_cfg({"daily_send_limit": 250,
                                  "newsletter_daily_limit": 60}) == 60


def test_arena_keeps_separate_newsletter_budget(monkeypatch):
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: False)
    assert fa._tm_total_send_cap({"daily_send_limit": 250}) == 0
    assert fa._nl_limit_from_cfg({"daily_send_limit": 250}) == 500
