"""Build the six ThriveModal industry guide PDFs (Recruiting = "The Offshore Staff Augmentation Guide").

    python tools/tmguide/build_guides.py            # all six
    python tools/tmguide/build_guides.py Construction

Needs Google Chrome (headless print) and the Inter web font (fetched from
Google Fonts at print time; falls back to Arial offline). Output lands in
out/ next to this file and is copied to static/ThriveModal/Guides/ by hand.

Each role card shows the role's ThriveModal monthly rate, priced by the same
rate rule the app uses (_TM_RATE_GROUPS / _tm_rate_group in flowdrip_app.py,
read from that file at build time so the guides never drift from the site).
"""
import re, base64, html, sys, os, subprocess, shutil, pathlib, statistics
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from data import V, W

# --- the app's monthly rate rule, lifted from flowdrip_app.py ---------------
_app = HERE.parent.parent / "flowdrip_app.py"
_src = _app.read_text(encoding="utf-8")
_m = re.search(r"^_TM_RATE_GROUPS = \(.*?^    return _TM_RATE_GROUPS\[-1\]\[:2\]\n", _src, re.S | re.M)
assert _m, "rate rule not found in flowdrip_app.py"
_ns = {}
exec(_m.group(0), _ns)
monthly = lambda title: _ns["_tm_rate_group"](title)[1]
INCLUDES = _ns.get("_TM_RATE_INCLUDES", "HR and back office, payroll, the laptop and the internet connection")

E = lambda s: html.escape(s, quote=False)
def b64(p): return "data:image/png;base64," + base64.b64encode((HERE / p).read_bytes()).decode()
LOGO, MARK = b64("logo_white.png"), b64("logo_mark.png")
LINK = "https://info.thrivemodal.com/zero-risk-consultation"
card_css = re.search(r"<style>(.*?)</style>", (HERE / "project/Roles1.dc.html").read_text(encoding="utf-8"), re.S).group(1)
cost_css = re.search(r"<style>(.*?)</style>", (HERE / "project/Costs.dc.html").read_text(encoding="utf-8"), re.S).group(1)
strip = lambda st: re.sub(r"body\{margin:0\}|a\{color:[^}]*\}a:hover\{[^}]*\}", "", st)
CSS = ("@page{size:816px 1056px;margin:0}html,body{margin:0}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}"
       ".pg{break-after:page;width:816px;height:1056px;overflow:hidden;box-sizing:border-box;font-family:Inter,Arial,sans-serif;color:#14212E;display:flex;flex-direction:column;background:#fff}.pg-costs a{color:#001D38}"
       + strip(card_css) + strip(cost_css)
       # five roles per page: tighter card, bullets in two columns
       + ".pg .card{min-height:0}.pg .card .main{padding:9px 16px 8px;gap:3px}.pg .card .num{font-size:10px}"
         ".pg .card h2{font-size:17px;line-height:1.15;margin:0}.pg .card .story{font-size:11px;line-height:1.3;margin:0}"
         ".pg .card ul{margin:2px 0 0;padding-left:15px;columns:2;column-gap:20px;font-size:10.5px;line-height:1.3}"
         ".pg .card li{break-inside:avoid;padding-right:4px;margin:0}"
         ".pg .card .side{width:150px;padding:10px 14px;gap:2px}.pg .card .save{font-size:9px;letter-spacing:1.5px}"
         ".pg .card .amt{font-size:24px}.pg .card .per{font-size:11px}.pg .card .pct{margin-top:6px;font-size:12px;padding:4px 7px}")
