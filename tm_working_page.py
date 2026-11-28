"""The two Working Sequence pages (logic in tm_working.py):

  * Use a Working Sequence (tm_working): pick the industry, read every step
    exactly as it will go, then create the draft campaign and pick its
    contacts on the campaign's own Choose Contacts screen.
  * To Approve (tm_approvals): every Working Sequence email waits here,
    personal line written in, until it is approved, edited or skipped.
    Nothing from a Working Sequence sends without an approval.
"""

import asyncio
from datetime import date, datetime

from nicegui import ui

import tm_working as tw
import tm_custom_campaign_page as tmc

_KIND = {"linkedin_connection_request": ("in", "indigo", "LinkedIn"),
         "call": ("☎", "call_col", "Call"),
         "email": ("✉", "email_col", "Email")}


def _ff():
    return tw._ff()


def _state(s) -> dict:
    st = getattr(s, "_tws", None)
    if not isinstance(st, dict):
        st = {"key": tw.keys()[0], "open": None, "building": False, "err": ""}
        s._tws = st
    return st


def open_page(s, rf, key: str = ""):
    """Open the picker fresh (the Start a Campaign dialog's card)."""
    ff = _ff()
    try:
        s._nav_history.append(ff._nav_snapshot(s))
    except Exception:
        pass
    ff._reset_wizard_state(s)
    s._tws = None
    if key in tw.keys():
        _state(s)["key"] = key
    s.loaded_camp = None
    s.hub = "sales"
    s.sp = tw.PAGE_KEY
    rf()


def _header(title, sub, back_label="", on_back=None):
    with ui.element("div").style(
            "display:flex;align-items:flex-start;justify-content:space-between;"
            "gap:12px;margin-bottom:14px;max-width:920px;"):
        with ui.element("div"):
            ui.label(title).classes("fd-h1")
            ui.label(sub).classes("fd-sub")
        if on_back:
            with ui.element("button").classes("fd-gb").style(
                    "padding:6px 14px;font-size:11px;white-space:nowrap;"
                    ).on("click", on_back):
                ui.label(back_label)


def _script_block(text: str, highlight: bool = True):
    """Mike's copy as it will read, with the AI's one sentence marked."""
    C = _ff().C
    with ui.element("div").style(
            f"background:{C['bg']};border:1px solid {C['border']};"
            f"border-radius:8px;padding:12px 14px;margin-top:8px;"):
        for para in (text or "").split("\n\n"):
            if para.strip() == "[PERSONALIZED LINE]" and highlight:
                ui.label("AI writes one sentence here from research on the "
                         "company. If it cannot back it up, the fallback "
                         "line goes in or the sentence is left out."
                         ).style(
                    f"font-size:12px;font-style:italic;color:{C['teal']};"
                    f"border-left:3px solid {C['teal']};padding:2px 0 2px 8px;"
                    f"margin:0 0 10px;display:block;")
                continue
            ui.label(para).style(
                f"font-size:12px;color:{C['text']};line-height:1.6;"
                f"white-space:pre-wrap;margin:0 0 10px;display:block;")


def _step_row(st: dict, seq: dict, w: dict, rf):
    C = _ff().C
    kind = st.get("type")
    ico, col, word = _KIND.get(kind, ("•", "muted", kind))
    n = st.get("step")
    is_open = w["open"] == n
    title = st.get("subject") or st.get("name") or word
    if kind == "call":
        title = st.get("name") or "Call"
    tag = {"ai_prompt": "Script + one AI sentence",
           "fixed_template": "Fixed email, no AI"}.get(st.get("mode") or "",
                                                      "")
    if st.get("tw_saved_body"):
        tag = "Your saved version" + (", one AI sentence"
                                      if tw.LINE_TOKEN in st["tw_saved_body"]
                                      else "")
    if kind == "linkedin_connection_request":
        tag = "Note + two follow-ups to copy"
    elif kind == "call":
        tag = "Dial task"

    def _toggle(n=n):
        w["open"] = None if w["open"] == n else n
        rf()
    with ui.element("div").style(
            f"border:1px solid {C['border']};border-radius:10px;"
            f"background:{C['card']};margin-bottom:8px;"):
        with ui.element("div").style(
                "display:flex;align-items:center;gap:12px;padding:10px 14px;"
                + ("cursor:pointer;" if kind != "call" else "")
                ).on("click", _toggle if kind != "call" else (lambda: None)):
            ui.label(f"Day {st.get('day', 0)}").style(
                f"font-size:11px;font-weight:700;color:{C['muted']};"
                f"min-width:48px;")
            ui.label(ico).style(
                f"width:24px;height:24px;border-radius:6px;display:flex;"
                f"align-items:center;justify-content:center;font-size:12px;"
                f"font-weight:800;color:#fff;background:{C[col]};flex-shrink:0;")
            with ui.element("div").style("flex:1;min-width:0;"):
                ui.label(title).style(
                    f"font-size:13px;font-weight:700;color:{C['text_l']};")
                ui.label(f"{st.get('name')}  ·  {tag}" if kind == "email"
                         else tag).style(f"font-size:11px;color:{C['muted']};")
            if kind != "call":
                ui.label("Hide" if is_open else "Read it").style(
                    f"font-size:11px;color:{C['teal']};font-weight:700;")
        if is_open:
            with ui.element("div").style("padding:0 14px 14px 74px;"):
                if kind == "linkedin_connection_request":
                    li = {k: st.get(k) for k in ("invite_note", "on_accept",
                                                 "on_not_accepted")}
                    _script_block(tw.linkedin_text(li, "[first name]",
                                                   "[company]"), False)
                else:
                    _script_block(tw.email_text(st))


