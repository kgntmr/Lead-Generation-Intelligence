from __future__ import annotations
import csv, hashlib, io, re, zipfile, json
from pathlib import Path
from contextlib import contextmanager
from sqlalchemy import select, update, insert, func
from .store import Store, entities, claims, snapshots, runs, key, now, digest
from .bulk import Batch, lock_import

@contextmanager
def csv_input(path):
    path=Path(path)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names=[n for n in z.namelist() if n.lower().endswith('.csv') and not n.endswith('/')]
            if len(names)!=1: raise ValueError('ZIP must contain exactly one CSV')
            with z.open(names[0]) as raw, io.TextIOWrapper(raw,encoding='utf-8-sig',newline='') as f: yield csv.DictReader(f)
    else:
        with path.open(encoding='utf-8-sig',newline='') as f: yield csv.DictReader(f)

def sha_file(path):
    with open(path,'rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def sector(code):
    match=re.match(r'^\s*(\d{2})(?:\D|$|\d)',code or '')
    if not match:return None
    n=int(match.group(1));return 'manufacturing' if 10<=n<=33 else 'wholesale' if n==46 else None

def registered_street(row):
    from .site_identity import street_signature
    return street_signature([row.get('company_address_'+str(i)) for i in range(1,5)])


def unique_registered_streets(path):
    """Count matching registered-office signatures across the entire active
    register, not just target-sector entities. Only unique premises qualify.
    """
    from collections import Counter
    counts=Counter()
    with csv_input(path) as reader:
        if not {'company_address_1','company_address_2'}<=set(reader.fieldnames or []):return counts
        for row in reader:
            if row['company_status'].strip().casefold()=='normal' and (sig:=registered_street(row)):
                counts[sig]+=1
    return counts


def import_cro(store,path,*,identity_evidence=False):
    sha=sha_file(path); started=now(); stats={'rows':0,'normal':0,'modern_sector_candidates':0,'activity_unknown_candidates':0,'missing_modern_code':0,'candidate_rows':0,'invalid_registration':0}
    with store.engine.begin() as c:
        lock_import(c)
        store.source(c,'S01','Companies Registration Office','https://opendata.cro.ie/dataset/companies',True,'CRO-company-register')
        snap=store.snapshot(c,'S01',sha)
        existing=c.execute(select(runs.c.result_json).where(runs.c.snapshot_id==snap)).scalar_one_or_none()
        previous=json.loads(existing) if existing else None
        if previous is not None and (not identity_evidence or previous.get('site_identity_v2')):
            return {**previous,'replayed':True}
        # Backfill the same immutable snapshot once: do not rewrite or duplicate
        # registry observations, and do not retain raw address lines.
        address_count=street_count=0
        streets=unique_registered_streets(path) if identity_evidence else {}
        if identity_evidence:
            from .site_identity import eircode_digest
        batch=Batch(c,snap)
        distinct=set()
        with csv_input(path) as reader:
            if not {'company_num','company_name','company_status','nace_v2_code'}<=set(reader.fieldnames or []):raise ValueError('Unexpected CRO schema')
            for i,r in enumerate(reader,2):
                stats['rows']+=1; state=r['company_status'].strip();normal=state.casefold()=='normal';stats['normal']+=normal
                code=r['nace_v2_code'].strip();category=sector(code);stats['missing_modern_code']+=not bool(code)
                # Stage target-sector NACE candidates, plus active companies with no
                # NACE code at all (the register leaves almost every pre-2015
                # company uncoded). Those are 'activity unknown': never mapped from
                # the name, and selectable only once reviewed sector evidence
                # exists (demand.candidate / scan_query). A code outside the
                # target sectors is still excluded.
                if not normal or (code and not category):continue
                stats['modern_sector_candidates' if category else 'activity_unknown_candidates']+=1
                number=r['company_num'].strip();name=r['company_name'].strip()
                if not number.isdigit() or not name:stats['invalid_registration']+=1;continue
                entity=batch.entity('legal_entity','CRO:'+number,name)
                if identity_evidence and (postal:=eircode_digest(r.get('eircode'))):
                    if batch.claim(entity,'registry_site_identity',{'registered_eircode':postal,'registration':number},f'CSV row {i} eircode'):
                        address_count+=1
                if identity_evidence and not eircode_digest(r.get('eircode')):
                    street=registered_street(r)
                    if street and streets.get(street)==1:
                        if batch.claim(entity,'registry_street_identity',
                            {'digest':street[0],'tokens':street[1],'registration':number},
                            f'CSV row {i} unique registered office'):
                            street_count+=1
                if previous is not None:continue
                if batch.claim(entity,'registry_observation',{'registration':number,'legal_name':name,'status':state,'nace_rev2':code,'sector_candidate':category,'operating_country':None},f'CSV row {i}'):
                    stats['candidate_rows']+=1
                    distinct.add(entity)
        batch.flush()
        if identity_evidence:
            stats['site_identity_v1']=True
            stats['site_identity_addresses']=address_count
            stats['site_identity_v2']=True
            stats['site_identity_unique_streets']=street_count
        if previous is not None:
            result={**previous,'site_identity_v1':True,
                    'site_identity_addresses':previous.get('site_identity_addresses',address_count),
                    'site_identity_v2':True,'site_identity_unique_streets':street_count}
            c.execute(update(runs).where(runs.c.snapshot_id==snap).values(result_json=json.dumps(result)))
            return {**result,'replayed':True,'identity_backfilled':True}
        stats['unique_candidates']=len(distinct)
        c.execute(update(snapshots).where(snapshots.c.id==snap).values(record_count=stats['rows']))
        c.execute(insert(runs),dict(id=key('run',snap),source_id='S01',snapshot_id=snap,started_at=started,finished_at=now(),result_json=json.dumps(stats)))
    return stats

def import_filings(store,path):
    sha=sha_file(path);started=now();stats={'rows':0,'linked':0,'not_in_candidate_store':0}
    with store.engine.begin() as c:
        lock_import(c)
        store.source(c,'S02','Companies Registration Office','https://opendata.cro.ie/dataset/financial-statements',True,'CRO-filing-index')
        snap=store.snapshot(c,'S02',sha)
        existing=c.execute(select(runs.c.result_json).where(runs.c.snapshot_id==snap)).scalar_one_or_none()
        if existing:return {**json.loads(existing),'replayed':True}
        batch=Batch(c,snap)
        distinct=set()
        lookup={r.native_id.removeprefix('CRO:'):r.id for r in c.execute(select(entities.c.native_id,entities.c.id).where(entities.c.kind=='legal_entity',entities.c.native_id.startswith('CRO:')))}
        with csv_input(path) as reader:
            if not {'company_num','submission_num','submissions_accounts_to_date','file_name'}<=set(reader.fieldnames or []):raise ValueError('Unexpected filings schema')
            for i,r in enumerate(reader,2):
                stats['rows']+=1;company=lookup.get(r['company_num'].strip())
                if not company or company in batch.blocked:stats['not_in_candidate_store']+=1;continue
                ref=r['submission_num'].strip() or r['file_name'].strip()
                if not ref:continue
                filing=batch.entity('filing',r['company_num']+':'+ref,ref)
                if batch.claim(company,'has_filing',{'period_end':r['submissions_accounts_to_date'],'file_name':r['file_name'],'submission_num':r['submission_num'],'metadata_only':True},f'CSV row {i}',object_id=filing):
                    stats['linked']+=1
                    distinct.add(filing)
        batch.flush()
        stats['unique_filings']=len(distinct)
        c.execute(update(snapshots).where(snapshots.c.id==snap).values(record_count=stats['rows']))
        c.execute(insert(runs),dict(id=key('run',snap),source_id='S02',snapshot_id=snap,started_at=started,finished_at=now(),result_json=json.dumps(stats)))
    return stats
