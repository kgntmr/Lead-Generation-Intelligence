"""Private operator-only full-snapshot import. Dry-run by default.

Never upload an archive to the public API or copy it into the repository.
Only a limited observed projection is produced; predictions remain in KLI.
"""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit
import zipfile

from sqlalchemy import select, update, text
from .store import Store, digest, key, now, legal_name
from .sales_store import accounts, contacts, imports, blocks

CHANNELS={'listed_mobile':'mobile','reported_work_email':'email','direct_office_phone':'office'}
ACTIVE={'pending','observed','accepted'}
ID=re.compile(r'research_(?:person|company):[0-9a-f]{32}')
BAD=re.compile(r'\b(?:restricted|private only|emergency.only|wrong employer|ambiguous|shared|personal(?: number| email)|former employee)\b',re.I)
MAX_ARCHIVE=128*1024*1024

def require(condition,reason):
    if not condition:raise ValueError(reason)

def public_url(v):
    if not isinstance(v,str) or len(v)>1800:return False
    try:
        p=urlsplit(v)
        return p.scheme=='https' and '.' in (p.hostname or '') and not p.username and not p.password
    except ValueError:return False

def value_text(v,limit):
    return v.strip() if isinstance(v,str) and 0<len(v.strip())<=limit and not any(ord(ch)<32 for ch in v) else None

def observed(v, locator, today):
    if not isinstance(v,dict) or v.get('basis') not in ('observed','corroborated') or not public_url(locator):return False
    try:return date.fromisoformat(v['checked'])<=today<=date.fromisoformat(v['review_due']) and bool(v['as_of'])
    except (ValueError,TypeError,KeyError):return False

