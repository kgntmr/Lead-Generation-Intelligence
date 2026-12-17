"""Request-scoped professional acquisition using the existing fenced research queue.

Only explicitly reviewed exact source bindings can be used. No autonomous approval.
No periodic polling; wake a finite request and retry safely after interruption.
"""
import json,os,time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from sqlalchemy import Table,Column,String,Text,Integer,ForeignKey,DateTime,select,update,func,text
from .wake import commands as worker_command_receipts
from .store import m,entities,claims,sources,snapshots,key,now
from .production_store import source_policies,jobs,insert_once,lease,finish,utcnow,aware
from .demand import requests,results,LeadRequest
from .acquisition import checked_url
from .professional import fresh
from .discovery_scope import scopes,validate_fields as validate_scope,read_scope,family,reviewed_websites
from . import title_research,publisher_discovery,email_intelligence,reverse_publisher_discovery,document_evidence,research_controls

bindings=Table('professional_source_bindings',m,
    Column('policy_id',ForeignKey('source_policies.id'),primary_key=True),
    Column('company_id',ForeignKey('entities.id'),nullable=False),
    Column('domain',String(253),nullable=False),
    Column('permission_ref',Text,nullable=False))
tasks=Table('professional_request_jobs',m,
    Column('job_id',ForeignKey('research_jobs.id'),primary_key=True),
    Column('request_id',ForeignKey('lead_requests.id'),nullable=False,index=True))
wakes=Table('professional_wakes',m,
    Column('request_id',ForeignKey('lead_requests.id'),primary_key=True),
    Column('state',String(20),nullable=False),
    Column('title_approval_digest',String(64)),
    Column('updated_at',DateTime(timezone=True),nullable=False))
host_quotas=Table('professional_host_quotas',m,
    Column('id',String(80),primary_key=True),Column('used',Integer,nullable=False))
NEW_TABLES=(bindings,tasks,wakes,host_quotas)
stage_failures=Table('research_stage_failures',m,
    Column('request_id',ForeignKey('lead_requests.id'),primary_key=True),
    Column('stage',String(32),primary_key=True),Column('error_code',String(80),nullable=False),
    Column('observed_at',DateTime(timezone=True),nullable=False))

def record_stage_failure(store,request_id,stage,exc):
    if stage not in {'worker','publisher_search','reverse_search','email_enrichment','title_research'}:raise ValueError('Unknown stage')
    code=type(exc).__name__[:80]
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        values=dict(request_id=request_id,stage=stage,error_code=code,observed_at=utcnow())
        c.execute(insert(stage_failures).values(**values).on_conflict_do_update(index_elements=['request_id','stage'],set_={'error_code':code,'observed_at':values['observed_at']}))

def clear_stage_failure(store,request_id,stage):
    with store.engine.begin() as c:
        c.execute(stage_failures.delete().where(stage_failures.c.request_id==request_id,stage_failures.c.stage==stage))

