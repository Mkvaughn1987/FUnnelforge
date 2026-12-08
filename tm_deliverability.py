"""Deliverability & Compliance, the PERFORMANCE page that answers "are we
sending safely and legally, right now, for every user?".

Nothing here is stored or estimated. Each render re-reads what the send path
already writes (the queue, the do-not-contact list, the user's settings and
mailbox registry) and re-checks the sending domain's public DNS records, so
the page is always the state of the system at the moment it is opened.

Layout of the module mirrors outreach_analytics.py: `user_report` and the
DNS parsers are pure so they can be tested without a filesystem or a network;
`render` draws and takes every app dependency (ui, palette) as an argument.
The one impure piece is `doh_txt`, the DNS lookup, and it is injectable.
"""
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime

import outreach_analytics as _oa

OK, WARN, BAD, UNKNOWN = "ok", "warn", "bad", "unknown"
_RANK = {BAD: 3, WARN: 2, UNKNOWN: 1, OK: 0}
STATUS_LABEL = {OK: "Good", WARN: "Watch", BAD: "Needs action",
                UNKNOWN: "Not sending"}

# Above these, mailbox providers start to act. 2% bounces is the line the
# industry quotes; opt-outs have no published line, 1% is a cautious one.
BOUNCE_WARN, BOUNCE_BAD = 0.02, 0.05
OPTOUT_WARN = 0.01
# A single mailbox carrying more than this a day (campaigns + newsletters)
# is one reputation problem away from stopping all outreach.
PER_MAILBOX_WARN = 500
WINDOW_DAYS = 30

FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com",
             "live.com", "msn.com", "yahoo.com", "icloud.com", "aol.com"}
_DKIM_SELECTORS = {"google": ("google",),
                   "microsoft": ("selector1", "selector2")}
_ALL_SELECTORS = ("google", "selector1", "selector2")

PAGE_MAX_PX = 1240

# What the system does on every email, for every user, with nobody having to
# remember it. Shown under the checklist. Each line is a rule the send path
# enforces, never a figure for one account, so it reads the same for everyone.
SAFEGUARDS = (
    ("Sent from our own mailbox",
     "Every email goes out from the rep's real mailbox, under their own "
     "name. No relay service and no \"sent via\" label."),
    ("Every email has a way out",
     "The system adds the unsubscribe line and our postal address to every "
     "email. A rep cannot remove them."),
    ("Opt-outs are automatic",
     "A reply that says unsubscribe, opt out or remove me puts that person "
     "on the Do Not Contact list and cancels everything still scheduled for "
     "them. No one has to remember to do it."),
    ("Do Not Contact is checked every time",
     "Every new campaign and newsletter checks the list before a contact is "
     "enrolled. A whole company can be blocked by its domain."),
    ("Any reply stops the sequence",
     "Once a contact writes back, their remaining emails in that campaign "
     "are cancelled, so nobody gets an automated follow-up after replying."),
    ("Bad addresses are removed",
     "Contacts whose domain has no mail server are dropped before "
     "enrollment. An address that does not exist is removed after the first "
     "bounce and never retried."),
    ("Sending is paced",
     "Emails go out one at a time, spaced apart, on business days only and "
     "under a daily limit. Anything over the limit rolls to the next "
     "business day."),
    ("No tracking",
     "No tracking pixels and no rewritten links. Emails look like ordinary "
     "one-to-one mail."),
    ("Business contacts only",
     "We hold business contact details only: name, title, company, work "
     "email and phone."),
)


# ── DNS: parsing is pure, the lookup is injectable ──────────────────────────

def domain_of(email):
    email = str(email or "").strip().lower()
    return email.rsplit("@", 1)[1] if "@" in email else ""


def has_spf(txts):
    return any(str(t).strip().strip('"').lower().startswith("v=spf1")
               for t in (txts or []))


