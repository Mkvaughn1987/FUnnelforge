"""ThriveModal's Organic newsletter is about the Philippines offshore market,
with a ThriveModal header across the top instead of Arena's full-width banner, and never
says "nonfarm" (Mike, 2026-10-16). Arena's Organic render is unchanged."""
import flowdrip_app as fa

PH = {
    "ph": True, "company": "ThriveModal", "month_year": "November 2026",
    "industry": "Construction",
    "intro": "More U.S. firms are hiring in the Philippines.",
    "why_hire": ["Contractors face a **1.8M** worker gap in 2026",
                 "U.S. payrolls added 29,000 jobs"],
    "ph_source_url": "https://example.org/ibpap",
    "movers": ["**A freight broker** opened a Cebu desk"],
    "quick_answer": {"question": "Is my data safe?", "answer": "Yes, with controls."},
    "candidates": [{"role": "Project Coordinator",
                    "bullets": ["Experience: 5+ years", "- Tools: Procore"],
                    "salary": "$1,855 a month"}],
}


def test_ph_render_layout(monkeypatch):
    """Mike, 2026-11-29: header across the top, Why hire for <industry>,
    no Philippines by the Numbers / Role Spotlight / Why Now, Candidates on
    the market as a title plus real bullets with monthly pay."""
    monkeypatch.setattr(fa, "_SALES_MODE", True)
    html = fa._jway_render(dict(PH), "Mike")
    assert "thrivemodal_logo_email.png" in html
    assert html.index("thrivemodal_logo_email.png") < html.index("Hi {FirstName},")
    # Inc. 5000 No. 171 badge on the far right of the logo row (2026-12-03),
    # the only right-aligned cell, as a hosted PNG (no data URI).
    assert html.count("align='right'") == 1
    assert (html.index("thrivemodal_logo_email.png")
            < html.index("/static/inc5000_171_badge.png")
            < html.index("MARKET NOTE &middot;"))
    assert "data:image" not in html
    assert "inc5000_171_badge.png" in fa._STATIC_ALLOWLIST
    assert (fa._APP_DIR / "inc5000_171_badge.png").is_file()
    assert "MARKET NOTE &middot; NOVEMBER 2026" in html
    assert "Why hire for Construction in the Philippines now" in html
    for gone in ("Philippines by the Numbers", "Role Spotlight", "Why Now",
                 "Inside:", "Candidate Profiles", "Profile A", "Estimated rate"):
        assert gone not in html, gone
    assert "Candidate profiles" in html and ">Project Coordinator</p>" in html
    assert "<li" in html and ">Tools: Procore</li>" in html and "- Tools" not in html
    assert "<em>Average monthly fee: $1,855, all-in" in html and "laptop" in html
    assert "Our process, from cradle to grave" in html and "Quick Answer" not in html
    assert "Is my data safe?" not in html          # fixed how-it-works, not the Q&A
    assert "<ol" in html and len(fa._TM_NL_FINE_PRINT) == 5
    assert "100% risk-free until you find your newest teammate." in html
    assert "font-style:italic;color:#082139;" in html
    assert "Intake call." in html and "three qualified candidates" in html
    assert "against the KPIs you set" in html and "ThriveModal takes care of payroll, HR, insurance, PTO" in html
    assert "text-decoration:underline" not in html and "<u>" not in html
    assert "<strong>1.8M</strong>" not in html and "1.8M" in html
    # Every list item carries the same font as the paragraphs.
    assert html.count("<li style='margin:0 0 6px 0;padding:0;font-family:Arial") == html.count("<li")
    assert "nonfarm" not in html.lower()


def test_monthly_pay_levels(monkeypatch):
    monkeypatch.setattr(fa, "_tm_our_monthly", lambda r="", base=None:
                        2400 if "CAD" in r else 2000)
    assert fa._tm_nl_monthly_pay("CAD Drafter") == "$2,376 a month"
    assert fa._tm_nl_monthly_pay("AP Clerk") == "$1,855 a month"


def test_industry_label():
    assert fa._tm_nl_industry("General Contractors", "", "ThriveModal Construction Note")         == "Construction"
    assert fa._tm_nl_industry("staffing", "Staffing Agencies", "x") == "Staffing & Recruiting"
    assert fa._tm_nl_industry("Law Firms", "", "Legal Note") == "Law Firms"
    assert fa._tm_nl_industry("Small and Mid-Sized U.S. Businesses", "",
                              "ThriveModal Business Note") == ""
    assert fa._tm_ph_reader("Small and Mid-Sized U.S. Businesses") ==         "small and mid-sized U.S. businesses"


def test_ph_prompt_is_about_the_philippines_and_keeps_the_rules(monkeypatch):
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    plan = fa._tm_newsletter_plan("Offshore Staffing", 2026, 11, 1)
    p = fa._jway_ph_prompt("Thrivemodal", "Offshore Staffing", "November 2026",
                           plan, 0, "", "", "PLAYBOOK TEXT")
    assert "PHILIPPINES OFFSHORE MARKET" in p and "NOT written for staffing firms" in p
    assert "small and mid-sized U.S. businesses" in p
    assert "ROLE SPOTLIGHT" not in p and "QUICK ANSWER" not in p and '"quick_answer"' not in p
    assert '"why_hire"' in p and '"ph_numbers"' not in p and '"why_now"' not in p
    assert "up to 60-70%" in p and "retention" in p and "PLAYBOOK TEXT" in p
    assert 'Never write the word "nonfarm"' in p
    assert '"candidates":[]' in p


