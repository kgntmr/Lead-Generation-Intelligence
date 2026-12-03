"""Optional exact published-work-email discovery with separate disclosure approval.

Never search an inferred address, a personal mailbox, or an unreviewed role.
Search results are URL proposals, not observations or source authorization.
The company-only and reverse stages share the provider's durable budget.
"""
import json,os
from dataclasses import dataclass
from datetime import datetime,timedelta
from sqlalchemy import Table,Column,String,Text,DateTime,ForeignKey,select,update,func,text
from .store import m,claims,key
from .production_store import utcnow,aware,insert_once
from .publisher_discovery import Approval,KEY_NAMES,search_runs,search_quotas,candidates,request_accounts,locator_rows,live_search
from .email_intelligence import domains,company_roles,observed,reverse_conflict
from .professional import reviewed_people
from .demand import requests,LeadRequest

reverse_bindings=Table('publisher_reverse_bindings',m,
    Column('search_id',ForeignKey('publisher_search_runs.id'),primary_key=True),
    Column('claim_id',ForeignKey('claims.id'),nullable=False),
    Column('permission_ref',Text,nullable=False),
    Column('expires_at',DateTime(timezone=True),nullable=False))

@dataclass(frozen=True)
class ReverseApproval:
    search:Approval
    permission_ref:str
    max_per_wake:int=5
    def validate(self):
        self.search.validate()
        if not isinstance(self.permission_ref,str) or not self.permission_ref.strip():raise PermissionError('Separate professional-data disclosure review required')
        if type(self.max_per_wake) is not int or not 1<=self.max_per_wake<=10:raise ValueError('Reverse lookup budget must be 1–10')
        return self
    @classmethod
    def from_env(cls):
        raw=os.environ.get('KW_REVERSE_EMAIL_SEARCH_APPROVAL')
        if not raw:return None
        obj=json.loads(raw)
        if set(obj)!={'search','permission_ref','max_per_wake'}:raise ValueError('Reverse disclosure approval contract')
        a=cls(Approval(**obj['search']),obj['permission_ref'],obj['max_per_wake']).validate()
        if not os.environ.get(KEY_NAMES[a.search.provider]):raise PermissionError('Reverse search provider credential unavailable')
        return a

def eligible_records(store,c,company_id):
    """Use only the existing current, accepted, published association graph."""
    known=domains(store,c,company_id);roles,conflicts=company_roles(store,c,company_id)
    obs=observed(store,c,company_id,roles,conflicts,known)
    out={}
    for pid,rows in obs.items():
        addresses={r['email'] for r in rows}
        if len(addresses)!=1:continue
        address=next(iter(addresses))
        if reverse_conflict(store,c,address,pid,company_id,equivalent_ids=roles[pid]['equivalent_person_ids']):continue
        for r in rows:
            if r['origin']=='published':out[r['claim_id']]=r
    return out

def binding_current(store,c,search_id,company_id):
    r=c.execute(select(reverse_bindings).where(reverse_bindings.c.search_id==search_id)).mappings().first()
    if not r:return True
    if aware(r['expires_at'])<=utcnow():return False
    return r['claim_id'] in eligible_records(store,c,company_id)