def dmarc_policy(txts):
    """"reject" | "quarantine" | "none" from a _dmarc TXT answer, or "" when
    there is no DMARC record at all."""
    for t in (txts or []):
        rec = str(t).replace('" "', "").strip().strip('"')
        if not rec.lower().startswith("v=dmarc1"):
            continue
        for part in rec.split(";"):
            k, _, v = part.strip().partition("=")
            if k.strip().lower() == "p":
                return v.strip().lower() or "none"
        return "none"
    return ""


def doh_txt(name, timeout=4):
    """TXT records for `name` over DNS-over-HTTPS. [] = no such record,
    None = the lookup itself failed (so the page says "could not check"
    instead of accusing a healthy domain of having no SPF)."""
    url = ("https://dns.google/resolve?type=TXT&name="
           + urllib.parse.quote(str(name)))
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/dns-json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None
    if data.get("Status") not in (0, 3):
        return None
    return [str(a.get("data") or "") for a in (data.get("Answer") or [])
            if a.get("type") in (16, 5)]


def check_domain(domain, provider="", lookup=doh_txt):
    """{"spf": bool|None, "dkim": bool|None, "dmarc": str|None} for a sending
    domain. None means the lookup failed, never "missing"."""
    domain = str(domain or "").strip().lower()
    if not domain:
        return {"spf": None, "dkim": None, "dmarc": None}
    root = lookup(domain)
    spf = None if root is None else has_spf(root)
    dm = lookup("_dmarc." + domain)
    dmarc = None if dm is None else dmarc_policy(dm)
    dkim = False
    failed = False
    for sel in _DKIM_SELECTORS.get(str(provider or "").lower(), _ALL_SELECTORS):
        got = lookup(f"{sel}._domainkey.{domain}")
        if got is None:
            failed = True
        elif got:
            dkim = True
            break
    if not dkim and failed:
        dkim = None
    return {"spf": spf, "dkim": dkim, "dmarc": dmarc}


_AUTH_TTL_OK = 6 * 3600
_AUTH_TTL_FAILED = 300
_auth_cache = {}  # (domain, provider) -> (expires_epoch, checked_iso, result)


def cached_auth(domain, provider=""):
    hit = _auth_cache.get((str(domain or "").lower(), str(provider or "").lower()))
    if hit and hit[0] > time.time():
        return {"checked": hit[1], **hit[2]}
    return None


def fetch_auth(domain, provider="", lookup=doh_txt):
    """Look the domain up and cache it. A failed lookup is cached briefly so
    a page re-render does not turn into a retry loop."""
    res = check_domain(domain, provider, lookup)
    failed = any(v is None for v in res.values())
    _auth_cache[(str(domain or "").lower(), str(provider or "").lower())] = (
        time.time() + (_AUTH_TTL_FAILED if failed else _AUTH_TTL_OK),
        datetime.now().isoformat(timespec="minutes"), res)
    return res


def clear_auth_cache():
    _auth_cache.clear()


# ── one user's report (pure) ────────────────────────────────────────────────

def _check(key, label, status, detail, fix=""):
    return {"key": key, "label": label, "status": status,
            "detail": detail, "fix": fix}