FONT = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;800&display=swap">'
money = lambda n: f"${n:,}"
# Average monthly fee per role, per seat: median of ThriveModal HubSpot deal
# amounts / 12 (all priced deals in HubSpot, 2024-03 to 2026-12, 666 rows).
# Filled (closed-won) deals first; a role with under 2 filled deals uses the
# quoted median. Multi-seat deals are split when the amount is an exact
# multiple of a same-role single seat. Source per role in the comment.
# Cards show FEE_RANGE: a $100 band around the median (Mike, 2026-12-03).
FEES = {
    'Logistics Coordinator': 1958,  # 2026-12-06: 24-month per-seat average, same-job titles merged (was median, filled n=21)
    'Dispatcher': 2000,  # filled n=4
    'Track & Trace Specialist': 2133,  # 2026-12-06: 24-month per-seat average, same-job titles merged (was median, filled n=13)
    'Customer Service Representative': 2075,  # 2026-12-06: 24-month per-seat average, same-job titles merged (was median, filled n=8)
    'Carrier Operations Specialist': 2375,  # 2026-12-06: 24-month per-seat average, same-job titles merged (was median, filled n=6)
    'POD / Document Retrieval Specialist': 1620,  # filled n=2
    'Compliance & Driver Safety Coordinator': 2315,  # filled n=3
    'Freight Billing Specialist': 2282,  # filled n=4
    'AR / Collections Specialist': 2283,  # 2026-12-06: 24-month per-seat average, same-job titles merged (was median, filled n=7)
    'AP / Carrier Payables Specialist': 2350,  # 2026-12-06: 24-month per-seat average, same-job titles merged (was median, filled n=7)
    'Intake & Referral Coordinator': 2215,  # filled n=2
    'Scheduling Coordinator': 2150,  # filled n=6
    'Insurance Verification & Authorization Specialist': 2177,  # est: filled home health biller median
    'Home Health Biller': 2177,  # filled n=3
    'Medical Coder': 3042,  # quoted n=2 (filled 1)
    'EVV & Visit Compliance Specialist': 2315,  # filled n=3
    'Caregiver Recruiting Coordinator': 2480,  # filled n=3
    'Credentialing & Onboarding Coordinator': 1827,  # filled n=4
    'Payroll Specialist': 2474,  # quoted n=4 (filled 1)
    'After-Hours Client Care Representative': 1989,  # filled n=5
    'Estimator': 2982,  # quoted n=10 (filled 1)
    'CAD Drafter': 2828,  # quoted n=4 (filled 1)
    'BIM Modeler': 2828,  # quoted n=3 (filled 1)
    'Project Coordinator': 2832,  # quoted n=4 (filled 0)
    'Submittals & RFI Coordinator': 2817,  # quoted n=3 (filled 0)
    'Project Scheduler': 2312,  # filled n=5
    'Document Controller': 2268,  # quoted n=4 (filled 0)
    'Procurement & Purchasing Coordinator': 2830,  # quoted n=4 (filled 1)
    'Construction Accounting Specialist': 2856,  # filled n=7
    'Service Dispatcher': 2000,  # filled n=4
    'Full Cycle Recruiter': 2330,  # Mike 2026-12-03: renamed from Recruiter; was 2480, cut $300 then +150; order coordinator < sourcer < recruiter < BDR
    'Sourcer': 2080,  # Mike 2026-12-03: was 2614, cut >=$300 and kept under Recruiter
    'Recruiting Coordinator': 1980,  # Mike 2026-12-03: was 2878, cut >=$300 and kept under Sourcer
    'Business Development Representative': 2739,  # filled n=11
    'Onboarding & Compliance Specialist': 1890,  # filled n=6
    'Payroll & Timekeeping Specialist': 2474,  # quoted n=4 (filled 1)
    'ATS & CRM Data Administrator': 1740,  # filled n=3
    'Candidate Marketing & Job Posting Specialist': 2370,  # filled n=11
    'Billing & Collections Specialist': 2175,  # filled n=8
    'Recruiter Assistant': 2451,  # filled n=6
    'Bookkeeper': 2615,  # filled n=5
    'Accounts Payable Specialist': 2333,  # filled n=7
    'Accounts Receivable Specialist': 2388,  # filled n=8
    'Collections Specialist': 2000,  # filled n=3
    'Staff Accountant': 3058,  # filled n=7
    'Tax Preparer': 2917,  # quoted "Tax Prep" deal (senior tax deals excluded)
    'Audit Associate': 2294,  # filled n=2
    'Financial Analyst': 2977,  # filled n=2
    'Client Services Administrator': 2679,  # filled n=7
    'Leasing Coordinator': 2489,  # filled n=4
    'Application Screening Specialist': 3102,  # filled n=2
    'Lease Administrator': 2489,  # filled n=4
    'Resident Services Representative': 2137,  # filled n=8
    'Maintenance Coordinator': 2274,  # filled n=2
    'Assistant Property Manager': 2489,  # filled n=4
    'Rent Collections Specialist': 2194,  # filled n=4
    'Property Accountant': 3602,  # filled n=4
    'Marketing & Listing Coordinator': 2758,  # filled n=4
}

