"""One monthly newsletter per ThriveModal vertical, and the hand-off that
moves every finished campaign's contacts into the right one (Mike
2026-11-29: "create a newsletter for all of our verticals ... make sure all
campaigns ran get added to the correct one").

A contact graduates when the LAST email step of their campaign is sent to
them, the same moment the Arena 4x4 hand-off uses, so nobody gets a
newsletter issue while they are still mid-sequence. Repliers, opt-outs and
people already on the newsletter are left alone (repliers are a warm lead,
handled by hand with graduate_responders).

The campaign's vertical comes from its Working Sequence key when it has one,
otherwise from its industry fields or its name. The newsletter is found by
its `tm_vertical` tag, or by its name in VERTICALS (and tagged then, so a
later rename does not break the link). No newsletter for that vertical:
nothing happens. That keeps this a no-op on instances that never created
them (DripDrop shares this code).
"""

import re
from datetime import date, timedelta

# key, newsletter name, newsletter sector key, niche, words that name it.
# Keys match tm_working's sequence keys where a sequence exists.
VERTICALS = (
    ("recruitment", "ThriveModal Staffing & Recruiting Note", "staffing",
     "Staffing Agencies & Recruiting Firms",
     ("staffing", "recruiting", "recruitment", "recruiter", "recruiters",
      "search firm", "executive search", "rpo")),
    ("construction", "ThriveModal Construction Note", "construction",
     "General Contractors & Subcontractors",
     ("construction", "contractor", "contractors", "subcontractor",
      "builder", "builders", "hvac", "roofing", "plumbing", "electrical")),
    ("engineering", "ThriveModal Engineering Note", "construction",
     "Engineering Firms (civil, structural, MEP, A&E)",
     ("engineering", "engineer", "engineers", "a&e", "aec", "civil",
      "structural", "mep")),
    ("logistics", "ThriveModal Logistics Note", "logistics",
     "Freight Brokerage, 3PL & Trucking",
     ("logistics", "3pl", "freight", "trucking", "brokerage", "carrier",
      "carriers", "warehousing", "transportation")),
    ("property_management", "ThriveModal Property Management Note",
     "real_estate", "Residential & Commercial Property Management",
     ("property management", "property manager", "property managers",
      "real estate", "hoa", "multifamily", "leasing")),
    ("home_care", "ThriveModal Home Healthcare Note", "healthcare",
     "Home Health & Home Care Agencies",
     ("home care", "home healthcare", "home health", "hospice", "homecare",
      "private duty")),
    # The rest of the Contacts page's industry tabs (Mike, 2026-11-30).
    ("manufacturing", "ThriveModal Manufacturing Note", "professional_services",
     "Manufacturers",
     ("manufacturing", "manufacturer", "manufacturers", "fabrication",
      "machining", "cnc", "aerospace", "packaging")),
    ("heavy_equipment", "ThriveModal Heavy Equipment & Rental Note",
     "construction", "Heavy Equipment Dealers & Rental Companies",
     ("heavy equipment", "equipment rental", "equipment dealer",
      "equipment dealers")),
    ("energy", "ThriveModal Energy Note", "professional_services",
     "Energy, Utilities, Oil & Gas Companies",
     ("energy", "oil", "gas", "solar", "renewable", "renewables",
      "utilities", "utility")),
    ("technology", "ThriveModal Technology Note", "technology",
     "SaaS & Technology Companies",
     ("technology", "tech", "saas", "software")),
    ("government_education", "ThriveModal Government & Education Note",
     "professional_services", "Government Contractors & Education Organizations",
     ("government", "education", "school", "schools", "university",
      "universities", "public sector", "municipal")),
    ("accounting_finance", "ThriveModal Accounting & Finance Note",
     "accounting", "Accounting, CPA & Financial Services Firms",
     ("accounting", "accountant", "accountants", "cpa", "cpas",
      "bookkeeping", "finance", "financial", "banking", "insurance",
      "wealth")),
    ("healthcare", "ThriveModal Healthcare Note", "healthcare",
     "Medical Practices & Healthcare Organizations",
     ("healthcare", "health care", "medical", "hospital", "hospitals",
      "clinic", "clinics", "dental", "pharma")),
    # The catch-all: a campaign no industry matches still lands somewhere.
    ("other", "ThriveModal Business Note", "professional_services",
     "Small and Mid-Sized U.S. Businesses", ()),
)
OTHER = "other"

