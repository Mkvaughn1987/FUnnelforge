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
            "the one personal sentence in emails 1 to 3, from research on each "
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
                     f"{last} business days. Emails 1 to 3 carry one "
                     f"researched sentence each; 4 and 5 go exactly as "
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


def render_approvals(s, rf):
    ff = _ff()
    C = ff.C
    owner = getattr(s, "_user_email", "") or ""
    tw.resume_if_stalled(owner)
    ed = getattr(s, "_tw_edit", None) or {}
    rows = tw.waiting()
    today = date.today()
    ready = [r for r in rows if tw.is_ready(r, today)]
    later = [r for r in rows if not tw.is_ready(r, today)]
    writing = sum(1 for r in rows if r.get("tw_line") == tw.LINE_PENDING)

    _header(tw.APPROVE_TITLE,
            "Working Sequence emails wait here until you approve them. An "
            "approved email goes out at its scheduled time, or in the next "
            "minute if that time has passed.")

    with ui.element("div").style("max-width:920px;"):
        if not rows:
            with ui.element("div").classes("fd-empty"):
                ui.label("Nothing waiting. Launch a Working Sequence "
                         "(Start a Campaign > Use a Working Sequence) and its "
                         "emails show up here.")
            return
        if writing:
            ui.label(f"Writing personal lines for {writing} email"
                     f"{'s' if writing != 1 else ''}. This page updates by "
                     f"itself.").style(
                f"font-size:12px;color:{C['muted']};margin-bottom:10px;")

            async def _poll(n=writing):
                for _ in range(120):
                    await asyncio.sleep(5)
                    now = sum(1 for r in tw.waiting()
                              if r.get("tw_line") == tw.LINE_PENDING)
                    if now != n:
                        rf()
                        return
            asyncio.ensure_future(_poll())

        def _approve(ids):
            res = tw.approve(ids)
            if res["approved"]:
                ui.notify(f"Approved {res['approved']}. "
                          f"{'It goes' if res['approved'] == 1 else 'They go'}"
                          " out at the scheduled time.", type="positive")
            if res["skipped"]:
                ui.notify("Not approved: " + "; ".join(res["skipped"][:4]),
                          type="warning", timeout=10000)
            rf()

        for label, group, bulk in (("Ready now", ready, True),
                                   ("Coming up", later, False)):
            if not group:
                continue
            with ui.element("div").style(
                    "display:flex;align-items:center;justify-content:space-between;"
                    "margin:14px 0 8px;"):
                ui.label(f"{label} ({len(group)})").style(
                    f"font-size:14px;font-weight:800;color:{C['text_l']};")
                ok_ids = [r["id"] for r in group
                          if r.get("tw_line") != tw.LINE_PENDING]
                if bulk and ok_ids:
                    with ui.element("button").classes("fd-pb").style(
                            "padding:6px 14px;font-size:12px;").on(
                            "click", lambda ids=ok_ids: _approve(ids)):
                        ui.label(f"Approve all {len(ok_ids)}")
            for r in group:
                _approval_card(s, rf, r, ed, _approve)


def _approval_card(s, rf, r, ed, _approve):
    C = _ff().C
    rid = r.get("id")
    pending = r.get("tw_line") == tw.LINE_PENDING
    with ui.element("div").style(
            f"border:1px solid {C['border']};border-radius:10px;"
            f"background:{C['card']};padding:12px 16px;margin-bottom:10px;"):
        with ui.element("div").style(
                "display:flex;justify-content:space-between;gap:12px;"
                "flex-wrap:wrap;"):
            with ui.element("div"):
                ui.label(f"{r.get('contact_name') or r.get('to')}  ·  "
                         f"{r.get('contact_company') or ''}").style(
                    f"font-size:13px;font-weight:700;color:{C['text_l']};")
                ui.label(f"{r.get('to')}  ·  {r.get('step_name')}  ·  "
                         f"{r.get('campaign')}").style(
                    f"font-size:11px;color:{C['muted']};")
            ui.label(_when(r)).style(
                f"font-size:11px;font-weight:700;color:{C['muted']};")
        note = _LINE_NOTE.get(r.get("tw_line") or "")
        if note:
            ui.label(note[0]).style(
                f"font-size:11px;font-weight:600;color:{C[note[1]]};margin-top:6px;")
        if ed.get("id") == rid:
            subj = ui.input("Subject", value=r.get("subject") or "").classes(
                "w-full").style("margin-top:8px;")
            body = ui.textarea("Email", value=tw.html_to_text(r.get("body"))
                               ).classes("w-full").props("autogrow").style(
                "margin-top:6px;")

            def _save(rid=rid):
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
                    ui.label("Cancel")
            return
        ui.label(r.get("subject") or "").style(
            f"font-size:13px;font-weight:700;color:{C['text_l']};margin-top:8px;")
        ui.label(tw.html_to_text(r.get("body"))).style(
            f"font-size:12px;color:{C['text']};line-height:1.6;"
            f"white-space:pre-wrap;margin-top:4px;")

        def _edit(rid=rid):
            s._tw_edit = {"id": rid}
            rf()

        def _skip(rid=rid):
            tw.skip([rid])
            ui.notify("Skipped. It won't send.", type="info")
            rf()
        with ui.element("div").style("display:flex;gap:8px;margin-top:10px;"):
            with ui.element("button").classes("fd-pb").style(
                    "padding:6px 16px;font-size:12px;"
                    + ("opacity:0.4;pointer-events:none;" if pending else "")
                    ).on("click", lambda rid=rid: _approve([rid])):
                ui.label("Approve")
            with ui.element("button").classes("fd-gb").style(
                    "padding:6px 14px;font-size:12px;").on("click", _edit):
                ui.label("Edit")
            with ui.element("button").classes("fd-gb").style(
                    "padding:6px 14px;font-size:12px;").on("click", _skip):
                ui.label("Skip")