def hdr(t):
    return f'''<div style="height:56px;background:#001D38;color:#fff;padding:0 56px;display:flex;align-items:center;justify-content:space-between;flex-shrink:0"><div style="display:flex;align-items:center;gap:10px"><img src="{MARK}" alt="" style="width:35px;height:26px"><div style="font-size:13px;font-weight:700;letter-spacing:3px">THRIVEMODAL</div></div><div style="font-size:12px;color:#D6E2EE">{E(t)}</div></div>'''
def ftr(n):
    return f'''<div style="height:44px;margin:0 56px;border-top:1px solid #C9D3DD;display:flex;align-items:center;justify-content:space-between;font-size:12px;color:#55657A;flex-shrink:0"><div>thrivemodal.com</div><div>{n}</div></div>'''

def card(i, r, extra=""):
    title, _, mo, story, bul, us = r
    pct = round((us - mo * 12) / us * 100)
    lis = "".join(f"<li>{E(b)}</li>" for b in bul)
    return (f'<div class="card" id="role-{i:02d}"{extra}><div class="main"><div class="num">ROLE {i:02d}</div><h2>{E(title)}</h2>'
            f'<p class="story">{E(story)}</p><ul>{lis}</ul></div>'
            f'<div class="side"><div class="save">AVG MONTHLY FEE</div>'
            f'<div class="amt">{money(mo)}</div><div class="per">per seat, all in</div></div></div>')

# Guide titles: Mike 2026-12-03 wants a consultative name, not "Top 10". Guides not listed keep the old title until he picks one.
TITLES = {"Recruiting": "The Offshore Staff Augmentation Guide",  # Mike's pick
          "Logistics": "Scaling Freight Without Adding Desks",  # the rest picked by Claude at Mike's request, kept distinct
          "Accounting": "Capacity Without Overtime",
          "Construction": "Bid More, Hire Less",
          "Home_Healthcare": "Keep Nurses on Visits",
          "Property_Management": "More Doors, Same Team"}
# Who the guide is for, shown big under the cover title (Mike 2026-12-03: "add something for construction or engineering etc so they see that on the cover")
FOR = {"Recruiting": "For Recruiting & Staffing Firms", "Logistics": "For Freight, Logistics & 3PL Teams",
       "Accounting": "For Accounting & Finance Teams", "Construction": "For Construction & Engineering Firms",
       "Home_Healthcare": "For Home Healthcare Agencies", "Property_Management": "For Property Management Companies"}

