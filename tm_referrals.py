"""Referrals (ThriveModal / inboxslide only).

ThriveModal's referral rule (the CEO, via Mike, 2026-12-03): referrals lower
a prospect's guard and build trust right away, so they matter more than any
cold list. We never tell clients up front that a referral is rewarded. When
a good one comes in, we thank the person personally with a $200 gift card.
No percentage deals.

So this module:
- keeps every referral (who sent it, who they sent, how it came in, where
  it stands) in tm_referrals.json in the owner's user folder;
- files the referred person on a saved contact list named "Referrals";
- starts a warm-intro campaign for them (the hidden "referral" Working
  Sequence, whose first email opens "<Referrer> suggested I reach out");
  every email waits in Awaiting Approval like any Working Sequence;
- puts "Thank <referrer> personally + send the $200 gift card" on My Day
  once a referral is a good one, has a meeting or became a client, until
  the thank-you is marked sent (on My Day or here).

The reward is never written into outreach: tm_working.mentions_referral_reward
is checked on every AI line and every ThriveModal AI email.

Companion module, lazy-imported by the host for the page, the API and My Day.
"""
import json
import re
import secrets
import sys
import threading
from datetime import date, datetime, timezone

STATE_FILE = "tm_referrals.json"
PAGE_KEY = "tm_referrals"
LIST_NAME = "Referrals"
SEQUENCE_KEY = "referral"
REFERRER_TOKEN = "{ReferredBy}"
THANK_AMOUNT = 200
THANK_HOW = "Gift card"
TASK_GROUP = "Referral thank-yous"

STATUSES = [("new", "New"), ("talking", "Talking"), ("meeting", "Meeting"),
            ("client", "Became a client"), ("not_fit", "Not a fit")]
STATUS_LABEL = dict(STATUSES)
# A referral earns the thank-you once it is marked a good one or gets this
# far; "Not a fit" alone never does.
THANK_STATUSES = ("meeting", "client")

_LOCK = threading.RLock()
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _ff():
    for name in ("flowdrip_app", "__main__"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "_BASE_DATA_DIR") and hasattr(m, "C"):
            return m
    import flowdrip_app as m  # standalone/test fallback
    return m


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clip(v, n):
    return " ".join(str(v or "").split())[:n]


def first_name(full) -> str:
    return (str(full or "").strip().split(" ") or [""])[0]


# ── Storage ──────────────────────────────────────────────────────────────

def _state_path(owner=None):
    return _ff()._resolve_user_root(owner) / STATE_FILE


def load(owner=None) -> list:
    """Every referral, newest first. owner None = the user bound to this
    request."""
    try:
        p = _state_path(owner)
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            rows = d.get("referrals") if isinstance(d, dict) else None
            return [r for r in (rows or []) if isinstance(r, dict) and r.get("id")]
    except Exception as ex:
        print(f"[Referrals] load failed: {ex}", flush=True)
    return []


def _save(owner, rows):
    p = _state_path(owner)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"referrals": rows}, indent=2), encoding="utf-8")
    tmp.replace(p)


def _mutate(owner, fn):
    with _LOCK:
        rows = load(owner)
        out = fn(rows)
        _save(owner, rows)
        return out


# ── The record ───────────────────────────────────────────────────────────

