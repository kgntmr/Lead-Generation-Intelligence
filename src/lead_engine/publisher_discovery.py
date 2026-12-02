"""Discover previously unknown publishers through a permitted search API.

Search is a locator-only stage. Results never authorize collection or assert
professional identity. No credentials, snippets, or contact values are stored.
"""
import json,os,re,time
from datetime import datetime,timezone,timedelta
from dataclasses import dataclass
from urllib.parse import urlsplit
from sqlalchemy import Table,Column,String,Text,Integer,DateTime,ForeignKey,select,update,func,text
from .store import m,entities,claims,key
from .production_store import insert_once,utcnow,aware
from .discovery_scope import clean_url,family,RELEVANT
from .professional import fresh

search_runs=Table('publisher_search_runs',m,
    Column('id',String(80),primary_key=True),
    Column('request_id',ForeignKey('lead_requests.id'),nullable=False,index=True),
    Column('company_id',ForeignKey('entities.id'),nullable=False),
    Column('provider',String(24),nullable=False),
    Column('state',String(24),nullable=False),
    Column('result_count',Integer,nullable=False),
    Column('day',String(10),nullable=False),
    Column('started_at',DateTime(timezone=True),nullable=False),
    Column('finished_at',DateTime(timezone=True)),
    Column('error_code',String(80)))
candidates=Table('publisher_candidates',m,
    Column('id',String(80),primary_key=True),
    Column('search_id',ForeignKey('publisher_search_runs.id'),nullable=False),
    Column('url',Text,nullable=False),
    Column('publisher',String(253),nullable=False),
    Column('relationship',String(24),nullable=False),
    Column('rank',Integer,nullable=False),
    Column('observed_at',DateTime(timezone=True),nullable=False))
search_quotas=Table('publisher_search_quotas',m,
    Column('id',String(80),primary_key=True),Column('used',Integer,nullable=False))
NEW_TABLES=(search_runs,candidates,search_quotas)
ENDPOINTS={'brave':'https://api.search.brave.com/res/v1/web/search',
           'parallel':'https://api.parallel.ai/v1/search'}
KEY_NAMES={'brave':'KW_BRAVE_SEARCH_API_KEY','parallel':'KW_PARALLEL_API_KEY'}
EXCLUDED={'linkedin.com','facebook.com','instagram.com','x.com','twitter.com','tiktok.com','youtube.com','reddit.com'}
PRIVATE_SUFFIXES=('localhost','.local','.internal','.test','.invalid','.onion')

@dataclass(frozen=True)
class Approval:
    provider:str
    approved_by:str
    permission_ref:str
    expires_at:str
    daily_limit:int
    request_limit:int
    free_credit_only:bool
    provider_cap_confirmed:bool
    monthly_limit:int=100
    def validate(self):
        if self.provider not in ENDPOINTS or not isinstance(self.approved_by,str) or not self.approved_by.strip() or not isinstance(self.permission_ref,str) or not self.permission_ref.strip():raise PermissionError('Missing search terms review')
        expiry=datetime.fromisoformat(self.expires_at)
        if expiry.tzinfo is None or expiry<=utcnow():raise PermissionError('Search approval expired')
        if type(self.daily_limit) is not int or type(self.request_limit) is not int or type(self.monthly_limit) is not int or not 1<=self.request_limit<=self.daily_limit<=min(100,self.monthly_limit) or not self.monthly_limit<=1000:raise ValueError('Search query budget invalid')
        if self.free_credit_only is not True or self.provider_cap_confirmed is not True:raise PermissionError('Free-credit limit must be established at provider')
        return self
    @classmethod
    def from_env(cls):
        raw=os.environ.get('KW_PUBLISHER_SEARCH_APPROVAL')
        if not raw:return None
        a=cls(**json.loads(raw));a.validate()
        if not os.environ.get(KEY_NAMES[a.provider]):raise PermissionError('Approved search credential unavailable')
        return a

def make_query(label):
    # Company label from the graph only; no named-professional input or labels.
    label=' '.join(re.findall(r"[\w&.'-]+",label,flags=re.UNICODE))[:125]
    if not label.strip():raise ValueError('Missing company name')
    return label+' Ireland leadership management appointments'

def locator_rows(urls,domain=None):
    """Deduplicate and rank URLs; neither follow them nor keep result snippets."""
    rows=[];seen=set()
    for rank,value in enumerate(urls[:50],1):
        try:
            if not isinstance(value,str):continue
            u=urlsplit(value)
            # Do not silently drop query parameters: they can identify a
            # different document. Only stable HTTPS locators are supported.
            url=clean_url(value);host=urlsplit(url).hostname
            if any(host==d or host.endswith('.'+d) for d in EXCLUDED) or host.endswith(PRIVATE_SUFFIXES):continue
            import ipaddress
            try:ipaddress.ip_address(host)
            except ValueError:pass
            else:continue
            if url in seen:continue
            seen.add(url)
            same=bool(domain and host in {domain,'www.'+domain})
            if not same and urlsplit(url).path!='/' and not RELEVANT.search(urlsplit(url).path):continue
            rows.append({'url':url,'publisher':family(url),'relationship':'first_party_candidate' if same else 'third_party_candidate','rank':rank})
        except (ValueError,TypeError,AttributeError,PermissionError):continue
    return rows[:20]