def channel_value(kind, v):
    if isinstance(v,dict):
        if any(v.get(k) for k in ('restricted','shared','suppressed','wrong_employer','historical','ambiguous','predicted')):return None
        v=v.get('address') or v.get('number')
    v=value_text(v,320)
    if not v:return None
    if kind=='email':
        if not re.fullmatch(r'[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',v):return None
        if v.split('@')[0].casefold() in {'info','sales','contact','office','admin','support','hello','accounts','finance','enquiries','orders','reception','hr'}:return None
        return v.casefold()
    number=re.sub(r'[\s().-]','',v)
    if not re.fullmatch(r'\+[1-9][0-9]{7,14}',number):return None
    import phonenumbers
    try:
        parsed=phonenumbers.parse(number,None)
        if not phonenumbers.is_valid_number(parsed):return None
        typ=phonenumbers.number_type(parsed)
        if kind=='mobile' and typ!=phonenumbers.PhoneNumberType.MOBILE:return None
        if kind=='office' and typ not in (phonenumbers.PhoneNumberType.FIXED_LINE,phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE):return None
        return phonenumbers.format_number(parsed,phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:return None

def proof(v,url):
    return {'source':url,'checked':v['checked'],'period':str(v['as_of'])[:500],
            'basis':v['basis'],'caveat':str(v.get('caveat',''))[:1000]}

def portable(path, *, on=None):
    today=on or date.today()
    require(Path(path).stat().st_size<=MAX_ARCHIVE,'Archive too large')
    raw_archive=Path(path).read_bytes()
    fingerprint=hashlib.sha256(raw_archive).hexdigest()
    import io
    with zipfile.ZipFile(io.BytesIO(raw_archive)) as z:
        names=z.namelist()
        require(len(names)==len(set(names)) and set(names)<= {'market.sqlite','SHA256','runs.json'} and {'market.sqlite','SHA256'}<=set(names),'Unexpected portable archive format')
        require(sum(x.file_size for x in z.infolist())<=MAX_ARCHIVE,'Archive too large')
        data=z.read('market.sqlite')
        require(hashlib.sha256(data).hexdigest()==z.read('SHA256').decode().strip(),'Archive checksum mismatch')
    c=sqlite3.connect(':memory:')
    try:
        c.deserialize(data)
        c.execute('PRAGMA trusted_schema=OFF')
        c.execute('PRAGMA query_only=ON')
        require(c.execute('PRAGMA application_id').fetchone()==(0x4B4C4931,), 'Not a KLI market archive')
        require(c.execute('PRAGMA integrity_check').fetchall()==[('ok',)] and not c.execute('PRAGMA foreign_key_check').fetchall(),'Database integrity failed')
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        require({'entities','claims','suppressions','market_segments'}<=tables,'Required projection or suppression feed missing')
        require(c.execute('SELECT count(*) FROM entities').fetchone()[0]<=50000 and c.execute('SELECT count(*) FROM claims').fetchone()[0]<=500000,'Snapshot exceeds import limits')
        suppressed={r[0] for r in c.execute('SELECT entity_id FROM suppressions')}
        company={};people={}
        for ident,kind,label in c.execute('SELECT id,kind,label FROM entities'):
            if kind not in ('research_company','research_person'):continue
            require(ID.fullmatch(ident) and value_text(label,240),'Unrecognised research identity')
            (company if kind=='research_company' else people)[ident]=label
        names=Counter(legal_name(x) for x in company.values())
        seg={}
        for ident,raw in c.execute('SELECT company,data FROM market_segments ORDER BY revision'):
            seg[ident]=json.loads(raw)
        roles=defaultdict(list);found=defaultdict(list);facts=defaultdict(list);company_channels=set()
        for ident,sub,obj,pred,raw,url,status in c.execute('SELECT id,subject_id,object_id,predicate,value_json,locator,status FROM claims ORDER BY id'):
            if status not in ACTIVE or sub in suppressed or obj in suppressed:continue
            if pred not in set(CHANNELS)|{'candidate_role','office_phone','general_inbox','department_phone','activity','location','employee_count','revenue','website','technology_intelligence'}:continue
            v=json.loads(raw)
            if not isinstance(v,dict):continue
            r=v.get('reported')
            if pred in ('office_phone','general_inbox','department_phone') and sub in company:
                if isinstance(r,str):company_channels.add(re.sub(r'[\s().-]','',r).casefold())
                continue
            if not observed(v,url,today):continue
            if sub in people and obj in company and pred=='candidate_role':
                title=value_text(r,240)
                if title and not BAD.search(str(v.get('caveat',''))):roles[(sub,obj)].append((title,v,url,ident))
            elif sub in people and obj in company and pred in CHANNELS:
                kind=CHANNELS[pred];val=channel_value(kind,r)
                if val and not BAD.search(str(v.get('caveat',''))):found[(sub,obj)].append((kind,val,v,url,ident))
            elif sub in company and obj is None and len(facts[sub])<80:
                if isinstance(r,(str,dict,list,int,float)) and len(json.dumps(r))<=2500:
                    facts[sub].append({'field':pred,'value':r,'evidence':proof(v,url)})
        account_rows={}
        for ident,label in company.items():
            if ident in suppressed or names[legal_name(label)]!=1:continue
            s=seg.get(ident,{})
            classification={k:s[k] for k in ('industries','subindustry','employees','revenue_eur','checked','sources') if k in s}
            # Always provisional until a human confirms geography, size/revenue,
            # business purpose and scope. No inferred financial values.
            profile={'classification':classification,'facts':facts[ident]}
            account_rows[ident]={'id':ident,'label':label,'profile_json':json.dumps(profile,ensure_ascii=False,sort_keys=True),'fingerprint':digest([label,profile])}
        values=defaultdict(set)
        for (person,account),items in found.items():
            for kind,val,*_ in items:values[(kind,val)].add((person,account))
        projected={}
        for (person,account),items in found.items():
            if account not in account_rows:continue
            candidates=roles[(person,account)]
            # Conflicting titles require identity resolution outside this import.
            if not candidates or len({r[0].casefold() for r in candidates})!=1:continue
            title,rv,ru,rid=max(candidates,key=lambda r:(r[1]['checked'],r[3]))
            for kind,val,v,url,cid in sorted(items,key=lambda r:(r[2]['checked'],r[4])):
                if val in company_channels or len(values[(kind,val)])!=1:continue
                ident=key('sale_contact',[person,account,kind,val])
                evidence={'contact':proof(v,url),'role':proof(rv,ru),'contact_claim_id':cid,'role_claim_id':rid}
                expiry=min(v['review_due'],rv['review_due'],(date.fromisoformat(v['checked'])+timedelta(days=30)).isoformat())
                if expiry < today.isoformat():continue
                row={'id':ident,'person_id':person,'account_id':account,'name':people[person],'title':title,'channel':kind,'value':val,
                     'evidence_json':json.dumps(evidence,ensure_ascii=False,sort_keys=True),'expires_on':expiry}
                row['fingerprint']=digest(row);projected[ident]=row
        return fingerprint, account_rows, projected, suppressed
    finally:c.close()

def suppression_manifest(path):
    # Independent, reviewed reconciliation with all current suppression feeds.
    # A missing file or stale attestation is not a cleared contact list.
    manifest=json.loads(Path(path).read_text())
    require(set(manifest)=={'checked','complete','graph_ids'} and manifest['complete'] is True
        and manifest['checked']==date.today().isoformat() and isinstance(manifest['graph_ids'],list)
        and all(isinstance(x,str) and ID.fullmatch(x) for x in manifest['graph_ids']),'Complete current suppression reconciliation required')
    return set(manifest['graph_ids'])

def apply(store,version,fingerprint,account_rows,contact_rows,suppressed,*,reconcile_live=False,graph_snapshot=None):
    require(type(version) is int and version>=0,'Invalid Library version')
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104025)'))
        else:c.exec_driver_sql('BEGIN IMMEDIATE')
        if reconcile_live:
            require(c.dialect.name=='postgresql','Live suppression reconciliation requires PostgreSQL')
            # The narrowly granted function locks both authoritative live
            # suppression tables for this transaction and returns IDs only.
            live=set(c.execute(text('SELECT public.kw_sales_import_live_blocks()')).scalars())
            require(all(isinstance(x,str) and ID.fullmatch(x) for x in live),
                    'Unmapped live suppression identity; operator review required')
            suppressed=set(suppressed)|live
        last=c.execute(select(imports).order_by(imports.c.version.desc()).limit(1)).mappings().first()
        if last and last['version']==version and last['digest']==fingerprint:
            # Suppressions are monotonic even for an identical input digest.
            for ident in suppressed:store.put(c,blocks,{'id':ident,'kind':'graph_suppression','at':now()})
            c.execute(update(imports).where(imports.c.version==version).values(reconciled_at=now()))
            if graph_snapshot is not None:
                from .market_research_import import write
                graph_state=write(c,graph_snapshot,version,fingerprint)
                return {'state':'already_imported','graph_state':graph_state}
            return {'state':'already_imported'}
        require(not last or version>last['version'],'Stale or conflicting snapshot version')
        require(not c.execute(select(imports.c.version).where(imports.c.digest==fingerprint)).first(),'Repeated archive under different version')
        for ident in suppressed:store.put(c,blocks,{'id':ident,'kind':'graph_suppression','at':now()})
        denied=set(c.execute(select(blocks.c.id)).scalars())
        account_rows={k:r for k,r in account_rows.items() if k not in denied}
        contact_rows={k:r for k,r in contact_rows.items() if k not in denied and r['person_id'] not in denied and r['account_id'] in account_rows}
        counts={'accounts':len(account_rows),'contact_channels':len(contact_rows),'suppressed':len(suppressed)}
        c.execute(imports.insert().values(version=version,digest=fingerprint,imported_at=now(),reconciled_at=now(),counts_json=json.dumps(counts)))
        old_accounts={r['id']:r for r in c.execute(select(accounts)).mappings()}
        old_contacts={r['id']:r for r in c.execute(select(contacts)).mappings()}
        for ident,old in old_accounts.items():
            if ident not in account_rows and old['active']:
                c.execute(update(accounts).where(accounts.c.id==ident).values(active=False,approved=False,version=old['version']+1,updated_at=now()))
        for ident,row in account_rows.items():
            old=old_accounts.get(ident)
            if old:
                changed=old['fingerprint']!=row['fingerprint'] or not old['active']
                c.execute(update(accounts).where(accounts.c.id==ident).values(**{k:v for k,v in row.items() if k!='id'},source_version=version,active=True,
                    approved=old['approved'] and not changed,version=old['version']+int(changed),updated_at=now() if changed else old['updated_at']))
            else:c.execute(accounts.insert().values(**row,source_version=version,active=True,approved=False,priority=2,stage='new',version=1,updated_at=now()))
        for ident,old in old_contacts.items():
            if ident not in contact_rows and old['active']:
                c.execute(update(contacts).where(contacts.c.id==ident).values(active=False,approved=False))
        for ident,row in contact_rows.items():
            old=old_contacts.get(ident)
            if old:
                c.execute(update(contacts).where(contacts.c.id==ident).values(**{k:v for k,v in row.items() if k!='id'},source_version=version,active=True,
                    approved=old['approved'] and old['active'] and old['fingerprint']==row['fingerprint']))
            else:c.execute(contacts.insert().values(**row,source_version=version,active=True,approved=False))
        if graph_snapshot is not None:
            from .market_research_import import write
            graph_state=write(c,graph_snapshot,version,fingerprint)
            return {'state':'imported',**counts,'graph_state':graph_state}
        return {'state':'imported',**counts}

