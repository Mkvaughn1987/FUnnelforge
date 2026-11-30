"""Mike, 2026-11-05: "make the jobs specific to whatever company or industry
we are targeting". The generic rate line ("most support staff at about
$2,000 a month", monthly since 2026-11-29) names the campaign's own lead job
and that job's own monthly rate.
"""
import flowdrip_app as fa


def _tm(monkeypatch):
    monkeypatch.setattr(fa, "_is_thrivemodal", lambda cfg=None: True)


def test_line_names_the_campaign_role(monkeypatch):
    _tm(monkeypatch)
    line = fa._tm_target_rate_line("Dispatcher", "Trucking", "Acme")
    assert line == ("dispatcher roles", "$1,950 a month")
    body = ("Did you have a chance to look at my last email, with most "
            "support staff at about $2,000 a month? Most support staff come "
            "in at about $2,000 a month, and the companies that start with "
            "one keep adding.")
    out = fa._tm_localize_rate_line(body, line)
    assert "support staff" not in out
    assert "with most dispatcher roles at about $1,950 a month?" in out
    assert "Most dispatcher roles come in at about $1,950 a month," in out


def test_line_uses_the_industry_job_when_no_role_is_given(monkeypatch):
    _tm(monkeypatch)
    noun, fig = fa._tm_target_rate_line("", "Accounting", "Smith CPA")
    assert noun.endswith(" roles") and "support staff" not in noun
    assert fig.startswith("$") and fig.endswith(" a month")


def test_localizing_a_campaign_touches_every_email(monkeypatch):
    _tm(monkeypatch)
    camp = {"emails": [
        {"body": "Hi,<br><br>Most support staff come in at about $2,000 a month."},
        {"body": "No figure here."},
        {"body": ""},
    ]}
    fa._tm_localize_campaign_rate_lines(camp, "Estimator", "Construction")
    assert ("most estimator roles come in at about $2,400 a month"
            in camp["emails"][0]["body"].lower())
    assert camp["emails"][1]["body"] == "No figure here."


def test_a_localized_line_still_counts_as_the_rate_line():
    # A profiles rerun must not add the worth-a-shot line a second time.
    assert fa._TM_ANY_RATE_LINE_RE.search("most dispatcher roles come in at about $1,950 a month")
    assert fa._TM_ANY_RATE_LINE_RE.search("most support staff at about $2,000 a month")