KEYS = tuple(v[0] for v in VERTICALS)
NAMES = {v[0]: v[1] for v in VERTICALS}
# How an issue names the industry: "Why hire for Construction in the
# Philippines now".
LABELS = {"recruitment": "Staffing & Recruiting", "construction": "Construction",
          "engineering": "Engineering", "logistics": "Logistics",
          "property_management": "Property Management",
          "home_care": "Home Healthcare", "manufacturing": "Manufacturing",
          "heavy_equipment": "Heavy Equipment & Rental", "energy": "Energy",
          "technology": "Technology",
          "government_education": "Government & Education",
          "accounting_finance": "Accounting & Finance",
          "healthcare": "Healthcare",
          OTHER: ""}   # the catch-all names no industry


def key_for_name(name) -> str:
    """The vertical whose newsletter is called `name`, or ""."""
    n = str(name or "").strip().lower()
    return next((k for k, v in NAMES.items() if v.lower() == n), "")

# A graduate's first issue is at least this many days after their last
# outbound email, so the newsletter never lands on the heels of email 5.
MIN_GAP_DAYS = 7


def resolve(text) -> str:
    """The vertical key named in `text`, or "". When several are named
    ("Construction & Engineering") the one mentioned first wins."""
    t = re.sub(r"\s+", " ", str(text or "").strip().lower())
    if not t:
        return ""
    if t in KEYS and t != OTHER:
        return t
    best = ("", len(t) + 1)
    for key, _n, _s, _ni, words in VERTICALS:
        for w in words:
            m = re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", t)
            if m and m.start() < best[1]:
                best = (key, m.start())
    return best[0]


def vertical_for(camp: dict) -> str:
    """The vertical a campaign belongs to, or "". Newsletters themselves
    never belong to one (they are the destination, not a source)."""
    camp = camp or {}
    if camp.get("evergreen_only"):
        return ""
    key = str((camp.get("tm_working") or {}).get("key") or "").strip()
    if key in KEYS:
        return key
    for field in ("tm_vertical", "industry", "aicb_primary_industry",
                  "aicb_industry", "market_sector", "template_name", "name"):
        k = resolve(camp.get(field))
        if k:
            return k
    # Every campaign lands in a newsletter (Mike, 2026-11-29): one that names
    # no industry goes to the catch-all. A no-op where it does not exist.
    return OTHER


def last_email_idx(camp: dict) -> int:
    """Index of the campaign's last email step (calls, LinkedIn and tasks
    are steps too, and a sequence can end on one), or -1."""
    steps = (camp or {}).get("emails") or []
    for i in range(len(steps) - 1, -1, -1):
        st = steps[i] if isinstance(steps[i], dict) else {}
        kind = str(st.get("step_type") or "email_auto")
        if kind.startswith("email") and (st.get("channel") or "email") == "email":
            return i
    return -1


def find_newsletter(key: str, camps: list):
    """The live newsletter for vertical `key` among `camps`, or None.
    Returns (camp, needs_tag)."""
    live = [c for c in camps or []
            if c.get("evergreen_only")
            and str(c.get("status") or "").lower() not in ("cancelled", "completed")]
    for c in live:
        if c.get("tm_vertical") == key:
            return c, False
    want = NAMES.get(key, "").strip().lower()
    for c in live:
        if want and (c.get("name") or "").strip().lower() == want:
            return c, True
    return None, False


def first_step_after_gap(camp: dict, today: date = None,
                         gap: int = MIN_GAP_DAYS) -> int:
    """First issue index dated at least `gap` days from `today`, or the
    issue count when none is left."""
    today = today or date.today()
    cutoff = today + timedelta(days=gap)
    steps = camp.get("emails") or []
    for i, st in enumerate(steps):
        fd = str((st or {}).get("fixed_date") or "").strip()
        try:
            if fd and date.fromisoformat(fd) >= cutoff:
                return i
        except ValueError:
            continue
    return len(steps)


def is_graduate(item: dict, camp: dict, responded: set, dnc: set) -> bool:
    """True when this just-sent queue item was the contact's last email of
    a vertical campaign and they are a clean non-replier."""
    if not vertical_for(camp):
        return False
    try:
        idx = int(item.get("_step_idx", -1))
    except (TypeError, ValueError):
        return False
    if idx < 0 or idx != last_email_idx(camp):
        return False
    email = str(item.get("to") or "").strip().lower()
    return bool(email) and email not in responded and email not in dnc


def contact_for(item: dict, camp: dict) -> dict:
    """The enrolment contact: the campaign's own record when it has one
    (name, company, title carry over), else the bare address."""
    email = str(item.get("to") or "").strip().lower()
    for c in (camp.get("contacts") or []):
        if str(c.get("email") or c.get("Email") or "").strip().lower() == email:
            out = {k: v for k, v in c.items()
                   if k not in ("removed", "completed", "status")}
            out["email"] = email
            return out
    return {"email": email, "first_name": "", "last_name": "",
            "name": item.get("contact_name") or item.get("to_name") or email}
