"""Call Queue: a Nooks-style calling session on My Day.

My Day lists the calls due as cards grouped by campaign. "Start calling"
turns them into one person at a time: the numbers to dial, the campaign's
AI call briefing, what already went out to them, a notes box and one
button per outcome. Each outcome is saved to the same outcomes file the
My Day buttons write (load_outcomes / save_outcomes), so a call logged here
leaves My Day exactly as a "VM" or "Connected" click would.

Outcome records are {"result", "date", "at", "channel": "call", "note"?}.
Older records are {"result", "date"} only; call_stats counts them when the
result is call-only (vm, no_answer, wrong_number, meeting). A legacy
"connected" with no channel could be a LinkedIn touch, so it is left out.

`_call_outcome_hooks` is the extension point for anything that wants every
logged call (a CRM sync registers `hook(task, record)` there). Hooks run
after the save, and a hook that raises never loses the outcome.
"""
import sys
from datetime import date, datetime, timedelta

# Outcomes a call can get, in button order. "skipped" is not a dial.
CALL_RESULTS = [
    ("connected",    "Connected",      "1"),
    ("meeting",      "Meeting booked", "2"),
    ("vm",           "Left voicemail", "3"),
    ("no_answer",    "No answer",      "4"),
    ("wrong_number", "Wrong number",   "5"),
    ("skipped",      "Skip",           "6"),
]
CALL_RESULT_LABEL = {k: lbl for k, lbl, _ in CALL_RESULTS}
DIAL_RESULTS = ("connected", "meeting", "vm", "no_answer", "wrong_number")
CONNECT_RESULTS = ("connected", "meeting")
# Results only a call can have, so a record without "channel" still counts.
CALL_ONLY_RESULTS = ("meeting", "vm", "no_answer", "wrong_number")

_call_outcome_hooks: list = []


def _ff():
    """The loaded flowdrip_app module. Never import it at module level: the
    server runs it as __main__ (same rule as sales_pages.py)."""
    for name in ("flowdrip_app", "__main__"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "_BASE_DATA_DIR") and hasattr(m, "C"):
            return m
    import flowdrip_app as m  # standalone/test fallback
    return m


# ── Logic ────────────────────────────────────────────────────────────────

def touch_number(task) -> int:
    """The campaign step of a task, from its id (<camp_path>::<email>::<n>)."""
    try:
        return int(str(task.get("id", "")).rsplit("::", 1)[-1])
    except (TypeError, ValueError):
        return 0


def _person_key(task) -> str:
    em = (task.get("email") or "").strip().lower()
    if em:
        return em
    return ((task.get("name") or "") + "|" + (task.get("company") or "")).strip().lower()


def order_calls(tasks, done_ids=()) -> list:
    """The calls to make, in order: overdue first, then the earliest
    campaign step, then campaign and name. One row per person: someone in
    two campaigns is called once (their first row wins); two numbers stay
    on one row."""
    done = set(done_ids or ())
    calls = [t for t in tasks or []
             if t.get("channel") == "call" and t.get("id") not in done]
    calls.sort(key=lambda t: (0 if t.get("overdue") else 1, touch_number(t),
                              (t.get("sequence") or "").lower(),
                              (t.get("name") or "").lower()))
    seen, out = set(), []
    for t in calls:
        k = _person_key(t)
        if k in seen:
            continue
        seen.add(k)
        out.append(t)
    return out


def outcome_record(result: str, note: str = "", now=None, extra=None) -> dict:
    """`extra` carries the dialer's call fields (call_sid, call_seconds,
    call_status, recording_sid) when the call went through ix_dialer."""
    now = now or datetime.now()
    rec = {"result": result, "date": now.date().isoformat(),
           "at": now.replace(microsecond=0).isoformat(), "channel": "call"}
    note = (note or "").strip()
    if note:
        rec["note"] = note
    for k, v in (extra or {}).items():
        if k in ("call_sid", "call_seconds", "call_status", "recording_sid") and v not in (None, ""):
            rec[k] = v
    return rec