def render_page(s, rf):
    ff = _ff()
    C = ff.C
    w = _state(s)

    def _back():
        if w["building"]:
            return
        s.sp = "start_seq"
        s._tab = ""
        rf()
    _header(tw.TITLE,
            "Mike's sequences for one industry, word for word. AI writes only "
            "the one personal sentence in email 2, from research on each "
            "company. Every email waits on To Approve until you OK it.",
            "← Back to Build a Campaign", _back)

    with ui.element("div").style("max-width:920px;"):
        ui.label("Which industry?").style(
            f"font-size:13px;font-weight:700;color:{C['text_l']};margin:4px 0 8px;")
        with ui.element("div").style(
                "display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px;"):
            for seq in tw.load_sequences():
                lbl = seq["label"] + ("  (draft)" if seq.get("draft") else "")

                def _pick(k=seq["key"]):
                    w["key"], w["open"] = k, None
                    rf()
                tmc._pill(lbl, w["key"] == seq["key"], _pick, size=12)

        seq = tw.sequence(w["key"]) or tw.load_sequences()[0]
        with ui.element("div").style(
                f"background:{C['surface']};border:1px solid {C['border']};"
                f"border-radius:10px;padding:14px 16px;margin-bottom:14px;"):
            ui.label(seq.get("sequence") or "").style(
                f"font-size:15px;font-weight:800;color:{C['text_l']};"
                f"font-family:'Nunito',sans-serif;")
            ui.label(seq.get("audience") or "").style(
                f"font-size:12px;color:{C['muted']};margin-top:2px;")
            n_e = len(tw.email_steps(seq))
            n_c = sum(1 for x in seq["steps"] if x.get("type") == "call")
            last = max((x.get("day") or 0) for x in seq["steps"])
            ui.label(f"{n_e} emails, {n_c} calls and a LinkedIn connect over "
                     f"{last} business days. Email 2 carries one "
                     f"researched sentence; 1, 3, 4 and 5 go exactly as "
                     f"written.").style(
                f"font-size:12px;color:{C['text']};margin-top:8px;line-height:1.5;")
            if seq.get("draft"):
                ui.label("Draft: Claude wrote this one from the Construction "
                         "sequence's shape. Read it before you use it, and "
                         "tell Claude what to change.").style(
                    f"font-size:12px;font-weight:600;color:{C['warn']};"
                    f"margin-top:8px;line-height:1.5;")

        for st in seq["steps"]:
            _step_row(st, seq, w, rf)

        if w["err"]:
            ui.label(w["err"]).style(
                f"font-size:12px;color:{C['danger']};margin:10px 0;")
        tmc._big_button(
            "Creating..." if w["building"] else
            f"Create the {seq['label']} campaign and pick contacts →",
            lambda: _create(s, rf, seq["key"]), off=w["building"])
        tmc._note("Creates a draft. Nothing is written or sent until you "
                  "launch it, and then every email waits on To Approve.",
                  margin="margin:8px 0 24px;")


