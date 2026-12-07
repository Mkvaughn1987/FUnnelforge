"""One newsletter per ThriveModal vertical; a campaign's contacts move into
it when their last email sends (tm_vertical_newsletters)."""
from datetime import date

import flowdrip_app as fa
import tm_vertical_newsletters as tvn
import tm_working


def _ws_camp(key, name="X Working Sequence"):
    return {"name": name, "template_key": "tm_working",
            "tm_working": {"key": key},
            "emails": tm_working.build_steps(tm_working.sequence(key)),
            "contacts": [{"email": "pat@acme.com", "first_name": "Pat",
                          "company": "Acme"}]}


def _nl(name, key=None, status="active", dates=("2026-12-15", "2027-01-15")):
    c = {"name": name, "evergreen_only": True, "status": status,
         "emails": [{"fixed_date": d} for d in dates]}
    if key:
        c["tm_vertical"] = key
    return c


def test_every_working_sequence_has_a_vertical():
    for key in tm_working.keys():
        if key == "private_equity":   # no industry: the catch-all newsletter
            continue
        if key.endswith("_10"):       # the 10-email twin of an industry
            key = key[:-3]
        assert key in tvn.KEYS


def test_priority_verticals_all_present():
    assert set(tvn.KEYS) >= {"recruitment", "construction", "engineering",
                             "logistics", "property_management", "home_care"}


def test_resolve_names():
    assert tvn.resolve("Staffing & Recruiting") == "recruitment"
    assert tvn.resolve("Home Health Agencies") == "home_care"
    assert tvn.resolve("Residential Property Management") == "property_management"
    assert tvn.resolve("Freight Brokerage") == "logistics"
    assert tvn.resolve("Construction & Engineering") == "construction"
    assert tvn.resolve("Accounting") == "accounting_finance"
    assert tvn.resolve("Home Healthcare") == "home_care"
    assert tvn.resolve("Healthcare Practices") == "healthcare"
    assert tvn.resolve("Heavy Equipment & Rental") == "heavy_equipment"
    assert tvn.resolve("Government & Education") == "government_education"
    assert tvn.resolve("other") == ""
    # "Recruiting" must not match inside unrelated words.
    assert tvn.resolve("Civilian staffers") == ""


def test_vertical_for_uses_working_key_first():
    camp = _ws_camp("engineering", name="Construction Working Sequence")
    assert tvn.vertical_for(camp) == "engineering"
    assert tvn.vertical_for({"name": "Logistics Quick Intro"}) == "logistics"
    assert tvn.vertical_for({"name": "Untitled"}) == "other"
    # A newsletter is a destination, never a source.
    assert tvn.vertical_for(_nl("ThriveModal Logistics Note")) == ""


def test_last_email_idx_skips_trailing_calls():
    camp = _ws_camp("construction")
    idx = tvn.last_email_idx(camp)
    assert camp["emails"][idx]["channel"] == "email"
    assert all(s["channel"] != "email" for s in camp["emails"][idx + 1:])


def test_is_graduate_only_on_last_email():
    camp = _ws_camp("recruitment")
    last = tvn.last_email_idx(camp)
    item = {"to": "Pat@Acme.com", "_step_idx": last}
    assert tvn.is_graduate(item, camp, set(), set())
    assert not tvn.is_graduate(dict(item, _step_idx=last - 1), camp, set(), set())
    assert not tvn.is_graduate(item, camp, {"pat@acme.com"}, set())
    assert not tvn.is_graduate(item, camp, set(), {"pat@acme.com"})


def test_find_newsletter_by_tag_then_name_and_skips_cancelled():
    camps = [_nl("ThriveModal Construction Note", status="cancelled"),
             _nl("Renamed", key="logistics"),
             _nl("thrivemodal construction note")]
    nl, tag = tvn.find_newsletter("logistics", camps)
    assert nl["name"] == "Renamed" and tag is False
    nl, tag = tvn.find_newsletter("construction", camps)
    assert nl["name"] == "thrivemodal construction note" and tag is True
    assert tvn.find_newsletter("home_care", camps) == (None, False)


def test_first_issue_waits_a_week():
    nl = _nl("n")
    assert tvn.first_step_after_gap(nl, date(2026, 12, 1)) == 0
    assert tvn.first_step_after_gap(nl, date(2026, 12, 10)) == 1
    assert tvn.first_step_after_gap(nl, date(2027, 1, 20)) == 2


def test_contact_carries_campaign_record():
    camp = _ws_camp("logistics")
    c = tvn.contact_for({"to": "PAT@acme.com"}, camp)
    assert c["email"] == "pat@acme.com" and c["company"] == "Acme"


def test_hook_enrolls_into_matching_newsletter(monkeypatch):
    camp = _ws_camp("construction", name="Construction Working Sequence 1")
    nl = _nl("ThriveModal Construction Note")
    calls = []
    monkeypatch.setattr(fa, "load_campaigns", lambda: [camp, nl])
    monkeypatch.setattr(fa, "load_responded", lambda: [])
    monkeypatch.setattr(fa, "load_dnc", lambda: [])
    monkeypatch.setattr(fa, "_user_today", lambda: date(2026, 12, 12))
    monkeypatch.setattr(fa, "enroll_contacts_in_newsletter",
                        lambda cs, n, start_step=None, skip_mid_campaign=True:
                        calls.append((cs[0]["email"], n["name"], start_step))
                        or {"enrolled": 1})
    item = {"to": "pat@acme.com", "campaign": camp["name"],
            "_step_idx": tvn.last_email_idx(camp)}
    fa._maybe_vertical_newsletter_graduate(item, camp)
    assert calls == [("pat@acme.com", "ThriveModal Construction Note", 1)]
    assert nl["tm_vertical"] == "construction"
    # Not the last email: nothing.
    calls.clear()
    fa._maybe_vertical_newsletter_graduate(dict(item, _step_idx=0), camp)
    assert calls == []


def test_hook_noop_without_newsletter(monkeypatch):
    camp = _ws_camp("home_care")
    monkeypatch.setattr(fa, "load_campaigns", lambda: [camp])
    monkeypatch.setattr(fa, "load_responded", lambda: [])
    monkeypatch.setattr(fa, "load_dnc", lambda: [])
    monkeypatch.setattr(fa, "enroll_contacts_in_newsletter",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    fa._maybe_vertical_newsletter_graduate(
        {"to": "pat@acme.com", "_step_idx": tvn.last_email_idx(camp)}, camp)


def test_every_contacts_tab_has_a_newsletter():
    """Each of the Contacts page's industry tabs routes to a newsletter."""
    tabs = ("Construction", "Manufacturing", "Engineering", "Other",
            "Heavy Equipment & Rental", "Energy", "Technology",
            "Property & Real Estate", "Government & Education", "Healthcare",
            "Accounting & Finance", "Logistics & Freight", "Staffing & Recruiting")
    for tab in tabs:
        assert tvn.vertical_for({"name": tab}) in tvn.KEYS, tab
    assert tvn.vertical_for({"name": "Other"}) == "other"
    assert tvn.LABELS["other"] == ""
