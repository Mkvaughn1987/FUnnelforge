"""Working Sequences (tm_working, Mike 2026-11-27): fixed scripts, one AI
sentence per AI-prompt email, nothing sends without an approval."""
import json
import types

import pytest

import tm_working as tw

ORDER = ["linkedin_connection_request", "email", "call", "call", "email",
         "call", "email", "call", "email", "email"]
WAITS = [0, 0, 1, 1, 1, 0, 2, 0, 3, 3]
ALL_KEYS = ["construction", "engineering", "recruitment", "logistics",
            "home_care"]
TEN_KEYS = ["construction_10", "engineering_10", "recruitment_10"]


def _all_copy(seq):
    out = []
    for st in seq["steps"]:
        out += [st.get("subject") or "", st.get("body") or "",
                st.get("prompt") or "", st.get("invite_note") or ""]
        for k in ("on_accept", "on_not_accepted"):
            d = st.get(k) or {}
            out += [d.get("text") or "", d.get("subject") or "",
                    d.get("body") or ""]
    return "\n".join(out)


# ── The sequences as stored ───────────────────────────────────────────────

def test_five_sequences_with_mikes_three_final_and_two_drafts():
    seqs = tw.load_sequences()
    assert [s["key"] for s in seqs] == (ALL_KEYS + ["private_equity"]
                                        + TEN_KEYS)
    assert {s["key"]: s["draft"] for s in seqs} == {
        "construction": False, "engineering": False, "recruitment": False,
        "logistics": True, "home_care": True, "private_equity": False,
        "construction_10": False, "engineering_10": False,
        "recruitment_10": False}


@pytest.mark.parametrize("key", ALL_KEYS)
def test_ten_steps_in_order_with_mikes_waits(key):
    seq = tw.sequence(key)
    assert [st["type"] for st in seq["steps"]] == ORDER
    assert [st["step"] for st in seq["steps"]] == list(range(1, 11))
    steps = tw.build_steps(seq)
    assert [st["delay_days"] for st in steps] == WAITS
    assert [st["step_type"] for st in steps] == [
        "linkedin", "email_manual", "call", "call", "email_manual", "call",
        "email_manual", "call", "email_manual", "email_manual"]
    modes = [st.get("tw_mode") for st in steps if st["channel"] == "email"]
    # Emails 1 and 3 went fixed (Mike 2026-11-28): AI writes only in 2.
    assert modes == ["fixed_template", "ai_prompt"] + ["fixed_template"] * 3
    # Calls are bare dial tasks.
    assert all(st["body"] == "" and st["script_notes"] == ""
               for st in steps if st["step_type"] == "call")


@pytest.mark.parametrize("key", ALL_KEYS)
def test_every_prompt_holds_its_subject_script_cap_and_ends_on_mike(key):
    seq = tw.sequence(key)
    for st in tw.ai_steps(seq):
        p = st["prompt"]
        assert tw.prompt_subject(p) == st["subject"]
        script = tw.prompt_script(p)
        assert script.count("[PERSONALIZED LINE]") == 1
        assert script.startswith("Hi [prospect first name],")
        assert script.endswith("\n\nMike")
        assert tw.word_cap(p) in (25, 30, 35)
    for st in tw.email_steps(seq):
        if st["mode"] == "fixed_template":
            assert st["body"].startswith("Hi {{first_name}},")
            assert st["body"].endswith("\n\nMike")
    # Email 2 always opens on Mike's hesitation sentence (a fallback
    # ending when research is thin).
    e2, = tw.ai_steps(seq)
    assert tw.ai_email_nos(seq) == [2]
    assert tw.line_start(e2["prompt"]) == HESITANT
    assert tw.fallback_line(e2["prompt"]).startswith(HESITANT + " ")
    assert tw.word_cap(e2["prompt"]) == 35
    script = tw.prompt_script(e2["prompt"])
    assert script.startswith("Hi [prospect first name],\n\n[PERSONALIZED LINE]"
                             "\n\nThis is different, and here's how it works.")
    assert "Quick follow-up" not in script
    # Email 3: fixed, a professional opener and a close on our model.
    e3 = tw.email_steps(seq)[2]
    assert e3["mode"] == "fixed_template" and "prompt" not in e3
    assert "[PERSONALIZED LINE]" not in e3["body"]
    assert "often" in e3["body"].split("\n\n")[1]
    assert e3["body"].endswith(
        "Which of these is taking the most time on your team? Tell me the "
        "seat, and we'll headhunt three candidates for you to interview."
        "\n\nMike")


@pytest.mark.parametrize("key", ALL_KEYS)
def test_no_em_dashes_or_dollar_figures_in_any_copy(key):
    text = _all_copy(tw.sequence(key))
    assert "—" not in text and "–" not in text
    scripts = "\n".join(tw.email_text(st) for st in tw.email_steps(tw.sequence(key)))
    assert "$" not in scripts


def test_no_content_bleeds_between_sequences():
    words = {"construction": ("sourcer", "redline", "TMS", "caregiver", "HIPAA"),
             "engineering": ("sourcer", "takeoff", "TMS", "HIPAA"),
             "recruitment": ("takeoff", "redline", "Bluebeam", "TMS", "HIPAA"),
             "logistics": ("sourcer", "takeoff", "redline", "HIPAA"),
             "home_care": ("sourcer", "takeoff", "redline", "TMS")}
    for key, banned in words.items():
        scripts = "\n".join(tw.email_text(st)
                            for st in tw.email_steps(tw.sequence(key)))
        for w in banned:
            assert w.lower() not in scripts.lower(), (key, w)


def test_mikes_copy_is_exactly_what_he_sent():
    """Spot checks against the brief Mike pasted (2026-11-27)."""
    con = tw.sequence("construction")
    assert tw.email_steps(con)[3]["body"].split("\n\n")[1] == (
        "If I were in your seat, my first question would be: can someone in "
        "the Philippines really do a takeoff or keep up with my project team?")
    rec = tw.sequence("recruitment")
    assert rec["steps"][0]["invite_note"] == (
        "Hi {{first_name}} - I spent 14 years in recruitment and successfully "
        "integrated a Filipino sourcing & recruiting team. It was so "
        "successful, I just moved over to staffing offshore to help other "
        "staffing companies. Would love to see if I can help out "
        "{{company_name}}.")
    # The brief's "237 characters before merging" counts the text without
    # the two merge tokens.
    note = rec["steps"][0]["invite_note"]
    assert len(note.replace("{{first_name}}", "").replace("{{company_name}}", "")) == 237
    eng = tw.sequence("engineering")
    assert tw.email_steps(eng)[2]["subject"] == "What comes off your engineers' plate"
    assert con["steps"][0]["invite_note"] == "" == eng["steps"][0]["invite_note"]


# ── Company names and LinkedIn ────────────────────────────────────────────

@pytest.mark.parametrize("raw, want", [
    ("Summit Builders, Inc.", "Summit Builders"),
    ("Summit Builders Inc", "Summit Builders"),
    ("Ridgeline Engineering LLC", "Ridgeline Engineering"),
    ("Turner Construction Company", "Turner Construction"),
    ("Acme Corp.", "Acme"),
    ("Wheelhouse Group, L.L.C.", "Wheelhouse Group"),
    ("Smith & Co", "Smith & Co"),
    ("Northline Logistics", "Northline Logistics"),
    ("  ", ""),
])
def test_clean_company(raw, want):
    assert tw.clean_company(raw) == want