def record_call_outcome(task, result, note="", *, outcomes=None, save=None,
                        now=None, extra=None) -> dict:
    """Save one call's outcome to the outcomes file and run the hooks.
    `outcomes`/`save` default to the app's load_outcomes/save_outcomes;
    the page passes its in-memory s.outcomes so My Day sees it at once."""
    if result not in CALL_RESULT_LABEL:
        raise ValueError("result must be one of " + ", ".join(CALL_RESULT_LABEL))
    if outcomes is None or save is None:
        ff = _ff()
        if outcomes is None:
            outcomes = ff.load_outcomes()
        if save is None:
            save = ff.save_outcomes
    if now is None:
        # The user's own clock, as call_stats counts by _user_today(): the
        # server is on UTC, so an evening call in Denver would otherwise be
        # dated tomorrow and drop out of "Today".
        try:
            now = datetime.now(_ff()._user_tz()).replace(tzinfo=None)
        except Exception:
            now = datetime.now()
    rec = outcome_record(result, note, now, extra)
    outcomes[task["id"]] = rec
    save(outcomes)
    for hook in list(_call_outcome_hooks):
        try:
            hook(task, rec)
        except Exception as ex:  # a hook never loses the outcome
            print(f"[CallQueue] hook {getattr(hook, '__name__', hook)} failed: {ex}",
                  flush=True)
    return rec


# The name the HubSpot sync and the page call.
_record_call_outcome = record_call_outcome


def _hubspot_call_hook(task, rec):
    """Log every recorded call on the HubSpot contact's timeline. A no-op
    when HubSpot isn't connected or call logging is off; the push itself
    runs in the background (ix_hubspot.log_call)."""
    email = (task.get("email") or "").strip()
    if not email:
        return
    import ix_hubspot
    note = rec.get("note", "")
    if rec.get("call_seconds"):
        secs = int(rec["call_seconds"])
        note = (note + "\n\n" if note else "") + f"Dialed from inboxslide, {secs // 60}:{secs % 60:02d}."
    ix_hubspot.log_call(email, rec.get("result", ""), note,
                        task_id=task.get("id", ""),
                        campaign=task.get("sequence") or task.get("campaign") or "")


_call_outcome_hooks.append(_hubspot_call_hook)


def is_call_record(rec) -> bool:
    if not isinstance(rec, dict) or rec.get("bulk"):
        return False  # "Mark all done" clears a list; it is not a dial
    if rec.get("channel"):
        return rec.get("channel") == "call"
    return rec.get("result") in CALL_ONLY_RESULTS


def _tally(recs) -> dict:
    by = {}
    for r in recs:
        by[r.get("result")] = by.get(r.get("result"), 0) + 1
    dials = sum(by.get(k, 0) for k in DIAL_RESULTS)
    connects = sum(by.get(k, 0) for k in CONNECT_RESULTS)
    return {
        "dials": dials,
        "connects": connects,
        "connect_rate": round(connects / dials, 3) if dials else None,
        "meetings": by.get("meeting", 0),
        "voicemails": by.get("vm", 0),
        "no_answer": by.get("no_answer", 0),
        "wrong_number": by.get("wrong_number", 0),
        "skipped": by.get("skipped", 0),
    }


def call_stats(outcomes, today=None) -> dict:
    """Dials, connects, connect rate and meetings for today, this week
    (Monday on) and the last 30 days, from the outcomes file."""
    today = today or date.today()
    week_start = today - timedelta(days=today.weekday())
    d30 = today - timedelta(days=29)
    calls = []
    for rec in (outcomes or {}).values():
        if not is_call_record(rec):
            continue
        try:
            d = date.fromisoformat(str(rec.get("date", ""))[:10])
        except ValueError:
            continue
        calls.append((d, rec))
    return {
        "today": _tally(r for d, r in calls if d == today),
        "week": _tally(r for d, r in calls if week_start <= d <= today),
        "30_days": _tally(r for d, r in calls if d30 <= d <= today),
    }


def session_summary(results: dict) -> dict:
    """The End session numbers for {task_id: result}."""
    return _tally({"result": r} for r in (results or {}).values())