def _create(s, rf, key):
    ff = _ff()
    w = _state(s)
    seq = tw.sequence(key)
    try:
        owner = getattr(s, "_user_email", "") or ""
        name = tmc._unique_camp_name(seq.get("sequence") or tw.TITLE)
        start = ff._add_business_days(date.today(), 1)
        camp = tw.new_campaign(owner, key, name, start)
        ff.save_campaign(camp)
    except Exception as ex:
        print(f"[tm_working] create failed: {type(ex).__name__}: {ex}", flush=True)
        w["err"] = f"Couldn't create the campaign: {ex}"
        rf()
        return
    ff._cache_campaigns.invalidate()
    ff._reset_wizard_state(s)
    s._tws = None
    s.loaded_camp = camp
    s.loaded_view = "contacts"
    s.loaded_tab = 0
    s.launch_result = None
    s.hub = "sales"
    s.sp = "start_seq"
    s._tab = "custom"
    ui.notify(f'"{camp["name"]}" is ready. Pick who it goes to, then launch. '
              "Emails will wait on To Approve.", type="positive", timeout=8000)
    rf()


# ── To Approve ────────────────────────────────────────────────────────────

_LINE_NOTE = {
    tw.LINE_PENDING: ("Writing the personal line...", "muted"),
    tw.LINE_AI: ("Personal line written from research", "teal"),
    tw.LINE_FALLBACK: ("Fallback line: research couldn't back up a sentence",
                       "warn"),
    tw.LINE_OMITTED: ("Personal line left out: nothing it could back up",
                      "warn"),
    "edited": ("Edited by you", "teal"),
}


def _when(row) -> str:
    try:
        d = datetime.fromisoformat(row.get("send_dt") or "")
        return d.strftime("%a %b %d, %I:%M %p").replace(" 0", " ")
    except Exception:
        return row.get("send_dt") or ""


def _range(rows) -> str:
    """'Mon Nov 30' or 'Mon Nov 30 to Wed Dec 2' for a step's send days."""
    days = sorted({(r.get("send_dt") or "")[:10] for r in rows} - {""})
    out = []
    for d in (days[:1] + days[-1:]) if len(days) > 1 else days:
        try:
            out.append(datetime.fromisoformat(d).strftime("%a %b %d")
                       .replace(" 0", " "))
        except Exception:
            out.append(d)
    return " to ".join(out)


def _line_counts(rows) -> str:
    """'131 personal lines written, 13 left out' for an AI-prompt step."""
    n = {}
    for r in rows:
        n[r.get("tw_line") or ""] = n.get(r.get("tw_line") or "", 0) + 1
    parts = []
    for key, word in ((tw.LINE_AI, "personal lines written"),
                      ("edited", "edited by you"),
                      (tw.LINE_FALLBACK, "fallback lines"),
                      (tw.LINE_OMITTED, "left out (nothing research backed up)"),
                      (tw.LINE_PENDING, "still being written")):
        if n.get(key):
            parts.append(f"{n[key]} {word}")
    return ", ".join(parts)


def _flush(s) -> None:
    """Save the open edit box, if there is one and it changed."""
    f = getattr(s, "_tw_flush", None)
    s._tw_flush = None
    if callable(f):
        try:
            f()
        except Exception as ex:
            print(f"[WorkingSequence] autosave failed: {ex}", flush=True)


def _autosave(s, subj, body, save):
    """Save this box when it loses focus and before any rebuild; only when
    the text changed since the last save."""
    last = {"v": (subj.value, body.value)}

    def _go():
        now = (subj.value or "", body.value or "")
        if now != last["v"]:
            save(*now)
            last["v"] = now
    s._tw_flush = _go
    subj.on("blur", lambda: _go())
    body.on("blur", lambda: _go())


def _approved_block(s, rf):
    """Approved emails that haven't gone out yet, per campaign, with a way
    to bring them back here to edit."""
    try:
        unsent = tw.approved_unsent()
    except Exception as ex:
        print(f"[WorkingSequence] approved list failed: {ex}", flush=True)
        return
    if not unsent:
        return
    C = _ff().C

    def _back(c):
        n = tw.take_back(c)
        ui.notify(f"{n} email{'s' if n != 1 else ''} from {c} are back here "
                  "to edit. Approve them again when you're done; nothing goes "
                  "out until you do.", type="info", timeout=9000)
        rf()
    with ui.element("div").style(
            f"border:1px solid {C['border']};border-radius:10px;"
            f"background:{C['card']};padding:12px 18px;margin-bottom:14px;"):
        ui.label("Approved, not sent yet").style(
            f"font-size:14px;font-weight:800;color:{C['text_l']};")
        ui.label("Want to change one? Bring it back here, edit, then approve "
                 "it again.").style(
            f"font-size:12px;color:{C['muted']};margin-bottom:6px;")
        for camp, n in sorted(unsent.items()):
            with ui.element("div").style(
                    "display:flex;align-items:center;gap:12px;"
                    "justify-content:space-between;margin-top:6px;"):
                ui.label(f"{camp}  ·  {n} email{'s' if n != 1 else ''}").style(
                    f"font-size:13px;color:{C['text']};")
                with ui.element("button").classes("fd-gb").style(
                        "padding:5px 14px;font-size:12px;").on(
                        "click", lambda c=camp: _back(c)):
                    ui.label("Bring back to edit")