def test_recruitment_invite_note_drops_the_company_sentence_past_300():
    li = tw.sequence("recruitment")["steps"][0]
    short = tw.invite_note(li, "Dana", "Wheelhouse Group, LLC")
    assert short.startswith("Hi Dana - I spent 14 years")
    assert short.endswith("help out Wheelhouse Group.")
    assert len(short) <= 300
    long = tw.invite_note(li, "Dana", "The Very Long Named Staffing Solutions "
                          "and Executive Search Partners of North America")
    assert len(long) <= 300
    assert "Would love" not in long
    assert long.endswith("help other staffing companies.")
    # Construction has no note: the task says so.
    con = tw.sequence("construction")["steps"][0]
    text = tw.linkedin_text(con, "Dana", "Summit")
    assert text.startswith("Connection request: send it with no note.")
    assert "1 day later" in text and "after 3 days" in text
    assert "Subject: From a construction recruiter" in text


# ── The personalized line ─────────────────────────────────────────────────

HESITANT = "Most leaders are hesitant about offshore, especially when it comes to"


def test_email_two_line_must_finish_mikes_sentence():
    fb = HESITANT + " estimating and the project work behind every bid."
    good = HESITANT + " the takeoffs behind a ground-up multifamily bid."
    assert tw.check_line(good, 35, fb, start=HESITANT) == (good, tw.LINE_AI)
    # A free-standing sentence, or the bare opener, falls back.
    assert tw.check_line("I saw your estimator posting.", 35, fb,
                         start=HESITANT) == (fb, tw.LINE_FALLBACK)
    assert tw.check_line(HESITANT + ".", 35, fb, start=HESITANT) == (
        fb, tw.LINE_FALLBACK)

FB = "I'd guess takeoffs and submittals eat a lot of your team's week."


@pytest.mark.parametrize("line, want", [
    ("With the hospital work Summit builds, I'd guess takeoffs eat your week.",
     ("With the hospital work Summit builds, I'd guess takeoffs eat your week.", tw.LINE_AI)),
    ("No final stop", ("No final stop.", tw.LINE_AI)),
    ("Summit builds hospitals — lots of takeoffs.", (FB, tw.LINE_FALLBACK)),
    ("They saved $40k last year.", (FB, tw.LINE_FALLBACK)),
    ("One sentence. Then another.", (FB, tw.LINE_FALLBACK)),
    (" ".join(["word"] * 31), (FB, tw.LINE_FALLBACK)),
    ("See https://summit.com for more", (FB, tw.LINE_FALLBACK)),
    ("", (FB, tw.LINE_FALLBACK)),
])
def test_check_line_keeps_the_rules_or_falls_back(line, want):
    assert tw.check_line(line, 30, FB) == want


def test_check_line_without_a_fallback_leaves_it_out():
    assert tw.check_line("Two. Sentences.", 25, "") == ("", tw.LINE_OMITTED)
    assert tw.check_line("Same line.", 25, "", earlier=["same line."]) == (
        "", tw.LINE_OMITTED)
    assert tw.check_line(" ".join(["w"] * 26), 25, "") == ("", tw.LINE_OMITTED)


def test_parse_and_finish_lines_from_messy_model_output():
    seq = tw.sequence("construction")
    # Brief 1 is Email 2: lines come back by email number.
    raw = ('Here you go:\n{"p1": {"1": "With the hospital work Summit builds, '
           'I\'d guess takeoffs eat a lot of your week."}}')
    rows = tw.finish_lines(seq, tw.parse_lines(raw, 2, 1))
    assert set(rows[0]) == {2}
    # Email 2's line didn't finish Mike's sentence: the fallback goes in.
    fb2 = tw.fallback_line(tw.ai_steps(seq)[0]["prompt"])
    assert rows[0][2] == (fb2, tw.LINE_FALLBACK)
    # p2 missing entirely: falls back too.
    assert rows[1][2] == (fb2, tw.LINE_FALLBACK)
    good = {"p1": {"1": HESITANT + " the takeoffs behind a hospital bid."}}
    rows = tw.finish_lines(seq, tw.parse_lines(json.dumps(good), 1, 1))
    assert rows[0][2][1] == tw.LINE_AI
    assert tw.parse_lines("not json", 1, 1) == [{1: ""}]


def test_write_lines_sends_mikes_prompts_verbatim_with_web_search(monkeypatch):
    import flowdrip_app as fa
    seq = tw.sequence("recruitment")
    seen = {}

    class _Msgs:
        def create(self, **kw):
            seen.update(kw)
            text = json.dumps({"p1": {
                "1": HESITANT + " sourcing for a contract and direct hire desk."}})
            return types.SimpleNamespace(
                content=[types.SimpleNamespace(type="text", text=text)],
                usage=None)
    client = types.SimpleNamespace(messages=_Msgs())
    monkeypatch.setattr(fa, "_log_ai_usage", lambda *a, **k: None)
    got = tw.write_lines(seq, "Wheelhouse", [{"name": "Dana Ruiz",
                                             "title": "Founder"}], "", client)
    prompt = seen["messages"][0]["content"]
    for st in tw.ai_steps(seq):
        assert st["prompt"] in prompt
    assert "p1: Dana Ruiz, Founder" in prompt
    assert seen["model"] == tw.RESEARCH_MODEL
    assert seen["tools"][0]["name"] == "web_search"
    assert got[0] == {2: (HESITANT + " sourcing for a contract and direct "
                          "hire desk.", tw.LINE_AI)}


# ── Holding, rendering and approving ──────────────────────────────────────

def _stub_queue_env(monkeypatch):
    import flowdrip_app as fa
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
    monkeypatch.setattr(fa, "_load_signature_text", lambda: "Mike Vaughn<br>ThriveModal")
    monkeypatch.setattr(fa, "validate_contact_emails", lambda c: (c, []))
    workers = []
    monkeypatch.setattr(tw, "start_line_worker", lambda o: workers.append(o))
    return captured, workers


def _camp(key="construction"):
    from datetime import date
    camp = tw.new_campaign("tester@example.com", key, "WS Test", date.today())
    camp["contacts"] = [{"email": "dana@summit.com", "first_name": "Dana",
                         "last_name": "Ruiz", "company": "Summit Builders, Inc.",
                         "title": "President"}]
    return camp


