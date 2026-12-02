"""Resolve company-only benchmark inputs against the complete CRO snapshot.

No contact answers or vendor-supplied domains enter accepted graph evidence.
Only unique active exact normalized names are seeded; unknown activity remains
provisional and known out-of-scope modern activity is not a qualified account.
"""
import json,re,hashlib
from pathlib import Path
from collections import defaultdict,Counter
from sqlalchemy import select
from .store import Store,legal_name,key,sources
from .ingestion import csv_input,sector,sha_file
from .bulk import lock_import

def company_inputs(obj):
    if set(obj)!={'reference_sha256','items'} or not re.fullmatch(r'[a-f0-9]{64}',obj['reference_sha256']):raise ValueError('Company-only manifest required')
    rows=obj['items']
    if not isinstance(rows,list) or not 1<=len(rows)<=100:raise ValueError('Company input budget')
    ids=set()
    for r in rows:
        if set(r)!={'id','company_name','company_domain'} or not isinstance(r['id'],str) or not re.fullmatch(r'[a-f0-9]{24}',r['id']) or r['id'] in ids:raise ValueError('Invalid company-only input')
        if not isinstance(r['company_name'],str) or not 1<=len(r['company_name'])<=300 or not legal_name(r['company_name']):raise ValueError('Invalid company name')
        if not isinstance(r['company_domain'],str) or len(r['company_domain'])>500:raise ValueError('Invalid domain hint')
        ids.add(r['id'])
    return rows

def resolve_rows(inputs,company_path):
    wanted={legal_name(r['company_name']) for r in inputs};matches=defaultdict(dict);scanned=0
    with csv_input(company_path) as reader:
        if not {'company_num','company_name','company_status','nace_v2_code'}<=set(reader.fieldnames or []):raise ValueError('Unexpected CRO schema')
        for index,row in enumerate(reader,2):
            scanned+=1;name=row['company_name'].strip();namekey=legal_name(name)
            if namekey not in wanted:continue
            num=row['company_num'].strip()
            if not num.isdigit():continue
            status=row['company_status'].strip();code=row['nace_v2_code'].strip()
            sig=(name,status,code)
            group=matches[namekey].setdefault(num,{})
            group.setdefault(sig,index)
    out=[]
    for inp in inputs:
        group=matches[legal_name(inp['company_name'])]
        active={num:records for num,records in group.items() if any(sig[1].casefold()=='normal' for sig in records)}
        selected=None
        if not group:reason='no_exact_registry_name'
        elif not active:reason='no_active_exact_match'
        elif len(active)!=1 or len(next(iter(active.values())))!=1:reason='ambiguous_registry_identity'
        else:
            num,records=next(iter(active.items()));(name,status,code),index=next(iter(records.items()))
            category=sector(code)
            reason='target_sector_candidate' if category else 'activity_unknown' if not code else 'outside_or_unmapped_modern_sector'
            selected={'registration':num,'legal_name':name,'status':status,'nace_rev2':code,'sector_candidate':category,'operating_country':None,'locator':f'CSV row {index}'}
        out.append({'id':inp['id'],'resolution_status':reason,'exact_registry_ids':len(group),'active_registry_ids':len(active),'registry':selected})
    return out,scanned

def resolve(store,input_path,company_path,*,expected_sha256):
    path=Path(input_path);data=path.read_bytes();inputs=company_inputs(json.loads(data))
    digest=sha_file(company_path)
    if digest!=expected_sha256:raise ValueError('CRO snapshot hash mismatch')
    rows,scanned=resolve_rows(inputs,company_path)
    accounts={}
    with store.engine.begin() as c:
        lock_import(c)
        sid='S01'
        store.source(c,sid,'Companies Registration Office','https://opendata.cro.ie/dataset/companies',True,'CRO-company-register')
        source=c.execute(select(sources).where(sources.c.id==sid)).mappings().one()
        if not source['approved_local'] or source['url']!='https://opendata.cro.ie/dataset/companies' or source['origin_family']!='CRO-company-register':raise PermissionError('CRO source binding mismatch')
        snap=store.snapshot(c,sid,digest,scanned)
        for row in rows:
            registry=row['registry']
            if not registry or row['resolution_status'] not in {'target_sector_candidate','activity_unknown'}:continue
            native='CRO:'+registry['registration'];ident=key('legal_entity',native)
            if store.blocked(c,ident):row['resolution_status']='suppressed';continue
            account=store.entity(c,'legal_entity',native,registry['legal_name'])
            value={k:v for k,v in registry.items() if k!='locator'}
            store.claim(c,account,'registry_observation',value,snap,registry['locator'],status='observed')
            accounts[row['id']]=account
    return {'input_sha256':hashlib.sha256(data).hexdigest(),'cro_sha256':digest,'account_ids':accounts,'scanned_registry_rows':scanned,'resolution_counts':dict(Counter(r['resolution_status'] for r in rows))}

def main():
    import argparse,os
    p=argparse.ArgumentParser(description='Resolve private company-only inputs from a pinned CRO snapshot')
    p.add_argument('--inputs',required=True,type=Path);p.add_argument('--companies',required=True,type=Path)
    p.add_argument('--expected-sha256',required=True);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--confirm-private',action='store_true');a=p.parse_args()
    if not a.confirm_private:raise PermissionError('Explicit private benchmark execution required')
    if a.output.exists():raise FileExistsError('Refuse to replace frozen resolution')
    obj=resolve(Store(create_schema=False),a.inputs,a.companies,expected_sha256=a.expected_sha256)
    fd=os.open(a.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(obj,f,sort_keys=True,indent=2)
    print(json.dumps({k:v for k,v in obj.items() if k!='account_ids'},sort_keys=True))
if __name__=='__main__':main()