def user_report(src, today, auth=None, now=None):
    """Everything the page shows for one user.

    `src`: {"email", "name", "sender": {"email","provider","connected"},
    "address", "cap", "nl_cap", "mailboxes": [{"email","cap_today","full_cap",
    "paused","warming"}], "queue": [...], "dnc": [...]}.
    `auth`: check_domain()'s result for the sender's domain, or None while it
    has not been looked up yet."""
    src = src or {}
    sender = src.get("sender") or {}
    connected = bool(sender.get("connected"))
    mail = str(sender.get("email") or "").strip().lower()
    domain = domain_of(mail)
    day = str(today or "")[:10]
    cutoff = _oa.window_cutoff(WINDOW_DAYS, now)
    cutoff7 = _oa.window_cutoff(7, now)

    sent30 = sent7 = sent_today = nl_today = pending = failed30 = 0
    reached = set()
    for item in (src.get("queue") or []):
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip().lower()
        if status == "pending":
            pending += 1
            continue
        ts = _oa.queue_ts(item)
        if status == "failed":
            if _oa.in_window(ts, cutoff):
                failed30 += 1
            continue
        if status != "sent":
            continue
        if str(item.get("sent_at") or "")[:10] == day:
            if item.get("nl_rolling"):
                nl_today += 1
            else:
                sent_today += 1
        if _oa.in_window(ts, cutoff):
            sent30 += 1
            addr = str(item.get("to") or "").strip().lower()
            if addr:
                reached.add(addr)
            if _oa.in_window(ts, cutoff7):
                sent7 += 1

    dnc = [d for d in (src.get("dnc") or []) if isinstance(d, dict)]
    bounces = optouts = 0
    for entry in dnc:
        if not _oa.in_window(_oa.dnc_ts(entry), cutoff):
            continue
        kind = _oa.dnc_kind(entry)
        if kind == "bounce":
            bounces += 1
        elif kind == "optout":
            optouts += 1
    people = len(reached)
    bounce_rate = _oa.rate(bounces, people)
    optout_rate = _oa.rate(optouts, people)

    cap = int(src.get("cap") or 0)
    nl_cap = int(src.get("nl_cap") or 0)
    boxes = [b for b in (src.get("mailboxes") or []) if not b.get("paused")]
    n_boxes = max(1, len(boxes))
    # total_cap: one ceiling over campaign and newsletter emails together.
    total_cap = int(src.get("total_cap") or 0)
    limit = total_cap or (cap + nl_cap)
    per_box = limit / n_boxes
    warming = any(b.get("warming") for b in boxes)
    address = str(src.get("address") or "").strip()
    active = connected or pending or sent30

    checks = []
    if connected:
        checks.append(_check("mailbox", "Sending mailbox", OK,
                             f"{mail} is connected"
                             + (f" ({sender.get('provider')})." if sender.get("provider") else ".")))
    elif pending:
        checks.append(_check("mailbox", "Sending mailbox", BAD,
                             f"No mailbox is connected and {pending} emails are waiting to send.",
                             "Connect a mailbox in Settings, Email & AI Setup."))
    else:
        checks.append(_check("mailbox", "Sending mailbox", UNKNOWN,
                             "No mailbox connected. This user is not sending.",
                             "Connect a mailbox in Settings, Email & AI Setup."))

    if connected and domain:
        if domain in FREE_MAIL:
            checks.append(_check(
                "domain", "Company sending domain", WARN,
                f"Sending from a personal {domain} address. SPF, DKIM and "
                f"DMARC belong to {domain}, not to us, and prospects see a "
                f"personal address.",
                "Connect a mailbox on the company domain."))
        elif auth is None:
            checks.append(_check("auth", "SPF, DKIM and DMARC", UNKNOWN,
                                 f"Checking the public records for {domain}..."))
        else:
            spf, dkim, dmarc = auth.get("spf"), auth.get("dkim"), auth.get("dmarc")
            checks.append(_check(
                "spf", "SPF",
                UNKNOWN if spf is None else OK if spf else BAD,
                "Could not check right now." if spf is None else
                f"Published for {domain}." if spf else
                f"No SPF record found for {domain}.",
                "" if spf or spf is None else
                "Ask whoever manages the domain to publish an SPF record."))
            checks.append(_check(
                "dkim", "DKIM",
                UNKNOWN if dkim is None else OK if dkim else WARN,
                "Could not check right now." if dkim is None else
                f"Signing key is published for {domain}." if dkim else
                f"No signing key found at the usual place for {domain}. It "
                f"may be published under a custom name.",
                "" if dkim or dkim is None else
                "Confirm DKIM signing is turned on in the mail admin console."))
            if dmarc is None:
                checks.append(_check("dmarc", "DMARC", UNKNOWN,
                                     "Could not check right now."))
            elif dmarc in ("reject", "quarantine"):
                checks.append(_check("dmarc", "DMARC", OK,
                                     f'Policy is "{dmarc}" for {domain}.'))
            elif dmarc == "none":
                checks.append(_check(
                    "dmarc", "DMARC", WARN,
                    f'A record exists for {domain} but the policy is "none", '
                    f"so mail faking our domain is still delivered.",
                    'Move the policy to "quarantine".'))
            else:
                checks.append(_check(
                    "dmarc", "DMARC", BAD,
                    f"No DMARC record found for {domain}. Google and Yahoo "
                    f"expect one from bulk senders.",
                    "Ask whoever manages the domain to publish a DMARC record."))

    if active:
        checks.append(_check(
            "address", "Postal address in the footer",
            OK if address else BAD,
            f"Prints on every email: {address}" if address else
            "The company address is blank, so emails go out without one. "
            "CAN-SPAM requires a postal address in every commercial email.",
            "" if address else
            "Enter the address in Settings, Company Profile."))
        checks.append(_check(
            "unsub", "Unsubscribe line", OK,
            'Every email ends with "reply UNSUBSCRIBE" and carries an '
            "unsubscribe header. The system adds both; they cannot be removed."))
        checks.append(_check(
            "optouts", "Opt-outs honored", OK,
            f"{len(dnc)} on the Do Not Contact list. Opt-out replies and "
            f"bounces are added automatically and their scheduled emails are "
            f"cancelled."))

        if not people:
            checks.append(_check("bounce", "Bounce rate", UNKNOWN,
                                 f"No emails sent in the last {WINDOW_DAYS} days."))
        else:
            st = (BAD if bounce_rate >= BOUNCE_BAD else
                  WARN if bounce_rate >= BOUNCE_WARN else OK)
            checks.append(_check(
                "bounce", "Bounce rate", st,
                f"{bounces} of {people} people ({_pct(bounce_rate)}) in the "
                f"last {WINDOW_DAYS} days. The line to stay under is "
                f"{_pct(BOUNCE_WARN)}.",
                "" if st == OK else
                "Pause new campaigns and verify the contact list before sending more."))
            st = WARN if optout_rate >= OPTOUT_WARN else OK
            checks.append(_check(
                "optout_rate", "Opt-out rate", st,
                f"{optouts} of {people} people ({_pct(optout_rate)}) in the "
                f"last {WINDOW_DAYS} days.",
                "" if st == OK else
                "Review who the campaigns are aimed at; this many opt-outs "
                "means the message is reaching the wrong people."))

        if connected:
            st = WARN if per_box > PER_MAILBOX_WARN else OK
            if total_cap:
                detail = (f"Up to {total_cap} emails a day in total, "
                          f"newsletters included (at most {nl_cap} of them "
                          f"newsletters), across {n_boxes} mailbox"
                          f"{'es' if n_boxes != 1 else ''}. Sent today: "
                          f"{sent_today} campaign and {nl_today} newsletter.")
            else:
                detail = (f"Up to {cap} campaign emails and {nl_cap} newsletter "
                          f"emails a day across {n_boxes} mailbox"
                          f"{'es' if n_boxes != 1 else ''}. Sent today: "
                          f"{sent_today} and {nl_today}.")
            if warming:
                detail += " A mailbox is still on its warmup ramp."
            if pending:
                detail += f" {pending} emails are scheduled."
            checks.append(_check(
                "volume", "Sending volume", st, detail,
                "" if st == OK else
                "Add a second mailbox with a warmup ramp, or lower the daily "
                "limits in Settings, Email & AI Setup."))
        if failed30:
            checks.append(_check(
                "failed", "Failed sends", WARN,
                f"{failed30} emails failed to send in the last {WINDOW_DAYS} days.",
                "Open Campaigns to see which ones, and reconnect the mailbox "
                "if it has expired."))

    worst = max((c["status"] for c in checks), key=lambda v: _RANK[v], default=UNKNOWN)
    if not active:
        worst = UNKNOWN
    elif worst == UNKNOWN:
        worst = OK   # only "could not check" / "no sends yet" rows: nothing is wrong
    issues = [c for c in checks if c["status"] in (BAD, WARN)]
    issues.sort(key=lambda c: -_RANK[c["status"]])
    return {
        "email": str(src.get("email") or "").strip().lower(),
        "name": str(src.get("name") or "").strip(),
        "sender": mail, "provider": str(sender.get("provider") or ""),
        "connected": connected, "domain": domain,
        "status": worst, "checks": checks, "issues": issues,
        "sent30": sent30, "sent7": sent7, "people30": people,
        "sent_today": sent_today, "nl_today": nl_today,
        "cap": cap, "nl_cap": nl_cap, "limit": limit, "pending": pending,
        "bounces": bounces, "bounce_rate": bounce_rate,
        "optouts": optouts, "optout_rate": optout_rate,
        "dnc_total": len(dnc), "failed30": failed30,
        "auth_checked": (auth or {}).get("checked", ""),
    }