def _editing(s) -> bool:
    """True while a person's email or a step's email-for-everyone is open
    in an edit box on To Approve."""
    return bool(getattr(s, "_tw_edit", None)
                or getattr(s, "_tw_step_edit", None))


def render_approvals(s, rf):
    """One Approve button for everything waiting. Under it, each campaign's
    emails one step at a time: the email as it reads, edit it or add a PDF
    for everyone, and a list of each person's version to edit or skip. A
    campaign can be saved for later, out of Approve all."""
    ff = _ff()
    C = ff.C
    owner = getattr(s, "_user_email", "") or ""
    # Whatever is typed in an open edit box is saved before the page is
    # rebuilt, whatever rebuilt it (another button, Approve all, the line
    # poll). Nothing typed is ever thrown away.
    _flush(s)
    tw.resume_if_stalled(owner)
    ed = getattr(s, "_tw_edit", None) or {}
    opened = getattr(s, "_tw_open", None)
    if not isinstance(opened, set):
        opened = set()
        s._tw_open = opened
    all_rows = tw.waiting()
    rows = [r for r in all_rows if not r.get(tw.PARKED)]
    parked = [r for r in all_rows if r.get(tw.PARKED)]
    writing = sum(1 for r in rows if r.get("tw_line") == tw.LINE_PENDING)

    _header(tw.APPROVE_TITLE,
            "Working Sequence emails wait here until you approve them. One "
            "approval sends each email at its scheduled time; anyone who "
            "replies is stopped.")

    with ui.element("div").style("max-width:920px;"):
        _approved_block(s, rf)
        if not all_rows:
            with ui.element("div").classes("fd-empty"):
                ui.label("Nothing waiting. Launch a Working Sequence "
                         "(Start a Campaign > Use a Working Sequence) and its "
                         "emails show up here.")
            return
        if any(r.get("tw_line") == tw.LINE_PENDING for r in all_rows):
            n_now = sum(1 for r in all_rows
                        if r.get("tw_line") == tw.LINE_PENDING)

            # One poll per page build: an older one quits when a newer
            # build starts. It never rebuilds the page while an edit box is
            # open, since that wipes what is being typed and the cursor;
            # Save or Cancel rebuilds the page anyway.
            token = object()
            s._tw_poll_token = token

            async def _poll(n=n_now, token=token):
                for _ in range(120):
                    await asyncio.sleep(5)
                    if getattr(s, "_tw_poll_token", None) is not token:
                        return
                    if "tm_approvals" not in (getattr(s, "sp", None),
                                              getattr(s, "ep", None)):
                        return  # left To Approve: never rebuild another page
                    if _editing(s):
                        continue
                    now = sum(1 for r in tw.waiting()
                              if r.get("tw_line") == tw.LINE_PENDING)
                    if now != n:
                        rf()
                        return
            asyncio.ensure_future(_poll())

        def _approve(ids):
            _flush(s)
            res = tw.approve(ids)
            if res["approved"]:
                ui.notify(f"Approved {res['approved']}. Each goes out at its "
                          "scheduled time.", type="positive")
            if res["skipped"]:
                ui.notify("Not approved: " + "; ".join(res["skipped"][:4]),
                          type="warning", timeout=10000)
            rf()

        def _camps(rs):
            out = []
            for r in rs:
                if r.get("campaign") not in out:
                    out.append(r.get("campaign"))
            return out
        camps = _camps(rows)

        # The one approval.
        if rows:
            people = {(r.get("to") or "").lower() for r in rows}
            ok_ids = [r["id"] for r in rows
                      if r.get("tw_line") != tw.LINE_PENDING]
            with ui.element("div").style(
                    f"border:1px solid {C['border']};border-radius:10px;"
                    f"background:{C['card']};padding:14px 18px;"
                    "margin-bottom:14px;display:flex;align-items:center;"
                    "justify-content:space-between;gap:14px;flex-wrap:wrap;"):
                with ui.element("div"):
                    ui.label(f"{len(rows)} emails to {len(people)} "
                             f"{'person' if len(people) == 1 else 'people'}"
                             ).style(f"font-size:15px;font-weight:800;"
                                     f"color:{C['text_l']};")
                    sub = ", ".join(str(c) for c in camps)
                    if writing:
                        sub += (f". Writing personal lines for {writing} "
                                f"email{'s' if writing != 1 else ''}: this "
                                "page updates by itself; approve those once "
                                "they're done.")
                    ui.label(sub).style(f"font-size:12px;color:{C['muted']};")
                if ok_ids:
                    with ui.element("button").classes("fd-pb").style(
                            "padding:8px 20px;font-size:13px;").on(
                            "click", lambda ids=ok_ids: _approve(ids)):
                        ui.label(f"Approve all {len(ok_ids)}")

            both = {}
            for r in rows:
                both.setdefault((r.get("to") or "").lower(), set()).add(
                    r.get("campaign"))
            dup = sum(1 for v in both.values() if len(v) > 1)
            if dup:
                ui.label(f"{dup} {'person is' if dup == 1 else 'people are'} "
                         "in more than one of these campaigns and would get "
                         "every one of those sequences. Save one for later "
                         "to hold it back.").style(
                    f"font-size:12px;font-weight:600;color:{C['warn']};"
                    "margin-bottom:10px;")

        def _park(camp, on):
            tw.park(camp, on)
            ui.notify((f"Saved for later. {camp} stays here, out of Approve "
                       "all, until you bring it back.") if on else
                      (f"{camp} is back. If its dates passed, its schedule "
                       "moved forward so the emails keep their spacing."),
                      type="info", timeout=8000)
            rf()

        for group, is_parked in ((rows, False), (parked, True)):
            if is_parked and group:
                ui.label("Saved for later").style(
                    f"font-size:15px;font-weight:800;color:{C['text_l']};"
                    "margin:26px 0 2px;")
                ui.label("Not in Approve all. Edit them any time; bring one "
                         "back when you're ready to send it.").style(
                    f"font-size:12px;color:{C['muted']};margin-bottom:4px;")
            for camp in _camps(group):
                crows = [r for r in group if r.get("campaign") == camp]
                n_people = len({(r.get("to") or "").lower() for r in crows})
                with ui.element("div").style(
                        "display:flex;align-items:center;"
                        "justify-content:space-between;gap:10px;"
                        "margin:16px 0 8px;flex-wrap:wrap;"):
                    ui.label(f"{camp}  ·  {n_people} "
                             f"{'person' if n_people == 1 else 'people'}").style(
                        f"font-size:14px;font-weight:800;color:{C['text_l']};")
                    with ui.element("button").classes(
                            "fd-pb" if is_parked else "fd-gb").style(
                            "padding:5px 14px;font-size:12px;").on(
                            "click", lambda c=camp, p=is_parked: _park(c, not p)):
                        ui.label("Bring back to approve" if is_parked
                                 else "Save for later")
                for no in sorted({int(r.get("tw_email_no") or 0)
                                  for r in crows}):
                    srows = [r for r in crows
                             if int(r.get("tw_email_no") or 0) == no]
                    _step_card(s, rf, camp, no, srows, ed, opened, owner)