def register(store,manifest,*,defer_prerequisites=False):
    required={'company_id','source_id','url','approved_by','licence','purpose','expires_at','allowed_fields','domain','permission_ref','version'}
    if set(manifest)-{'scope'}!=required:raise ValueError('Invalid professional approval fields')
    if manifest['purpose']!='professional business contact research' or not all(isinstance(manifest[k],str) and manifest[k].strip() for k in ('approved_by','licence','permission_ref','source_id')):raise PermissionError('Missing permission evidence')
    if type(manifest['version']) is not int or manifest['version']<1 or len(manifest['source_id'])>40:raise ValueError('Invalid source version')
    exp=datetime.fromisoformat(manifest['expires_at'])
    if exp.tzinfo is None or exp<=utcnow():raise PermissionError('Expired approval')
    if not isinstance(manifest['allowed_fields'],list):raise ValueError('Fields must be a list')
    fields=set(manifest['allowed_fields'])
    if not fields or not fields<={'role','profile','email','phone','company_channel','company_profile','pattern_examples','mail_domain_discovery','company_identity_discovery'}:raise PermissionError('Unapproved fields')
    if 'pattern_examples' in fields and not {'role','email'}<=fields:raise PermissionError('Pattern examples require role and email approval')
    if 'company_identity_discovery' in fields and fields!={'company_identity_discovery'}:raise PermissionError('Corporate identity research must be isolated')
    domain=manifest['domain'].lower();u=checked_url(manifest['url'])
    origin=family(manifest['url'])
    with store.engine.begin() as c:
        company=c.execute(select(entities).where(entities.c.id==manifest['company_id'],entities.c.kind=='legal_entity')).mappings().one()
        if store.blocked(c,company['id']):raise PermissionError('Company suppressed')
        websites=reviewed_websites(c,company['id'])
        # An owner may pre-authorize an exact locator while its evidence
        # prerequisite is still pending. This is permission, not identity.
        # Both scheduler and collector revalidate actual reviewed ownership.
        tentative=websites
        if defer_prerequisites and fields!={'company_identity_discovery'} and (manifest.get('scope') is None or manifest['scope'].get('publisher_kind')=='first_party'):
            tentative=websites|{u.hostname.removeprefix('www.')}
        scope=validate_scope(manifest['url'],manifest.get('scope'),domain,tentative,fields)
        from .email_intelligence import domains as current_domains
        established=domain in current_domains(store,c,company['id'])
        if 'mail_domain_discovery' in fields and (fields!={'mail_domain_discovery'} or (domain not in websites and not defer_prerequisites) or u.hostname not in {domain,'www.'+domain}):
            raise PermissionError('Domain discovery requires a separately reviewed official website and isolated scope')
        if not defer_prerequisites and not established and fields not in ({'mail_domain_discovery'},{'company_identity_discovery'}):raise PermissionError('Reviewed official mail domain required')
        sid=manifest['source_id']
        prior=c.execute(select(sources).where(sources.c.id==sid)).mappings().first()
        if prior and (prior['url']!=manifest['url'] or prior['origin_family']!=origin or not prior['approved_local']):raise PermissionError('Source binding mismatch')
        store.source(c,sid,company['label'],manifest['url'],True,origin_family=origin)
        # Exact URL, versioned permission, no automatic approval of discovered links.
        c.execute(select(sources.c.id).where(sources.c.id==sid).with_for_update() if c.dialect.name=='postgresql' else select(sources.c.id).where(sources.c.id==sid))
        old=c.execute(select(source_policies.c.version).where(source_policies.c.source_id==sid)).scalars().all()
        if old and manifest['version']<=max(old):raise ValueError('Approval version must increase')
        ident=key('policy',[sid,manifest['version']])
        c.execute(update(source_policies).where(source_policies.c.source_id==sid).values(enabled=False))
        c.execute(source_policies.insert().values(id=ident,source_id=sid,version=manifest['version'],url=manifest['url'],adapter='professional_page',approved_by=manifest['approved_by'],licence=manifest['licence'],purpose=manifest['purpose'],allowed_fields=json.dumps(sorted(fields)),expires_at=exp,enabled=True,interval_seconds=86400,next_due=utcnow()))
        c.execute(bindings.insert().values(policy_id=ident,company_id=company['id'],domain=domain,permission_ref=manifest['permission_ref']))
        if scope is not None:c.execute(scopes.insert().values(policy_id=ident,scope_json=json.dumps(scope,sort_keys=True)))
    return ident

def request_wake(store,actor,request_id,*,watch_id=None):
    from .demand import find_request,lock
    with store.engine.begin() as c:
        lock(c,actor);r=find_request(c,actor,request_id)
        if r['state']!='completed':raise ValueError('Finish company selection first')
        if watch_id is not None:
            from .watchlists import get,subscriptions
            from datetime import timedelta
            from .production_store import aware
            watch=get(c,actor,watch_id)
            if watch['state']!='enabled' or aware(watch['expires_at'])<=utcnow():raise PermissionError('Watch not active')
            scope=json.loads(watch['scope_json'])
            body=json.loads(r['request_json'])
            if body.get('person_id')!=scope.get('person_id') or not set(body['account_ids'])<=set(scope['account_ids']) or not body['account_ids']:
                raise PermissionError('Watch scope changed')
            previous=watch['last_request']
            if previous and previous!=request_id:
                previous_wake=c.execute(select(wakes.c.state).where(wakes.c.request_id==previous)).scalar_one_or_none()
                active_job=c.execute(select(jobs.c.id).join(tasks,tasks.c.job_id==jobs.c.id).where(tasks.c.request_id==previous,jobs.c.state.in_(['queued','running'])).limit(1)).first()
                if previous_wake in {'pending','discovering'} or active_job:raise PermissionError('Previous watch check still active')
            c.execute(update(subscriptions).where(subscriptions.c.id==watch_id).values(last_request=request_id,next_due=utcnow()+timedelta(days=watch['interval_days']) if watch['interval_days'] else None))
        prior=c.execute(select(wakes).where(wakes.c.request_id==request_id)).mappings().first()
        if prior and prior['state']=='cancelled':raise ValueError('Research request cancelled')
        approval_digest = None
        if LeadRequest.model_validate_json(r['request_json']).identity_v2:
            approval_digest = title_research.approval_digest(title_research.approval())
            if not approval_digest or (prior and prior['title_approval_digest'] != approval_digest):
                raise PermissionError('Missing or mismatched title research approval')
        if not prior:
            insert_once(c,wakes,dict(request_id=request_id,state='pending',updated_at=utcnow(),
                                     title_approval_digest=approval_digest))
    return request_id

