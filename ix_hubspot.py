"""HubSpot connection for inboxslide (ThriveModal), 2026-12-03.

Two jobs, both keyed off a HubSpot private-app token the user pastes in
Settings > Email & AI Setup:

1. PULL: HubSpot contacts (with their primary company, owner, lifecycle
   stage, industry, phones and LinkedIn) go into a saved contact list named
   "HubSpot - <owner>" or "HubSpot - All". The list is merged, never replaced,
   deduped on lowercased email, and Do Not Contact is honoured. Every contact
   carries an Industry, so the Companies page (which reads every saved list)
   files the company under its industry, the same way Upload CSV does.

2. PUSH: what inboxslide does lands on the HubSpot contact's timeline - sent
   campaign emails, replies, call outcomes and LinkedIn touches. A per-user
   ledger (hubspot_sync.json) records every id already logged, so nothing is
   logged twice. The work runs on the server scheduler (every five minutes,
   leader only) and on a per-user thread when the user clicks; it never runs
   on the send path and a HubSpot failure never stops an email.

Everything is a quiet no-op when no token is saved.

The token lives in the user's dripdrop_config.json under "hubspot_token" and
is never logged, never returned by the API, and only ever shown masked.

Never `import flowdrip_app` at module level: the server runs it as
__main__ and importing it would execute the whole app again (see _ff()).
"""
from __future__ import annotations

import csv
import html as _html
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

API = "https://api.hubapi.com"
STATE_FILE = "hubspot_sync.json"
CONFIG_FILE = "dripdrop_config.json"

# Config keys (per-user dripdrop_config.json).
K_TOKEN = "hubspot_token"
K_CREATE = "hubspot_create_missing"      # default off
# Claude as the go-between (no token): a scheduled Claude job reads the
# outbox, writes to HubSpot through its own HubSpot connector, and acks.
K_VIA_CLAUDE = "hubspot_via_claude"
K_LOG = {                                # default on
    "email": "hubspot_log_emails",
    "reply": "hubspot_log_replies",
    "call": "hubspot_log_calls",
    "linkedin": "hubspot_log_linkedin",
}
LOG_LABELS = {
    "email": "Emails inboxslide sends",
    "reply": "Replies",
    "call": "Call outcomes",
    "linkedin": "LinkedIn touches",
}

# The private-app scopes this needs (Settings > Integrations > Private Apps).
SCOPES = (
    "crm.objects.contacts.read",
    "crm.objects.contacts.write",
    "crm.objects.companies.read",
    "crm.objects.owners.read",
    "sales-email-read",
)

CONTACT_PROPS = (
    "email", "firstname", "lastname", "company", "jobtitle", "phone",
    "mobilephone", "city", "state", "industry", "lifecyclestage",
    "hubspot_owner_id", "associatedcompanyid", "hs_linkedin_url",
    "linkedin_url", "linkedinbio",
)
COMPANY_PROPS = ("name", "domain", "industry", "numberofemployees")

CALL_RESULTS = {
    "connected": "Connected",
    "vm": "Left voicemail",
    "voicemail": "Left voicemail",
    "no_answer": "No answer",
    "meeting": "Meeting booked",
    "done": "Call made",
    "skipped": "Skipped",
    "wrong_number": "Wrong number",
}

BACKFILL_DAYS = 14          # how far back the first sync looks
MAX_WRITES_PER_RUN = 150    # HubSpot objects created per sync pass
PENDING_MAX_AGE_DAYS = 7    # a queued call/LinkedIn log with no contact gives up
NEG_CACHE_HOURS = 24        # re-check "not in HubSpot" after a day
MAX_ERRORS_KEPT = 20


class HubSpotError(Exception):
    def __init__(self, status, message):
        super().__init__(f"HubSpot {status}: {message}")
        self.status = status
        self.message = message


def _ff():
    """The already-loaded flowdrip_app module, as tm_signals finds it."""
    for name in ("flowdrip_app", "__main__"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "_BASE_DATA_DIR") and hasattr(m, "C"):
            return m
    import flowdrip_app as m  # standalone/test fallback
    return m


# ── Token helpers ─────────────────────────────────────────────────────────

def mask_token(token) -> str:
    """'pat-…abcd' - enough to recognise, never enough to use."""
    t = str(token or "").strip()
    if not t:
        return ""
    head = t.split("-")[0] if "-" in t else ""
    return (head + "-" if head else "") + "…" + t[-4:]


def _scrub(text, token):
    """Take the token out of any message before it is logged or shown."""
    s = str(text or "")
    if token:
        s = s.replace(str(token), mask_token(token))
    return s[:300]


# ── HTTP ──────────────────────────────────────────────────────────────────

def _default_transport(method, url, headers, data, timeout):
    """One HTTP call. Returns (status, headers_dict, body_bytes). Kept tiny
    so tests replace it instead of the network."""
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers.items()), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()) if e.headers else {}, e.read() or b""


_transport = _default_transport
_sleep = time.sleep


def _request(token, method, path, body=None, params=None, retries=4, timeout=30):
    """Call the HubSpot API. Retries 429 (honouring Retry-After) and 5xx with
    backoff; any other error raises HubSpotError. Returns parsed JSON or {}."""
    if not token:
        raise HubSpotError(0, "no HubSpot token saved")
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    attempt = 0
    while True:
        try:
            status, hdrs, raw = _transport(method, url, headers, data, timeout)
        except Exception as ex:  # network down, DNS, timeout
            if attempt >= retries:
                raise HubSpotError(0, _scrub(ex, token))
            _sleep(min(2 ** attempt, 30))
            attempt += 1
            continue
        if status == 429 or status >= 500:
            if attempt >= retries:
                raise HubSpotError(status, "HubSpot is busy; try again shortly")
            wait = None
            for k, v in (hdrs or {}).items():
                if k.lower() == "retry-after":
                    try:
                        wait = float(v)
                    except (TypeError, ValueError):
                        wait = None
            _sleep(min(wait if wait is not None else 2 ** attempt, 60))
            attempt += 1
            continue
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            payload = {}
        if status >= 400:
            msg = payload.get("message") if isinstance(payload, dict) else ""
            raise HubSpotError(status, _scrub(msg or "request failed", token))
        return payload


# ── Reads ─────────────────────────────────────────────────────────────────