def _step_card(s, rf, camp, no, srows, ed, opened, owner=""):
    """One sequence email: how it reads, edit it or add a PDF for everyone,
    and each person's version."""
    C = _ff().C
    key = f"{camp}|{no}"
    sample = next((r for r in srows if r.get("tw_line") != tw.LINE_PENDING),
                  srows[0])
    ai = any(r.get("tw_line") not in (tw.LINE_NONE, "", None) for r in srows)
    with ui.element("div").style(
            f"border:1px solid {C['border']};border-radius:10px;"
            f"background:{C['card']};padding:12px 16px;margin-bottom:10px;"):
        with ui.element("div").style(
                "display:flex;justify-content:space-between;gap:12px;"
                "flex-wrap:wrap;"):
            ui.label(sample.get("step_name") or f"Email {no}").style(
                f"font-size:13px;font-weight:800;color:{C['text_l']};")
            ui.label(f"{len(srows)} "
                     f"{'person' if len(srows) == 1 else 'people'}  ·  "
                     f"{_range(srows)}").style(
                f"font-size:11px;font-weight:700;color:{C['muted']};")
        if ai:
            ui.label(_line_counts(srows)).style(
                f"font-size:11px;font-weight:600;color:{C['teal']};"
                "margin-top:4px;")

        if getattr(s, "_tw_step_edit", None) == key:
            _step_edit_form(s, rf, camp, no, srows)
        else:
            ui.label(sample.get("subject") or "").style(
                f"font-size:13px;font-weight:700;color:{C['text_l']};"
                "margin-top:8px;")
            ui.label(tw.html_to_text(sample.get("body"))).style(
                f"font-size:12px;color:{C['text']};line-height:1.6;"
                f"white-space:pre-wrap;margin-top:4px;")
            ui.label(f"Shown as {sample.get('contact_name') or sample.get('to')}"
                     " gets it.").style(
                f"font-size:11px;color:{C['muted']};margin-top:6px;")

        _pdf_row(s, rf, camp, no, srows, key, owner)

        def _toggle(k=key):
            opened.symmetric_difference_update({k})
            rf()

        def _edit_step(k=key):
            s._tw_step_edit = k
            rf()
        is_open = key in opened or any(ed.get("id") == r.get("id")
                                       for r in srows)
        with ui.element("div").style(
                "display:flex;gap:8px;margin-top:10px;flex-wrap:wrap;"):
            if getattr(s, "_tw_step_edit", None) != key:
                with ui.element("button").classes("fd-gb").style(
                        "padding:5px 12px;font-size:12px;").on(
                        "click", _edit_step):
                    ui.label("Edit this email for everyone")
            if no != 1 and getattr(s, "_tw_pdf", None) != key:
                def _open_pdf(k=key):
                    s._tw_pdf = k
                    rf()
                with ui.element("button").classes("fd-gb").style(
                        "padding:5px 12px;font-size:12px;").on(
                        "click", _open_pdf):
                    ui.label("Add a PDF")
            with ui.element("button").classes("fd-gb").style(
                    "padding:5px 12px;font-size:12px;").on("click", _toggle):
                ui.label("Hide each person's email" if is_open else
                         f"See each person's email ({len(srows)})")
        if is_open:
            for r in srows:
                _person_row(s, rf, r, ed, ai)