def build(key):
    v = V[key]; name = v["name"]; title = TITLES.get(key, f"Top 10 Offshore Roles in {name}")
    kicker = f"2026 {v['label']} GUIDE" if v['label'].endswith("STAFFING") else f"2026 {v['label']} STAFFING GUIDE"
    # (title, wage key, MONTHLY rate, story, bullets, annual US cost)
    roles = [(r[0], r[1], FEES.get(r[0]) or monthly(r[0]), r[3], r[4], round(1.3 * sum(W[r[1]]) / 2 / 100) * 100) for r in v["roles"]]
    roles.sort(key=lambda r: r[2])  # cheapest monthly fee first (Mike 2026-12-03)
    aus = round(sum(r[5] for r in roles) / 10 / 50) * 50
    amo = round(statistics.mean(r[2] for r in roles) / 10) * 10
    aoff = amo * 12
    asv = aus - aoff; apct = round(asv / aus * 100); about = apct // 5 * 5
    flat = len(set(r[2] for r in roles)) == 1
    offlabel = "All-in annual cost of the same seat offshore" if flat else "Average all-in annual cost of the same seat offshore"
    tile = lambda big, small, bg="#0B2D4F", fg="#fff", sc="#DDE1E6", w="": f'<div style="background:{bg};color:{fg};padding:22px 20px;display:flex;flex-direction:column;gap:6px"><div style="font-size:34px;font-weight:800;letter-spacing:-0.5px">{big}</div><div style="font-size:13px;line-height:1.4;color:{sc};{w}">{small}</div></div>'
    # cover figures stacked vertically, one obvious row each (Mike 2026-12-03)
    vrow = lambda lab, sub, big, bg="#0B2D4F", fg="#fff", sc="#CBD2DA": f'<div style="background:{bg};color:{fg};padding:18px 26px;display:flex;align-items:center;justify-content:space-between;gap:24px"><div style="display:flex;flex-direction:column;gap:3px"><div style="font-size:21px;font-weight:800;line-height:1.2">{E(lab)}</div><div style="font-size:14px;color:{sc};font-weight:600">{E(sub)}</div></div><div style="font-size:48px;font-weight:800;letter-spacing:-1px;line-height:1">{big}</div></div>'
    cover = f'''<section class="pg" style="background:#001D38;color:#fff;padding:56px 64px"><img src="{LOGO}" alt="ThriveModal" style="width:172px;height:94px;align-self:flex-start"><div style="flex-grow:1;display:flex;flex-direction:column;justify-content:center;gap:28px"><div style="font-size:14px;font-weight:700;letter-spacing:3px;color:#84BF55">{E(kicker)}</div><h1 style="margin:0;font-size:68px;line-height:1.03;font-weight:800;letter-spacing:-1.5px;text-wrap:balance">{E(title)}</h1>{f'<div style="margin-top:-12px;font-size:34px;line-height:1.15;font-weight:700;color:#84BF55;letter-spacing:-0.5px">{E(FOR[key])}</div>' if key in FOR else ''}<div style="width:96px;height:6px;background:#84BF55"></div><p style="margin:0;font-size:22px;line-height:1.45;color:#D6E2EE;max-width:580px">The seats {E(v['audience'])} move offshore first, what each one costs, and how to tell whether it fits your team.</p></div><div style="display:flex;flex-direction:column;gap:10px">{vrow("A US employee in these roles", "average cost per year", money(aus))}{vrow("The same seat offshore, all in", "average cost per year", money(aoff))}{vrow("What you save", "per seat, every year, on average", f"{apct}%", "#84BF55", "#001D38", "#001D38")}</div></section>'''
    P = "margin:0;font-size:16px;line-height:1.55;text-wrap:pretty"; H = "margin:0;font-size:18px;font-weight:700;color:#001D38"
    intro = f'''<section class="pg">{hdr(title)}<div style="flex-grow:1;padding:44px 56px 0 56px;display:flex;flex-direction:column;gap:20px"><div style="font-size:12px;font-weight:700;letter-spacing:2.5px;color:#001D38">THE CASE</div><h1 style="margin:0;font-size:36px;line-height:1.12;font-weight:800;letter-spacing:-0.6px;color:#001D38;text-wrap:balance">Why {E(v['audience'])} are building offshore teams</h1><p style="{P}">{E(v['lead'])}</p><div style="display:flex;flex-direction:column;gap:6px"><h2 style="{H}">{E(v['h1'])}</h2><p style="{P}">{E(v['p1'])}</p></div><div style="display:flex;flex-direction:column;gap:6px"><h2 style="{H}">Same expectations, about {about}% less cost</h2><p style="{P}">{E(v['p2'])}</p></div><div style="display:flex;flex-direction:column;gap:6px"><h2 style="{H}">What it looks like</h2><p style="{P}">Start with one seat or build a full team across several roles. You choose the people, set the priorities and run the day to day. An experienced partner handles everything behind it: recruiting, employment, payroll, equipment, IT, onboarding and ongoing performance support.</p></div><div style="margin-top:8px;background:#F4F5F7;border-top:4px solid #84BF55;padding:22px 26px;display:flex;flex-direction:column;gap:6px"><div style="font-size:22px;line-height:1.3;font-weight:800;color:#001D38">You manage the work. Your partner manages everything behind it.</div><div style="font-size:14px;line-height:1.45;color:#40505F">Next: a quick way to tell whether it fits your team, then the ten roles {E(v['audience'])} move offshore first and what each one costs.</div></div></div>{ftr(2)}</section>'''
    rows = "".join(f'<tr><td class="l"><a href="#role-{i:02d}">{i}. {E(r[0])}</a></td><td>{money(r[5])}</td><td>{money(r[2]*12)}</td><td class="s">{money(r[5]-r[2]*12)} ({round((r[5]-r[2]*12)/r[5]*100)}%)</td></tr>' for i, r in enumerate(roles, 1))
    costs = f'''<section class="pg pg-costs">{hdr(title)}<div style="flex-grow:1;padding:40px 56px 0 56px;display:flex;flex-direction:column;gap:16px"><div style="font-size:12px;font-weight:700;letter-spacing:2.5px;color:#001D38">THE NUMBERS</div><h1 style="margin:0;font-size:32px;line-height:1.12;font-weight:800;letter-spacing:-0.5px;color:#001D38">What these roles cost</h1><p style="margin:0;font-size:16px;line-height:1.5">Across these ten roles a US employee costs {money(aus)} a year on average. The same seat offshore runs {money(aoff)} a year on average, all in. That is {money(asv)} saved per seat, or {apct}%.</p><table><thead><tr><th class="l">Role</th><th>Annual US Employee Cost</th><th>Annual Cost Offshore</th><th>Annual Savings</th></tr></thead><tbody>{rows}</tbody></table><p style="margin:0;font-size:12px;line-height:1.5;color:#40505F">US employee cost is the average market salary for the role plus 30% for payroll taxes, insurance, benefits and paid leave. The offshore figure is twelve months of the average monthly fee clients paid us for the role over the last two years. It is all in: the salary plus {E(INCLUDES)}, with nothing added on top. Salary data: US Bureau of Labor Statistics, May 2025{E(v['note_extra'])}.</p><div style="margin-top:4px;background:#001D38;color:#fff;padding:22px 26px;display:flex;align-items:center;justify-content:space-between;gap:24px"><div style="display:flex;flex-direction:column;gap:6px"><div style="font-size:20px;font-weight:800">Do not see your exact roles?</div><div style="font-size:14px;line-height:1.45;color:#DDE1E6">Tell us the seat you cannot fill or cannot afford. We will show you what it looks like offshore, with a real number attached.</div></div><a href="{LINK}" style="flex-shrink:0;background:#84BF55;color:#001D38;font-size:14px;font-weight:800;text-decoration:none;padding:14px 18px">Book a no-risk consultation</a></div></div>{ftr(4)}</section>'''
    def rp(ids, n):
        return f'''<section class="pg">{hdr(title)}<div style="flex-grow:1;min-height:0;padding:18px 56px 14px 56px;display:flex;flex-direction:column;gap:10px">{"".join(card(i, roles[i-1]) for i in ids)}</div>{ftr(n)}</section>'''
    step = lambda wk, t, d, c="#001D38", tc="#001D38": f'<div style="border-top:4px solid {c};background:#F4F5F7;padding:14px;display:flex;flex-direction:column;gap:6px"><div style="font-size:11px;font-weight:700;letter-spacing:1.5px;color:{tc}">{wk}</div><div style="font-size:15px;font-weight:800;color:#001D38">{t}</div><div style="font-size:12.5px;line-height:1.45;color:#40505F">{d}</div></div>'
    close = f'''<section class="pg">{hdr(title)}<div style="flex-grow:1;min-height:0;padding:32px 56px 24px 56px;display:flex;flex-direction:column;gap:16px"><div style="display:flex;flex-direction:column;gap:12px;margin-top:8px"><h2 style="margin:0;font-size:24px;font-weight:800;letter-spacing:-0.4px;color:#001D38">From brief to a working hire in three weeks</h2><div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px">{step("WEEK 1","The brief","Your systems, your hours, the exact work the seat will own.")}{step("WEEKS 1 TO 2","Shortlist","Candidates recruited in the Philippines and tested on the work.")}{step("WEEK 2","You interview","You meet the finalists and choose. Nobody is assigned to you.")}{step("WEEK 3","Onboarded","Employment, payroll, equipment and compliance handled for you.","#84BF55","#0B2D4F")}</div></div><div style="flex-grow:1;margin-top:8px;background:#001D38;color:#fff;padding:40px 44px;display:flex;flex-direction:column;justify-content:center;gap:20px"><div style="font-size:13px;font-weight:700;letter-spacing:2.5px;color:#84BF55">YOUR NEXT STEP</div><div style="font-size:40px;line-height:1.1;font-weight:800;letter-spacing:-0.8px;text-wrap:balance;max-width:560px">Build your offshore team one seat at a time</div><div style="font-size:17px;line-height:1.5;color:#D6E2EE;max-width:560px">Pick the role in this guide that hurts most and start there. You manage the work. We manage everything behind it.</div><div style="display:flex;align-items:center;gap:28px;margin-top:4px"><a href="{LINK}" style="background:#84BF55;color:#001D38;font-size:15px;font-weight:800;text-decoration:none;padding:15px 22px">Book a no-risk consultation</a><div style="display:flex;gap:24px"><div><div style="font-size:26px;font-weight:800">87%</div><div style="font-size:12px;color:#D6E2EE">staff retention</div></div><div><div style="font-size:26px;font-weight:800">75%</div><div style="font-size:12px;color:#D6E2EE">of clients add seats</div></div></div></div></div></div>{ftr(7)}</section>'''
    Q = [("Is the work done on a screen?", "If it happens in your software, email, phone system or spreadsheets, it can be done from anywhere."),
         ("Can you describe a good week in the seat?", "Clear outputs, like calls made, records cleaned or invoices sent, make a remote hire easy to manage."),
         ("Is the work repeatable?", "Recurring tasks fit best. One-off judgment calls and face-to-face work stay with your local team."),
         ("Can someone own the first 30 days?", "An hour a day of training and feedback early on is what makes a new hire stick."),
         ("Would freeing up your best people pay off?", "The real win is giving your top producers back the hours they spend on support work.")]
    qs = "".join(f'<div style="display:flex;gap:16px;align-items:flex-start;background:#F4F5F7;padding:16px 20px"><div style="flex-shrink:0;width:30px;height:30px;background:#001D38;color:#fff;font-size:15px;font-weight:800;display:flex;align-items:center;justify-content:center">{i}</div><div style="display:flex;flex-direction:column;gap:4px"><div style="font-size:16px;font-weight:800;color:#001D38">{E(q)}</div><div style="font-size:14px;line-height:1.45;color:#40505F">{E(a)}</div></div></div>' for i, (q, a) in enumerate(Q, 1))
    fit = f'''<section class="pg">{hdr(title)}<div style="flex-grow:1;padding:44px 56px 0 56px;display:flex;flex-direction:column;gap:18px"><div style="font-size:12px;font-weight:700;letter-spacing:2.5px;color:#001D38">BEFORE THE NUMBERS</div><h1 style="margin:0;font-size:36px;line-height:1.12;font-weight:800;letter-spacing:-0.6px;color:#001D38;text-wrap:balance">The savings are real. But does it work for you? Let's find out.</h1><p style="{P}">Our clients save about {about}% on every seat they move offshore. That only matters if the seat works for your team, so start with five questions.</p><div style="display:flex;flex-direction:column;gap:10px">{qs}</div><div style="margin-top:6px;background:#001D38;color:#fff;padding:22px 26px;display:flex;align-items:center;justify-content:space-between;gap:24px"><div style="display:flex;flex-direction:column;gap:6px"><div style="font-size:20px;font-weight:800">Three or more yes answers?</div><div style="font-size:14px;line-height:1.45;color:#D6E2EE">Your first seat is probably on the next pages. Not sure? Talk it through with us. We will tell you honestly which seats fit and which do not.</div></div><a href="{LINK}" style="flex-shrink:0;background:#84BF55;color:#001D38;font-size:14px;font-weight:800;text-decoration:none;padding:14px 18px">Book a no-risk consultation</a></div></div>{ftr(3)}</section>'''
    body = f"{cover}{intro}{fit}{costs}{rp([1,2,3,4,5],5)}{rp([6,7,8,9,10],6)}{close}"
    doc = f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{E(title)}</title>{FONT}<style>{CSS}</style></head><body>{body}</body></html>'
    assert "\u2014" not in doc and "\u2013" not in doc
    return doc, f"ThriveModal_Top_10_{key}_Offshore_Roles.pdf", (aus, amo, aoff, asv, apct)