def test_connection(token) -> dict:
    """{'ok': True} when the token can read contacts, else ok False + why."""
    if not token:
        return {"ok": False, "error": "Paste your HubSpot token first."}
    try:
        _request(token, "GET", "/crm/v3/objects/contacts", params={"limit": 1})
    except HubSpotError as ex:
        if ex.status == 401:
            why = "HubSpot didn't accept that token. Copy it again from the private app."
        elif ex.status == 403:
            why = ("The token works but is missing a permission. Check the private "
                   "app has these scopes: " + ", ".join(SCOPES) + ".")
        else:
            why = str(ex.message or ex)
        return {"ok": False, "error": why}
    return {"ok": True}


def list_owners(token) -> list:
    """[{id, name, email}] for every HubSpot user who can own a contact."""
    out, after = [], None
    while True:
        params = {"limit": 100}
        if after:
            params["after"] = after
        page = _request(token, "GET", "/crm/v3/owners", params=params)
        for o in page.get("results") or []:
            name = " ".join(x for x in (o.get("firstName"), o.get("lastName")) if x)
            out.append({"id": str(o.get("id") or ""), "name": name or o.get("email") or "",
                        "email": (o.get("email") or "").lower()})
        after = ((page.get("paging") or {}).get("next") or {}).get("after")
        if not after:
            return out


def iter_contacts(token, owner_id=None, limit=None):
    """Every HubSpot contact (or one owner's), page by page."""
    after, n = None, 0
    while True:
        if owner_id:
            body = {"filterGroups": [{"filters": [{
                        "propertyName": "hubspot_owner_id", "operator": "EQ",
                        "value": str(owner_id)}]}],
                    "properties": list(CONTACT_PROPS), "limit": 100}
            if after:
                body["after"] = after
            page = _request(token, "POST", "/crm/v3/objects/contacts/search", body=body)
        else:
            params = {"limit": 100, "properties": ",".join(CONTACT_PROPS),
                      "archived": "false"}
            if after:
                params["after"] = after
            page = _request(token, "GET", "/crm/v3/objects/contacts", params=params)
        for c in page.get("results") or []:
            yield c
            n += 1
            if limit and n >= limit:
                return
        after = ((page.get("paging") or {}).get("next") or {}).get("after")
        if not after:
            return


def batch_companies(token, ids) -> dict:
    """{company_id: properties} for the ids, 100 per call."""
    ids = [str(i) for i in dict.fromkeys(i for i in ids if i)]
    out = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        page = _request(token, "POST", "/crm/v3/objects/companies/batch/read",
                        body={"properties": list(COMPANY_PROPS),
                              "inputs": [{"id": x} for x in chunk]})
        for r in page.get("results") or []:
            out[str(r.get("id"))] = r.get("properties") or {}
    return out


# ── Mapping a HubSpot contact to an inboxslide contact ────────────────────

def pretty_industry(raw) -> str:
    """HubSpot's 'STAFFING_AND_RECRUITING' -> 'Staffing and Recruiting'."""
    s = " ".join(str(raw or "").replace("_", " ").split())
    if not s:
        return ""
    if s.isupper() or s.islower():
        small = {"and", "or", "of", "the", "for", "in"}
        words = s.lower().split()
        s = " ".join(w if (i and w in small) else w.capitalize()
                     for i, w in enumerate(words))
    return s


def _headline(industry, company):
    """The Companies page headline for this company (Construction, ...)."""
    try:
        import sales_pages as sp
        return sp.company_industry(industry, company) or ""
    except Exception:
        return industry or ""


def map_contact(hs, company=None, owners=None) -> dict | None:
    """One HubSpot contact in the shape load_contacts() returns. None when
    it has no usable email."""
    p = (hs or {}).get("properties") or {}
    email = str(p.get("email") or "").strip().lower()
    if "@" not in email or " " in email:
        return None
    co = company or {}
    co_name = (co.get("name") or p.get("company") or "").strip()
    industry = pretty_industry(co.get("industry") or p.get("industry"))
    owner = (owners or {}).get(str(p.get("hubspot_owner_id") or "")) or {}
    linkedin = (p.get("hs_linkedin_url") or p.get("linkedin_url")
                or p.get("linkedinbio") or "").strip()
    if linkedin and "linkedin.com" not in linkedin.lower():
        linkedin = ""
    rec = {
        "email": email,
        "first_name": (p.get("firstname") or "").strip(),
        "last_name": (p.get("lastname") or "").strip(),
        "company": co_name,
        "title": (p.get("jobtitle") or "").strip(),
        "phone_mobile": (p.get("mobilephone") or "").strip(),
        "phone_office": (p.get("phone") or "").strip(),
        "linkedin": linkedin,
        "city": (p.get("city") or "").strip(),
        "state": (p.get("state") or "").strip(),
        "industry": _headline(industry, co_name) if (industry or co_name) else "",
        "company_domain": (co.get("domain") or "").strip(),
        "company_size": str(co.get("numberofemployees") or "").strip(),
        "company_id": ("hs:" + str(p.get("associatedcompanyid")))
                      if p.get("associatedcompanyid") else "",
        # Carried in memory for the status line; not CSV columns.
        "hubspot_id": str(hs.get("id") or ""),
        "hubspot_owner": owner.get("name", ""),
        "lifecycle_stage": (p.get("lifecyclestage") or "").strip(),
    }
    return rec


def list_name_for(owner_name="") -> str:
    o = " ".join(str(owner_name or "").split())
    return "HubSpot - " + (o or "All")


def _dnc_checker(entries):
    """A fast is_on_dnc over a loaded DNC list (exact email or @domain)."""
    emails, domains = set(), set()
    for d in entries or []:
        e = str((d or {}).get("email", "") if isinstance(d, dict) else d).lower().strip()
        if e.startswith("@"):
            domains.add(e[1:])
        elif e:
            emails.add(e)

    def check(email):
        em = str(email or "").lower().strip()
        return em in emails or (em.split("@")[-1] in domains if "@" in em else False)
    return check


