"""Per-seat monthly fee per guide role from ThriveModal HubSpot deals.
argv: deals.tsv (date, annual amount, stage, name)  out.json  path-to-tmguide"""
import sys,re,json,statistics as st
sys.path.insert(0,sys.argv[3])
from data import V
GEN={'manager','specialist','coordinator','representative','senior','assistant','support','admin','operations','associate','clerk','level','with','from','role','roles','remote','replacement','clone','shift','evening','houston','tampa','sales','virtual','office','general','lead','team','junior','account','service','services','customer','data','experience'}
raw=[]
for l in open(sys.argv[1],encoding='utf-8'):
    d,a,s,n=l.rstrip('\n').split('\t'); raw.append((n.lower(),float(a)/12,s=='closedwon'))
words=lambda n:{w for w in re.findall(r'[a-z]+',n) if len(w)>3}-GEN
deals=[]
for n,mo,w in raw:
    per=mo
    if mo>3000:   # a multi-seat deal is an exact multiple of a same-role single seat
        for k in range(2,7):
            p=mo/k
            if any(o!=n or omo!=mo for o,omo,_ in raw) and any(omo<=3000 and abs(omo-p)/p<0.006 and words(o)&words(n) for o,omo,_ in raw):
                per=p; break
    deals.append((n,per,w))
K={
'Logistics Coordinator':(['logistics coordinator','dedicated operations coordinator'],[]),
'Dispatcher':(['dispatch','logistics scheduler'],['clerk']),
'Track & Trace Specialist':(['track','trace','tracking','t&t','tracing'],[]),
'Customer Service Representative':(['customer operations','customer service','customer success','customer support','csr'],['manager']),
'Carrier Operations Specialist':(['carrier operations','carrier rep'],[]),
'POD / Document Retrieval Specialist':(['document','pod ','data entry','dispatch clerk'],[]),
'Compliance & Driver Safety Coordinator':(['compliance','safety'],['tax','onboarding']),
'Freight Billing Specialist':(['billing specialist','billing/compliance','billing rep'],['aba']),
'AR / Collections Specialist':(['ar collector','ar rep','ar/collections','collections specialist','ar collections','accounts receivable'],[]),
'AP / Carrier Payables Specialist':(['payable','ar/ap'],[]),
'Intake & Referral Coordinator':(['intake','referral','patient access','patient experience'],[]),
'Scheduling Coordinator':(['scheduling coordinator','scheduler','scheduling'],['logistics','surgical']),
'Insurance Verification & Authorization Specialist':(['verification','authorization','eligibility','utilization'],[]),
'Home Health Biller':(['biller','medical billing','aba billing','billing specialist'],[]),
'Medical Coder':(['coder','coding','medical records'],[]),
'EVV & Visit Compliance Specialist':(['compliance','medical records','utilization review'],['tax','onboarding']),
'Caregiver Recruiting Coordinator':(['recruit','staffing coordinator'],['senior','sr.','manager','lead']),
'Credentialing & Onboarding Coordinator':(['credential','onboarding'],[]),
'Payroll Specialist':(['payroll'],[]),
'After-Hours Client Care Representative':(['after hours','afterhours','after-hours','overnight'],['dispatch']),
'Estimator':(['estimat','takeoff'],[]),
'CAD Drafter':(['drafter','cad','cabinet designer','architectural designer','design engineer'],[]),
'BIM Modeler':(['bim','revit','architectural designer','design engineer'],[]),
'Project Coordinator':(['project coordinator','project tracker','coordinator role','project assistant'],[]),
'Submittals & RFI Coordinator':(['submittal','rfi','project coordinator','document control','project tracker'],[]),
'Project Scheduler':(['scheduler','scheduling coordinator'],['after','surgical','logistics']),
'Document Controller':(['document','data management'],[]),
'Procurement & Purchasing Coordinator':(['procurement','purchasing','sourcing specialist','sourcing and'],[]),
'Construction Accounting Specialist':(['accounting specialist','staff accountant','accountant -','accounting operations'],['senior','sr']),
'Service Dispatcher':(['dispatch','logistics scheduler'],['clerk']),
'Full Cycle Recruiter':(['recruiter'],['assistant']),
'Sourcer':(['sourcer','sourcing','lead generation'],['procurement']),
'Recruiting Coordinator':(['recruiting coordinator','staffing coordinator','recruitment'],[]),
'Business Development Representative':(['business development','sdr','sales development','lead generation','appointment setter','cold caller','caller','call agent'],['manager']),
'Onboarding & Compliance Specialist':(['onboarding','compliance'],['tax']),
'Payroll & Timekeeping Specialist':(['payroll'],[]),
'ATS & CRM Data Administrator':(['data entry','data management','data validation','crm','hubspot','data quality'],[]),
'Candidate Marketing & Job Posting Specialist':(['marketing assistant','marketing specialist','marketing associate','social media','seo'],['manager']),
'Billing & Collections Specialist':(['billing','collection'],['manager','aba']),
'Recruiter Assistant':(['recruit','admin assistant','administrative assistant'],['senior','sr.']),
'Bookkeeper':(['bookkeep','book keeper'],['controller']),
'Accounts Payable Specialist':(['payable','ar/ap'],[]),
'Accounts Receivable Specialist':(['receivable','ar rep','ar/','ar collector','ar specialist','ar collections'],[]),
'Collections Specialist':(['collection'],[]),
'Staff Accountant':(['staff accountant','accountant'],['senior','sr','manager','cpa','property']),
'Tax Preparer':(['tax'],[]),
'Audit Associate':(['audit'],[]),
'Financial Analyst':(['financial analyst','fp&a','finance analyst','valuations analyst','business analyst','revenue operations analyst'],[]),
'Client Services Administrator':(['client service','admin support','administrative','back office','admin assistant'],['manager']),
'Leasing Coordinator':(['leasing','property manager','virtual property'],['accountant']),
'Application Screening Specialist':(['screening','underwrit'],['senior']),
'Lease Administrator':(['lease','property manager','virtual property'],['accountant']),
'Resident Services Representative':(['customer service','customer support','client service','receptionist','customer operations'],['manager']),
'Maintenance Coordinator':(['maintenance','work order','coordinator role','operations coordinator'],[]),
'Assistant Property Manager':(['property manager','virtual property'],['accountant']),
'Rent Collections Specialist':(['collection','receivable'],[]),
'Property Accountant':(['property accountant'],[]),
'Marketing & Listing Coordinator':(['marketing','social media'],['manager','lead','growth']),
}
fees={}
for key,v in V.items():
    print('==',key)
    for r in v['roles']:
        t=r[0]; inc,exc=K[t]
        m=lambda won: [mo for n,mo,w in deals if (w or not won) and any(k in n for k in inc) and not any(e in n for e in exc) and mo>=1500]
        w=m(True); a=m(False)
        if len(w)>=2: val,src=st.median(w),f'filled n={len(w)}'
        elif a: val,src=st.median(a),f'quoted n={len(a)} (filled {len(w)})'
        else: val,src=None,'none'
        fees[t]=[round(val) if val else None,src]
        print(f"  {t:<50} {fees[t][0] or '-':>6}  {src}")
json.dump(fees,open(sys.argv[2],'w'),indent=0)