def _step_edit_form(s, rf, camp, no, srows):
    C = _ff().C
    subj_t, body_t = tw.step_template(srows)
    hand = sum(1 for r in srows if r.get("edited_at"))
    ui.label("Each person's own details go where these sit: {FirstName}, "
             "{CompanyShort} and {PersonalLine} (their researched line). "
             "Keep them, move them or take them out.").style(
        f"font-size:11px;color:{C['muted']};margin-top:8px;")
    _field_label("Subject")
    subj = ui.input(value=subj_t).props(_BOX).classes("fd-input w-full")
    _field_label("Email")
    body = ui.textarea(value=body_t).props(
        _BOX + ' autogrow input-style="line-height:1.55"').classes(
        "fd-input w-full")
    if hand:
        ui.label(f"{hand} {'person' if hand == 1 else 'people'} whose email "
                 "you edited by hand keep that edit.").style(
            f"font-size:11px;color:{C['muted']};margin-top:4px;")
    ui.label("Your changes save automatically. The campaign under "
             "Campaigns gets the same text, and so does every future run of "
             "this sequence.").style(
        f"font-size:11px;color:{C['muted']};margin-top:4px;")
    _autosave(s, subj, body,
              lambda a, b: tw.edit_step(camp, no, a, b))

    def _save():
        s._tw_flush = None
        res = tw.edit_step(camp, no, subj.value, body.value)
        s._tw_step_edit = None
        ui.notify(f"Saved for {res['changed']} "
                  f"{'person' if res['changed'] == 1 else 'people'}.",
                  type="positive")
        rf()

    def _cancel():
        s._tw_step_edit = None
        rf()
    with ui.element("div").style("display:flex;gap:8px;margin-top:8px;"):
        with ui.element("button").classes("fd-pb").style(
                "padding:6px 14px;font-size:12px;").on("click", _save):
            ui.label("Save for everyone")
        with ui.element("button").classes("fd-gb").style(
                "padding:6px 14px;font-size:12px;").on("click", _cancel):
            ui.label("Close")


def _field_label(text: str):
    C = _ff().C
    ui.label(text).style(
        f"font-size:11px;font-weight:700;color:{C['muted']};"
        "margin:10px 0 4px;")


_BOX = "dense borderless"


def _tm_pdf_kinds() -> list:
    """[(kind, title, 'I attached...' sentence)] for Make a ThriveModal PDF."""
    try:
        return [(k, t, line) for k, t, line, *_ in _ff()._TM_CAMPAIGN_PDF_KINDS]
    except Exception:
        return []


