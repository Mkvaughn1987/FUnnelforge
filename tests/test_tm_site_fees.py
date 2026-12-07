"""Sales Assets quote the site's own per-role average fee (2026-12-06)."""
import importlib
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tm_site_fees as sf  # noqa: E402


@pytest.fixture(scope="module")
def fa():
    return importlib.import_module("flowdrip_app")


def test_every_calculator_role_is_priced_at_the_calculator_figure():
    text = (ROOT / "static/ThriveModal/Calculator/index.html").read_text(
        encoding="utf-8")
    data = json.loads(re.search(r"\bDATA\s*=\s*(\{.*?\});", text, re.S).group(1))
    roles = [r for rows in data.values() for r in rows]
    assert len(roles) >= 60
    seen = {}
    for r in roles:
        seen.setdefault(sf.norm(r["t"]), r["mo"])
    for title, fee in seen.items():
        assert sf.fee_for(title) == fee, title


def test_app_titles_resolve_to_the_site_name_for_the_same_job():
    assert sf.fee_for("Track and Trace Specialist") == sf.fee_for(
        "Track & Trace Specialist")
    assert sf.fee_for("Recruiter") == sf.fee_for("Full Cycle Recruiter")
    assert sf.fee_for("CAD and BIM Drafter") == sf.fee_for("CAD Drafter")
    assert sf.fee_for("HR Generalist")          # a role page, not the Calculator
    for target in sf.ALIASES.values():
        assert target in sf.fees(), target


def test_a_title_the_site_does_not_list_is_not_priced_here(fa):
    assert sf.fee_for("Data Entry Specialist") is None
    assert sf.fee_for("") is None
    assert fa._tm_pdf_fee("Data Entry Specialist") == fa._tm_our_monthly(
        "Data Entry Specialist")


def test_the_pdf_fee_is_the_site_fee_and_emails_keep_the_rate_card(fa):
    assert fa._tm_pdf_fee("Staff Accountant") == sf.fee_for("Staff Accountant")
    assert fa._tm_our_monthly("Staff Accountant") == 2100


def test_timing_language_is_three_weeks(fa):
    src = (ROOT / "flowdrip_app.py").read_text(encoding="utf-8")
    assert "about ten days" not in src
    assert '"about three weeks" is the only approved timing language' in src
    assert "average all-inclusive monthly fee" in src
    assert "estimated all-inclusive monthly rate" not in src


def test_model_written_pdfs_are_told_the_cost_sheets_figure(fa, monkeypatch):
    """A Blueprint and a Cost Comparison for one role quote one fee."""
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda *a, **k: True)
    fee = fa._tm_rate_text(fa._tm_pdf_fee("Track and Trace Specialist"))
    assert fee == "$2,133"
    for kind in ("tm_role_blueprint", "tm_how_it_works", "tm_myths",
                 "tm_roles_map", "tm_first_90", "tm_security", "market_pulse"):
        if not fa._is_tm_pdf_kind(kind):
            continue
        prompt = fa._rich_pdf_prompt(kind, {
            "company": "", "primary_industry": "Logistics",
            "positions": "Track and Trace Specialist"})
        tail = prompt[prompt.index("THE MONTHLY FEE FOR THIS DOCUMENT"):]
        assert f"- Track and Trace Specialist: {fee} a month" in tail, kind
        assert "our average" in tail
    assert fa._tm_pdf_fee_rule("") == ""