def clean(raw) -> tuple:
    """(referral, error). Needs who referred and who was referred: a
    referrer name, and the prospect's name or email."""
    raw = raw if isinstance(raw, dict) else {}
    ref = raw.get("referrer") if isinstance(raw.get("referrer"), dict) else {}
    pro = raw.get("prospect") if isinstance(raw.get("prospect"), dict) else {}

    def g(d, *keys, n=120):
        for k in keys:
            if d.get(k) not in (None, ""):
                return _clip(d.get(k), n)
            if raw.get(k) not in (None, ""):
                return _clip(raw.get(k), n)
        return ""
    referrer = {"name": g(ref, "name", "referrer_name", n=80),
                "company": g(ref, "company", "referrer_company"),
                "email": g(ref, "email", "referrer_email", n=160).lower()}
    first = g(pro, "first_name", "prospect_first_name", n=60)
    last = g(pro, "last_name", "prospect_last_name", n=60)
    full = g(pro, "name", "prospect_name", n=120)
    if full and not (first or last):
        bits = full.split(" ")
        first, last = bits[0], " ".join(bits[1:])
    prospect = {"first_name": first, "last_name": last,
                "title": g(pro, "title", "prospect_title"),
                "company": g(pro, "company", "prospect_company"),
                "email": g(pro, "email", "prospect_email", n=160).lower(),
                "phone": g(pro, "phone", "prospect_phone", n=40),
                "linkedin": g(pro, "linkedin", "prospect_linkedin", n=300)}
    if not referrer["name"]:
        return None, "Add who referred them."
    if not (first or last or prospect["email"]):
        return None, "Add the referred person's name or email."
    for em in (referrer["email"], prospect["email"]):
        if em and not _EMAIL_RE.match(em):
            return None, f"{em} doesn't look like an email."
    status = str(raw.get("status") or "new").strip().lower()
    if status not in STATUS_LABEL:
        status = "new"
    came_in = str(raw.get("date") or "").strip()[:10]
    try:
        date.fromisoformat(came_in)
    except ValueError:
        came_in = date.today().isoformat()
    r = {"id": "ref_" + secrets.token_hex(6), "created": _now(),
         "date": came_in, "referrer": referrer, "prospect": prospect,
         "note": _clip(raw.get("note"), 1000), "status": status,
         "good": bool(raw.get("good")),
         "thanks": {"status": "none", "amount": THANK_AMOUNT, "how": THANK_HOW,
                    "sent_on": ""},
         "campaign": ""}
    _refresh_thanks(r)
    return r, ""


def prospect_name(r) -> str:
    p = r.get("prospect") or {}
    return " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x) \
        or p.get("email") or "Someone"


def earns_thanks(r) -> bool:
    return bool(r.get("good")) or r.get("status") in THANK_STATUSES


def _refresh_thanks(r):
    """Owed once earned; sent stays sent; back to none if it no longer is."""
    t = r.setdefault("thanks", {"status": "none", "amount": THANK_AMOUNT,
                                "how": THANK_HOW, "sent_on": ""})
    if t.get("status") == "sent":
        return
    t["status"] = "owed" if earns_thanks(r) else "none"


def add(owner, raw) -> tuple:
    """(referral, error). Saves it and files the prospect on "Referrals"."""
    r, err = clean(raw)
    if err:
        return None, err

    def _do(rows):
        rows.insert(0, r)
    _mutate(owner, _do)
    try:
        file_prospect(r)
    except Exception as ex:
        print(f"[Referrals] list write failed: {ex}", flush=True)
    return r, ""


EDITABLE = ("status", "good", "note")


def update(owner, rid, changes) -> tuple:
    """(referral, error). changes may hold status, good, note, referrer
    {...} and prospect {...} fields."""
    changes = changes if isinstance(changes, dict) else {}
    if "status" in changes and str(changes["status"]).strip().lower() not in STATUS_LABEL:
        return None, "status must be one of: " + ", ".join(k for k, _ in STATUSES)

    def _do(rows):
        for r in rows:
            if r["id"] != rid:
                continue
            if "status" in changes:
                r["status"] = str(changes["status"]).strip().lower()
            if "good" in changes:
                r["good"] = bool(changes["good"])
            if "note" in changes:
                r["note"] = _clip(changes["note"], 1000)
            for part in ("referrer", "prospect"):
                if isinstance(changes.get(part), dict):
                    for k, v in changes[part].items():
                        if k in r[part]:
                            r[part][k] = _clip(v, 300)
            _refresh_thanks(r)
            return r
        return None
    r = _mutate(owner, _do)
    return (r, "") if r else (None, "no referral with that id")