def begin_discovery(store,request_id):
    with store.engine.begin() as c:
        q=select(wakes).where(wakes.c.request_id==request_id)
        if c.dialect.name=='postgresql':q=q.with_for_update()
        wake=c.execute(q).mappings().first()
        if not wake or wake['state']=='cancelled':raise PermissionError('Wake unavailable')
        c.execute(update(wakes).where(wakes.c.request_id==request_id).values(state='discovering',updated_at=utcnow()))

def policy_stage(fields):
    f=set(json.loads(fields) if isinstance(fields,str) else fields)
    if f=={'company_identity_discovery'}:return 'identity'
    if f=={'mail_domain_discovery'}:return 'domain'
    return 'contact'

def enqueue(store,request_id):
    with store.engine.begin() as c:
        q=select(wakes).where(wakes.c.request_id==request_id)
        if c.dialect.name=='postgresql':q=q.with_for_update()
        wake=c.execute(q).mappings().first()
        if not wake or wake['state']=='cancelled':raise PermissionError('Wake unavailable')
        if wake['state'] not in {'pending','queued','discovering'}:return 0
        request=c.execute(select(requests).where(requests.c.id==request_id)).mappings().one()
        if request['state']!='completed':raise PermissionError('Company selection incomplete')
        company_ids=c.execute(select(results.c.entity_id).where(results.c.request_id==request_id)).scalars().all()
        candidates=c.execute(select(bindings,source_policies.c.id,source_policies.c.source_id,source_policies.c.url,source_policies.c.allowed_fields).join(source_policies,source_policies.c.id==bindings.c.policy_id).where(bindings.c.company_id.in_(company_ids),source_policies.c.enabled.is_(True),source_policies.c.expires_at>utcnow(),source_policies.c.adapter=='professional_page')).mappings().all()
        # Prefer reviewed-role yield, then stable source ID. Bound each account.
        prior=c.execute(select(bindings.c.company_id,source_policies.c.allowed_fields,func.count()).select_from(tasks.join(jobs,jobs.c.id==tasks.c.job_id).join(bindings,bindings.c.policy_id==jobs.c.policy_id).join(source_policies,source_policies.c.id==jobs.c.policy_id)).where(tasks.c.request_id==request_id).group_by(bindings.c.company_id,source_policies.c.allowed_fields)).all()
        from collections import Counter
        counts=Counter()
        for cid,fields,n in prior:counts[cid,policy_stage(fields)]+=n
        total=sum(counts.values());n=0
        # Independent stage budgets prevent identity lookups from consuming
        # all contact research slots. The global 200 job ceiling is unchanged.
        from .email_intelligence import domains as current_domains
        readiness={cid:(reviewed_websites(c,cid),current_domains(store,c,cid)) for cid in company_ids}
        def ready(p):
            websites,mail=readiness[p['company_id']]
            stage=policy_stage(p['allowed_fields'])
            if stage=='domain' and not research_controls.active('domain_resolution'):return False
            prerequisite=stage=='identity' or (stage=='domain' and p['domain'] in websites) or (stage=='contact' and p['domain'] in mail)
            if not prerequisite:return False
            try:validate_scope(p['url'],read_scope(c,p['policy_id']),p['domain'],websites,set(json.loads(p['allowed_fields'])))
            except (ValueError,TypeError,PermissionError):return False
            return True
        def quality(p):
            return c.execute(select(func.count()).select_from(claims.join(snapshots,claims.c.snapshot_id==snapshots.c.id)).where(snapshots.c.source_id==p['source_id'],claims.c.predicate=='works_at',claims.c.status=='accepted')).scalar_one()
        ranked=sorted((p for p in candidates if ready(p)),key=lambda p:({'identity':0,'domain':1,'contact':2}[policy_stage(p['allowed_fields'])],-quality(p),p['policy_id']))
        # One source per publisher first, then remaining approved alternatives.
        first=[];rest=[];seen=set()
        for p in ranked:
            marker=(p['company_id'],policy_stage(p['allowed_fields']),family(p['url']))
            (rest if marker in seen else first).append(p);seen.add(marker)
        for p in first+rest:
            cid=p['company_id'];stage=policy_stage(p['allowed_fields'])
            if store.blocked(c,cid) or counts[cid,stage]>={'identity':2,'domain':2,'contact':3}[stage] or total+n>=200:continue
            jid=key('professional_job',[request_id,p['policy_id']])
            inserted=insert_once(c,jobs,dict(id=jid,policy_id=p['policy_id'],state='queued',due_at=utcnow(),attempts=0,created_at=utcnow()))
            if inserted:
                c.execute(tasks.insert().values(job_id=jid,request_id=request_id));n+=1
                counts[cid,stage]+=1
        c.execute(update(wakes).where(wakes.c.request_id==request_id).values(state='queued',updated_at=utcnow()))
        return n