CHECK_JS = """<script>window.addEventListener('load',()=>{setTimeout(()=>{const o=[];document.querySelectorAll('.pg').forEach((s,i)=>{const p=s.getBoundingClientRect();let w=0;s.querySelectorAll('*').forEach(e=>{const b=e.getBoundingClientRect();w=Math.max(w,b.bottom-p.bottom,b.right-p.right)});if(w>0.5)o.push(['page',i+1,Math.round(w)])});document.querySelectorAll('.card').forEach(c=>{const m=c.querySelector('.main');const d=m.scrollHeight-m.clientHeight;if(d>0)o.push([c.id,'overflow',d]);const u=m.querySelector('ul').getBoundingClientRect(),mm=m.getBoundingClientRect();if(u.bottom>mm.bottom-10)o.push([c.id,'tight',Math.round(u.bottom-mm.bottom)]);const sd=c.querySelector('.side');if(sd.scrollHeight>sd.clientHeight)o.push([c.id,'side',sd.scrollHeight-sd.clientHeight])});const pre=document.createElement('pre');pre.id='overflow-report';pre.textContent='REPORT '+JSON.stringify(o);document.body.appendChild(pre)},800)})</script>"""

def chrome():
    for c in (os.environ.get("CHROME"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "/usr/bin/google-chrome", shutil.which("google-chrome"), shutil.which("chrome")):
        if c and os.path.exists(c): return c
    raise SystemExit("Google Chrome not found; set CHROME=<path>")

def main():
    out = HERE / "out"; out.mkdir(exist_ok=True)
    ch = chrome()
    for key in (sys.argv[1:] or list(V)):
        doc, pdf, avg = build(key)
        hp = out / f"{key}.html"; hp.write_text(doc, encoding="utf-8")
        cp = out / f"{key}.check.html"; cp.write_text(doc.replace("</body>", CHECK_JS + "</body>"), encoding="utf-8")
        common = ["--headless=new", "--disable-gpu", "--no-first-run", "--virtual-time-budget=8000"]
        r = subprocess.run([ch, *common, "--dump-dom", cp.as_uri()], capture_output=True, text=True, encoding="utf-8", errors="replace")
        m = re.search(r"REPORT (\[.*?\])</pre>", r.stdout)
        problems = m.group(1) if m else "no report (page did not run)"
        subprocess.run([ch, *common, "--no-pdf-header-footer", f"--print-to-pdf={out / pdf}", hp.as_uri()], capture_output=True)
        print(key, "avg(us, mo, off, saved, pct)=", avg, "problems:", problems, "->", pdf)

if __name__ == "__main__":
    main()