def main(argv=None):
    import os
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path);parser.add_argument('--library-version',type=int,required=True)
    parser.add_argument('--apply',action='store_true');parser.add_argument('--expected-digest')
    parser.add_argument('--suppression-manifest',type=Path)
    args=parser.parse_args(argv)
    try:
        sha,a,p,blocked=portable(args.archive)
        if not args.apply:
            print(json.dumps({'state':'dry_run','version':args.library_version,'digest':sha,'accounts':len(a),'contact_channels':len(p),'graph_suppressions':len(blocked),'sales_approved':0}))
            return
        require(os.environ.get('KW_SALES_IMPORT_APPROVED')=='1' and args.expected_digest==sha and args.suppression_manifest,'Explicit approval, exact digest and suppression manifest required')
        blocked|=suppression_manifest(args.suppression_manifest)
        require(bool(os.environ.get('KW_MIGRATION_DATABASE_URL')),'Private operator database required')
        store=Store(os.environ['KW_MIGRATION_DATABASE_URL'],create_schema=False)
        require(store.engine.dialect.name=='postgresql','Operator import requires PostgreSQL')
        print(json.dumps(apply(store,args.library_version,sha,a,p,blocked)))
    except (ValueError,sqlite3.Error,zipfile.BadZipFile,KeyError,TypeError,OSError) as exc:
        # Never echo contact data or input paths from parse failures.
        raise SystemExit('Sales import refused; review archive, schema, version and approval') from None

if __name__=='__main__':main()