def manifest_for(c,job,*,lock_policy=False):
    q=select(source_policies,bindings.c.company_id,bindings.c.domain,bindings.c.permission_ref,tasks.c.request_id,wakes.c.state.label('wake_state'),requests.c.request_json).select_from(source_policies.join(bindings,bindings.c.policy_id==source_policies.c.id).join(jobs,jobs.c.policy_id==source_policies.c.id).join(tasks,tasks.c.job_id==jobs.c.id).join(wakes,wakes.c.request_id==tasks.c.request_id).join(requests,requests.c.id==tasks.c.request_id)).where(source_policies.c.id==job['policy_id'],jobs.c.id==job['id'])
    if lock_policy and c.dialect.name=='postgresql':
        c.execute(text('SELECT pg_advisory_xact_lock(726104022)'))
        q=q.with_for_update(of=wakes)
    p=c.execute(q).mappings().one()
    if not p['enabled'] or aware(p['expires_at'])<=utcnow() or p['wake_state']=='cancelled' or p['adapter']!='professional_page':raise PermissionError('Source or request no longer approved')
    body=LeadRequest.model_validate_json(p['request_json'])
    return {**{k:p[k] for k in ('company_id','source_id','url','approved_by','licence','purpose','domain')},'expires_at':aware(p['expires_at']).isoformat(),'allowed_fields':json.loads(p['allowed_fields']),'title_ids':body.title_ids,'match_mode':body.match_mode,'custom_titles':body.custom_titles,'scope':read_scope(c,p['id']),'person_id':body.person_id,'target_fields':body.target_fields,'department':body.department,'seniority':body.seniority}

def reserve_host(c,domain,limit=10):
    ident=key('professional_host',[utcnow().date().isoformat(),domain])
    insert_once(c,host_quotas,dict(id=ident,used=0))
    if not c.execute(update(host_quotas).where(host_quotas.c.id==ident,host_quotas.c.used<limit).values(used=host_quotas.c.used+1)).rowcount:raise PermissionError('Host daily quota exhausted')

def collection_parallelism(store):
    width=int(os.environ.get('KW_COLLECTION_PARALLELISM','2'))
    if not 1<=width<=4:raise ValueError('Collection parallelism must be 1–4')
    # SQLite's single-writer transactions and in-memory fixtures stay serial.
    return width if store.engine.dialect.name=='postgresql' else 1

def lease_batch(store,request_id,limit):
    """Lease distinct publisher families in a single transaction.

    Existing quotas, fencing and policy checks remain authoritative. No new
    source authorization or extra fetch budget is created by concurrency.
    """
    with store.engine.begin() as c:
        if c.execute(select(wakes.c.state).where(wakes.c.request_id==request_id)).scalar_one_or_none()=='cancelled':return []
        rows=c.execute(select(tasks.c.job_id,source_policies.c.url).select_from(tasks.join(jobs,jobs.c.id==tasks.c.job_id).join(source_policies,source_policies.c.id==jobs.c.policy_id)).where(tasks.c.request_id==request_id)).all()
        hosts={r[0]:family(r[1]) for r in rows}
        batch=[];used=set()
        for _ in range(limit):
            job=lease(c,professional=True,job_ids=[i for i,h in hosts.items() if h not in used],seconds=300)
            if not job:break
            batch.append(job);used.add(hosts[job['id']])
        return batch