def live_search(approval,query,*,client=None,purpose='company'):
    """Fixed provider endpoint. Bounded response; no redirects or retries."""
    import httpx
    approval.validate()
    if purpose not in {'company','reverse_email'}:raise ValueError('Unsupported search purpose')
    secret=os.environ.get(KEY_NAMES[approval.provider],'')
    if not secret:raise PermissionError('Missing search credential')
    owned=client is None
    http=client or httpx.Client(timeout=15,follow_redirects=False,trust_env=False)
    try:
        if approval.provider=='brave':
            req=http.build_request('GET',ENDPOINTS['brave'],params={'q':query,'count':20,'country':'IE','safesearch':'strict'},headers={'X-Subscription-Token':secret,'Accept':'application/json'})
        else:
            req=http.build_request('POST',ENDPOINTS['parallel'],json={'search_queries':[query],'objective':'Find permitted public publications explicitly containing the supplied known professional work email. Return source URLs, not additional contact information.' if purpose=='reverse_email' else 'Find public company leadership, management and appointment publication URLs. Return sources, not personal contact information.','advanced_settings':{'max_results':20}},headers={'x-api-key':secret,'Accept':'application/json'})
        response=http.send(req,stream=True)
        try:
            if response.status_code!=200:raise PermissionError('Search provider unavailable')
            chunks=bytearray()
            for chunk in response.iter_bytes():
                chunks.extend(chunk)
                if len(chunks)>2_000_000:raise ValueError('Search response limit')
            data=json.loads(chunks)
        finally:response.close()
        rows=data.get('web',{}).get('results',[]) if approval.provider=='brave' else data.get('results',[])
        if not isinstance(rows,list):raise ValueError('Search response contract')
        return [r.get('url') for r in rows[:50] if isinstance(r,dict)]
    finally:
        if owned:http.close()

def request_accounts(store,c,request_id,lock=False):
    from .contact_queue import wakes
    from .demand import requests,results
    q=select(wakes).where(wakes.c.request_id==request_id)
    if lock and c.dialect.name=='postgresql':q=q.with_for_update()
    wake=c.execute(q).mappings().first()
    if not wake or wake['state']=='cancelled':raise PermissionError('Request unavailable')
    if c.execute(select(requests.c.state).where(requests.c.id==request_id)).scalar_one()!='completed':raise PermissionError('Company selection incomplete')
    return list(c.execute(select(entities).join(results,results.c.entity_id==entities.c.id).where(results.c.request_id==request_id,entities.c.kind=='legal_entity').order_by(entities.c.id).limit(100)).mappings())

def approved_domain(c,company):
    from .domain_context import parse
    vals=set()
    for r in c.execute(select(claims).where(claims.c.subject_id==company,claims.c.predicate=='mail_domain',claims.c.status=='accepted')).mappings():
        if fresh(r):
            v=json.loads(r['value_json'])
            try:
                parsed=parse(v)
                if parsed['temporal_status']=='current' and not parsed['region'] and not parsed['business_unit']:vals.add(parsed['domain'])
            except (TypeError,ValueError):continue
    return next(iter(vals)) if len(vals)==1 else None