def _pdf_row(s, rf, camp, no, srows, key, owner):
    """The PDFs on this email, and the Add a PDF panel when it's open."""
    ff = _ff()
    C = ff.C
    names = tw.step_pdfs(srows)
    if names:
        with ui.element("div").style(
                "display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;"):
            for n in names:
                with ui.element("div").style(
                        f"display:flex;align-items:center;gap:6px;"
                        f"border:1px solid {C['border']};border-radius:99px;"
                        "padding:3px 6px 3px 10px;font-size:11px;"):
                    ui.label(f"📄 {n}").style(f"color:{C['text_l']};")

                    def _rm(n=n):
                        tw.remove_pdf(camp, no, n)
                        ui.notify(f"Removed {n}.", type="info")
                        rf()
                    with ui.element("button").classes("fd-gb").style(
                            "padding:0 6px;font-size:11px;border:none;").on(
                            "click", _rm):
                        ui.label("✕")
    if no == 1:
        ui.label("First emails go without attachments so they land in the "
                 "inbox.").style(f"font-size:11px;color:{C['muted']};"
                                 "margin-top:6px;")
        return
    if getattr(s, "_tw_pdf", None) != key:
        return

    def _done(msg):
        ui.notify(msg, type="positive", timeout=6000)
        s._tw_pdf = None
        rf()

    with ui.element("div").style(
            f"border:1px dashed {C['border']};border-radius:8px;"
            "padding:10px 12px;margin-top:8px;"):
        ui.label("Add a PDF to this email for everyone").style(
            f"font-size:12px;font-weight:700;color:{C['text_l']};")

        async def _upload(e):
            try:
                raw = getattr(e.file, "name", "") or "attachment.pdf"
                content = await e.file.read()
            except Exception as ex:
                ui.notify(f"Upload failed: {ex}", type="negative")
                return
            if len(content) > ff._MAX_ATTACHMENT_BYTES:
                ui.notify(f"{raw}: too large (25MB max)", type="negative")
                return
            dest = ff._safe_attachment_path(raw, ff._user_pdf_dir(), {".pdf"},
                                            fallback="attachment")
            if dest is None:
                ui.notify(f"{raw}: use a PDF", type="negative")
                return
            dest.write_bytes(content)
            tw.add_pdf(camp, no, dest.name)
            _done(f"Attached {dest.name}.")

        with ui.element("div").style("height:0;overflow:hidden;"):
            up = ui.upload(on_upload=_upload, auto_upload=True,
                           max_files=1).props('accept=".pdf,application/pdf"')
        with ui.element("div").style(
                "display:flex;gap:8px;align-items:center;flex-wrap:wrap;"
                "margin-top:8px;"):
            with ui.element("button").classes("fd-pb").style(
                    "padding:5px 14px;font-size:12px;").on(
                    "click", lambda u=up: u.run_method("pickFiles")):
                ui.label("Upload a PDF")

            def _close():
                s._tw_pdf = None
                rf()
            with ui.element("button").classes("fd-gb").style(
                    "padding:5px 14px;font-size:12px;").on("click", _close):
                ui.label("Close")

        pdir = ff._user_pdf_dir()
        saved = (sorted(p.name for p in pdir.glob("*.pdf")
                        if p.name not in names) if pdir.exists() else [])
        if saved:
            def _pick(e):
                if e.value:
                    tw.add_pdf(camp, no, e.value)
                    _done(f"Attached {e.value}.")
            _field_label("Or attach one you already have")
            ui.select(options={"": "Pick a PDF...", **{n: n for n in saved}},
                      value="", on_change=_pick).props(_BOX).classes(
                "fd-input w-full")

        kinds = _tm_pdf_kinds()
        if kinds:
            ui.label("Or make a ThriveModal PDF").style(
                f"font-size:11px;font-weight:700;color:{C['muted']};"
                "margin-top:12px;text-transform:uppercase;letter-spacing:0.5px;")
            seq = tw.sequence(srows[0].get("tw_key")) or {}
            industry = seq.get("label") or ""
            with ui.element("div").style(
                    "display:flex;gap:12px;align-items:flex-end;"
                    "flex-wrap:wrap;"):
                with ui.element("div").style("flex:1 1 220px;"):
                    _field_label("Which PDF")
                    kind = ui.select(options={k: t for k, t, _ in kinds},
                                     value=kinds[0][0]).props(_BOX).classes(
                        "fd-input w-full")
                with ui.element("div").style("flex:1 1 180px;"):
                    _field_label("For which role")
                    role = ui.input(placeholder="e.g. Estimator").props(
                        _BOX).classes("fd-input w-full")
            with ui.element("div").style(
                    "display:flex;gap:12px;align-items:center;"
                    "flex-wrap:wrap;margin-top:8px;"):
                mention = ui.checkbox("Add the 'I attached...' line", value=True)
                busy = {"on": False}

                async def _make():
                    if busy["on"]:
                        return
                    if not (role.value or "").strip():
                        ui.notify("Say which role the PDF is for.",
                                  type="warning")
                        return
                    busy["on"] = True
                    ui.notify("Making the PDF. This takes a minute or two.",
                              type="info", timeout=8000)
                    out = {}

                    def _build(k=kind.value, r=role.value.strip()):
                        try:
                            out["files"] = ff._tm_build_campaign_pdfs(
                                [k], "", r, "USA", industry)
                        except Exception as ex:
                            out["err"] = str(ex)
                        out["done"] = True
                    ff._run_as_user(owner, _build, name="tw_pdf")
                    for _ in range(300):
                        if out.get("done"):
                            break
                        await asyncio.sleep(1)
                    busy["on"] = False
                    fname = (out.get("files") or {}).get(kind.value)
                    if not fname:
                        ui.notify("The PDF couldn't be made"
                                  + (f": {out['err']}" if out.get("err") else
                                     ". Try again, or upload one."),
                                  type="negative", timeout=10000)
                        return
                    tw.add_pdf(camp, no, fname)
                    if mention.value:
                        line = dict((k, ln) for k, _t, ln in kinds).get(
                            kind.value, "")
                        tw.add_sentence(camp, no, line)
                    _done(f"Attached {fname}.")
                with ui.element("button").classes("fd-pb").style(
                        "padding:5px 14px;font-size:12px;").on("click", _make):
                    ui.label("Make it")


