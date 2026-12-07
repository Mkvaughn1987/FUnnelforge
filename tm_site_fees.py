"""Average monthly fee per role, read from the ThriveModal site itself.

The site (static/ThriveModal) and the industry guides quote one figure per
role: the per-seat average of filled HubSpot deals (tools/tmguide). The Sales
Assets PDFs read the same files here, so a PDF can never quote a different
price from the page the buyer opens next. Sources, first hit wins:

1. the Calculator page's DATA table (60 roles, six industries);
2. each role page's "$X per month, all-in" line (covers the HR and
   Healthcare pages, which the Calculator does not list);
3. FEES in tools/tmguide/build_guides.py (the deal averages themselves).

Nothing is priced here: a role none of the three lists has returns None and
the caller falls back to the rate card.
"""
import ast
import json
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_SITE = _ROOT / "static" / "ThriveModal"
_GUIDES = _ROOT / "tools" / "tmguide" / "build_guides.py"

_DATA_RE = re.compile(r"\bDATA\s*=\s*(\{.*?\});", re.S)
_PAGE_FEE_RE = re.compile(r"\$([\d,]{4,6}) per month, all-in")

# An app job title -> the site's name for the same seat. Only where it is
# the same job; a title with no true match stays unpriced here.
ALIASES = {
    "recruiter": "full cycle recruiter",
    "cad and bim drafter": "cad drafter",
    "medical biller": "medical billing specialist",
    "insurance verification specialist":
        "insurance verification and authorization specialist",
    "prior authorization specialist":
        "insurance verification and authorization specialist",
    "care scheduler": "scheduling coordinator",
    "patient scheduler": "scheduling coordinator",
    "intake coordinator": "intake and referral coordinator",
    "credentialing specialist": "credentialing and onboarding coordinator",
    "onboarding specialist": "onboarding and compliance specialist",
    "billing specialist": "billing and collections specialist",
    "tenant services representative": "resident services representative",
    "caregiver sourcer": "caregiver recruiting coordinator",
    "audit support specialist": "audit associate",
    "project accountant": "construction accounting specialist",
}

_cache = None


def norm(title) -> str:
    """'Track & Trace Specialist' and 'Track and Trace Specialist' -> one key."""
    low = str(title or "").lower().replace("&", " and ").replace("/", " ")
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", low).split())


def _from_calculator(out: dict) -> None:
    try:
        text = (_SITE / "Calculator" / "index.html").read_text(encoding="utf-8")
        data = json.loads(_DATA_RE.search(text).group(1))
    except Exception:
        return
    for roles in data.values():
        for r in roles or []:
            try:
                out.setdefault(norm(r["t"]), int(r["mo"]))
            except Exception:
                continue


def _from_role_pages(out: dict) -> None:
    try:
        pages = sorted(_SITE.glob("*/*/index.html"))
    except Exception:
        return
    for page in pages:
        try:
            m = _PAGE_FEE_RE.search(page.read_text(encoding="utf-8"))
        except Exception:
            continue
        if m:
            out.setdefault(norm(page.parent.name.replace("-", " ")),
                           int(m.group(1).replace(",", "")))


def _from_guides(out: dict) -> None:
    try:
        tree = ast.parse(_GUIDES.read_text(encoding="utf-8"))
    except Exception:
        return
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and getattr(node.targets[0], "id", "") == "FEES"):
            try:
                fees = ast.literal_eval(node.value)
            except Exception:
                return
            for title, fee in fees.items():
                out.setdefault(norm(title), int(fee))


def fees() -> dict:
    """{normalised title: average monthly fee}, read once per process."""
    global _cache
    if _cache is None:
        out: dict = {}
        _from_calculator(out)
        _from_role_pages(out)
        _from_guides(out)
        _cache = out
    return _cache


def fee_for(role):
    """The site's average monthly fee for a job title, or None."""
    table = fees()
    key = norm(role)
    if not key:
        return None
    if key in table:
        return table[key]
    alias = ALIASES.get(key)
    if alias and alias in table:
        return table[alias]
    # "Dispatchers" -> "Dispatcher".
    if key.endswith("s") and key[:-1] in table:
        return table[key[:-1]]
    return None