def previous_touches(task, outcomes=None, queue=None) -> list:
    """What already happened with this person in this campaign, newest
    first: emails sent (from the send queue) and earlier call / LinkedIn /
    task outcomes (from the outcomes file). [(iso_date, text)]."""
    out = []
    em = (task.get("email") or "").strip().lower()
    camp = task.get("sequence") or ""
    prefix = f"{task.get('camp_path', '')}::{em}::"
    this_n = touch_number(task)
    for k, rec in (outcomes or {}).items():
        if not k.startswith(prefix) or k == task.get("id"):
            continue
        try:
            n = int(k.rsplit("::", 1)[-1])
        except ValueError:
            continue
        if n >= this_n:
            continue
        r = rec.get("result") if isinstance(rec, dict) else rec
        when = (rec.get("date") if isinstance(rec, dict) else "") or ""
        txt = f"Touch {n}: " + CALL_RESULT_LABEL.get(r, (r or "done").capitalize())
        if isinstance(rec, dict) and rec.get("note"):
            txt += f" ({rec['note']})"
        out.append((when, txt))
    if em:
        for it in queue or []:
            if (it.get("status") == "sent" and (it.get("to") or "").strip().lower() == em
                    and (not camp or it.get("campaign") == camp)):
                when = (it.get("sent_at") or it.get("send_dt") or "")[:10]
                out.append((when, "Email sent: " + (it.get("subject") or "(no subject)")))
    out.sort(key=lambda x: x[0] or "", reverse=True)
    return out


# ── Page ─────────────────────────────────────────────────────────────────

def start_session(s, tasks) -> int:
    """Snapshot today's calls into a session on s. Returns how many."""
    q = order_calls(tasks, done_ids=(getattr(s, "outcomes", None) or {}).keys())
    s._callq = {"tasks": q, "idx": 0, "results": {}, "notes": {},
                "started": datetime.now().isoformat(), "ended": False,
                "stop_camp": False}
    return len(q)


def active(s) -> bool:
    return bool(getattr(s, "_callq", None))