def mark_thanked(owner, rid, sent_on="", amount=None, how="", undo=False) -> tuple:
    """(referral, error). Records the thank-you as sent (default today,
    $200, gift card), or undoes that."""
    def _do(rows):
        for r in rows:
            if r["id"] != rid:
                continue
            t = r.setdefault("thanks", {})
            if undo:
                t.update(status="none", sent_on="")
                _refresh_thanks(r)
                _clear_outcome(task_id(r))
                return r
            day = str(sent_on or "").strip()[:10]
            try:
                date.fromisoformat(day)
            except ValueError:
                day = date.today().isoformat()
            try:
                amt = int(amount) if amount not in (None, "") else THANK_AMOUNT
            except (TypeError, ValueError):
                amt = THANK_AMOUNT
            t.update(status="sent", sent_on=day, amount=amt,
                     how=_clip(how, 60) or THANK_HOW)
            return r
        return None
    r = _mutate(owner, _do)
    return (r, "") if r else (None, "no referral with that id")


def _clear_outcome(tid):
    """Forget a My Day tick for this thank-you, so an undo here is not
    turned straight back into "sent" by the next My Day sync."""
    try:
        ff = _ff()
        oc = ff.load_outcomes()
        if tid in oc:
            oc.pop(tid, None)
            ff.save_outcomes(oc)
    except Exception as ex:
        print(f"[Referrals] outcome clear failed: {ex}", flush=True)


def delete(owner, rid) -> bool:
    def _do(rows):
        n = len(rows)
        rows[:] = [r for r in rows if r["id"] != rid]
        return len(rows) != n
    return _mutate(owner, _do)


def find(owner, rid):
    return next((r for r in load(owner) if r["id"] == rid), None)


def totals(rows) -> dict:
    sent = [r for r in rows if (r.get("thanks") or {}).get("status") == "sent"]
    return {"referrals": len(rows),
            "in_play": sum(1 for r in rows if r.get("status") in ("talking", "meeting")),
            "clients": sum(1 for r in rows if r.get("status") == "client"),
            "thanks_owed": sum(1 for r in rows
                               if (r.get("thanks") or {}).get("status") == "owed"),
            "thanks_sent": len(sent),
            "thanks_sent_amount": sum(int((r.get("thanks") or {}).get("amount") or 0)
                                      for r in sent)}


# ── Contacts list ────────────────────────────────────────────────────────

def contact(r) -> dict:
    """The referred person as a campaign/contact-list contact."""
    p = r.get("prospect") or {}
    return {"email": p.get("email", ""), "first_name": p.get("first_name", ""),
            "last_name": p.get("last_name", ""), "company": p.get("company", ""),
            "title": p.get("title", ""), "phone_office": p.get("phone", ""),
            "linkedin": p.get("linkedin", "")}


def file_prospect(r):
    """Add the referred person to the saved list "Referrals" (added to,
    never replaced; an email already there is skipped). Needs an email."""
    c = contact(r)
    if not c["email"]:
        return None
    return _ff()._file_into_industry_list([c], "", list_name=LIST_NAME)


# ── Warm intro ───────────────────────────────────────────────────────────

def intro_campaign(owner, r, start) -> dict:
    """The warm-intro campaign dict for one referral (not saved). The
    referrer's first name is written into every step here, so the campaign
    never carries an unfilled {ReferredBy}. The script as written is used,
    not a saved "for everyone" edit, because that edit would carry another
    referrer's name."""
    import tm_working as tw
    who = first_name((r.get("referrer") or {}).get("name")) or "A mutual contact"
    name = f"Referral - {prospect_name(r)} (from {who})"
    camp = tw.new_campaign(owner, SEQUENCE_KEY, name, start, use_saved=False)
    for st in camp.get("emails") or []:
        for k in ("subject", "body", "script_notes"):
            if st.get(k):
                st[k] = st[k].replace(REFERRER_TOKEN, who)
    camp["tm_referral"] = {"id": r["id"], "referrer": who}
    return camp