def discover(store,request_id,approval,*,searcher=None):
    approval.validate();a=approval.search
    with store.engine.connect() as c:
        accounts=request_accounts(store,c,request_id)
        body=LeadRequest.model_validate_json(c.execute(select(requests.c.request_json).where(requests.c.id==request_id)).scalar_one())
        targets=[];seen=set()
        for company in accounts:
            cid=company['id']
            if store.blocked(c,cid):continue
            selected={r['person_id'] for r in reviewed_people(store,c,cid,body.title_ids,body.match_mode,body.custom_titles,approved=True,limit=body.contacts_per_company,only_person_id=body.person_id,department=body.department,seniority=body.seniority)}
            for rid,r in sorted(eligible_records(store,c,cid).items()):
                if r['person_id'] not in selected or (cid,r['email']) in seen:continue
                existing=key('publisher_reverse_search',[request_id,cid,r['person_id'],r['email'],a.provider])
                if c.execute(select(search_runs.c.id).where(search_runs.c.id==existing)).first():continue
                seen.add((cid,r['email']));targets.append((cid,rid,existing))
                if len(targets)>=approval.max_per_wake:break
            if len(targets)>=approval.max_per_wake:break
    completed=failed=reserved=0
    for cid,claim_id,ident in targets:
        if failed>=3:break
        with store.engine.begin() as c:
            if c.dialect.name=='postgresql':
                c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
                c.execute(text('SELECT pg_advisory_xact_lock(726104027)'))
            request_accounts(store,c,request_id,True);approval.validate()
            record=eligible_records(store,c,cid).get(claim_id)
            if not record:continue
            if c.execute(select(search_runs.c.id).where(search_runs.c.id==ident)).first():continue
            total=c.execute(select(func.count()).select_from(search_runs).where(search_runs.c.request_id==request_id)).scalar_one()
            if total>=a.request_limit:break
            day=utcnow().date().isoformat()
            quota=key('publisher_quota',[a.provider,day]);month=key('publisher_quota_month',[a.provider,day[:7]])
            insert_once(c,search_quotas,{'id':quota,'used':0});insert_once(c,search_quotas,{'id':month,'used':0})
            if c.execute(select(search_quotas.c.used).where(search_quotas.c.id==month)).scalar_one()>=a.monthly_limit:break
            if not c.execute(update(search_quotas).where(search_quotas.c.id==quota,search_quotas.c.used<a.daily_limit).values(used=search_quotas.c.used+1)).rowcount:break
            c.execute(update(search_quotas).where(search_quotas.c.id==month).values(used=search_quotas.c.used+1))
            c.execute(search_runs.insert().values(id=ident,request_id=request_id,company_id=cid,provider=a.provider,state='reserved',result_count=0,day=day,started_at=utcnow()))
            c.execute(reverse_bindings.insert().values(search_id=ident,claim_id=claim_id,permission_ref=approval.permission_ref,expires_at=min(utcnow()+timedelta(days=60),datetime.fromisoformat(a.expires_at))))
        reserved+=1
        try:
            # No address or query string is written to the evidence ledger or logs.
            query='"'+record['email']+'"'
            urls=searcher(a,query) if searcher else live_search(a,query,purpose='reverse_email')
            rows=locator_rows(urls,record['domain'])
        except Exception as exc:
            with store.engine.begin() as c:
                c.execute(update(search_runs).where(search_runs.c.id==ident,search_runs.c.state=='reserved').values(state='failed',finished_at=utcnow(),error_code=type(exc).__name__[:80]))
            failed+=1;continue
        with store.engine.begin() as c:
            if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
            try:
                request_accounts(store,c,request_id,True);approval.validate()
                if not binding_current(store,c,ident,cid):raise PermissionError('Association no longer current')
            except PermissionError:
                c.execute(update(search_runs).where(search_runs.c.id==ident).values(state='blocked',finished_at=utcnow(),error_code='scope_changed'))
                continue
            for row in rows:
                insert_once(c,candidates,dict(id=key('publisher_candidate',[ident,row['url']]),search_id=ident,observed_at=utcnow(),**row))
            c.execute(update(search_runs).where(search_runs.c.id==ident,search_runs.c.state=='reserved').values(state='fixture_completed' if searcher else 'completed',result_count=len(rows),finished_at=utcnow()))
            completed+=1
    return {'reserved':reserved,'completed':completed,'failed':failed,'mode':'fixture' if searcher else 'live'}

def summary(c,request_id):
    rows=c.execute(select(search_runs.c.state,func.count()).join(reverse_bindings,reverse_bindings.c.search_id==search_runs.c.id).where(search_runs.c.request_id==request_id).group_by(search_runs.c.state)).all()
    return {'states':dict(rows),'reserved_queries':sum(r[1] for r in rows),'live_queries_completed':sum(r[1] for r in rows if r[0]=='completed')}
