"""Private market research planning, attribution checks and comparisons."""
import json, re, sys
from collections import defaultdict
from datetime import date
from urllib.parse import urlsplit
from discover import plan
from direct import holdout, token, propose
from sources import host

def queries(company,domain,person):
    q=plan(company,host(domain),person)
    c='"'+company+'"'
    p='"'+person.replace('’',"'")+'"'
    q.update(
        catalogue=f'"@{domain}" (filetype:pdf OR "catalogue" OR "trade mission" OR "exhibitors" OR "advertisement")',
        procurement=f'{c} (site:etenders.gov.ie OR site:ted.europa.eu OR site:gov.ie) ("award" OR "contract")',
        directory=f'{c} (site:bordbia.ie OR site:enterprise-ireland.com OR "member directory" OR "chamber")',
        event=f'{p} {c} ("speaker" OR "conference" OR "exhibitor" OR "panel")',
        public_profile=f'{c} {p} (site:linkedin.com OR site:facebook.com OR site:instagram.com)',
        accounts=f'{c} Ireland ("accounts" OR "financial statements" OR "turnover" OR "operating profit")',
        ownership=f'{c} Ireland ("acquisition" OR "parent company" OR "subsidiary" OR "annual report")',
        career=f'{p} {c} ("previously" OR "joined" OR "appointed" OR "formerly")',
        partner=f'{c} ("supplier" OR "partner" OR "implementation" OR "distributor" OR "auditor") Ireland',
        systems=f'{c} ("ERP" OR "Power BI" OR "Business Central" OR "SAP" OR "Sage") ("case study" OR "hiring" OR "implemented")',
        demand=f'{c} ("month end" OR "reconciliation" OR "reporting" OR "ERP migration") ("vacancy" OR "tender" OR "project")')
    return q

def evaluate(domain,examples,era='current'):
    """Historical format checks stay isolated and never emit addresses."""
    if era not in ('current','historical'):raise ValueError('era')
    domain=host(domain)
    pool=[]
    for x in examples:
        if x.get('era')!=era or x.get('reviewed') is not True:continue
        if any(x.get(k) for k in ('stale','predicted','shared','ambiguous','suppressed','restricted','wrong_employer','placeholder')):continue
        if x['email'].lower().split('@')[-1]!=domain or x['email'].count('@')!=1:continue
        url=urlsplit(x['source'])
        if url.scheme!='https' or not url.hostname:continue
        pool.append({k:v for k,v in x.items() if k!='era'})
    sources={x['source'] for x in pool}
    doc=lambda x:x.get('document_id') or x['source']
    docs={doc(x) for x in pool}
    counts=holdout(domain,pool)
    by_source=dict(exact=0,wrong=0,abstained=0)
    for doc_id in docs:
        test=[x for x in pool if doc(x)==doc_id]
        train=[x for x in pool if doc(x)!=doc_id]
        seen=set()
        for x in test:
            key=lambda v:(token(v['first']),token(v['last']))
            if key(x) in seen:continue
            seen.add(key(x))
            t=dict(first=x['first'],last=x['last'],role_source=x['source'],reviewed=True)
            out=propose(dict(domain=domain,examples=[v for v in train if key(v)!=key(x)],targets=[t]))
            expected={v['email'].lower() for v in test if key(v)==key(x)}
            by_source['abstained' if not out else 'exact' if {out[0]['address']}==expected else 'wrong']+=1
    return dict(era=era,people=sum(counts.values()),sources=len(sources),documents=len(docs),person=counts,document=by_source)

def rotation(ids,day,limit=3):
    unique=sorted(set(ids))
    if not unique:return []
    start=(date.fromisoformat(day).toordinal()*limit)%len(unique)
    return (unique[start:]+unique[:start])[:min(limit,len(unique))]

def links(rows):
    """Group reviewed professional relationships for review. No inferred people edges."""
    groups=defaultdict(set)
    for row in rows:
        if row.get('reviewed') is not True or row.get('suppressed') or not row.get('period'):continue
        if row.get('kind') not in ('supplier','parent','erp_partner','association','director','employer','auditor','event'):continue
        url=urlsplit(row['source'])
        if url.scheme!='https' or not url.hostname:continue
        if row.get('entity_id') and row.get('company_id'):
            groups[(row['kind'],row['entity_id'])].add(row['company_id'])
    return [dict(kind=k,via=v,companies=sorted(g)) for (k,v),g in groups.items() if len(g)>1]

def changes(previous,current):
    """Compare reviewed source identifiers only. Missing observations require review."""
    a,b=set(previous),set(current)
    return dict(new=sorted(b-a),recheck=sorted(a-b),unchanged=len(a&b))

if __name__=='__main__':
    d=json.load(open(sys.argv[1]))
    print(json.dumps({k:dict(searches=queries(x['company'],x['domain'],x['person']),
        checks=[evaluate(x['domain'],x.get('examples',[]),era) for era in ('current','historical')])
        for k,x in d.items()},indent=2))