def start_intro(owner, rid, start=None) -> tuple:
    """(campaign name, emails waiting for approval, error). Creates and
    launches the warm intro for one referral; every email waits on To
    Approve (tm_working.hold_for_review), nothing sends until approved."""
    ff = _ff()
    r = find(owner, rid)
    if not r:
        return "", 0, "no referral with that id"
    c = ff._tm_api_contact(contact(r))
    if not c:
        return "", 0, "Add the referred person's email first."
    if r.get("campaign"):
        return r["campaign"], 0, "A warm intro already started for this referral."
    if ff.is_on_dnc(c["email"]):
        return "", 0, f"{c['email']} is on Do Not Contact."
    start = start or ff._add_business_days(date.today(), 1)
    import tm_custom_campaign_page as tmc
    camp = intro_campaign(owner, r, start)
    camp["name"] = tmc._unique_camp_name(camp["name"])
    camp.update(contacts=[c], contact_count=1, contact_emails=[c["email"]],
                status="active")
    ff.save_campaign(camp)
    n = ff.queue_campaign_emails(camp)
    ff.save_campaign(camp)
    try:
        ff._cache_campaigns.invalidate()
    except Exception:
        pass

    def _do(rows):
        for x in rows:
            if x["id"] == rid:
                x["campaign"] = camp["name"]
                if x.get("status") == "new":
                    x["status"] = "talking"
    _mutate(owner, _do)
    return camp["name"], n, ""


# ── My Day ───────────────────────────────────────────────────────────────

def task_id(r) -> str:
    return f"referral::{r['id']}::thanks"


def my_day_tasks(outcomes, owner=None) -> list:
    """Thank-you tasks for My Day (build_drip_tasks shape, channel "task").
    A task ticked done on My Day is recorded here as sent, so the
    thank-you stays sent after My Day's 90-day outcome pruning."""
    rows = load(owner)
    if not rows:
        return []
    outcomes = outcomes or {}
    done = {}
    for r in rows:
        if (r.get("thanks") or {}).get("status") != "owed":
            continue
        o = outcomes.get(task_id(r))
        if o:
            day = (o.get("date") if isinstance(o, dict) else "") or date.today().isoformat()
            done[r["id"]] = day
    if done:
        def _do(all_rows):
            for x in all_rows:
                if x["id"] in done and (x.get("thanks") or {}).get("status") == "owed":
                    x["thanks"].update(status="sent", sent_on=done[x["id"]],
                                       amount=x["thanks"].get("amount") or THANK_AMOUNT,
                                       how=x["thanks"].get("how") or THANK_HOW)
        _mutate(owner, _do)
        rows = load(owner)
    out = []
    for r in rows:
        t = r.get("thanks") or {}
        if t.get("status") != "owed":
            continue
        ref = r.get("referrer") or {}
        amt = int(t.get("amount") or THANK_AMOUNT)
        why = STATUS_LABEL.get(r.get("status"), "") if r.get("status") in THANK_STATUSES \
            else "Good referral"
        pro = prospect_name(r)
        pco = (r.get("prospect") or {}).get("company")
        out.append(dict(
            id=task_id(r), channel="task",
            name=f"Thank {ref.get('name') or 'them'} personally",
            role=f"referred {pro}" + (f" ({pco})" if pco else ""),
            company=f"send the ${amt} gift card",
            note=(f"{why}: {pro}. Thank {first_name(ref.get('name'))} personally "
                  f"and send the ${amt} gift card. Never mention a reward in "
                  f"outreach; it is a thank-you after the fact."),
            touch="Referral thank-you", sequence=TASK_GROUP, phones=[],
            script="", overdue=False, email=ref.get("email", ""), linkedin="",
            camp_path="", is_evergreen=False, li_nooks="", referral_id=r["id"]))
    return out


# ── API view ─────────────────────────────────────────────────────────────

def public(r) -> dict:
    """One referral as the connector returns it."""
    out = {k: r.get(k) for k in ("id", "date", "referrer", "prospect", "note",
                                 "status", "good", "thanks", "campaign")}
    out["status_label"] = STATUS_LABEL.get(r.get("status"), r.get("status"))
    return out


# ── Page ─────────────────────────────────────────────────────────────────

def _state_attrs(s):
    for attr, default in (("_tmf_add", False), ("_tmf_form", {}), ("_tmf_filter", ""),
                          ("_tmf_del", ""), ("_tmf_msg", "")):
        if not hasattr(s, attr):
            setattr(s, attr, default)