def pull_contacts(token, owner_id=None, owners=None, is_dnc=None, limit=None):
    """Fetch and map. Returns (contacts, stats). Pure apart from HTTP."""
    raw = list(iter_contacts(token, owner_id=owner_id, limit=limit))
    co_ids = [((c.get("properties") or {}).get("associatedcompanyid")) for c in raw]
    companies = batch_companies(token, co_ids) if any(co_ids) else {}
    owners = owners or {}
    seen, out = set(), []
    stats = {"fetched": len(raw), "no_email": 0, "duplicate": 0, "dnc": 0}
    for c in raw:
        cid = str((c.get("properties") or {}).get("associatedcompanyid") or "")
        rec = map_contact(c, companies.get(cid), owners)
        if rec is None:
            stats["no_email"] += 1
            continue
        if rec["email"] in seen:
            stats["duplicate"] += 1
            continue
        seen.add(rec["email"])
        if is_dnc and is_dnc(rec["email"]):
            stats["dnc"] += 1
            continue
        out.append(rec)
    stats["kept"] = len(out)
    stats["companies"] = len({(r["company"] or "").lower() for r in out if r["company"]})
    return out, stats


# ── Per-user state (ledger, cache, queue of pending logs) ─────────────────

_locks: dict = {}
_locks_guard = threading.Lock()


def _lock_for(user_dir):
    key = str(Path(user_dir))
    with _locks_guard:
        return _locks.setdefault(key, threading.RLock())


def _blank_state():
    return {"logged": {}, "contact_ids": {}, "missing": {}, "pending": [],
            "errors": [], "owners": [], "last_import": {}, "last_sync": {}, "skipped": {},
            "since": "", "counts": {"email": 0, "reply": 0, "call": 0, "linkedin": 0}}


def load_state(user_dir) -> dict:
    p = Path(user_dir) / STATE_FILE
    st = _blank_state()
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                st.update(data)
    except Exception as ex:
        print(f"[HubSpot] state unreadable, starting fresh: {ex}", flush=True)
    for k, v in _blank_state().items():
        if not isinstance(st.get(k), type(v)):
            st[k] = v
    return st


def save_state(user_dir, st):
    p = Path(user_dir) / STATE_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
    tmp.replace(p)


def _note_error(st, where, ex, token=""):
    st["errors"] = ([{"at": datetime.now().isoformat(timespec="seconds"),
                      "where": where, "error": _scrub(ex, token)}]
                    + list(st.get("errors") or []))[:MAX_ERRORS_KEPT]


def read_config(user_dir) -> dict:
    p = Path(user_dir) / CONFIG_FILE
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        return {}


def via_claude(cfg) -> bool:
    """True when Claude moves the activity (no token on this account)."""
    cfg = cfg or {}
    return bool(cfg.get(K_VIA_CLAUDE)) and not (cfg.get(K_TOKEN) or "").strip()


def is_active(cfg) -> bool:
    cfg = cfg or {}
    return bool((cfg.get(K_TOKEN) or "").strip()) or bool(cfg.get(K_VIA_CLAUDE))


def settings_from(cfg) -> dict:
    cfg = cfg or {}
    out = {kind: cfg.get(key, True) is not False for kind, key in K_LOG.items()}
    out["create_missing"] = bool(cfg.get(K_CREATE, False))
    return out


# ── Writes to HubSpot ─────────────────────────────────────────────────────

def _ms(when) -> int:
    if isinstance(when, datetime):
        dt = when
    else:
        try:
            dt = datetime.fromisoformat(str(when or "").replace("Z", "+00:00"))
        except ValueError:
            dt = datetime.now()
    return int(dt.timestamp() * 1000)


def find_contact_id(token, email, st, create=False, first="", last=""):
    """HubSpot contact id for an email, cached in the state. Creates the
    contact only when `create`. '' when it isn't in HubSpot."""
    em = str(email or "").strip().lower()
    if "@" not in em:
        return ""
    cid = (st.get("contact_ids") or {}).get(em)
    if cid:
        return cid
    miss = (st.get("missing") or {}).get(em)
    if miss and not create:
        try:
            if datetime.now() - datetime.fromisoformat(miss) < timedelta(hours=NEG_CACHE_HOURS):
                return ""
        except ValueError:
            pass
    page = _request(token, "POST", "/crm/v3/objects/contacts/search", body={
        "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ",
                                       "value": em}]}],
        "properties": ["email"], "limit": 1})
    res = page.get("results") or []
    if res:
        cid = str(res[0].get("id") or "")
    elif create:
        made = _request(token, "POST", "/crm/v3/objects/contacts", body={
            "properties": {"email": em, "firstname": first or "", "lastname": last or ""}})
        cid = str(made.get("id") or "")
    else:
        cid = ""
    if cid:
        st.setdefault("contact_ids", {})[em] = cid
        st.get("missing", {}).pop(em, None)
    else:
        st.setdefault("missing", {})[em] = datetime.now().isoformat(timespec="seconds")
    return cid


def _create_on_contact(token, obj, props, contact_id):
    """Create an email/call/note and tie it to the contact (HubSpot's
    default association, so no association type ids to get wrong)."""
    made = _request(token, "POST", f"/crm/v3/objects/{obj}", body={"properties": props})
    oid = str(made.get("id") or "")
    if oid:
        _request(token, "PUT",
                 f"/crm/v4/objects/{obj}/{oid}/associations/default/contacts/{contact_id}")
    return oid


def _email_props(subject, body, when, incoming=False):
    body = str(body or "")
    props = {
        "hs_timestamp": _ms(when),
        "hs_email_direction": "INCOMING_EMAIL" if incoming else "EMAIL",
        "hs_email_status": "SENT",
        "hs_email_subject": str(subject or "")[:500],
    }
    if "<" in body and ">" in body:
        props["hs_email_html"] = body[:60000]
    else:
        props["hs_email_text"] = body[:60000]
    return props


def _call_props(result, note, when, campaign=""):
    label = CALL_RESULTS.get(str(result or "").lower(), str(result or "Call").title())
    body = label + (" - " + str(note).strip() if str(note or "").strip() else "")
    if campaign:
        body += f" (inboxslide campaign: {campaign})"
    return {"hs_timestamp": _ms(when), "hs_call_title": f"Call: {label}",
            "hs_call_body": body[:60000], "hs_call_direction": "OUTBOUND",
            "hs_call_status": "COMPLETED"}


def _note_props(text, when):
    return {"hs_timestamp": _ms(when), "hs_note_body": str(text or "")[:60000]}


# ── What needs logging ────────────────────────────────────────────────────

