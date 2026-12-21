"""Private 50-company comparison against independently adjudicated facts.

This is an offline scorer, not a generator of truth or a new acquisition route.
All three files must refer to the identical opaque cohort. No contacts or
identities are required; source metadata is retained only in private inputs.
"""
import json,re,math
from pathlib import Path
from .sales_import import public_url

FIELDS={'employees','revenue_eur','erp_product','company_relationship'}

def fact_key(f):
    if not isinstance(f,dict) or set(f)!={'field','value','source','sha256'} or f['field'] not in FIELDS or not public_url(f['source']) or not re.fullmatch('[a-f0-9]{64}',f['sha256']):
        raise ValueError('Invalid fact')
    v=f['value'];k=f['field']
    if k in ('employees','revenue_eur'):
        if not isinstance(v,list) or len(v)!=2 or any(type(n) is not int or not 0<=n<=10**12 for n in v) or v[0]>v[1]:raise ValueError('Invalid bounds')
    elif k=='erp_product':
        from .studio_web import ERP_PRODUCTS
        if v not in ERP_PRODUCTS.values():raise ValueError('Invalid ERP product')
    elif not isinstance(v,list) or len(v)!=2 or v[0] not in ('parent_company','subsidiary') or not isinstance(v[1],str) or not re.fullmatch(r'C(?:0[1-9]|[1-9][0-9])',v[1]):
        raise ValueError('Invalid opaque company relationship')
    return (k,json.dumps(v,sort_keys=True),f['source'],f['sha256'])

def cases(rows):
    if not isinstance(rows,list) or len(rows)!=50:raise ValueError('Exactly 50 cohort cases required')
    result={}
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'candidate','facts'} or not isinstance(row['candidate'],str) or not re.fullmatch(r'C(?:0[1-9]|[1-9][0-9])',row['candidate']) or row['candidate'] in result or not isinstance(row['facts'],list) or len(row['facts'])>100:raise ValueError('Invalid cohort')
        result[row['candidate']]={fact_key(f) for f in row['facts']}
    return result

def compare(labels,reports):
    if set(labels)!={'adjudicator','cases'} or not isinstance(labels['adjudicator'],str) or not labels['adjudicator'].strip() or len(reports)!=2:raise ValueError('Independent adjudicator and two reports required')
    truth=cases(labels['cases']);out=[]
    for r in reports:
        if set(r)!={'model','effort','cases','elapsed_ms','estimated_cost'} or any(not isinstance(r[k],str) or not 1<=len(r[k])<=100 for k in ('model','effort')):raise ValueError('Invalid report')
        for k in ('elapsed_ms','estimated_cost'):
            if r[k] is not None and (type(r[k]) not in (int,float) or not math.isfinite(r[k]) or r[k]<0):raise ValueError('Invalid measurement')
        values=cases(r['cases'])
        if set(values)!=set(truth):raise ValueError('Cohort mismatch')
        matched=sum(len(values[k]&truth[k]) for k in truth)
        submitted=sum(len(values[k]) for k in truth)
        total=sum(len(v) for v in truth.values())
        out.append({'model':r['model'],'effort':r['effort'],'companies':50,'companies_with_evidence':sum(bool(v) for v in values.values()),
                    'matched_facts':matched,'unmatched_submitted_facts':submitted-matched,'missed_labelled_facts':total-matched,
                    'labelled_facts':total,'submitted_facts':submitted,'elapsed_ms':r['elapsed_ms'],'estimated_cost':r['estimated_cost']})
    return {'suite':'adaptive-company-50-v1','results':out,'caveat':'Exact evidence agreement with supplied independent labels; unmatched facts require review, not automatically false. No contact or mailbox accuracy measured.'}