def _css():
    from nicegui import ui
    ui.html(
        "<style>"
        ".tmf-wrap{max-width:1080px;}"
        ".tmf-box{background:var(--dd-card);border:1px solid var(--dd-border);border-radius:12px;"
        "padding:16px 18px;margin-bottom:16px;display:flex;flex-direction:column;gap:10px;}"
        ".tmf-box .q-field{width:100%;}"
        ".tmf-row{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));}"
        ".tmf-h{font-size:13px;font-weight:800;color:var(--dd-text_l);margin-top:4px;}"
        ".tmf-list{display:flex;flex-direction:column;gap:10px;}"
        ".tmf-card{background:var(--dd-card);border:1px solid var(--dd-border);border-radius:12px;"
        "padding:14px 18px;display:flex;flex-direction:column;gap:8px;}"
        ".tmf-top{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;flex-wrap:wrap;}"
        ".tmf-name{font-size:15px;font-weight:800;color:var(--dd-text_l);}"
        ".tmf-meta{font-size:12px;color:var(--dd-muted);}"
        ".tmf-note{font-size:13px;color:var(--dd-text_l);}"
        ".tmf-acts{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}"
        ".tmf-pill{font-size:11px;font-weight:700;padding:3px 10px;border-radius:999px;"
        "background:var(--dd-bg);color:var(--dd-muted);border:1px solid var(--dd-border);}"
        ".tmf-pill.owed{color:var(--dd-warn);border-color:var(--dd-warn);}"
        ".tmf-pill.sent{background:var(--dd-good);color:#fff;border-color:var(--dd-good);}"
        ".tmf-pill.good{color:var(--dd-teal);border-color:var(--dd-teal);}"
        ".tmf-rule{font-size:12.5px;color:var(--dd-muted);border-left:3px solid var(--dd-teal);"
        "padding:2px 0 2px 12px;margin:4px 0 14px;max-width:760px;}"
        "</style>", sanitize=False)


def _referrer_options(ff) -> list:
    """Client names first (most referrals come from clients), then nothing:
    the box also takes any name typed in."""
    try:
        names = sorted({(c.get("client_name") or "").strip()
                        for c in ff.load_client_blocklist() if c.get("client_name")},
                       key=str.lower)
    except Exception:
        names = []
    return names