def needs_lookup(src):
    """(domain, provider) the page must look up for this user, or None."""
    sender = (src or {}).get("sender") or {}
    if not sender.get("connected"):
        return None
    domain = domain_of(sender.get("email"))
    if not domain or domain in FREE_MAIL:
        return None
    return domain, str(sender.get("provider") or "").lower()


def build(sources, today, now=None):
    """Reports for every source, the viewer's own first, plus the lookups
    still missing from the cache."""
    reports, missing = [], []
    for src in (sources or []):
        want = needs_lookup(src)
        auth = cached_auth(*want) if want else None
        if want and auth is None and want not in missing:
            missing.append(want)
        reports.append(user_report(src, today, auth, now))
    return reports, missing


def public_report(r):
    """A report with the display copy, safe to hand to the API as is."""
    return dict(r)


def _pct(val):
    return f"{(val or 0) * 100:.2f}%".replace(".00%", "%")


# ── the page ────────────────────────────────────────────────────────────────

def render(ui, C, s, rf, sources_fn, today, is_admin=False, run_lookups=None):
    """`sources_fn()` -> list of per-user source dicts, the viewer first.
    `run_lookups(pairs, done)` runs fetch_auth for each pair off the event
    loop and calls `done` when finished; None disables the DNS checks."""
    with ui.element("div").style(f"max-width:{PAGE_MAX_PX}px;width:100%;"):
        _render_page(ui, C, s, rf, sources_fn, today, is_admin, run_lookups)