def collect_job(store,job,fetcher,capture=None):
    from .contact_pages import collect
    try:
        collect(store,job,fetcher=fetcher, capture=capture)
        return 'completed'
    except Exception as exc:
        outcome='blocked' if isinstance(exc,PermissionError) else 'queued' if isinstance(exc,(OSError,TimeoutError)) and job['attempts']<3 else 'failed'
        with store.engine.begin() as c:
            try:finish(c,job,outcome,error=type(exc).__name__,retry_delay=60*2**(job['attempts']-1))
            except PermissionError:return 'lease_lost'
        return outcome

def run_request(store,request_id,*,fetcher=None,max_jobs=200,search_approval=None,searcher=None,reverse_approval=None,reverse_searcher=None,dns_resolver=None,identity_fetch=None):
    from .contact_pages import collect
    from .acquisition import fetch
    if not 1<=max_jobs<=200:raise ValueError('Invalid finite execution budget')
    title_research.check_wake_approval(store, request_id)
    if search_approval is None and fetcher is None:search_approval=publisher_discovery.Approval.from_env()
    if search_approval is not None:
        begin_discovery(store,request_id)
        try:
            publisher_discovery.discover(store,request_id,search_approval,searcher=searcher)
            clear_stage_failure(store,request_id,'publisher_search')
        except PermissionError as exc:
            record_stage_failure(store,request_id,'publisher_search',exc)
            if state(store,request_id)['state']=='cancelled':return state(store,request_id)
            # An expired or unavailable search approval must not stop already
            # permitted publisher collection.
    enqueue(store,request_id)
    try:
        capture=title_research.prepare(store,request_id)
    except PermissionError as exc:
        record_stage_failure(store,request_id,'title_research',exc)
        capture=None
    remaining=max_jobs
    width=collection_parallelism(store)
    started=time.monotonic()
    while remaining and time.monotonic()-started<180:
        # Re-evaluate current stage prerequisites between finite batches.
        try:enqueue(store,request_id)
        except PermissionError:
            if state(store,request_id)['state']=='cancelled':break
            raise
        batch=lease_batch(store,request_id,min(width,remaining))
        if not batch:break
        remaining-=len(batch)
        if len(batch)==1:collect_job(store,batch[0],fetcher or fetch,capture)
        else:
            with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                futures=[research_controls.submit_context(pool,collect_job,store,job,fetcher or fetch,capture) for job in batch]
                for future in futures:future.result()
    if capture is not None:
        try:
            title_research.run(store,request_id,capture,identity_fetch,fixture=fetcher is not None)
            clear_stage_failure(store,request_id,'title_research')
        except Exception as exc:
            record_stage_failure(store,request_id,'title_research',exc)
    # Retryable jobs remain queued with a persisted next-due timestamp.
    # A finite wake never sleeps through a provider outage.
    if reverse_approval is None and fetcher is None:
        reverse_approval=reverse_publisher_discovery.ReverseApproval.from_env()
    if reverse_approval is not None and research_controls.active('reverse_discovery') and state(store,request_id)['state']!='cancelled':
        try:
            reverse_publisher_discovery.discover(store,request_id,reverse_approval,searcher=reverse_searcher)
            clear_stage_failure(store,request_id,'reverse_search')
        except PermissionError as exc:record_stage_failure(store,request_id,'reverse_search',exc)
    if email_intelligence.enabled():
        try:
            email_intelligence.refresh_request(store,request_id,dns_enabled=(dns_resolver is not None) if fetcher is not None else None,dns_resolver=dns_resolver)
            clear_stage_failure(store,request_id,'email_enrichment')
        except Exception as exc:
            # Do not log addresses or exception payloads; retain explicit stage failure.
            import logging
            logging.getLogger(__name__).warning('email_enrichment_failed type=%s',type(exc).__name__)
            record_stage_failure(store,request_id,'email_enrichment',exc)
            return state(store,request_id)
    return state(store,request_id)