def render_session(s, rf):
    """The calling session view. My Day calls this instead of its list
    while s._callq is set."""
    from nicegui import ui
    ff = _ff()
    C = ff.C
    tint = ff._tint
    esc = ff.esc
    sess = s._callq
    tasks = sess["tasks"]
    n = len(tasks)

    def _end():
        sess["ended"] = True
        rf()

    def _close():
        s._callq = None
        rf()

    wrap = ("max-width:1040px;margin:0 auto;width:100%;")

    # ── Summary ──
    if sess.get("ended") or sess["idx"] >= n:
        summ = session_summary(sess["results"])
        with ui.element("div").style(wrap):
            ui.label("Session done").classes("fd-h1")
            ui.label(f"{len(sess['results'])} of {n} people logged.").classes("fd-sub")
            with ui.element("div").classes("fd-stat-strip").style("margin:16px 0;"):
                rate = summ["connect_rate"]
                for val, lbl, col in [
                    (summ["dials"], "Dials", C["call_col"]),
                    (summ["connects"], "Connects", C["teal"]),
                    ("—" if rate is None else f"{rate * 100:.0f}%", "Connect rate", C["teal"]),
                    (summ["meetings"], "Meetings", C["good"]),
                    (summ["voicemails"], "Voicemails", C["warn"]),
                    (summ["no_answer"], "No answer", C["muted"]),
                ]:
                    with ui.element("div").classes(
                            "fd-stat-cell" + (" zero" if str(val) in ("0", "—") else "")):
                        ui.label(str(val)).classes("fd-sn").style(f"color:{col};")
                        ui.label(lbl).classes("fd-sl")
            with ui.element("div").style("display:flex;gap:8px;"):
                with ui.element("button").classes("fd-pb").style(
                        "padding:8px 16px;font-size:13px;").on("click", _close):
                    ui.label("Back to My Day")
                if sess["idx"] < n:
                    def _resume():
                        sess["ended"] = False
                        rf()
                    with ui.element("button").classes("fd-gb").style(
                            "padding:8px 16px;font-size:13px;").on("click", _resume):
                        ui.label(f"Keep going ({n - sess['idx']} left)")
        return

    i = sess["idx"]
    t = tasks[i]
    tid = t["id"]

    def _go(delta):
        sess["idx"] = max(0, min(n, sess["idx"] + delta))
        rf()

    import ix_dialer
    try:
        dcfg = ff.load_config()
        dial_on = ix_dialer.ready(dcfg)
    except Exception:
        dcfg, dial_on = {}, False

    def _first_dialable(task):
        for ph in task.get("phones") or []:
            num = ix_dialer.normalize_number(ph.get("number"))
            if num:
                return num
        return ""

    def _log(result):
        note = sess["notes"].get(tid, "")
        extra = {}
        if dial_on:
            try:
                extra = ix_dialer.call_extra_for_task(ff._user_dir(), tid)
            except Exception:
                extra = {}
        try:
            record_call_outcome(t, result, note, outcomes=s.outcomes,
                                save=ff.save_outcomes, extra=extra)
        except Exception as ex:
            ui.notify(f"Could not save: {ex}", type="negative")
            return
        sess["results"][tid] = result
        if result in CONNECT_RESULTS and sess.get("stop_camp") and t.get("email"):
            try:
                ff._remove_contact_from_campaign_by_name(t["email"], t.get("sequence", ""))
                ff._cancel_pending_for_email_in_campaign(t["email"], t.get("sequence", ""))
                ui.notify(f"{t['name']} is out of {t.get('sequence', '')}", type="info")
            except Exception as ex:
                ui.notify(f"Logged, but could not stop the campaign: {ex}",
                          type="warning")
        _go(1)
        # Power dial: the next person's first number rings once this call
        # is over (right away if it already is).
        if dial_on and sess.get("auto_dial") and sess["idx"] < n:
            nt = tasks[sess["idx"]]
            num = _first_dialable(nt)
            if num:
                ui.run_javascript(ix_dialer.dial_js(
                    num, nt["id"], nt.get("name") or ix_dialer.pretty_number(num),
                    when_free=True))

    # ── Header: title, progress, End ──
    with ui.element("div").style(wrap):
        with ui.element("div").style(
                "display:flex;align-items:center;justify-content:space-between;"
                "gap:12px;margin-bottom:6px;flex-wrap:wrap;"):
            with ui.element("div").style("min-width:0;"):
                ui.label("Calling").classes("fd-h1")
                ui.label(f"{i + 1} of {n}").style(
                    f"font-size:13px;font-weight:600;color:{C['muted']};")
            with ui.element("div").style("display:flex;gap:8px;flex-shrink:0;"):
                with ui.element("button").classes("fd-gb").style(
                        "padding:7px 14px;font-size:12px;").props(
                        "disabled" if i == 0 else "").on("click", lambda: _go(-1)):
                    ui.label("← Back")
                with ui.element("button").classes("fd-gb").style(
                        "padding:7px 14px;font-size:12px;").on("click", _end):
                    ui.label("End session")
        with ui.element("div").classes("fd-progress").style("margin-bottom:16px;"):
            ui.element("div").classes("fd-progress-fill").style(
                f"width:{round(i / n * 100) if n else 0}%")
        if dial_on:
            ix_dialer.render_bar(s, dcfg)

        with ui.element("div").style(
                "display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));"
                "gap:16px;align-items:start;"):
            # ── Left: person, numbers, history, notes, outcomes ──
            with ui.element("div").style(
                    f"background:{C['card']};border:1px solid {C['border']};"
                    f"border-left:3px solid {C['call_col']};border-radius:0 10px 10px 0;"
                    f"padding:16px 18px;min-width:0;"):
                ui.label(t.get("name") or t.get("email") or "Unknown").style(
                    f"font-size:20px;font-weight:800;color:{C['text_l']};"
                    f"font-family:'Nunito',sans-serif;line-height:1.2;")
                sub = " · ".join(x for x in (t.get("role"), t.get("company")) if x)
                if sub:
                    ui.label(sub).style(f"font-size:13px;color:{C['text']};margin-top:2px;")
                meta = f"{t.get('sequence', '')} · {t.get('touch', '')}"
                ui.label(("⚠ Overdue · " if t.get("overdue") else "") + meta).style(
                    f"font-size:11px;color:{C['warn'] if t.get('overdue') else C['muted']};"
                    f"margin-top:4px;")
                prev = sess["results"].get(tid) or (
                    (s.outcomes.get(tid) or {}).get("result")
                    if isinstance(s.outcomes.get(tid), dict) else None)
                if prev:
                    ui.label("Logged: " + CALL_RESULT_LABEL.get(prev, prev)).classes(
                        "fd-tag").style(
                        f"background:{C['teal_dim']};color:{C['teal']};margin-top:6px;")
                orec = s.outcomes.get(tid) if isinstance(s.outcomes.get(tid), dict) else {}
                if orec.get("call_seconds") is not None or orec.get("recording_sid"):
                    secs = int(orec.get("call_seconds") or 0)
                    bits = [f"Call {secs // 60}:{secs % 60:02d}"]
                    if orec.get("recording_sid"):
                        bits.append(f'<a href="/dialer/recording/{esc(orec["recording_sid"])}.mp3" '
                                    f'target="_blank" style="color:{C["indigo"]};font-weight:600;'
                                    f'text-decoration:none;">▶ Recording</a>')
                    ui.html(" &nbsp;·&nbsp; ".join(bits)).style(
                        f"font-size:12px;color:{C['muted']};margin-top:4px;")

                # Numbers
                with ui.element("div").style(
                        "display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 4px;"):
                    phones = t.get("phones") or []
                    for ph in phones:
                        lbl = (ph.get("label") or "").strip()
                        e164 = ix_dialer.normalize_number(ph.get("number")) if dial_on else ""
                        if e164:
                            who = t.get("name") or ix_dialer.pretty_number(e164)
                            with ui.element("button").style(
                                    f"display:inline-flex;align-items:center;gap:6px;"
                                    f"padding:9px 16px;border-radius:8px;font-size:15px;"
                                    f"font-weight:700;cursor:pointer;font-family:inherit;"
                                    f"background:{tint(C['call_col'], '18')};color:{C['call_col']};"
                                    f"border:1px solid {tint(C['call_col'], '55')};"
                                    ).props('type="button"').on(
                                    "click", lambda _n=e164, _w=who: ui.run_javascript(
                                        ix_dialer.dial_js(_n, tid, _w))):
                                ui.label("☎ Call " + ph["number"]).style("pointer-events:none;")
                                if lbl:
                                    ui.label(lbl).style(
                                        "pointer-events:none;font-size:11px;font-weight:600;"
                                        "opacity:.8;")
                            continue
                        ui.html(
                            f'<a href="tel:{esc(ph["number"])}" style="display:inline-flex;'
                            f'align-items:center;gap:6px;padding:9px 16px;border-radius:8px;'
                            f'font-size:15px;font-weight:700;background:{tint(C["call_col"], "18")};'
                            f'color:{C["call_col"]};border:1px solid {tint(C["call_col"], "55")};'
                            f'text-decoration:none;">☎ {esc(ph["number"])}'
                            + (f'<span style="font-size:11px;font-weight:600;opacity:.8;">'
                               f'{esc(lbl)}</span>' if lbl else "")
                            + "</a>")
                    if not phones:
                        ui.label("No phone number on file.").style(
                            f"font-size:12px;color:{C['muted']};")
                links = []
                li = (t.get("linkedin") or "").strip()
                if li:
                    url = li if li.startswith("http") else f"https://{li}"
                    links.append(f'<a href="{esc(url)}" target="_blank" '
                                 f'style="color:{C["indigo"]};text-decoration:none;'
                                 f'font-weight:600;">LinkedIn ↗</a>')
                if t.get("email"):
                    links.append(f'<span style="color:{C["muted"]};">{esc(t["email"])}</span>')
                if links:
                    ui.html(" &nbsp;·&nbsp; ".join(links)).style(
                        "font-size:12px;margin-bottom:6px;")

                # Previous touches
                try:
                    hist = previous_touches(t, s.outcomes, ff._load_queue())
                except Exception:
                    hist = []
                ui.label("Before this call").style(
                    f"font-size:11px;font-weight:700;letter-spacing:.06em;"
                    f"text-transform:uppercase;color:{C['muted']};margin:12px 0 4px;")
                if not hist:
                    ui.label("Nothing yet. This is the first touch.").style(
                        f"font-size:12px;color:{C['muted']};")
                for when, txt in hist[:6]:
                    with ui.element("div").style(
                            "display:flex;gap:10px;font-size:12px;padding:2px 0;"):
                        ui.label(when or "").style(
                            f"color:{C['muted']};flex-shrink:0;width:78px;")
                        ui.label(txt).style(f"color:{C['text']};min-width:0;")

                # Notes
                ui.label("Notes").classes("fd-fl").style("margin-top:12px;")

                def _note_changed(e, _tid=tid):
                    sess["notes"][_tid] = e.value or ""
                ui.textarea(placeholder="What did they say? Saved with the outcome.",
                            value=sess["notes"].get(tid, ""),
                            on_change=_note_changed).classes("fd-input").props(
                    "autogrow").style("width:100%;")

                # Outcomes
                with ui.element("div").style(
                        "display:grid;grid-template-columns:repeat(3,minmax(0,1fr));"
                        "gap:8px;margin-top:12px;"):
                    for key, lbl, kb in CALL_RESULTS:
                        good = key in CONNECT_RESULTS
                        col = (C["good"] if key == "meeting" else C["teal"] if good
                               else C["muted"] if key == "skipped" else C["call_col"])
                        with ui.element("button").style(
                                f"padding:9px 8px;border-radius:8px;cursor:pointer;"
                                f"font-family:inherit;font-size:12px;font-weight:700;"
                                f"background:{tint(col, '18')};color:{col};"
                                f"border:1px solid {tint(col, '55')};"
                                ).props(f'type="button" title="Key {kb}"').on(
                                "click", lambda _k=key: _log(_k)):
                            ui.label(lbl).style("pointer-events:none;")
                            ui.label(kb).style(
                                "pointer-events:none;font-size:9px;opacity:.6;"
                                "font-weight:600;")

                def _stop_changed(e):
                    sess["stop_camp"] = bool(e.value)
                ui.checkbox("Take them out of the campaign when I log Connected or "
                            "Meeting booked", value=bool(sess.get("stop_camp")),
                            on_change=_stop_changed).style(
                    f"font-size:12px;color:{C['muted']};margin-top:8px;")
                if dial_on:
                    def _auto_changed(e):
                        sess["auto_dial"] = bool(e.value)
                    ui.checkbox("Dial the next person when I log an outcome",
                                value=bool(sess.get("auto_dial")),
                                on_change=_auto_changed).style(
                        f"font-size:12px;color:{C['muted']};")
                ui.label("Keys 1-6 log an outcome. ← and → move between people.").style(
                    f"font-size:11px;color:{C['muted']};margin-top:2px;")

            # ── Right: the campaign's call briefing ──
            with ui.element("div").style("min-width:0;"):
                camp = None
                try:
                    camp = next((c for c in ff.load_campaigns()
                                 if c.get("name") == t.get("sequence")), None)
                except Exception:
                    camp = None
                if t.get("script"):
                    with ui.element("div").style(
                            f"background:{C['surface']};border:1px solid {C['border']};"
                            f"border-radius:8px;padding:12px 14px;margin-bottom:6px;"):
                        ui.label("This step's script").style(
                            f"font-size:10px;font-weight:700;color:{C['call_col']};"
                            f"text-transform:uppercase;letter-spacing:.06em;")
                        ui.label(t["script"]).style(
                            f"font-size:13px;line-height:1.55;color:{C['text_l']};"
                            f"white-space:pre-wrap;margin-top:6px;")
                if camp is not None:
                    ff._render_call_briefing_card(camp, s, rf)

    # Keyboard: 1-6 outcomes, arrows move. Typing in the notes box is
    # ignored (ui.keyboard skips inputs and textareas by default).
    keymap = {kb: key for key, _l, kb in CALL_RESULTS}

    def _on_key(e):
        if not getattr(e.action, "keydown", False) or getattr(e.action, "repeat", False):
            return
        k = str(getattr(e.key, "name", "") or e.key)
        if k in keymap:
            _log(keymap[k])
        elif k == "ArrowRight":
            _go(1)
        elif k == "ArrowLeft":
            _go(-1)
    try:
        ui.keyboard(on_key=_on_key)
    except Exception:
        pass