def _read_list(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("items") or data.get("queue") or []
    return data if isinstance(data, list) else []


def collect_activity(user_dir, st, cfg) -> list:
    """Every sent email and reply since the cutoff that the ledger hasn't
    seen, oldest first, plus queued call/LinkedIn logs."""
    want = settings_from(cfg)
    since = st.get("since") or (datetime.now() - timedelta(days=BACKFILL_DAYS)).isoformat()
    logged = dict(st.get("logged") or {})
    # Items Claude reported as "not in HubSpot" aren't listed again.
    logged.update(st.get("skipped") or {})
    out = []
    if want["email"]:
        ud = Path(user_dir)
        for path in (ud / "scheduled_queue.json", ud / "scheduled_queue_archive.json"):
            for it in _read_list(path):
                if not isinstance(it, dict) or it.get("status") != "sent":
                    continue
                at = str(it.get("sent_at") or "")
                key = "email:" + str(it.get("id") or "")
                if not it.get("id") or at < since or key in logged:
                    continue
                out.append({"key": key, "kind": "email", "email": it.get("to") or "",
                            "subject": it.get("subject") or "", "body": it.get("body") or "",
                            "when": at, "campaign": it.get("campaign") or ""})
    if want["reply"]:
        for r in _read_list(Path(user_dir) / "Campaigns" / "responded.json"):
            if not isinstance(r, dict):
                continue
            at = str(r.get("replied_at") or "")
            em = str(r.get("email") or "").lower()
            key = f"reply:{em}:{at}"
            if not em or not at or at < since or key in logged:
                continue
            out.append({"key": key, "kind": "reply", "email": em,
                        "subject": "Re: " + str(r.get("subject") or ""),
                        "body": r.get("reply_body") or "", "when": at,
                        "campaign": r.get("campaign") or ""})
    for p in st.get("pending") or []:
        if isinstance(p, dict) and p.get("key") not in logged and want.get(p.get("kind"), True):
            out.append(dict(p))
    out.sort(key=lambda x: str(x.get("when") or ""))
    # Same key twice (an item in both queue and archive) -> once.
    seen, uniq = set(), []
    for x in out:
        if x["key"] not in seen:
            seen.add(x["key"])
            uniq.append(x)
    return uniq


def _push_one(token, item, st, create):
    """Log one item. Returns the HubSpot id, '' if the contact isn't in
    HubSpot (left for later), raises HubSpotError on failure."""
    cid = find_contact_id(token, item["email"], st, create=create,
                          first=item.get("first_name", ""), last=item.get("last_name", ""))
    if not cid:
        return ""
    kind = item["kind"]
    if kind == "email":
        return _create_on_contact(token, "emails", _email_props(
            item.get("subject"), item.get("body"), item.get("when")), cid)
    if kind == "reply":
        return _create_on_contact(token, "emails", _email_props(
            item.get("subject"), item.get("body"), item.get("when"), incoming=True), cid)
    if kind == "call":
        return _create_on_contact(token, "calls", _call_props(
            item.get("result"), item.get("note"), item.get("when"),
            item.get("campaign", "")), cid)
    if kind == "linkedin":
        what = item.get("action") or "LinkedIn touch"
        text = f"LinkedIn: {what}" + (f" - {item['note']}" if item.get("note") else "")
        return _create_on_contact(token, "notes", _note_props(text, item.get("when")), cid)
    raise HubSpotError(0, f"unknown kind {kind}")


def sync_user(user_dir, token=None, max_writes=MAX_WRITES_PER_RUN) -> dict:
    """One pass for one user: log everything not yet logged. Safe to run
    from any thread; a second concurrent call for the same user waits."""
    cfg = read_config(user_dir)
    token = token or (cfg.get(K_TOKEN) or "").strip()
    if not token:
        return {"skipped": "no token"}
    create = settings_from(cfg)["create_missing"]
    with _lock_for(user_dir):
        st = load_state(user_dir)
        if not st.get("since"):
            st["since"] = (datetime.now() - timedelta(days=BACKFILL_DAYS)).isoformat(
                timespec="seconds")
        items = collect_activity(user_dir, st, cfg)
        done = {"email": 0, "reply": 0, "call": 0, "linkedin": 0}
        waiting = failed = 0
        writes = 0
        pending_keep = []
        pending_keys = {p.get("key") for p in st.get("pending") or [] if isinstance(p, dict)}
        for it in items:
            if writes >= max_writes:
                if it["key"] in pending_keys:
                    pending_keep.append(it)
                continue
            try:
                hid = _push_one(token, it, st, create)
            except HubSpotError as ex:
                failed += 1
                _note_error(st, f"{it['kind']} {it.get('email', '')}", ex, token)
                if ex.status in (401, 403):
                    # Bad token or missing scope: stop now, every call would fail.
                    if it["key"] in pending_keys:
                        pending_keep.append(it)
                    for rest in items[items.index(it) + 1:]:
                        if rest["key"] in pending_keys:
                            pending_keep.append(rest)
                    break
                if it["key"] in pending_keys:
                    it["attempts"] = int(it.get("attempts") or 0) + 1
                    if it["attempts"] < 8:
                        pending_keep.append(it)
                continue
            writes += 1
            if hid:
                st["logged"][it["key"]] = hid
                done[it["kind"]] = done.get(it["kind"], 0) + 1
                st["counts"][it["kind"]] = st["counts"].get(it["kind"], 0) + 1
            else:
                waiting += 1
                if it["key"] in pending_keys:
                    try:
                        age = datetime.now() - datetime.fromisoformat(
                            str(it.get("queued_at") or it.get("when") or ""))
                    except ValueError:
                        age = timedelta(0)
                    if age < timedelta(days=PENDING_MAX_AGE_DAYS):
                        pending_keep.append(it)
        # Pending logs that weren't in this pass's items (kind switched off)
        # stay queued so switching the toggle back on still logs them.
        handled = {x["key"] for x in items}
        for p in st.get("pending") or []:
            if isinstance(p, dict) and p.get("key") not in handled and p.get("key") not in st["logged"]:
                pending_keep.append(p)
        st["pending"] = pending_keep
        st["last_sync"] = {"at": datetime.now().isoformat(timespec="seconds"),
                           "logged": done, "not_in_hubspot": waiting, "failed": failed}
        save_state(user_dir, st)
        return dict(st["last_sync"])


def queue_log(user_dir, item) -> bool:
    """Put a call/LinkedIn log on the user's pending list (instant, no
    network). Returns False when there's no token (nothing to do)."""
    cfg = read_config(user_dir)
    if not is_active(cfg):
        return False
    with _lock_for(user_dir):
        st = load_state(user_dir)
        if item["key"] in st["logged"] or any(
                p.get("key") == item["key"] for p in st["pending"] if isinstance(p, dict)):
            return True
        item = dict(item)
        item["queued_at"] = datetime.now().isoformat(timespec="seconds")
        st["pending"].append(item)
        save_state(user_dir, st)
    return True


def _current_user_dir():
    ff = _ff()
    return Path(ff._user_dir())


def _kick(user_dir):
    """Push now on a per-user thread so a click shows up in HubSpot within
    seconds, not at the next scheduler pass. Never blocks the caller."""
    try:
        ff = _ff()
        email = ff._email_from_user_path(user_dir) or ff._CURRENT_USER_EMAIL.get() or ""
        fn = lambda d=user_dir: _safe_sync(d)
        if email and getattr(ff, "_SERVER_MODE", False):
            ff._run_as_user(email, fn, name="hubspot_sync")
        else:
            threading.Thread(target=fn, daemon=True, name="hubspot_sync").start()
    except Exception as ex:
        print(f"[HubSpot] could not start a sync: {ex}", flush=True)


def _safe_sync(user_dir):
    try:
        sync_user(user_dir)
    except Exception as ex:
        print(f"[HubSpot] sync failed: {_scrub(ex, read_config(user_dir).get(K_TOKEN))}",
              flush=True)


def log_call(email, result, note="", when=None, task_id="", campaign="",
             user_dir=None, kick=True) -> bool:
    """Log a call outcome on the HubSpot contact. Called by My Day / the
    Call Queue. Returns immediately; the push happens in the background.
    False when HubSpot isn't connected (or call logging is off)."""
    try:
        ud = Path(user_dir) if user_dir else _current_user_dir()
        if not settings_from(read_config(ud))["call"]:
            return False
        when = when or datetime.now()
        when_s = when.isoformat(timespec="seconds") if isinstance(when, datetime) else str(when)
        key = "call:" + (str(task_id) if task_id else f"{str(email).lower()}:{when_s}")
        ok = queue_log(ud, {"key": key, "kind": "call", "email": str(email or "").lower(),
                            "result": result, "note": note or "", "when": when_s,
                            "campaign": campaign or ""})
        if ok and kick and not via_claude(read_config(ud)):
            _kick(ud)
        return ok
    except Exception as ex:
        print(f"[HubSpot] log_call failed: {ex}", flush=True)
        return False


def log_linkedin(email, action="connect", note="", when=None, task_id="",
                 campaign="", user_dir=None, kick=True) -> bool:
    """Log a LinkedIn touch (connect request, message) as a HubSpot note."""
    try:
        ud = Path(user_dir) if user_dir else _current_user_dir()
        if not settings_from(read_config(ud))["linkedin"]:
            return False
        when = when or datetime.now()
        when_s = when.isoformat(timespec="seconds") if isinstance(when, datetime) else str(when)
        key = "linkedin:" + (str(task_id) if task_id else f"{str(email).lower()}:{when_s}")
        label = {"connect": "connect request sent", "connected": "connect request sent",
                 "message": "message sent"}.get(str(action or "").lower(), str(action or ""))
        ok = queue_log(ud, {"key": key, "kind": "linkedin", "email": str(email or "").lower(),
                            "action": label, "note": note or "", "when": when_s,
                            "campaign": campaign or ""})
        if ok and kick and not via_claude(read_config(ud)):
            _kick(ud)
        return ok
    except Exception as ex:
        print(f"[HubSpot] log_linkedin failed: {ex}", flush=True)
        return False


# ── Import (pull) into a saved list ───────────────────────────────────────

def import_contacts(user_dir, owner=None, token=None, limit=None) -> dict:
    """Pull HubSpot contacts into "HubSpot - <owner>" (merge, never
    replace). `owner` is an owner id, email or name; None = everyone."""
    ff = _ff()
    cfg = read_config(user_dir)
    token = token or (cfg.get(K_TOKEN) or "").strip()
    if not token:
        return {"error": "HubSpot isn't connected yet."}
    owners = list_owners(token)
    by_id = {o["id"]: o for o in owners}
    owner_id, owner_name = None, ""
    if owner:
        o = str(owner).strip().lower()
        hit = next((x for x in owners if o in (x["id"], x["email"], x["name"].lower())), None)
        if hit is None:
            return {"error": f"No HubSpot owner matches {owner!r}.",
                    "owners": [x["name"] or x["email"] for x in owners]}
        owner_id, owner_name = hit["id"], hit["name"] or hit["email"]
    try:
        is_dnc = _dnc_checker(ff.load_dnc())
    except Exception:
        is_dnc = None
    contacts, stats = pull_contacts(token, owner_id=owner_id, owners=by_id,
                                    is_dnc=is_dnc, limit=limit)
    name = list_name_for(owner_name)
    rows = [{k: v for k, v in c.items()
             if k not in ("hubspot_id", "hubspot_owner", "lifecycle_stage")} for c in contacts]
    saved = ff._tm_zi_save_contacts(rows, name) if rows else {"added": 0, "updated": 0,
                                                              "list": name}
    with _lock_for(user_dir):
        st = load_state(user_dir)
        for c in contacts:
            if c.get("hubspot_id"):
                st["contact_ids"][c["email"]] = c["hubspot_id"]
                st["missing"].pop(c["email"], None)
        st["owners"] = owners
        st["last_import"] = {"at": datetime.now().isoformat(timespec="seconds"),
                             "list": saved.get("list") or name,
                             "owner": owner_name or "All",
                             "added": saved.get("added", 0),
                             "updated": saved.get("updated", 0), **stats}
        save_state(user_dir, st)
        return dict(st["last_import"])


# ── Status (what the page and the API show) ───────────────────────────────

def status(user_dir) -> dict:
    cfg = read_config(user_dir)
    token = (cfg.get(K_TOKEN) or "").strip()
    st = load_state(user_dir)
    claude = via_claude(cfg)
    waiting = 0
    if claude:
        try:
            waiting = len(collect_activity(user_dir, st, cfg))
        except Exception:
            waiting = 0
    return {
        "connected": bool(token) or claude,
        "via_claude": claude,
        "outbox_waiting": waiting,
        "token_hint": mask_token(token),
        "settings": settings_from(cfg),
        "scopes_needed": list(SCOPES),
        "owners": [{"id": o.get("id"), "name": o.get("name"), "email": o.get("email")}
                   for o in st.get("owners") or []],
        "last_import": st.get("last_import") or {},
        "last_sync": st.get("last_sync") or {},
        "logged_total": st.get("counts") or {},
        "waiting_to_log": len(st.get("pending") or []),
        "recent_errors": (st.get("errors") or [])[:5],
    }


def connect(user_dir, token, save_cfg) -> dict:
    """Test a token and, if it works, save it and load the owner list.
    `save_cfg(dict_of_updates)` writes the user's config."""
    token = str(token or "").strip()
    res = test_connection(token)
    if not res.get("ok"):
        return res
    save_cfg({K_TOKEN: token})
    owners = []
    try:
        owners = list_owners(token)
    except HubSpotError as ex:
        print(f"[HubSpot] owners unavailable: {ex.message}", flush=True)
    with _lock_for(user_dir):
        st = load_state(user_dir)
        st["owners"] = owners
        if not st.get("since"):
            st["since"] = (datetime.now() - timedelta(days=BACKFILL_DAYS)).isoformat(
                timespec="seconds")
        save_state(user_dir, st)
    return {"ok": True, "token_hint": mask_token(token), "owners": len(owners)}


# ── Claude as the go-between (outbox + ack) ──────────────────────────────

OUTBOX_BODY_MAX = 1000   # Claude logs the first 1,000 chars; keeps a batch of 50 readable
ACK_STATUSES = ("logged", "not_in_hubspot", "failed")


def _plain(text):
    """Email bodies are often HTML; Claude logs plain text."""
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", str(text or ""))
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t)
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