def render_page(s, rf):
    from nicegui import ui
    ff = _ff()
    C = ff.C
    owner = (getattr(s, "_user_email", "") or "").strip().lower()
    if owner:
        try:
            ff._CURRENT_USER_EMAIL.set(owner)
        except Exception:
            pass
    owner = owner or None
    _state_attrs(s)
    # Pick up thank-yous ticked off on My Day.
    try:
        my_day_tasks(ff.load_outcomes(), owner)
    except Exception as ex:
        print(f"[Referrals] My Day sync failed: {ex}", flush=True)
    rows = load(owner)
    tot = totals(rows)

    def _btn(label, fn, primary=False, small=True):
        with ui.element("button").classes("fd-pb" if primary else "fd-gb").props(
                'type="button"').style(
                "padding:6px 12px;font-size:12.5px;" if small else
                "padding:7px 14px;font-size:12.5px;").on("click", fn):
            ui.label(label)

    with ui.element("div").classes("tmf-wrap"):
        _css()
        ui.label("Referrals").classes("fd-h1")
        ui.label("Everyone a client or contact sent your way, where it stands, and "
                 "who you still owe a thank-you.").classes("fd-sub")
        ui.label("How we thank people: we never offer a reward up front. When a good "
                 "referral comes in, thank the person personally and send a $200 gift "
                 "card. No percentage deals. A good one, a meeting or a new client puts "
                 "the thank-you on My Day.").classes("tmf-rule")

        with ui.element("div").classes("fd-stat-strip").style("margin:6px 0 14px;"):
            for val, lbl, col in [
                    (tot["referrals"], "Referrals", C["teal"]),
                    (tot["in_play"], "Talking or meeting", C["indigo"]),
                    (tot["clients"], "Became clients", C["good"]),
                    (tot["thanks_owed"], "Thank-yous owed", C["warn"]),
                    (tot["thanks_sent"], f"Thank-yous sent (${tot['thanks_sent_amount']:,})",
                     C["good"])]:
                with ui.element("div").classes("fd-stat-cell" + (" zero" if not val else "")):
                    ui.label(str(val)).classes("fd-sn").style(f"color:{col};")
                    ui.label(lbl).classes("fd-sl")

        # ── Add a referral ──
        def _open_add(on):
            s._tmf_add = on
            if on:
                s._tmf_form = {"date": date.today().isoformat()}
            rf()

        def _save():
            f = dict(s._tmf_form or {})
            r, err = add(owner, {
                "referrer": {"name": f.get("ref_name"), "company": f.get("ref_company"),
                             "email": f.get("ref_email")},
                "prospect": {"name": f.get("name"), "title": f.get("title"),
                             "company": f.get("company"), "email": f.get("email"),
                             "phone": f.get("phone"), "linkedin": f.get("linkedin")},
                "note": f.get("note"), "date": f.get("date"), "good": f.get("good")})
            if err:
                ui.notify(err, type="warning")
                return
            s._tmf_add, s._tmf_form = False, {}
            extra = f" and added to the {LIST_NAME} contact list" if contact(r)["email"] else ""
            ui.notify(f"Referral saved{extra}.", type="positive")
            rf()

        if not s._tmf_add:
            with ui.element("div").style("margin-bottom:12px;"):
                _btn("+ Add a referral", lambda: _open_add(True), primary=True, small=False)
        else:
            with ui.element("div").classes("tmf-box"):
                ui.label("Add a referral").style(
                    f"font-size:15px;font-weight:800;color:{C['text_l']};")

                def _field(key):
                    def _on(e):
                        s._tmf_form[key] = e.value if e.value is not None else ""
                    return _on
                ui.label("Who referred them").classes("tmf-h")
                with ui.element("div").classes("tmf-row"):
                    # A text box with the client names as suggestions: what
                    # is typed always counts, no Enter needed to "add" it.
                    ui.input(label="Name (start typing a client)",
                             value=s._tmf_form.get("ref_name", ""),
                             autocomplete=_referrer_options(ff),
                             on_change=_field("ref_name")).classes("fd-input").props(
                        "outlined dense")
                    for key, lbl in (("ref_company", "Their company (optional)"),
                                     ("ref_email", "Their email (optional)")):
                        ui.input(label=lbl, value=s._tmf_form.get(key, ""),
                                 on_change=_field(key)).classes("fd-input").props(
                            "outlined dense")
                ui.label("Who they referred").classes("tmf-h")
                with ui.element("div").classes("tmf-row"):
                    for key, lbl in (("name", "Name"), ("title", "Title (optional)"),
                                     ("company", "Company"), ("email", "Email"),
                                     ("phone", "Phone (optional)"),
                                     ("linkedin", "LinkedIn (optional)")):
                        ui.input(label=lbl, value=s._tmf_form.get(key, ""),
                                 on_change=_field(key)).classes("fd-input").props(
                            "outlined dense")
                with ui.element("div").classes("tmf-row"):
                    ui.input(label="Date it came in", value=s._tmf_form.get("date", ""),
                             on_change=_field("date")).classes("fd-input").props(
                        "outlined dense type=date")
                    ui.checkbox("A good one (puts the thank-you on My Day now)",
                                value=bool(s._tmf_form.get("good")),
                                on_change=_field("good"))
                ui.textarea(label="How it came in (optional)",
                            value=s._tmf_form.get("note", ""),
                            on_change=_field("note")).classes("fd-input").props(
                    "outlined autogrow")
                with ui.element("div").classes("tmf-acts"):
                    _btn("Save referral", _save, primary=True, small=False)
                    _btn("Cancel", lambda: _open_add(False), small=False)

        if not rows:
            ui.label("No referrals yet. When a client sends someone your way, add them "
                     "here and start a warm intro.").style(
                f"color:{C['muted']};font-size:13px;")
            return

        # ── Filter ──
        with ui.element("div").classes("fd-seg").style("margin-bottom:12px;"):
            for key, lbl in [("", "All")] + STATUSES + [("owed", "Thank-you owed")]:
                n = (len(rows) if not key else
                     sum(1 for r in rows if (r.get("thanks") or {}).get("status") == "owed")
                     if key == "owed" else sum(1 for r in rows if r.get("status") == key))
                if key and not n:
                    continue

                def _pick(k=key):
                    s._tmf_filter = k
                    rf()
                with ui.element("button").classes(
                        "fd-seg-btn" + (" on" if s._tmf_filter == key else "")).props(
                        'type="button"').on("click", _pick):
                    ui.label(f"{lbl} ({n})")

        shown = [r for r in rows if not s._tmf_filter
                 or (s._tmf_filter == "owed"
                     and (r.get("thanks") or {}).get("status") == "owed")
                 or r.get("status") == s._tmf_filter]

        def _set_status(rid, val):
            r, err = update(owner, rid, {"status": val})
            if err:
                ui.notify(err, type="warning")
            elif (r.get("thanks") or {}).get("status") == "owed":
                ui.notify(f"Thank {first_name(r['referrer']['name'])} personally: "
                          f"the $200 gift card is on My Day.", type="positive")
            rf()

        def _toggle_good(rid, on):
            update(owner, rid, {"good": on})
            rf()

        def _thank(rid, undo=False):
            mark_thanked(owner, rid, undo=undo)
            tid = f"referral::{rid}::thanks"
            oc = getattr(s, "outcomes", None)
            if undo and isinstance(oc, dict):
                oc.pop(tid, None)
            rf()

        def _intro(rid):
            name, n, err = start_intro(owner, rid)
            if err:
                ui.notify(err, type="warning")
            else:
                ui.notify(f"Warm intro started: {n} emails wait in Awaiting Approval. "
                          f"Nothing sends until you approve.", type="positive")
            rf()

        def _delete(rid):
            if s._tmf_del != rid:
                s._tmf_del = rid
                rf()
                return
            delete(owner, rid)
            s._tmf_del = ""
            rf()

        with ui.element("div").classes("tmf-list"):
            for r in shown:
                ref, pro, t = r.get("referrer") or {}, r.get("prospect") or {}, r.get("thanks") or {}
                with ui.element("div").classes("tmf-card"):
                    with ui.element("div").classes("tmf-top"):
                        with ui.element("div"):
                            head = prospect_name(r)
                            if pro.get("company"):
                                head += f" · {pro['company']}"
                            ui.label(head).classes("tmf-name")
                            ui.label(" · ".join(x for x in (
                                pro.get("title"), pro.get("email"), pro.get("phone")) if x)
                            ).classes("tmf-meta")
                            ui.label("Referred by " + ref.get("name", "")
                                     + (f" ({ref['company']})" if ref.get("company") else "")
                                     + f" · {r.get('date', '')}").classes("tmf-meta")
                        with ui.element("div").classes("tmf-acts"):
                            if r.get("good"):
                                ui.label("Good one").classes("tmf-pill good")
                            if t.get("status") == "owed":
                                ui.label(f"Thank-you owed (${t.get('amount', THANK_AMOUNT)})"
                                         ).classes("tmf-pill owed")
                            elif t.get("status") == "sent":
                                ui.label(f"Thanked {t.get('sent_on', '')} "
                                         f"(${t.get('amount', THANK_AMOUNT)} {t.get('how', '').lower()})"
                                         ).classes("tmf-pill sent")
                            ui.select(dict(STATUSES), value=r.get("status", "new"),
                                      on_change=lambda e, rid=r["id"]: _set_status(rid, e.value)
                                      ).props("outlined dense").style("min-width:170px;")
                    if r.get("note"):
                        ui.label(r["note"]).classes("tmf-note")
                    with ui.element("div").classes("tmf-acts"):
                        if r.get("campaign"):
                            ui.label(f"Warm intro: {r['campaign']}").classes("tmf-meta")
                        elif pro.get("email"):
                            _btn("Start warm intro", lambda rid=r["id"]: _intro(rid),
                                 primary=True)
                        else:
                            ui.label("Add their email to start a warm intro.").classes(
                                "tmf-meta")
                        _btn("Not a good one" if r.get("good") else "Mark a good one",
                             lambda rid=r["id"], g=not r.get("good"): _toggle_good(rid, g))
                        if t.get("status") == "owed":
                            _btn("Thank-you sent", lambda rid=r["id"]: _thank(rid))
                        elif t.get("status") == "sent":
                            _btn("Undo thank-you", lambda rid=r["id"]: _thank(rid, True))
                        _btn("Click again to delete" if s._tmf_del == r["id"] else "Delete",
                             lambda rid=r["id"]: _delete(rid))