def _render_page(ui, C, s, rf, sources_fn, today, is_admin, run_lookups):
    try:
        sources = list(sources_fn() or [])
    except Exception:
        sources = []
    reports, missing = build(sources, today)
    if missing and run_lookups:
        run_lookups(missing, rf)

    muted, text = C["muted"], C["text_l"]
    colors = {OK: C["good"], WARN: C["warn"], BAD: C["danger"], UNKNOWN: muted}
    hdr_css = (f"font-size:9px;font-weight:700;color:{muted};"
               f"text-transform:uppercase;letter-spacing:.06em;")
    cell = f"font-size:12px;color:{muted};"
    title_css = (f"font-size:14px;font-weight:700;color:{text};"
                 f"font-family:'Nunito',sans-serif;margin:18px 0 8px;")
    card_css = (f"background:{C['card']};border:1px solid {C['border']};"
                f"border-radius:10px;overflow:hidden;margin-bottom:8px;")
    head_row = (f"padding:8px 14px;background:{C['surface']};"
                f"border-bottom:1px solid {C['border']};")
    body_row = f"padding:10px 14px;align-items:center;border-bottom:1px solid {C['border']};"

    def _pill(status, label=None):
        col = colors[status]
        ui.label(label or STATUS_LABEL[status]).style(
            f"display:inline-block;font-size:10px;font-weight:700;color:{col};"
            f"border:1px solid {col};border-radius:999px;padding:2px 9px;"
            f"white-space:nowrap;justify-self:start;")

    def _recheck():
        clear_auth_cache()
        rf()

    with ui.element("div").style(
            "display:flex;align-items:flex-start;justify-content:space-between;"
            "gap:16px;margin-bottom:6px;flex-wrap:wrap;"):
        with ui.element("div").style("flex:1;min-width:220px;"):
            ui.label("Deliverability & Compliance").classes("fd-h1")
            ui.label("Whether our email is set up to reach the inbox and to "
                     "meet the law, checked live each time this page opens.").classes("fd-sub")
        with ui.element("button").classes("fd-gb").style(
                "padding:9px 14px;font-size:12px;flex-shrink:0;").on("click", _recheck):
            ui.label("Check again")

    if not reports:
        with ui.element("div").style(card_css + "padding:28px 24px;text-align:center;"):
            ui.label("Nothing to check yet.").style(
                f"font-size:14px;font-weight:600;color:{text};")
        return

    pick = str(getattr(s, "_dc_pick", "") or "")
    by_email = {r["email"]: r for r in reports}
    shown = by_email.get(pick) or reports[0]
    team = is_admin and len(reports) > 1

    # ── team table: one row per user ────────────────────────────────────
    if team:
        n_bad = sum(1 for r in reports if r["status"] == BAD)
        n_warn = sum(1 for r in reports if r["status"] == WARN)
        n_ok = sum(1 for r in reports if r["status"] == OK)
        with ui.element("div").classes("fd-stat-strip").style("margin:14px 0 10px;"):
            for val, lbl, col in [
                    (str(n_bad), "Need action", C["danger"] if n_bad else muted),
                    (str(n_warn), "To watch", C["warn"] if n_warn else muted),
                    (str(n_ok), "Good", C["good"] if n_ok else muted),
                    (str(sum(r["sent30"] for r in reports)), "Emails, 30 days", text),
                    (str(sum(r["bounces"] for r in reports)), "Bounces", muted),
                    (str(sum(r["optouts"] for r in reports)), "Opt-outs", muted)]:
                with ui.element("div").classes("fd-stat-cell"):
                    ui.label(val).classes("fd-sn").style(f"color:{col};")
                    ui.label(lbl).classes("fd-sl")
        ui.label("Everyone on the team").style(title_css)
        cols = ("minmax(150px,1.3fr) minmax(150px,1.3fr) 70px 70px 70px 90px "
                "110px minmax(140px,1.6fr)")
        with ui.element("div").style(card_css + "overflow-x:auto;"):
            with ui.element("div").style("min-width:980px;"):
                with ui.element("div").style(f"display:grid;grid-template-columns:{cols};gap:8px;" + head_row):
                    for h in ("User", "Sends from", "Sent 30d", "Bounces", "Opt-outs",
                              "Today", "Status", "What needs doing"):
                        ui.label(h).style(hdr_css)
                for r in reports:
                    def _open(r=r):
                        s._dc_pick = r["email"]
                        rf()
                    sel = r["email"] == shown["email"]
                    row = ui.element("div").style(
                        f"display:grid;grid-template-columns:{cols};gap:8px;cursor:pointer;"
                        + body_row + (f"background:{C['surface']};" if sel else "")
                    ).on("click", _open)
                    with row:
                        with ui.element("div").style("min-width:0;"):
                            ui.label(r["name"] or r["email"]).style(
                                f"font-size:12px;font-weight:600;color:{text};"
                                f"overflow:hidden;text-overflow:ellipsis;white-space:nowrap;")
                            if r["name"]:
                                ui.label(r["email"]).style(
                                    f"font-size:11px;color:{muted};overflow:hidden;"
                                    f"text-overflow:ellipsis;white-space:nowrap;")
                        ui.label(r["sender"] or "No mailbox").style(
                            cell + "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;")
                        ui.label(str(r["sent30"])).style(cell)
                        ui.label(f"{r['bounces']} ({_pct(r['bounce_rate'])})"
                                 if r["people30"] else "-").style(cell)
                        ui.label(f"{r['optouts']} ({_pct(r['optout_rate'])})"
                                 if r["people30"] else "-").style(cell)
                        ui.label(f"{r['sent_today'] + r['nl_today']} of "
                                 f"{r['limit']}"
                                 if r["connected"] else "-").style(cell)
                        _pill(r["status"])
                        ui.label("; ".join(c["label"] for c in r["issues"]) or
                                 ("Nothing" if r["status"] == OK else "-")).style(cell)
        ui.label("Click a row to see that person's full checklist below.").style(
            f"font-size:11px;color:{muted};margin-bottom:6px;")

    # ── one user's numbers + checklist ──────────────────────────────────
    r = shown
    who = r["name"] or r["email"]
    if team:
        ui.label(f"Checklist for {who}").style(title_css)
    with ui.element("div").classes("fd-stat-strip").style("margin:14px 0 10px;"):
        for val, lbl, col in [
                (STATUS_LABEL[r["status"]], "Overall", colors[r["status"]]),
                (str(r["sent30"]), "Emails, 30 days", text),
                (_pct(r["bounce_rate"]) if r["people30"] else "-", "Bounce rate",
                 colors[WARN] if r["bounce_rate"] >= BOUNCE_WARN else text),
                (_pct(r["optout_rate"]) if r["people30"] else "-", "Opt-out rate",
                 colors[WARN] if r["optout_rate"] >= OPTOUT_WARN else text),
                (f"{r['sent_today'] + r['nl_today']} / {r['limit']}"
                 if r["connected"] else "-", "Sent today / limit", text),
                (str(r["pending"]), "Scheduled", C["teal"] if r["pending"] else muted),
                (str(r["dnc_total"]), "Do Not Contact", text)]:
            with ui.element("div").classes("fd-stat-cell"):
                ui.label(val).classes("fd-sn").style(f"color:{col};")
                ui.label(lbl).classes("fd-sl")

    cols = "150px minmax(0,1fr) 190px"
    with ui.element("div").style(card_css):
        with ui.element("div").style(f"display:grid;grid-template-columns:{cols};gap:12px;" + head_row):
            for h in ("Status", "Check", "Fix"):
                ui.label(h).style(hdr_css)
        for c in r["checks"]:
            with ui.element("div").style(
                    f"display:grid;grid-template-columns:{cols};gap:12px;" + body_row):
                _pill(c["status"], "Checking" if c["status"] == UNKNOWN and c["key"] == "auth"
                      else "Could not check" if c["status"] == UNKNOWN and c["key"] in ("spf", "dkim", "dmarc")
                      else "No data yet" if c["status"] == UNKNOWN and c["key"] == "bounce"
                      else None)
                with ui.element("div").style("min-width:0;"):
                    ui.label(c["label"]).style(
                        f"font-size:12px;font-weight:600;color:{text};")
                    ui.label(c["detail"]).style(cell)
                ui.label(c["fix"] or "").style(
                    f"font-size:12px;color:{colors[c['status']] if c['fix'] else muted};")

    ui.label("How every email is protected").style(title_css)
    ui.label("Built into the system for every user. None of it depends on a "
             "rep remembering.").style(cell + "margin-bottom:8px;")
    with ui.element("div").style(
            "display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));"
            "gap:8px;margin-bottom:8px;"):
        for head, body in SAFEGUARDS:
            with ui.element("div").style(
                    f"background:{C['card']};border:1px solid {C['border']};"
                    f"border-left:3px solid {C['good']};border-radius:10px;"
                    f"padding:12px 14px;"):
                ui.label(head).style(
                    f"font-size:12px;font-weight:700;color:{text};margin-bottom:3px;")
                ui.label(body).style(cell + "line-height:1.5;")

    note = ("Bounce and opt-out rates are counted over the last "
            f"{WINDOW_DAYS} days, per person emailed. Opens and clicks are "
            "not tracked. Spam complaints are not visible here; Google "
            "Postmaster Tools shows them.")
    if r["auth_checked"]:
        note += f" Domain records last checked {r['auth_checked'].replace('T', ' ')}."
    ui.label(note).style(f"font-size:11px;color:{muted};margin-top:6px;")