_DETAIL_COLS = {
    "first_name": ("first_name", "FirstName", "First Name"),
    "last_name": ("last_name", "LastName", "Last Name"),
    "company": ("company", "Company"),
    "title": ("title", "JobTitle", "Job Title"),
    "phone": ("phone_office", "WorkPhone", "phone_mobile", "MobilePhone", "phone"),
    "linkedin": ("linkedin", "LinkedInPage", "linkedin_url"),
}


def contact_details(user_dir, emails) -> dict:
    """Name, company, title, phone and LinkedIn for each email, from the
    user's saved contact lists (first list with a value wins per field), so
    Claude can create a missing HubSpot contact filled in, not bare."""
    want = {str(e or "").strip().lower() for e in emails if e}
    out = {e: {} for e in want}
    d = Path(user_dir) / "Contacts"
    if not want or not d.exists():
        return out
    for f in sorted(d.glob("*.csv")):
        try:
            with open(f, encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    em = str(row.get("email") or row.get("Email") or "").strip().lower()
                    if em not in want:
                        continue
                    cur = out[em]
                    for field, cols in _DETAIL_COLS.items():
                        if cur.get(field):
                            continue
                        for col in cols:
                            v = str(row.get(col) or "").strip()
                            if v:
                                cur[field] = v
                                break
        except Exception as ex:
            print(f"[HubSpot] could not read {f.name}: {ex}", flush=True)
    return out


def outbox(user_dir, limit=50, kinds=None) -> dict:
    """What still needs to go on HubSpot timelines, oldest first. Each item
    has a `key` to ack, `kind` (email | reply | call | linkedin), the
    contact `email`, `when`, and subject/body (emails, replies), result/
    note (calls) or action/note (LinkedIn), plus `hubspot_type` and
    `text` - a ready one-line summary for logging it as a note."""
    cfg = read_config(user_dir)
    if not is_active(cfg):
        return {"error": "HubSpot sync is off. Turn on 'Sync through Claude' first."}
    try:
        limit = max(1, min(int(limit or 50), 200))
    except (TypeError, ValueError):
        limit = 50
    with _lock_for(user_dir):
        st = load_state(user_dir)
        if not st.get("since"):
            st["since"] = (datetime.now() - timedelta(days=BACKFILL_DAYS)).isoformat(
                timespec="seconds")
            save_state(user_dir, st)
        items = collect_activity(user_dir, st, cfg)
    if kinds:
        want = {str(k).strip().lower() for k in kinds if str(k).strip()}
        items = [it for it in items if it.get("kind") in want]
    create = settings_from(cfg)["create_missing"]
    details = contact_details(user_dir, [it.get("email") for it in items[:limit]])
    out = []
    for it in items[:limit]:
        x = {k: it.get(k) for k in ("key", "kind", "email", "when", "campaign")}
        x["contact"] = details.get(str(it.get("email") or "").lower()) or {}
        kind = it.get("kind")
        if kind in ("email", "reply"):
            body = _plain(it.get("body"))
            x["subject"] = it.get("subject") or ""
            x["body"] = body[:OUTBOX_BODY_MAX]
            x["hubspot_type"] = "email (incoming)" if kind == "reply" else "email (sent)"
            x["text"] = (("Reply received: " if kind == "reply" else "Email sent: ")
                         + x["subject"])
        elif kind == "call":
            label = CALL_RESULTS.get(str(it.get("result") or "").lower(),
                                     str(it.get("result") or "Call").title())
            x.update(result=it.get("result"), result_label=label,
                     note=it.get("note") or "", hubspot_type="call")
            x["text"] = f"Call: {label}" + (f" - {it['note']}" if it.get("note") else "")
        else:
            x.update(action=it.get("action") or "", note=it.get("note") or "",
                     hubspot_type="note")
            x["text"] = f"LinkedIn: {it.get('action') or 'touch'}" + (
                f" - {it['note']}" if it.get("note") else "")
        if x.get("campaign"):
            x["text"] += f" (inboxslide campaign: {x['campaign']})"
        out.append(x)
    if create:
        how = ("Log each item on the HubSpot contact with that email. If there is no "
               "such contact, CREATE it first from `contact` (email, first and last "
               "name, company, job title, phone, LinkedIn where given), then log. "
               "Then call ack with every key: logged (with hubspot_id if you have "
               "one) or failed (it comes back next time).")
    else:
        how = ("Log each item on the HubSpot contact with that email; do NOT create "
               "contacts. Then call ack with every key: logged (with hubspot_id if "
               "you have one), not_in_hubspot, or failed (it comes back next time).")
    return {"items": out, "count": len(out), "waiting_total": len(items),
            "create_missing_contacts": create, "how": how}


def ack(user_dir, results) -> dict:
    """Claude reports what it did with outbox items. `results` is a list
    of {key, status: logged|not_in_hubspot|failed, hubspot_id?, error?}."""
    if not isinstance(results, list) or not results:
        return {"error": "results must be a non-empty list of {key, status}"}
    done = {"logged": 0, "not_in_hubspot": 0, "failed": 0}
    bad = []
    with _lock_for(user_dir):
        st = load_state(user_dir)
        pend = {p.get("key"): p for p in st.get("pending") or [] if isinstance(p, dict)}
        now = datetime.now().isoformat(timespec="seconds")
        for r in results:
            if not isinstance(r, dict):
                bad.append(str(r)[:80])
                continue
            key = str(r.get("key") or "").strip()
            stt = str(r.get("status") or "").strip().lower()
            if not key or stt not in ACK_STATUSES:
                bad.append(key or str(r)[:80])
                continue
            kind = key.split(":", 1)[0]
            if stt == "logged":
                if key not in st["logged"]:
                    st["counts"][kind] = st["counts"].get(kind, 0) + 1
                st["logged"][key] = str(r.get("hubspot_id") or "via-claude")
                st["skipped"].pop(key, None)
                pend.pop(key, None)
            elif stt == "not_in_hubspot":
                st["skipped"][key] = now
                pend.pop(key, None)
            else:
                p = pend.get(key)
                if p is not None:
                    p["attempts"] = int(p.get("attempts") or 0) + 1
                    if p["attempts"] >= 8:
                        pend.pop(key, None)
                if r.get("error"):
                    _note_error(st, f"{kind} via Claude", str(r.get("error"))[:300], None)
            done[stt] += 1
        st["pending"] = list(pend.values())
        st["last_sync"] = {"at": now, "via": "claude",
                           "logged": done["logged"], "not_in_hubspot": done["not_in_hubspot"],
                           "failed": done["failed"]}
        save_state(user_dir, st)
    out = dict(done)
    if bad:
        out["ignored"] = bad[:20]
    return out


# ── Scheduler (server leader, every five minutes) ─────────────────────────

_TICK_EVERY = 5 * 60
_last_tick = [0.0]
_running: set = set()
_running_lock = threading.Lock()


def scheduler_tick(force=False) -> int:
    """For each ThriveModal user with a token, start a sync thread (one at
    a time per user). Returns how many started."""
    now = time.monotonic()
    if not force and now - _last_tick[0] < _TICK_EVERY:
        return 0
    _last_tick[0] = now
    ff = _ff()
    users_dir = Path(ff._BASE_DATA_DIR) / "users"
    if not users_dir.exists():
        return 0
    started = 0
    for user_dir in users_dir.iterdir():
        if not user_dir.is_dir():
            continue
        cfg = read_config(user_dir)
        if not (cfg.get(K_TOKEN) or "").strip():
            continue
        try:
            if not ff._is_thrivemodal(cfg):
                continue
        except Exception:
            continue
        email = ff._email_from_user_path(user_dir)
        if not email:
            continue
        with _running_lock:
            if email in _running:
                continue
            _running.add(email)

        def _run(d=user_dir, e=email):
            try:
                _safe_sync(d)
            finally:
                with _running_lock:
                    _running.discard(e)
        ff._run_as_user(email, _run, name="hubspot_tick")
        started += 1
    return started


# ── The Settings card ─────────────────────────────────────────────────────

def render_card(s, rf):
    """HubSpot card on Settings > Email & AI Setup (ThriveModal only)."""
    from nicegui import ui
    ff = _ff()
    C = ff.C
    ud = _current_user_dir()
    info = status(ud)
    card = (f"background:{C['card']};border:1px solid {C['border']};"
            f"border-radius:12px;padding:18px;margin-top:16px;max-width:720px;")
    small = f"font-size:12px;color:{C['muted']};line-height:1.5;"

    def _save_cfg(updates):
        cfg = ff.load_config()
        for k, v in updates.items():
            if v is None:
                cfg.pop(k, None)
            else:
                cfg[k] = v
        ff.save_config(cfg)

    with ui.element("div").style(card):
        with ui.element("div").style("display:flex;align-items:center;gap:8px;margin-bottom:4px;"):
            ui.label("HubSpot").style(
                f"font-size:13px;font-weight:700;color:{C['text_l']};"
                f"font-family:'Nunito',sans-serif;")
            if info["connected"]:
                ui.label("CONNECTED").style(
                    f"font-size:10px;font-weight:800;color:{C['good']};"
                    f"background:{ff._tint(C['good'], '20')};padding:3px 9px;"
                    f"border-radius:99px;letter-spacing:0.6px;")
        ui.label("Bring your HubSpot contacts in, and put every email, reply, call and "
                 "LinkedIn touch from inboxslide on the contact's HubSpot timeline.").style(
            small + "margin-bottom:10px;")

        if info.get("via_claude"):
            ui.label("SYNCED BY CLAUDE").style(
                f"font-size:10px;font-weight:800;color:{C['good']};letter-spacing:0.6px;")
            ui.label("A scheduled Claude job moves the activity: it reads what's waiting "
                     "here and logs it in HubSpot through your HubSpot connector. No token "
                     "needed.").style(small)
            ls = info.get("last_sync") or {}
            tot = info.get("logged_total") or {}
            ui.label(f"Waiting for Claude: {info.get('outbox_waiting', 0)}. Logged so far: "
                     f"{tot.get('email', 0)} emails, {tot.get('reply', 0)} replies, "
                     f"{tot.get('call', 0)} calls, {tot.get('linkedin', 0)} LinkedIn."
                     + (f" Last run {ls.get('at', '')[:16].replace('T', ' ')}." if ls else "")
                     ).style(small + "margin-top:6px;")
            cfg_now = ff.load_config()
            for kind, key in K_LOG.items():
                def _flip(e, k=key):
                    _save_cfg({k: bool(e.value)})
                ui.switch(LOG_LABELS[kind], value=cfg_now.get(key, True) is not False,
                          on_change=_flip).props("dense").style("font-size:12px;")

            def _off():
                _save_cfg({K_VIA_CLAUDE: None})
                ui.notify("Turned off. Nothing more will be listed for HubSpot.")
                rf()
            with ui.element("span").style(
                    f"font-size:11px;color:{C['muted']};cursor:pointer;"
                    f"text-decoration:underline;display:inline-block;margin-top:10px;").on(
                    "click", _off):
                ui.label("Stop syncing through Claude")
            return

        if not info["connected"]:
            def _use_claude():
                _save_cfg({K_VIA_CLAUDE: True})
                ui.notify("HubSpot will sync through Claude.", type="positive")
                rf()
            with ui.element("div").style("display:flex;gap:8px;align-items:center;"
                                         "flex-wrap:wrap;margin:4px 0 12px;"):
                with ui.element("button").classes("fd-pb").style(
                        "padding:7px 18px;font-size:12px;").on("click", _use_claude):
                    ui.label("Sync through Claude")
                ui.label("No token needed. Or paste a HubSpot token below.").style(small)
            tok = ui.input("HubSpot private app token", password=True,
                           password_toggle_button=True).props("outlined dense").classes(
                "fd-input").style("max-width:460px;width:100%;")

            def _connect():
                res = connect(ud, tok.value, _save_cfg)
                if res.get("ok"):
                    ui.notify("HubSpot is connected.", type="positive")
                    rf()
                else:
                    ui.notify(res.get("error") or "That didn't work. Try again?",
                              type="warning", multi_line=True, timeout=8000)
            with ui.element("div").style("display:flex;gap:8px;margin:10px 0;"):
                with ui.element("button").classes("fd-pb").style(
                        "padding:7px 18px;font-size:12px;").on("click", _connect):
                    ui.label("Connect HubSpot")
            with ui.expansion("Where do I get the token?").style(small):
                for ln in (
                    "1. In HubSpot, click the settings gear (top right).",
                    "2. In the left menu: Integrations > Private Apps, then Create a private app.",
                    "3. Name it inboxslide. On the Scopes tab tick: " + ", ".join(SCOPES) + ".",
                    "4. Click Create app, then Continue creating. On the Auth tab, Show token and Copy.",
                    "5. Paste it above. You need to be a HubSpot Super Admin to make one; if you "
                    "aren't, ask whoever runs your HubSpot to make it and send you the token.",
                ):
                    ui.label(ln).style(small)
            return

        ui.label(f"Token {info['token_hint']}").style(small + "font-family:monospace;")

        # Import
        owners = info.get("owners") or []
        opts = {"": "Everyone's contacts"}
        for o in owners:
            opts[o["id"]] = o["name"] or o["email"]
        own = ui.select(opts, value="", label="Whose contacts").props(
            "outlined dense options-dense").classes("fd-input").style(
            "max-width:320px;width:100%;margin-top:10px;")

        def _import():
            owner = own.value or None
            email = ff._CURRENT_USER_EMAIL.get() or ""

            def _job(d=ud, o=owner):
                try:
                    import_contacts(d, owner=o)
                except Exception as ex:
                    with _lock_for(d):
                        st = load_state(d)
                        _note_error(st, "import", ex, read_config(d).get(K_TOKEN))
                        save_state(d, st)
            if email and getattr(ff, "_SERVER_MODE", False):
                ff._run_as_user(email, _job, name="hubspot_import")
            else:
                threading.Thread(target=_job, daemon=True).start()
            ui.notify("Importing from HubSpot. Large lists take a minute or two; "
                      "refresh this page to see the count.", multi_line=True)

        def _sync_now():
            _kick(ud)
            ui.notify("Sending inboxslide activity to HubSpot now.")

        with ui.element("div").style("display:flex;gap:8px;flex-wrap:wrap;margin:10px 0;"):
            with ui.element("button").classes("fd-pb").style(
                    "padding:7px 16px;font-size:12px;").on("click", _import):
                ui.label("Import contacts now")
            with ui.element("button").classes("fd-gb").style(
                    "padding:7px 14px;font-size:12px;").on("click", _sync_now):
                ui.label("Sync activity now")
        li = info.get("last_import") or {}
        if li:
            ui.label(f"Last import {li.get('at', '')[:16].replace('T', ' ')}: "
                     f"{li.get('added', 0)} new and {li.get('updated', 0)} updated in "
                     f"“{li.get('list', '')}”"
                     + (f", {li['dnc']} on Do Not Contact left out" if li.get("dnc") else "")
                     + ".").style(small)

        # What to log
        ui.label("Put these on HubSpot timelines").style(
            f"font-size:12px;font-weight:700;color:{C['text_l']};margin-top:12px;")
        cfg_now = ff.load_config()
        for kind, key in K_LOG.items():
            def _flip(e, k=key):
                _save_cfg({k: bool(e.value)})
            ui.switch(LOG_LABELS[kind], value=cfg_now.get(key, True) is not False,
                      on_change=_flip).props("dense").style("font-size:12px;")

        def _flip_create(e):
            _save_cfg({K_CREATE: bool(e.value)})
        ui.switch("Add people who aren't in HubSpot yet",
                  value=bool(cfg_now.get(K_CREATE, False)),
                  on_change=_flip_create).props("dense").style("font-size:12px;")
        ui.label("Off: activity for someone who isn't in HubSpot waits until they are.").style(small)

        ls = info.get("last_sync") or {}
        tot = info.get("logged_total") or {}
        if ls:
            ui.label(f"Last sync {ls.get('at', '')[:16].replace('T', ' ')}. Logged so far: "
                     f"{tot.get('email', 0)} emails, {tot.get('reply', 0)} replies, "
                     f"{tot.get('call', 0)} calls, {tot.get('linkedin', 0)} LinkedIn.").style(
                small + "margin-top:8px;")
        if info.get("recent_errors"):
            ui.label("Last problem: " + info["recent_errors"][0].get("error", "")).style(
                f"font-size:12px;color:{C['warn']};")

        def _disconnect():
            _save_cfg({K_TOKEN: None})
            ui.notify("HubSpot disconnected. Nothing more will be sent to it.")
            rf()
        with ui.element("span").style(
                f"font-size:11px;color:{C['muted']};cursor:pointer;"
                f"text-decoration:underline;display:inline-block;margin-top:10px;").on(
                "click", _disconnect):
            ui.label("Disconnect HubSpot")