def test_reader_is_the_buyer_industry():
    assert fa._tm_ph_reader("Freight Brokerages") == "U.S. Freight Brokerages companies"
    assert fa._tm_ph_reader("Offshore Staffing") == "small and mid-sized U.S. businesses"


def test_arena_render_unchanged(monkeypatch):
    monkeypatch.setattr(fa, "_SALES_MODE", False)
    d = {"sector": "Manufacturing", "highlights": ["U.S. nonfarm payrolls added 29K"],
         "takeaway": ["x"]}
    html = fa._jway_render(d, "J")
    assert "nonfarm" in html  # Arena keeps its wording
    assert "for Manufacturing and Skilled Trades" in html


def test_sales_mode_drops_skilled_trades_and_nonfarm(monkeypatch):
    monkeypatch.setattr(fa, "_SALES_MODE", True)
    d = {"sector": "Offshore Staffing", "highlights": ["U.S. Nonfarm payrolls added 29K"],
         "takeaway": ["x"]}
    html = fa._jway_render(d, "J")
    assert "Skilled Trades" not in html and "nonfarm" not in html.lower()


def test_logo_is_servable():
    assert "thrivemodal_logo_email.png" in fa._STATIC_ALLOWLIST
    assert (fa._APP_DIR / "thrivemodal_logo_email.png").is_file()


def test_generator_strips_cite_tags(monkeypatch):
    import json, types
    monkeypatch.setattr(fa, "_SALES_MODE", True)
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    monkeypatch.setattr(fa, "_thrivemodal_playbook_text", lambda cfg=None: "")
    monkeypatch.setattr(fa, "_tm_our_monthly", lambda r="", base=None: 2000)
    reply = dict(PH, ph=None, company=None, month_year=None, subject="Big year",
                 why_hire=['Workforce hit <cite index="10-1">1.9 million in 2025</cite>.'],
                 candidates=[{"label": "Profile A", "role": "AP Clerk", "bullets": []}])
    msg = types.SimpleNamespace(content=[types.SimpleNamespace(text=json.dumps(reply))])
    monkeypatch.setattr(fa, "_claude_create_with_retry", lambda *a, **k: msg)
    subject, html = fa._generate_jway_newsletter(
        None, {}, "Market Note", "Thrivemodal", "Offshore Staffing", "", "",
        "November 2026", "Mike", 0, "", year=2026, month=11, step_idx=1)
    assert "cite" not in html and "1.9 million in 2025" in html
    assert "<em>Average monthly fee: $1,855, all-in" in html
    assert "MARKET NOTE &middot; NOVEMBER 2026" in html and "AP Clerk" in html


def test_subject_title_case():
    """Mike, 2026-11-30: subjects were all lowercase."""
    t = fa._tm_nl_title_case
    assert t("why gcs are quietly moving work to manila") == \
        "Why GCs Are Quietly Moving Work to Manila"
    assert t("why 3pls are hiring in cebu, and what it means for u.s. ops") == \
        "Why 3PLs Are Hiring in Cebu, and What It Means for U.S. Ops"
    assert t("the philippines offshore market just crossed $42 billion") == \
        "The Philippines Offshore Market Just Crossed $42 Billion"
    assert t("what clients are asking for") == "What Clients Are Asking For"
    assert t("why saas teams are building in the philippines") ==         "Why SaaS Teams Are Building in the Philippines"


def test_staffing_newsletter_has_its_own_candidate_profiles():
    """Mike, 2026-12-07: the Staffing & Recruiting Note is written for
    staffing firms, with recruiting-desk roles as its candidate profiles."""
    ind = fa._tm_nl_industry("staffing", "Staffing Agencies & Recruiting Firms",
                             "ThriveModal Staffing & Recruiting Note")
    p = fa._jway_ph_prompt("ThriveModal", "Staffing Agencies & Recruiting Firms",
                           "January 2027", {}, 3, "", "", "PB", industry=ind)
    assert "U.S. staffing agencies and recruiting firms" in p
    assert "small and mid-sized U.S. businesses" not in p
    assert "NOT written for staffing firms" not in p
    for role in ("Full Cycle Recruiter", "Sourcer", "Recruiting Coordinator"):
        assert role in p
    # Every other newsletter is unchanged.
    q = fa._jway_ph_prompt("ThriveModal", "Offshore Staffing", "January 2027",
                           {}, 3, "", "", "PB")
    assert "NOT written for staffing firms" in q and "Full Cycle Recruiter" not in q
    c = fa._jway_ph_prompt("ThriveModal", "General Contractors", "January 2027",
                           {}, 3, "", "", "PB", industry="Construction")
    assert "Full Cycle Recruiter" not in c