def _person_row(s, rf, r, ed, ai):
    """A person's version of one email: their line, Edit and Skip."""
    C = _ff().C
    rid = r.get("id")
    with ui.element("div").style(
            f"border-top:1px solid {C['border']};padding:8px 0;margin-top:6px;"):
        with ui.element("div").style(
                "display:flex;justify-content:space-between;gap:10px;"
                "align-items:center;flex-wrap:wrap;"):
            ui.label(f"{r.get('contact_name') or r.get('to')}  ·  "
                     f"{r.get('contact_company') or ''}  ·  {r.get('to')}"
                     ).style(f"font-size:12px;font-weight:700;"
                             f"color:{C['text_l']};")
            with ui.element("div").style(
                    "display:flex;gap:8px;align-items:center;"):
                ui.label(_when(r)).style(
                    f"font-size:11px;color:{C['muted']};")

                def _edit(rid=rid):
                    s._tw_edit = {"id": rid}
                    rf()

                def _skip(rid=rid):
                    tw.skip([rid])
                    ui.notify("Skipped. It won't send.", type="info")
                    rf()
                with ui.element("button").classes("fd-gb").style(
                        "padding:3px 10px;font-size:11px;").on("click", _edit):
                    ui.label("Edit")
                with ui.element("button").classes("fd-gb").style(
                        "padding:3px 10px;font-size:11px;").on("click", _skip):
                    ui.label("Skip")
        if ai:
            line = (r.get("tw_line_text") or "").strip()
            if line:
                ui.label(line).style(
                    f"font-size:12px;color:{C['text']};font-style:italic;"
                    "margin-top:3px;")
            note = _LINE_NOTE.get(r.get("tw_line") or "")
            if note and r.get("tw_line") != tw.LINE_AI:
                ui.label(note[0]).style(
                    f"font-size:11px;font-weight:600;color:{C[note[1]]};"
                    "margin-top:3px;")
        if ed.get("id") == rid:
            _edit_form(s, rf, r)


def _edit_form(s, rf, r):
    rid = r.get("id")
    _field_label("Subject")
    subj = ui.input(value=r.get("subject") or "").props(_BOX).classes(
        "fd-input w-full")
    _field_label("Email")
    body = ui.textarea(value=tw.html_to_text(r.get("body"))
                       ).classes("fd-input w-full").props(
        _BOX + ' autogrow input-style="line-height:1.55"').style(
        "margin-top:6px;")

    _autosave(s, subj, body, lambda a, b, rid=rid: tw.edit(rid, a, b))

    def _save(rid=rid):
        s._tw_flush = None
        tw.edit(rid, subj.value, body.value)
        s._tw_edit = None
        ui.notify("Saved.", type="positive")
        rf()

    def _cancel():
        s._tw_edit = None
        rf()
    with ui.element("div").style("display:flex;gap:8px;margin-top:8px;"):
        with ui.element("button").classes("fd-pb").style(
                "padding:6px 14px;font-size:12px;").on("click", _save):
            ui.label("Save")
        with ui.element("button").classes("fd-gb").style(
                "padding:6px 14px;font-size:12px;").on("click", _cancel):
            ui.label("Close")