def state(store,request_id):
    with store.engine.connect() as c:
        wake=c.execute(select(wakes.c.state).where(wakes.c.request_id==request_id)).scalar_one_or_none()
        if not wake:return {'state':'not_requested','jobs':{}}
        rows=c.execute(select(jobs.c.state,func.count()).join(tasks,tasks.c.job_id==jobs.c.id).where(tasks.c.request_id==request_id).group_by(jobs.c.state)).all()
        counts=dict(rows)
        errors=dict(c.execute(select(jobs.c.error_code,func.count()).join(tasks,tasks.c.job_id==jobs.c.id).where(tasks.c.request_id==request_id,jobs.c.error_code.is_not(None)).group_by(jobs.c.error_code)).all())
        receipts=[]
        for value in c.execute(select(jobs.c.result).join(tasks,tasks.c.job_id==jobs.c.id).where(tasks.c.request_id==request_id,jobs.c.state=='completed')).scalars():
            if value:receipts.append(json.loads(value))
        state='cancelled' if wake=='cancelled' else 'pending' if wake=='pending' else 'running' if wake=='discovering' or counts.get('running') or counts.get('queued') else 'partial' if counts.get('blocked') or counts.get('failed') or any(r.get('document_failures') for r in receipts) else 'completed' if counts else 'blocked_no_approved_sources'
        stage_errors=dict(c.execute(select(stage_failures.c.stage,stage_failures.c.error_code).where(stage_failures.c.request_id==request_id)).all())
        # Stage errors remain visible while recoverable work is active. Only
        # a worker-level crash or exhausted work can terminate progress.
        if stage_errors and state!='cancelled' and ('worker' in stage_errors or state not in {'pending','running'}):state='partial' if receipts else 'failed'
        discovery=publisher_discovery.summary(c,request_id)
        if state=='blocked_no_approved_sources' and discovery['publisher_candidates']:state='source_review_required'
        elif state=='blocked_no_approved_sources' and discovery['states']:state='source_search_incomplete'
        progress=title_research.progress(c,request_id)
        if progress and progress['state']=='running' and state!='cancelled' and 'worker' not in stage_errors:
            state='running'
        elif progress and state not in ('cancelled','pending','running','failed','partial'):
            state=progress['state']
        diagnostics={'documents_retrieved':sum(r.get('retrieved',r.get('documents',0)) for r in receipts),'duplicate_documents':sum(r.get('duplicates',0) for r in receipts),'published_email_observations':sum(r.get('published_emails',0) for r in receipts),'company_observations':sum(r.get('company_observations',0) for r in receipts),'source_errors':errors,'source_failures':counts.get('blocked',0)+counts.get('failed',0),'distinct_sources':len({d['url'] for r in receipts for d in r.get('document_receipts',[])})}
        shadow=[r['contact_shadow'] for r in receipts if 'contact_shadow' in r]
        if shadow:
            diagnostics['contact_shadow']={k:sum(r.get(k,0) for r in shadow)
                                           for k in ('pages','observed','shortlisted','overlap','additional','failures')}
        return {'state':state,'jobs':counts,**({'title_research':progress} if progress else {}),'stage_errors':stage_errors,'collection_diagnostics':diagnostics,'publisher_discovery':discovery,'reverse_discovery':reverse_publisher_discovery.summary(c,request_id),'live_discovery':bool(progress and progress['live']) or any(r.get('mode')=='live' for r in receipts),'candidate_observations':sum(r.get('candidates',0) for r in receipts),'receipts':len(receipts),'documents_researched':sum(r.get('documents',0) for r in receipts),'document_failures':sum(r.get('document_failures',0) for r in receipts),'email_enrichment':email_intelligence.summary(c,request_id) if email_intelligence.enabled() else {'state':'disabled'}}

def cancel(store,request_id):
    with store.engine.begin() as c:
        c.execute(update(jobs).where(jobs.c.id.in_(select(tasks.c.job_id).where(tasks.c.request_id==request_id)),jobs.c.state.in_(['queued','running'])).values(state='blocked',error_code='cancelled',token=None,lease_until=None))
        c.execute(update(wakes).where(wakes.c.request_id==request_id).values(state='cancelled',updated_at=utcnow()))

def main():
    import argparse
    from pathlib import Path
    from .store import Store
    p=argparse.ArgumentParser(description='Review a source or run a finite approved request')
    g=p.add_mutually_exclusive_group(required=True);g.add_argument('--approve-source',type=Path);g.add_argument('--request');g.add_argument('--cancel');p.add_argument('--defer-prerequisites',action='store_true')
    a=p.parse_args();store=Store(create_schema=False)
    if a.approve_source:print(register(store,json.loads(a.approve_source.read_text()),defer_prerequisites=a.defer_prerequisites))
    elif a.cancel:cancel(store,a.cancel)
    else:print(json.dumps(run_request(store,a.request)))
if __name__=='__main__':main()