def test_launch_holds_every_email_for_approval_not_the_send_queue(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    captured, workers = _stub_queue_env(monkeypatch)
    n = fa.queue_campaign_emails(_camp())
    assert n == 5
    assert captured["items"] is None             # nothing reached the queue
    rows = tw.load_review()
    assert [r["status"] for r in rows] == [tw.AWAITING] * 5
    assert [r["tw_line"] for r in rows] == (
        [tw.LINE_NONE, tw.LINE_PENDING] + [tw.LINE_NONE] * 3)
    assert workers == ["tester@example.com"]
    # Relaunching does not double them up.
    assert fa.queue_campaign_emails(_camp()) == 0
    assert len(tw.load_review()) == 5


def _expected(step, first, company, line=None):
    text = tw.email_text(step)
    for a, b in (("[prospect first name]", first), ("{{first_name}}", first),
                 ("[prospect company name]", company),
                 ("{{company_name}}", company)):
        text = text.replace(a, b)
    if line is not None:
        text = text.replace("[PERSONALIZED LINE]", line) if line else \
            text.replace("[PERSONALIZED LINE]\n\n", "")
    return text


def test_rendered_emails_are_the_script_word_for_word_plus_one_line(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    seq = tw.sequence("construction")
    line2 = HESITANT + " the takeoffs behind a hospital bid."
    lines = {"dana@summit.com": {2: (line2, tw.LINE_AI)}}
    ids = {r["id"] for r in tw.load_review()}
    tw._mutate(lambda rows: tw._apply(rows, ids, lines, []))
    rows = sorted(tw.load_review(), key=lambda r: r["tw_email_no"])
    emails = tw.email_steps(seq)
    want_lines = [None, line2, None, None, None]
    for r, st, ln in zip(rows, emails, want_lines):
        body = tw.html_to_text(r["body"])
        assert body == _expected(st, "Dana", "Summit Builders", ln)
        assert r["subject"] == st["subject"]
        assert body.endswith("\n\nMike")          # Awaiting Approval copy: no signature
        assert "—" not in body and "$" not in body
    assert "headhunt 3 candidates" in tw.html_to_text(rows[0]["body"])
    assert tw.LINE_TOKEN not in rows[0]["body"]
    assert tw.LINE_TOKEN not in rows[2]["body"]
    assert "headhunt three candidates" in tw.html_to_text(rows[2]["body"])
    assert "consider for Summit Builders?" in tw.html_to_text(rows[4]["body"])


def test_every_first_email_is_fixed_and_short():
    # Mike 2026-11-28: Email 1 is our model + close, no personal line, a
    # professional opening on the industry's roles.
    for k in ALL_KEYS:
        st = tw.email_steps(tw.sequence(k))[0]
        text = tw.email_text(st)
        assert st["mode"] == "fixed_template" and "prompt" not in st
        assert len(text.split()) <= 105, k
        assert "headhunt 3 candidates" in text
        assert "[PERSONALIZED LINE]" not in text and "{PersonalLine}" not in text
        assert "same quality of work at 70% less" in text
        assert text.endswith(
            "Let me know if I can show you a few candidates.\n\nMike")


def test_approval_moves_one_email_into_the_queue_and_only_when_ready(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    captured, _w = _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    rows = sorted(tw.load_review(), key=lambda r: r["tw_email_no"])
    e1, e4 = rows[1]["id"], rows[3]["id"]
    # Email 2's line is not written yet: it cannot be approved.
    res = tw.approve([e1])
    assert res["approved"] == 0 and "still being written" in res["skipped"][0]
    assert captured["items"] is None
    # Email 4 is fixed: approvable straight away.
    res = tw.approve([e4])
    assert res["approved"] == 1
    item = captured["items"][0]
    assert item["status"] == "pending" and item["id"] == e4
    assert not any(k.startswith("tw_") for k in item)
    assert {r["id"]: r["status"] for r in tw.load_review()}[e4] == tw.APPROVED
    assert tw.approve([e4])["approved"] == 0          # never twice
    assert len(tw.waiting()) == 4


def test_replied_people_drop_off_and_cannot_be_approved(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    captured, _w = _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    monkeypatch.setattr(fa, "load_responded", lambda: [{"email": "dana@summit.com"}])
    assert tw.waiting() == []
    e4 = [r for r in tw.load_review() if r["tw_email_no"] == 4][0]["id"]
    assert tw.approve([e4])["approved"] == 0
    assert captured["items"] is None


def test_skip_and_edit(isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    rows = sorted(tw.load_review(), key=lambda r: r["tw_email_no"])
    assert tw.skip([rows[4]["id"]]) == 1
    assert tw.edit(rows[3]["id"], "New subject", "Hi Dana,\n\nShort.\n\nMike")
    got = {r["id"]: r for r in tw.load_review()}
    assert got[rows[4]["id"]]["status"] == tw.SKIPPED
    assert got[rows[3]["id"]]["subject"] == "New subject"
    assert got[rows[3]["id"]]["body"] == "Hi Dana,<br><br>Short.<br><br>Mike"


def _written(monkeypatch):
    """One person, lines written in, rows by email number."""
    import flowdrip_app as fa
    captured, _w = _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    line1 = "With the hospital work Summit builds, takeoffs must pile up."
    lines = {"dana@summit.com": {2: (line1, tw.LINE_AI),
                                 3: ("", tw.LINE_OMITTED)}}
    ids = {r["id"] for r in tw.load_review()}
    tw._mutate(lambda rows: tw._apply(rows, ids, lines, []))
    rows = sorted(tw.load_review(), key=lambda r: r["tw_email_no"])
    return captured, rows, line1


def test_step_template_puts_tokens_back_and_refills_to_the_same_email(
        isolated_appdata, with_user, monkeypatch):
    _c, rows, line1 = _written(monkeypatch)
    subj, body = tw.step_template([rows[1]])
    assert tw.LINE_TOKEN in body and line1 not in body
    assert body.startswith("Hi {FirstName},") and "Dana" not in body
    s5, b5 = tw.step_template([rows[4]])
    assert "{CompanyShort}" in b5 and "Summit Builders" not in b5
    for r, (sj, bd) in ((rows[1], (subj, body)), (rows[4], (s5, b5))):
        before = r["body"]
        res = tw.edit_step(r["campaign"], r["tw_email_no"], sj, bd)
        assert res == {"changed": 1, "kept": 0}
        assert {x["id"]: x for x in tw.load_review()}[r["id"]]["body"] == before


def test_edit_step_rewrites_for_everyone_keeping_each_persons_details(
        isolated_appdata, with_user, monkeypatch):
    _c, rows, line1 = _written(monkeypatch)
    camp = rows[0]["campaign"]
    tw.edit_step(camp, 2, "Quick one, {FirstName}",
                 "Hi {FirstName},\n\nNew opener for {CompanyShort}.\n\n"
                 "{PersonalLine}\n\nMike")
    r1 = {r["id"]: r for r in tw.load_review()}[rows[1]["id"]]
    assert r1["subject"] == "Quick one, Dana"
    assert tw.html_to_text(r1["body"]) == (
        f"Hi Dana,\n\nNew opener for Summit Builders.\n\n{line1}\n\nMike")
    # Omitted line: its paragraph goes, not a blank gap.
    tw.edit_step(camp, 3, "S", "Hi {FirstName},\n\n{PersonalLine}\n\nMike")
    r2 = {r["id"]: r for r in tw.load_review()}[rows[2]["id"]]
    assert tw.html_to_text(r2["body"]) == "Hi Dana,\n\nMike"
    # A hand edit is kept.
    tw.edit(rows[3]["id"], "Mine", "Hi Dana,\n\nMine.\n\nMike")
    assert tw.edit_step(camp, 4, "S", "Other")["kept"] == 1
    assert {r["id"]: r for r in tw.load_review()}[rows[3]["id"]]["subject"] == "Mine"


def test_edit_step_leaves_the_token_for_a_line_still_being_written(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    r = [x for x in tw.load_review() if x["tw_email_no"] == 2][0]
    tw.edit_step(r["campaign"], 2, "S", "Hi {FirstName},\n\n{PersonalLine}\n\nMike")
    got = {x["id"]: x for x in tw.load_review()}[r["id"]]
    assert tw.LINE_TOKEN in got["body"] and got["tw_line"] == tw.LINE_PENDING


def test_pdfs_attach_to_one_email_for_everyone_and_reach_the_queue(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    captured, rows, _l = _written(monkeypatch)
    camp = rows[0]["campaign"]
    assert tw.add_pdf(camp, 3, "Cost.pdf") == 1
    assert tw.add_pdf(camp, 3, "Cost.pdf") == 1          # no double
    assert tw.step_pdfs([x for x in tw.load_review() if x["tw_email_no"] == 3]) == ["Cost.pdf"]
    assert tw.add_sentence(camp, 3, "I attached the Cost sheet for your review.") == 1
    r3 = {x["id"]: x for x in tw.load_review()}[rows[2]["id"]]
    assert tw.html_to_text(r3["body"]).endswith(
        "I attached the Cost sheet for your review.\n\nMike")
    tw.approve([rows[2]["id"]])
    att = captured["items"][0]["attachments"]
    assert att == [str(fa._user_pdf_dir() / "Cost.pdf")]
    tw.add_pdf(camp, 4, "Cost.pdf")
    tw.remove_pdf(camp, 4, "Cost.pdf")
    assert {x["id"]: x for x in tw.load_review()}[rows[3]["id"]]["attachments"] == []


def test_save_for_later_holds_a_campaign_out_and_brings_it_back_spaced(
        isolated_appdata, with_user, monkeypatch):
    from datetime import date, datetime, timedelta
    _c, rows, _l = _written(monkeypatch)
    camp = rows[0]["campaign"]
    gaps = [datetime.fromisoformat(r["send_dt"]) for r in rows]
    assert tw.park(camp, True) == 5
    assert tw.ready_count() == 0
    assert all(r.get(tw.PARKED) for r in tw.waiting())
    # Ten days pass, then it comes back.
    tw._mutate(lambda rs: [r.update(send_dt=(datetime.fromisoformat(r["send_dt"])
                                             - timedelta(days=10)).isoformat())
                           for r in rs])
    tw.park(camp, False)
    back = sorted(tw.load_review(), key=lambda r: r["tw_email_no"])
    assert not any(r.get(tw.PARKED) for r in back)
    first = date.fromisoformat(back[0]["send_dt"][:10])
    assert first >= date.today() and first.weekday() < 5
    new = [datetime.fromisoformat(r["send_dt"]) for r in back]
    assert [b - new[0] for b in new] == [g - gaps[0] for g in gaps]


def test_late_approval_keeps_the_spacing(
        isolated_appdata, with_user, monkeypatch):
    from datetime import date, datetime, timedelta
    captured, rows, _l = _written(monkeypatch)
    tw._mutate(lambda rs: [r.update(send_dt=(datetime.fromisoformat(r["send_dt"])
                                             - timedelta(days=30)).isoformat())
                           for r in rs])
    tw.approve([r["id"] for r in rows])
    days = sorted(i["send_dt"][:10] for i in captured["items"])
    assert days[0] >= date.today().isoformat()
    assert len(set(days)) > 1                   # not all at once


def test_line_worker_fills_lines_and_falls_back_when_research_fails(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())

    def boom(*a, **k):
        raise RuntimeError("no network")
    monkeypatch.setattr(tw, "write_lines", boom)
    groups = tw._company_groups(tw.load_review())
    assert len(groups) == 1
    (key, _co), rows = next(iter(groups.items()))
    lines = tw.write_group(key, rows)
    ids = {r["id"] for r in rows}
    tw._mutate(lambda all_rows: tw._apply(all_rows, ids, lines, []))
    got = sorted(tw.load_review(), key=lambda r: r["tw_email_no"])
    assert [r["tw_line"] for r in got[:3]] == [tw.LINE_NONE, tw.LINE_FALLBACK,
                                               tw.LINE_NONE]
    assert tw.html_to_text(got[1]["body"]).startswith("Hi Dana,\n\n" + HESITANT)
    assert tw.LINE_TOKEN not in "".join(r["body"] for r in got)
    assert tw.approve([r["id"] for r in got])["approved"] == 5


def test_linkedin_task_shows_this_persons_note(monkeypatch):
    import inspect
    import flowdrip_app as fa
    src = inspect.getsource(fa)
    assert 'step.get("tw_linkedin")' in src
    assert "_tw.linkedin_text(step[\"tw_linkedin\"]" in src


def test_wired_into_the_app():
    import flowdrip_app as fa
    assert fa._TM_NAV_PAGES["approvals"] == "tm_approvals"
    rows = dict((sec, r) for sec, r in fa.SIDEBAR_NAV)["CAMPAIGNS"]
    assert ("approvals", "Awaiting Approval", None) in rows
    assert fa.SIDEBAR_PAGE_ROW["tm_approvals"] == "approvals"
    assert "approvals" in fa._SIDEBAR_ICONS
    # Its Start a Campaign card came off on 2026-12-07.
    assert all(o["key"] != "working" for o in fa.START_CAMPAIGN_OPTIONS)


# ── The pages draw (a stand-in ui records every label) ───────────────────

class _El:
    def __init__(self, log, text=""):
        self.log, self.value = log, text
        if text:
            log.append(str(text))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def classes(self, *a, **k):
        return self

    def style(self, *a, **k):
        return self

    def props(self, *a, **k):
        return self

    def on(self, *a, **k):
        return self


class _UI:
    def __init__(self):
        self.log = []

    def element(self, *a, **k):
        return _El(self.log)

    def label(self, text="", *a, **k):
        return _El(self.log, text)

    def input(self, label="", value="", **k):
        return _El(self.log, value)

    def textarea(self, label="", value="", **k):
        return _El(self.log, value)

    def notify(self, msg, **k):
        self.log.append(f"NOTIFY {msg}")

    def upload(self, *a, **k):
        return _El(self.log)

    def select(self, options=None, value=None, **k):
        self.log.extend(str(v) for v in (options or {}).values())
        return _El(self.log)

    def checkbox(self, text="", value=False, **k):
        return _El(self.log, text)


def test_picker_page_draws_every_sequence_and_its_steps(monkeypatch):
    import tm_working_page as twp
    import tm_custom_campaign_page as tmc
    fake = _UI()
    monkeypatch.setattr(twp, "ui", fake)
    monkeypatch.setattr(tmc, "ui", fake)
    for key in ALL_KEYS:
        s = types.SimpleNamespace(_tws={"key": key, "open": 5,
                                        "building": False, "err": ""})
        fake.log.clear()
        twp.render_page(s, lambda: None)
        text = "\n".join(fake.log)
        seq = tw.sequence(key)
        assert seq["sequence"] in text
        assert all(st["subject"] in text for st in tw.email_steps(seq))
        # Email 2 is open: its script shows, the AI slot is explained.
        assert "AI writes one sentence here" in text
        assert ("Draft: Claude wrote this one" in text) == seq["draft"]


def test_approvals_page_has_one_approve_button_over_every_email(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    import tm_working_page as twp
    _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    fake = _UI()
    monkeypatch.setattr(twp, "ui", fake)
    monkeypatch.setattr(twp.asyncio, "ensure_future", lambda c: c.close())
    monkeypatch.setattr(tw, "resume_if_stalled", lambda o: None)
    s = types.SimpleNamespace(_user_email="tester@example.com", _tw_edit=None)
    twp.render_approvals(s, lambda: None)
    text = "\n".join(fake.log)
    # One approval for everything; no per-email or per-group Approve.
    assert sum(1 for x in fake.log if x.startswith("Approve")) == 1
    assert "Approve all 4" in text      # 1 line still being written
    assert "5 emails to 1 person" in text
    assert "Writing personal lines for 1 email:" in text
    # Each email of the sequence shows once, how it reads.
    assert "The question I'd ask too" in text
    assert text.count("See each person's email (1)") == 5
    # Opening a step lists each person with Edit and Skip.
    no5 = [r for r in tw.load_review() if r["tw_email_no"] == 5][0]
    s._tw_open = {f"{no5['campaign']}|5"}
    fake.log.clear()
    twp.render_approvals(s, lambda: None)
    assert "Hide each person's email" in fake.log
    assert "Skip" in fake.log and "Edit" in fake.log
    # Editing one shows its text in the boxes.
    s._tw_open, s._tw_edit = set(), {"id": no5["id"]}
    fake.log.clear()
    twp.render_approvals(s, lambda: None)
    assert sum(1 for x in fake.log if "consider for Summit Builders?" in x) >= 2
    # Edit for everyone shows the template with its tokens.
    s._tw_edit, s._tw_step_edit = None, f"{no5['campaign']}|5"
    fake.log.clear()
    twp.render_approvals(s, lambda: None)
    assert any("consider for {CompanyShort}?" in x for x in fake.log)
    assert "Save for everyone" in fake.log
    # Add a PDF: upload, and make a ThriveModal one; never on Email 1.
    s._tw_step_edit, s._tw_pdf = None, f"{no5['campaign']}|5"
    fake.log.clear()
    twp.render_approvals(s, lambda: None)
    assert "Upload a PDF" in fake.log and "Make it" in fake.log
    assert "Staffing Cost Comparison" in fake.log
    assert fake.log.count("Add a PDF") == 3              # Emails 2-4
    assert any("First emails go without attachments" in x for x in fake.log)
    # Save for later: out of Approve all, in its own section.
    tw.park(no5["campaign"], True)
    s._tw_pdf = None
    fake.log.clear()
    twp.render_approvals(s, lambda: None)
    assert "Saved for later" in fake.log and "Bring back to approve" in fake.log
    assert not any(x.startswith("Approve all") for x in fake.log)
    # Nothing waiting: the empty state says where they come from.
    tw.skip([r["id"] for r in tw.load_review()])
    fake.log.clear()
    twp.render_approvals(s, lambda: None)
    assert any("Nothing waiting" in x for x in fake.log)


# ── Starting one from Claude (connector) and the AI Prompt job ────────────

@pytest.mark.parametrize("said, key", [
    ("Construction", "construction"), ("staffing", "recruitment"),
    ("Staffing and Recruiting", "recruitment"), ("recruiting firms", "recruitment"),
    ("home health", "home_care"), ("Home Healthcare", "home_care"),
    ("3PL", "logistics"), ("freight brokers", "logistics"),
    ("Engineering Working Sequence", "engineering"), ("MEP firms", "engineering"),
    ("bakeries", ""), ("", ""),
])
def test_resolve_key(said, key):
    assert tw.resolve_key(said) == key


def test_summary_lists_every_step_and_what_ai_writes():
    sm = tw.summary(tw.sequence("logistics"))
    assert sm["draft"] is True and len(sm["steps"]) == 10
    assert sm["steps"][0]["type"] == "linkedin"
    emails = [x for x in sm["steps"] if x["type"] == "email"]
    assert [x["ai_writes"] for x in emails] == (
        ["nothing: fixed email", "one personal sentence"]
        + ["nothing: fixed email"] * 3)


@pytest.fixture
def wapi(isolated_appdata, with_user, monkeypatch, tmp_path):
    import flowdrip_app as fa
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    captured, workers = _stub_queue_env(monkeypatch)
    monkeypatch.setattr(fa, "_api_keys_path", lambda: tmp_path / "keys.json")
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)
    monkeypatch.setattr(fa, "_switch_to_user_paths", lambda *a, **k: None)
    monkeypatch.setattr(fa, "is_on_dnc", lambda e: e == "blocked@x.com")
    app = FastAPI()
    app.get("/api/v1/tm/working")(fa.api_tm_working)
    app.post("/api/v1/tm/working")(fa.api_tm_working_start)
    client = TestClient(app)
    key = fa._mint_api_key("tester@example.com")
    return {"c": client, "h": {"X-API-Key": key}, "queue": captured,
            "workers": workers}


def test_connector_lists_the_sequences(wapi):
    r = wapi["c"].get("/api/v1/tm/working", headers=wapi["h"])
    assert r.status_code == 200
    data = r.json()
    assert [q["key"] for q in data["sequences"]] == (
        ALL_KEYS + ["private_equity"] + TEN_KEYS)
    assert data["waiting_for_approval"] == 0
    assert wapi["c"].get("/api/v1/tm/working").status_code == 401


def test_connector_start_creates_launches_and_holds_everything(wapi):
    people = [
        {"email": "dana@summit.com", "firstName": "Dana", "lastName": "Ruiz",
         "company": "Summit Builders, Inc.", "title": "President"},
        {"Email": "lee@summit.com", "FirstName": "Lee", "company": "Summit Builders"},
        {"email": "dana@summit.com", "first_name": "Dana"},       # duplicate
        {"email": "not-an-email", "first_name": "X"},
    ]
    r = wapi["c"].post("/api/v1/tm/working", headers=wapi["h"],
                       json={"industry": "contractors", "contacts": people})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["industry"] == "Construction" and d["contacts"] == 2
    assert d["companies"] == 1 and d["invalid_email"] == 1
    assert d["emails_waiting_for_approval"] == 10
    assert wapi["queue"]["items"] is None                 # nothing to send
    assert len(tw.waiting()) == 10
    assert wapi["workers"] == ["tester@example.com"]
    import flowdrip_app as fa
    camp = [c for c in fa.load_campaigns() if c.get("name") == d["campaign"]][0]
    assert camp["status"] == "active" and camp["tm_working"]["key"] == "construction"


def test_connector_start_refuses_bad_input(wapi):
    post = lambda b: wapi["c"].post("/api/v1/tm/working", headers=wapi["h"], json=b)
    assert "industry must be one of" in post({"industry": "bakeries",
                                              "contacts": [{"email": "a@b.com"}]}).json()["error"]
    assert post({"industry": "construction"}).status_code == 400
    assert post({"industry": "construction", "list": "Nope"}).status_code == 404
    assert post({"industry": "construction",
                 "contacts": [{"email": "bad"}]}).status_code == 400
    assert post({"industry": "construction", "contacts": [{"email": "a@b.com"}],
                 "start_date": "soon"}).status_code == 400


def test_mcp_tool_and_client_method_exist():
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    src = (root / "mcp_server/dripdrop_mcp.py").read_text(encoding="utf-8")
    names = [n.name for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.AsyncFunctionDef)]
    assert "tm_working_sequence" in names
    assert "never write or rewrite" in src
    client = (root / "mcp_server/dripdrop_client.py").read_text(encoding="utf-8")
    assert "async def tm_working_sequence" in client
    assert '_tm_post("working"' in client and '_tm_get("working")' in client


def _flat(text):
    return " ".join(text.split())


def test_ai_prompt_job_starts_it_through_the_connector():
    import ai_prompts
    import tm_prompts as t
    assert t.WORKING_LABELS == [q["label"] for q in tw.load_sequences()]
    # Its own section with ONE tile; the industry is picked on the next
    # screen (Mike 2026-11-27).
    groups = dict(t.TM.tile_groups)
    assert groups["ThriveModal Sequences"] == [
        "working_seq", "pe_seq", "recruit10_seq", "construct10_seq",
        "engineer10_seq"]
    assert [h for h, _ in t.TM.tile_groups][-2:] == ["ThriveModal Sequences",
                                                     "Off script"]
    st = t.STARTER_BY_ID["working_seq"]
    assert st["routine"] == "tm_working" and st["vals"] == {}
    f = t.ROUTINE_BY_KEY["tm_working"]["field_by_key"]["industry"]
    assert f["options"] == [q["label"] for q in tw.load_sequences()]
    req = ai_prompts._req_from_starter(st, t.TM)
    req["vals"]["industry"] = "Home Healthcare"
    p = _flat(t.build_prompt(req))
    assert "tm_working_sequence action='list'" in p
    assert "industry 'Home Healthcare'" in p
    assert "never write, reword or improve" in p
    assert "stop and ask me for it" in p

    # Saved list in inboxslide: Claude reads that list and starts with it.
    req["vals"].update(contacts_source=t.WS_IX, list_name="TM - Home Care")
    p = _flat(t.build_prompt(req))
    assert "list_name 'TM - Home Care'" in p and "stop and ask me for it" not in p
    assert "Where:" not in p
    # No list named: Claude shows the saved lists and asks.
    req["vals"]["list_name"] = ""
    assert "ask which one to use" in _flat(t.build_prompt(req))

    # ZoomInfo: Claude finds them, with the industry's titles by default.
    req["vals"].update(contacts_source=t.WS_ZI, location="Ohio")
    p = _flat(t.build_prompt(req))
    assert "ZoomInfo connector" in p and "in Ohio" in p
    assert t.WORKING_BUYERS["home_care"] in p
    assert "never guess an email" in p
    assert "campaigns_list" in p and "tm_clients" in p
    req["vals"]["who_to_reach"] = "Owner only"
    assert "best fit first: Owner only" in _flat(t.build_prompt(req))
    assert set(t.WORKING_BUYERS) == (set(ALL_KEYS) | {"private_equity"}
                                     | set(TEN_KEYS))


def test_approvals_poll_holds_while_editing():
    """The Awaiting Approval poll must not rebuild the page while an edit box is
    open, or the typed text and cursor vanish."""
    import types
    import tm_working_page as twp
    s = types.SimpleNamespace()
    assert not twp._editing(s)
    s._tw_edit = {"id": "x"}
    assert twp._editing(s)
    s._tw_edit = None
    s._tw_step_edit = "camp|2"
    assert twp._editing(s)


def test_step_edit_reaches_the_campaign_on_the_campaigns_page(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    _c, rows, _line = _written(monkeypatch)
    fa.save_campaign(_camp())
    fa._cache_campaigns.invalidate()
    tw.edit_step("WS Test", 2, "New subject {FirstName}",
                 "Hi {FirstName},\n\n{PersonalLine}\n\nNew text.\n\nMike")
    fa._cache_campaigns.invalidate()
    camp = [c for c in fa.load_campaigns() if c.get("name") == "WS Test"][0]
    st = [e for e in camp["emails"] if e.get("tw_email_no") == 2][0]
    assert st["subject"] == "New subject {FirstName}"
    assert tw.html_to_text(st["body"]) == (
        "Hi {FirstName},\n\n{PersonalLine}\n\nNew text.\n\nMike")


def test_cancelled_campaign_is_never_approved(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    captured, _w = _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    monkeypatch.setattr(tw, "cancelled_campaigns", lambda: {"WS Test"})
    e4 = [r for r in tw.load_review() if r["tw_email_no"] == 4][0]["id"]
    res = tw.approve([e4])
    assert res["approved"] == 0 and res["skipped"] == ["WS Test: campaign is cancelled"]
    assert captured["items"] is None


def test_take_back_brings_unsent_emails_back_to_edit_and_reapprove(
        isolated_appdata, with_user, monkeypatch):
    import json
    import flowdrip_app as fa
    _stub_queue_env(monkeypatch)
    fa.queue_campaign_emails(_camp())
    monkeypatch.setattr(fa, "_FUNNELFORGE_OK", False)   # real queue file
    monkeypatch.setattr(tw, "cancelled_campaigns", lambda: set())
    rows = sorted(tw.load_review(), key=lambda r: r["tw_email_no"])
    e4, e5 = rows[3]["id"], rows[4]["id"]
    assert tw.approve([e4, e5])["approved"] == 2
    qp = fa._user_queue_path()
    q = json.loads(qp.read_text(encoding="utf-8"))
    for d in q:                      # one already went out
        if d["id"] == e5:
            d["status"] = "sent"
    qp.write_text(json.dumps(q), encoding="utf-8")
    assert tw.approved_unsent() == {"WS Test": 1}
    assert tw.take_back("WS Test") == 1
    got = {r["id"]: r["status"] for r in tw.load_review()}
    assert got[e4] == tw.AWAITING and got[e5] == tw.APPROVED
    assert [d["id"] for d in json.loads(qp.read_text(encoding="utf-8"))] == [e5]
    assert tw.edit(e4, "Edited", "Hi Dana,\n\nEdited.\n\nMike")
    assert tw.approve([e4])["approved"] == 1
    q = {d["id"]: d for d in json.loads(qp.read_text(encoding="utf-8"))}
    assert q[e4]["subject"] == "Edited" and q[e4]["status"] == "pending"


def test_open_edit_box_saves_itself_before_any_rebuild():
    import types
    import tm_working_page as twp

    class _Box:
        def __init__(self, v):
            self.value, self.handlers = v, {}

        def on(self, ev, fn):
            self.handlers[ev] = fn
    saved = []
    s = types.SimpleNamespace()
    subj, body = _Box("S"), _Box("B")
    twp._autosave(s, subj, body, lambda a, b: saved.append((a, b)))
    twp._flush(s)                       # nothing changed: nothing saved
    assert saved == []
    twp._autosave(s, subj, body, lambda a, b: saved.append((a, b)))
    body.value = "B typed"
    body.handlers["blur"]()             # leaving the box saves it
    assert saved == [("S", "B typed")]
    twp._flush(s)                       # same text: not saved twice
    assert saved == [("S", "B typed")]
    subj.value = "S2"
    subj.handlers["blur"]()             # the box keeps saving after a flush
    assert saved == [("S", "B typed"), ("S2", "B typed")]


def test_step_edit_is_saved_for_the_next_run_of_the_sequence(
        isolated_appdata, with_user, monkeypatch):
    import flowdrip_app as fa
    _c, rows, _line = _written(monkeypatch)
    tw.edit_step(rows[0]["campaign"], 1, "Let's solve your backlog",
                 "Hi {FirstName},\n\nMy own opener.\n\nMike")
    tw.edit_step(rows[0]["campaign"], 2, "Following up",
                 "Hi {FirstName},\n\n{PersonalLine}\n\nMine.\n\nMike")
    seq = tw.sequence("construction")
    em = tw.email_steps(seq)
    assert em[0]["subject"] == "Let's solve your backlog"
    assert tw.email_text(em[0]) == "Hi {FirstName},\n\nMy own opener.\n\nMike"
    assert em[1]["mode"] == "ai_prompt" and em[1]["prompt"]  # line rules kept
    # The shared script itself is untouched, other sequences too.
    raw = [s for s in tw.load_sequences() if s["key"] == "construction"][0]
    assert "tw_saved_body" not in tw.email_steps(raw)[0]
    assert "tw_saved_body" not in tw.email_steps(tw.sequence("engineering"))[0]
    # A new run starts from the saved text, the AI line still goes in.
    from datetime import date
    camp = tw.new_campaign("tester@example.com", "construction", "WS Two",
                           date.today())
    camp["contacts"] = [{"email": "lee@acme.com", "first_name": "Lee",
                         "company": "Acme Builders LLC"}]
    fa.queue_campaign_emails(camp)
    new = sorted([r for r in tw.load_review() if r["campaign"] == "WS Two"],
                 key=lambda r: r["tw_email_no"])
    assert new[0]["subject"] == "Let's solve your backlog"
    assert tw.html_to_text(new[0]["body"]).startswith("Hi Lee,\n\nMy own opener.")
    assert new[1]["tw_line"] == tw.LINE_PENDING


def test_approved_email_gets_the_signature_under_mike_once(monkeypatch):
    """Mike 2026-11-29: the signature goes under "Mike" on every Working
    Sequence email, added only as it is approved into the send queue."""
    fa = tw._ff()
    monkeypatch.setattr(fa, "_load_signature_text", lambda:
                        "\n\nMichael Vaughn\nAccount Executive & Offshore Partner\nThriveModal Inc")
    row = {"id": "x", "body": "Hi Dana,<br><br>Worth a look?<br><br>Mike",
           "send_dt": "2030-01-01T09:00:00", "send_tz": "", "tw_line": "none"}
    item = tw.queue_item(row)
    sig = ("Michael Vaughn<br>Account Executive &amp; Offshore Partner"
           "<br>ThriveModal Inc")
    assert item["body"] == row["body"] + "<br><br>" + sig
    assert row["body"].endswith("Mike")              # Awaiting Approval copy untouched
    assert tw.queue_item(dict(row, body=item["body"]))["body"] == item["body"]
    monkeypatch.setattr(fa, "_load_signature_text", lambda: "")
    assert tw.queue_item(row)["body"] == row["body"]


# ── Private Equity Sequence (Mike 2026-12-07) ─────────────────────────────

def test_private_equity_is_ten_emails_five_calls_no_ai():
    seq = tw.sequence("private_equity", use_saved=False)
    kinds = [st["type"] for st in seq["steps"]]
    assert kinds.count("email") == 10 and kinds.count("call") == 5
    assert len(kinds) == 15 and kinds[0] == "email"
    assert tw.ai_steps(seq) == []
    steps = tw.build_steps(seq)
    assert [st["delay_days"] for st in steps] == [
        0, 1, 1, 2, 0, 3, 2, 0, 3, 3, 0, 3, 4, 0, 4]
    assert [st["tw_email_no"] for st in steps
            if st["channel"] == "email"] == list(range(1, 11))
    # Every call carries its script, with merge tokens for the task list.
    calls = [st for st in steps if st["step_type"] == "call"]
    assert all("LIVE:" in c["script_notes"] and "VOICEMAIL:" in c["script_notes"]
               for c in calls)
    assert "{CompanyShort}" in calls[0]["script_notes"]
    assert "Acme" in tw.merge(calls[0]["script_notes"], "Sam", "Acme, Inc.")


def test_private_equity_copy_keeps_the_house_rules():
    seq = tw.sequence("private_equity", use_saved=False)
    text = _all_copy(seq) + "\n".join(st.get("script") or ""
                                      for st in seq["steps"])
    assert "—" not in text and "–" not in text
    low = text.lower()
    # No benefits in the rate, the only price is the average monthly one,
    # and the saving is always "up to".
    assert "benefits" not in low and "hmo" not in low
    assert "average about $2,000 a month" in text
    assert text.count("$") == text.count("$2,000")
    # Email 1 is Mike's own intro (2026-12-07): no percentage in the copy.
    assert "70%" not in text and "fraction of the cost" in text
    assert "about three weeks" in text
    for banned in ("guarantee", "risk free", "zero risk", "24/7", "hipaa"):
        assert banned not in low
    for st in tw.email_steps(seq):
        assert st["body"].startswith("Hi {{first_name}},")
        assert st["body"].endswith("\n\nMike")
        assert len(st["body"].split()) <= 125, st["name"]


def test_private_equity_pdfs_ride_emails_3_6_9():
    seq = tw.sequence("private_equity", use_saved=False)
    plan = tw.pdf_plan(seq)
    assert sorted(plan) == [3, 6, 9]
    assert [plan[n]["kind"] for n in (3, 6, 9)] == [
        "tm_roles_map", "tm_cost_compare", "tm_first_90"]
    assert all(p["line"].startswith("I attached") for p in plan.values())
    assert tw.pdf_plan(tw.sequence("construction", use_saved=False)) == {}


def test_planned_pdfs_attach_to_their_emails(tmp_path, monkeypatch):
    rows = [{"id": f"r{n}", "status": tw.AWAITING, "campaign": "PE Test",
             "tw_email_no": n, "attachments": [],
             "body": "Hi Sam,<br><br>Body.<br><br>Mike"} for n in range(1, 11)]
    store = {"rows": rows}
    monkeypatch.setattr(tw, "load_review", lambda: store["rows"])
    monkeypatch.setattr(tw, "_save_review", lambda r: store.update(rows=r))
    ff = types.SimpleNamespace(_user_pdf_dir=lambda: tmp_path)
    monkeypatch.setattr(tw, "_ff", lambda: ff)
    seen = {}

    def build(kinds, company, role, location, industry):
        seen.update(kinds=kinds, industry=industry, company=company)
        # The cost sheet could not be made: that email goes without one.
        return {k: k + ".pdf" for k in kinds if k != "tm_cost_compare"}

    done = tw.attach_planned_pdfs("PE Test", "private_equity", build=build)
    assert done == {3: "tm_roles_map.pdf", 9: "tm_first_90.pdf"}
    assert seen["company"] == "" and "Home services" in seen["industry"]
    by = {r["tw_email_no"]: r for r in store["rows"]}
    assert [a.replace("\\", "/").split("/")[-1]
            for a in by[3]["attachments"]] == ["tm_roles_map.pdf"]
    assert by[6]["attachments"] == [] and by[1]["attachments"] == []
    assert by[3]["body"].endswith(
        "where to start.<br><br>Mike") and "I attached" in by[9]["body"]
    assert "I attached" not in by[6]["body"]


def test_private_equity_resolves_and_has_its_own_tile():
    import ai_prompts
    import tm_prompts as t
    for said in ("Private Equity", "private equity sequence", "PE",
                 "PE-backed platform companies"):
        assert tw.resolve_key(said) == "private_equity", said
    assert tw.resolve_key("Construction") == "construction"
    st = t.STARTER_BY_ID["pe_seq"]
    assert st["label"] == "Private Equity Sequence"
    assert st["routine"] == "tm_working"
    req = ai_prompts._req_from_starter(st, t.TM)
    assert req["vals"]["industry"] == "Private Equity"
    p = _flat(t.build_prompt(req))
    assert "industry 'Private Equity'" in p
    assert "never write, reword or improve" in p


def test_pdfs_sync_onto_the_campaign_for_previews(monkeypatch):
    camp = tw.new_campaign("me", "private_equity", "PE Test", tw.date.today())
    rows = [{"id": f"r{n}", "status": tw.AWAITING, "campaign": "PE Test",
             "tw_email_no": n,
             "attachments": (["/pdfs/roles.pdf"] if n == 3 else [])}
            for n in range(1, 11)]
    saved = []
    ff = types.SimpleNamespace(load_campaigns=lambda: [camp],
                               save_campaign=saved.append)
    monkeypatch.setattr(tw, "_ff", lambda: ff)
    monkeypatch.setattr(tw, "load_review", lambda: rows)
    assert tw.sync_campaign_pdfs("PE Test") == 1 and len(saved) == 1
    by = {st["tw_email_no"]: st for st in camp["emails"]
          if st["channel"] == "email"}
    assert by[3]["attachments"] == ["roles.pdf"]
    assert by[3]["body"].endswith("where to start.<br><br>Mike")
    assert by[6]["attachments"] == [] and "I attached" not in by[6]["body"]
    # A second call changes nothing.
    assert tw.sync_campaign_pdfs("PE Test") == 0 and len(saved) == 1


# ── The 10-email industry sequences (Mike 2026-12-07) ─────────────────────

@pytest.mark.parametrize("key", TEN_KEYS)
def test_ten_email_sequences_match_the_private_equity_shape(key):
    seq = tw.sequence(key, use_saved=False)
    pe = tw.sequence("private_equity", use_saved=False)
    assert [st["type"] for st in seq["steps"]] == [st["type"] for st in pe["steps"]]
    assert ([st["delay_days"] for st in tw.build_steps(seq)]
            == [st["delay_days"] for st in tw.build_steps(pe)])
    assert tw.ai_steps(seq) == []
    plan = tw.pdf_plan(seq)
    assert [plan[n]["kind"] for n in (3, 6, 9)] == [
        "tm_roles_map", "tm_cost_compare", "tm_first_90"]
    calls = [st for st in tw.build_steps(seq) if st["step_type"] == "call"]
    assert len(calls) == 5 and all(
        "LIVE:" in c["script_notes"] and "VOICEMAIL:" in c["script_notes"]
        for c in calls)


@pytest.mark.parametrize("key", TEN_KEYS)
def test_ten_email_copy_keeps_the_house_rules(key):
    seq = tw.sequence(key, use_saved=False)
    text = _all_copy(seq) + " ".join(st.get("script") or ""
                                     for st in seq["steps"])
    low = text.lower()
    assert chr(8212) not in text and chr(8211) not in text
    assert "benefits" not in low and "hmo" not in low
    # Only the approved average monthly rates, and no percentages at all.
    assert text.count("$") == text.count("$2,000") + text.count("$2,400")
    assert "averages about $" in text and "%" not in text
    assert "ebitda" not in low and "about three weeks" in text
    for banned in ("guarantee", "risk free", "zero risk", "24/7", "hipaa",
                   "75%", "private equity", "add-on"):
        assert banned not in low, banned
    for st in tw.email_steps(seq):
        assert st["body"].startswith("Hi {{first_name}},")
        assert st["body"].endswith("Mike")
        assert len(st["body"].split()) <= 125, st["name"]
    first = tw.email_steps(seq)[0]["body"]
    assert "I spent 14 years running a recruiting desk" in first
    assert "where it works and where it doesn't" in first


def test_ten_email_sequences_keep_to_their_own_industry():
    words = {"construction_10": ("sourcer", "redline", "ATS", "AutoCAD"),
             "engineering_10": ("sourcer", "takeoff", "ATS", "pay app"),
             "recruitment_10": ("takeoff", "redline", "Bluebeam", "AutoCAD")}
    for key, banned in words.items():
        scripts = " ".join(st.get("body") or st.get("script") or ""
                           for st in tw.sequence(key, use_saved=False)["steps"])
        for w in banned:
            assert w.lower() not in scripts.lower(), (key, w)


def test_ten_email_sequences_resolve_and_have_tiles():
    import ai_prompts
    import tm_prompts as t
    import tm_vertical_newsletters as tvn
    pairs = {"Construction (10 emails)": "construction_10",
             "Engineering (10 emails)": "engineering_10",
             "Staffing and Recruiting (10 emails)": "recruitment_10",
             "Construction 10-Email Sequence": "construction_10"}
    for said, key in pairs.items():
        assert tw.resolve_key(said) == key, said
    # The plain industry names still mean Mike's own Nooks scripts.
    assert tw.resolve_key("Construction") == "construction"
    assert tw.resolve_key("Staffing") == "recruitment"
    for tid, _icon, label, _who, industry in t.TEN_EMAIL_TILES:
        st = t.STARTER_BY_ID[tid]
        assert st["label"] == label
        req = ai_prompts._req_from_starter(st, t.TM)
        assert req["vals"]["industry"] == industry
        assert f"industry '{industry}'" in _flat(t.build_prompt(req))
    # Each graduates into its industry's newsletter.
    for key in TEN_KEYS:
        camp = {"tm_working": {"key": key},
                "template_name": tw.sequence(key)["sequence"]}
        assert tvn.vertical_for(camp) == key[:-3]


def test_planned_pdfs_are_retried_after_a_restart(tmp_path, monkeypatch):
    def row(n, camp="PE Test", **kw):
        return dict({"id": f"{camp}{n}", "status": tw.AWAITING,
                     "campaign": camp, "tw_key": "private_equity",
                     "tw_email_no": n, "attachments": [],
                     "body": "Hi Sam,<br><br>Body.<br><br>Mike"}, **kw)
    rows = ([row(n) for n in range(1, 11)]
            + [row(n, "Dropped") for n in range(1, 11)]
            + [row(3, "Nooks", tw_key="construction")])
    store = {"rows": rows}
    monkeypatch.setattr(tw, "load_review", lambda: store["rows"])
    monkeypatch.setattr(tw, "_save_review", lambda r: store.update(rows=r))
    ff = types.SimpleNamespace(
        _user_pdf_dir=lambda: tmp_path,
        load_campaigns=lambda: [{"name": "Dropped", "status": "cancelled"}])
    monkeypatch.setattr(tw, "_ff", lambda: ff)
    # Nothing attached yet: the live campaign is stalled; the cancelled one
    # and a sequence with no planned PDFs are not.
    assert tw.stalled_pdf_campaigns() == {"PE Test": "private_equity"}

    def build(kinds, company, role, location, industry):
        return {k: k + ".pdf" for k in kinds if k != "tm_cost_compare"}

    tw.attach_planned_pdfs("PE Test", "private_equity", build=build)
    # Email 6 got nothing: one more try, then it is left alone.
    assert tw.stalled_pdf_campaigns() == {"PE Test": "private_equity"}
    tw.attach_planned_pdfs("PE Test", "private_equity", build=build)
    assert tw.stalled_pdf_campaigns() == {}
    # A PDF the user takes off an email is not put back.
    tw.remove_pdf("PE Test", 3, "tm_roles_map.pdf")
    assert tw.stalled_pdf_campaigns() == {}


def test_cancelled_campaign_leaves_to_approve(monkeypatch):
    """Mike, 2026-12-07: four cancelled test campaigns still showed 40
    emails under Approve all, and approving only said "campaign is
    cancelled". A cancelled campaign's emails are not waiting."""
    import tm_working as tw
    rows = [{"id": "a", "status": tw.AWAITING, "campaign": "Dead", "to": "a@x.com"},
            {"id": "b", "status": tw.AWAITING, "campaign": "Live", "to": "b@x.com"}]
    monkeypatch.setattr(tw, "cancelled_campaigns", lambda: {"Dead"})
    assert [r["id"] for r in tw.waiting(rows, blocked=set())] == ["b"]
    monkeypatch.setattr(tw, "cancelled_campaigns", lambda: set())
    assert [r["id"] for r in tw.waiting(rows, blocked=set())] == ["a", "b"]