def discover(store,request_id,approval,*,searcher=None):
    """One finite search per selected account; reserve before external action.

    A lost response remains an ambiguous reservation; never resend it under the
    same request. URL results are distinct from source policies and claims.
    """
    approval.validate();deadline=time.monotonic()+180
    with store.engine.connect() as c:accounts=request_accounts(store,c,request_id)
    consecutive_failures=0
    # Stop an unhealthy provider for this wake; no ambiguous retry or
    # unbudgeted fallback request. Previous failed attempts are never replayed.
    for account in accounts[:approval.request_limit]:
        if time.monotonic()>=deadline or consecutive_failures>=3:break
        cid=account['id'];ident=key('publisher_search',[request_id,cid,approval.provider])
        with store.engine.begin() as c:
            if c.dialect.name=='postgresql':
                c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
                c.execute(text('SELECT pg_advisory_xact_lock(726104027)'))
            request_accounts(store,c,request_id,True);approval.validate()
            if store.blocked(c,cid):continue
            if c.execute(select(search_runs.c.id).where(search_runs.c.id==ident)).first():continue
            total=c.execute(select(func.count()).select_from(search_runs).where(search_runs.c.request_id==request_id)).scalar_one()
            if total>=approval.request_limit:break
            day=utcnow().date().isoformat()
            quota=key('publisher_quota',[approval.provider,day])
            month=key('publisher_quota_month',[approval.provider,day[:7]])
            insert_once(c,search_quotas,{'id':quota,'used':0})
            insert_once(c,search_quotas,{'id':month,'used':0})
            if c.execute(select(search_quotas.c.used).where(search_quotas.c.id==month)).scalar_one()>=approval.monthly_limit:break
            if not c.execute(update(search_quotas).where(search_quotas.c.id==quota,search_quotas.c.used<approval.daily_limit).values(used=search_quotas.c.used+1)).rowcount:break
            c.execute(update(search_quotas).where(search_quotas.c.id==month).values(used=search_quotas.c.used+1))
            domain=approved_domain(c,cid)
            c.execute(search_runs.insert().values(id=ident,request_id=request_id,company_id=cid,provider=approval.provider,state='reserved',result_count=0,day=day,started_at=utcnow()))
        try:
            urls=(searcher or live_search)(approval,make_query(account['label']))
            rows=locator_rows(urls,domain)
            consecutive_failures=0
        except Exception as exc:
            consecutive_failures+=1
            with store.engine.begin() as c:
                c.execute(update(search_runs).where(search_runs.c.id==ident,search_runs.c.state=='reserved').values(state='failed',finished_at=utcnow(),error_code=type(exc).__name__[:80]))
            continue
        with store.engine.begin() as c:
            if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
            try:
                request_accounts(store,c,request_id,True);approval.validate()
                if store.blocked(c,cid):raise PermissionError('Suppressed company')
            except PermissionError:
                c.execute(update(search_runs).where(search_runs.c.id==ident).values(state='blocked',finished_at=utcnow(),error_code='scope_changed'))
                continue
            for row in rows:
                insert_once(c,candidates,dict(id=key('publisher_candidate',[ident,row['url']]),search_id=ident,observed_at=utcnow(),**row))
            c.execute(update(search_runs).where(search_runs.c.id==ident,search_runs.c.state=='reserved').values(state='fixture_completed' if searcher else 'completed',result_count=len(rows),finished_at=utcnow()))
    with store.engine.connect() as c:return summary(c,request_id)

def summary(c,request_id):
    rows=c.execute(select(search_runs.c.state,func.count(),func.sum(search_runs.c.result_count)).where(search_runs.c.request_id==request_id).group_by(search_runs.c.state)).all()
    return {'states':{r[0]:r[1] for r in rows},'publisher_candidates':sum(r[2] or 0 for r in rows),'live_queries_completed':sum(r[1] for r in rows if r[0]=='completed'),'search_queries_reserved':sum(r[1] for r in rows),'provider_failures':sum(r[1] for r in rows if r[0]=='failed')}

def proposals(store,c,request_id):
    q=select(candidates,search_runs.c.company_id,search_runs.c.provider,search_runs.c.state.label('search_state')).join(search_runs,search_runs.c.id==candidates.c.search_id).where(search_runs.c.request_id==request_id).order_by(search_runs.c.company_id,candidates.c.rank).limit(1000)
    from .production_store import source_policies
    from .contact_queue import bindings
    from .reverse_publisher_discovery import binding_current
    out=[]
    for r in c.execute(q).mappings():
        if store.blocked(c,r['company_id']) or aware(r['observed_at'])+timedelta(days=60)<=utcnow() or not binding_current(store,c,r['search_id'],r['company_id']):continue
        active=c.execute(select(source_policies.c.id).join(bindings,bindings.c.policy_id==source_policies.c.id).where(bindings.c.company_id==r['company_id'],source_policies.c.url==r['url'],source_policies.c.enabled.is_(True),source_policies.c.expires_at>utcnow())).first()
        row=dict(r);row['observed_at']=aware(row['observed_at']).isoformat();row['approval_state']='approved' if active else 'review_required';out.append(row)
    return out

def activate(store,candidate_id,manifest):
    """Administrative operation: explicit reviewed source permission only."""
    from .contact_queue import register
    from .reverse_publisher_discovery import binding_current
    with store.engine.connect() as c:
        r=c.execute(select(candidates,search_runs.c.company_id,search_runs.c.state.label('search_state')).join(search_runs,search_runs.c.id==candidates.c.search_id).where(candidates.c.id==candidate_id)).mappings().one()
        if r['search_state']!='completed' or aware(r['observed_at'])+timedelta(days=60)<=utcnow():raise PermissionError('Fresh live search receipt required')
        if not binding_current(store,c,r['search_id'],r['company_id']) or store.blocked(c,r['company_id']) or manifest['company_id']!=r['company_id'] or clean_url(manifest['url'])!=r['url']:raise PermissionError('Candidate binding mismatch')
    return register(store,manifest)

def main():
    import argparse
    from pathlib import Path
    from .store import Store
    p=argparse.ArgumentParser(description='Review discovered publisher proposals or activate an explicitly permitted one')
    g=p.add_mutually_exclusive_group(required=True);g.add_argument('--request');g.add_argument('--activate',type=Path)
    a=p.parse_args();store=Store(create_schema=False)
    if a.request:
        with store.engine.connect() as c:print(json.dumps(proposals(store,c,a.request)))
    else:
        data=json.loads(a.activate.read_text())
        if set(data)!={'candidate_id','manifest'}:raise ValueError('Activation manifest mismatch')
        print(json.dumps({'policy_id':activate(store,data['candidate_id'],data['manifest'])}))
if __name__=='__main__':main()
