"""Owner-only Research Studio: durable model and bounded public web runs."""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from fastapi import BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update, func
from . import sales_store as s, market_research_store as market, studio_model as model, studio_web as web, studio_discipline as discipline, studio_pdf, studio_p2, studio_adaptive

def stamp():return datetime.now(timezone.utc).isoformat(timespec='seconds')

def check(store,u):
    if 'owner' not in u['roles']:raise HTTPException(403,'Owner access required')
    if store is None:raise HTTPException(503,'Sales workspace not enabled')

def selection(c,u,available):
    if os.getenv('KW_STUDIO_AUTO_SELECT')!='1':return None
    t=s.studio_runs
    rows=c.execute(select(t).where(t.c.actor==u['sub'],t.c.mode=='benchmark',t.c.completed.is_not(None))
                   .order_by(t.c.completed.desc(),t.c.id.desc()).limit(100)).mappings()
    return discipline.select_provider(available,[public(r) for r in rows])

def lessons(c,u):
    t=s.studio_evidence
    version=current(c)
    rows=c.execute(select(t.c.fact_json,t.c.decision,t.c.company_id).where(t.c.actor==u['sub'],t.c.graph_version==version,
        ~t.c.company_id.in_(select(s.blocks.c.id))).order_by(t.c.reviewed_at.desc(),t.c.id.desc()).limit(1000))
    return discipline.method_yields((json.loads(f)|{'company_id':ident},d) for f,d,ident in rows)


def configured():
    try:return model.providers()
    except (ValueError,TypeError):return {}

def config(store,u):
    check(store,u)
    approval=web.configured()
    available=configured()
    with s.transaction(store,u) as c:
        auto=selection(c,u,available)
        yields=lessons(c,u)
    return {'providers':[{'id':p.id,'label':p.label,'model':p.model} for p in available.values()],
            'auto_available':auto is not None,'discipline':discipline.VERSION,'method_yields':yields,
            'max_companies':model.MAX_COMPANIES,'daily_limit':10,
            'web_enabled':approval is not None,'web_max_companies':web.MAX_COMPANIES,'web_max_fetches':web.MAX_FETCHES,
            'adaptive_enabled':bool(approval and studio_adaptive.enabled()),'adaptive_providers':[p.id for p in available.values() if studio_adaptive.eligible_provider(p)],
            'web_directories':len(approval.directories) if approval else 0,'web_pdf_enabled':approval is not None and studio_pdf.configured() is not None}

def listing(store,u):
    check(store,u)
    with s.transaction(store,u,write=True) as c:
        interrupt(c,u)
        rows=c.execute(select(s.studio_runs).where(s.studio_runs.c.actor==u['sub']).order_by(s.studio_runs.c.created.desc(),s.studio_runs.c.id.desc()).limit(30)).mappings().all()
        return {'items':[public(r,c) for r in rows]}

def interrupt(c,u):
    t=s.studio_runs
    cutoff=(datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat(timespec='seconds')
    c.execute(update(t).where(t.c.actor==u['sub'],t.c.state=='running',t.c.created<cutoff).values(state='interrupted',completed=stamp()))

def current(c):return c.execute(select(func.max(market.versions.c.version))).scalar()

def company_available(c,ident,version):
    n=market.nodes
    return c.execute(select(n.c.id).where(n.c.id==ident,n.c.version==version,n.c.kind=='research_company',~n.c.id.in_(select(s.blocks.c.id)))).first() is not None

def public(r,c=None):
    result=json.loads(r['result_json'])
    if c is not None and r['mode'] in ('web','adaptive_web'):
        # Review decisions are separately stored; a stale/blocked company is not reviewable.
        version=current(c)
        reviews={row['id']:row for row in c.execute(select(s.studio_evidence).where(s.studio_evidence.c.run_id==r['id'],s.studio_evidence.c.actor==r['actor'])).mappings()}
        result['companies']=[x for x in result.get('companies',[]) if company_available(c,x['company_id'],version)]
        for x in result['companies']:
            x['facts']=[f for f in x['facts'] if f['field']!='company_relationship' or company_available(c,f.get('counterparty_id'),version)]
            x['graph_context']=studio_p2.graph_context(c,x['company_id'],version)
            n=market.nodes
            fit=dict(c.execute(select(n.c.employees_low,n.c.employees_high,n.c.revenue_low,n.c.revenue_high).where(
                n.c.id==x['company_id'],n.c.version==version)).mappings().one())
            apply_missing(c,{'sub':r['actor']},fit,x['company_id'],version)
            x['graph_context']['numeric_fit']=model.expected(fit)
            for f in x['facts']:
                review=reviews.get(f['id'])
                f['review']=review['decision'] if review else 'pending'
                f['revision']=review['revision'] if review else 0
                f['reviewable']=r['graph_version']==version
    return {k:r[k] for k in ('id','provider','mode','objective','sector','state','created','completed','graph_version')}|{'result':result}

def overlay(c,u,company_id,version):
    """Reviewed supplemental evidence, never rewrite the imported graph."""
    t=s.studio_evidence
    if not company_available(c,company_id,version):return []
    rows=c.execute(select(t).where(t.c.actor==u['sub'],t.c.company_id==company_id,t.c.decision=='approved').order_by(t.c.reviewed_at.desc(),t.c.id).limit(50)).mappings()
    out=[];seen=set()
    for r in rows:
        f=json.loads(r['fact_json'])
        if f['field']=='company_relationship' and not company_available(c,f.get('counterparty_id'),version):continue
        key=(f['field'],f.get('low'),f.get('high'),f.get('value'),f.get('relationship'),f.get('counterparty_id'),f['source'],f['sha256'])
        if key in seen:continue
        seen.add(key)
        out.append(f|{'reviewed_at':r['reviewed_at'],'graph_version':r['graph_version'],'current_version':r['graph_version']==version})
    return out

def apply_missing(c,u,row,company_id,version):
    """Only unambiguous current-version reviewed bounds fill missing fields."""
    approved=overlay(c,u,company_id,version)
    for field,prefix in [('employees','employees'),('revenue_eur','revenue')]:
        relevant=[x for x in approved if x['field']==field and x['current_version'] and not x.get('historical_context')]
        options={(x['low'],x['high']) for x in relevant}
        if not any(x['conflict'] for x in relevant) and len(options)==1 and row[prefix+'_low'] is None and row[prefix+'_high'] is None:
            row[prefix+'_low'],row[prefix+'_high']=next(iter(options))

def complete(store,u,ident,job,provider,rows,local,version,approval,recent_hosts,source_history=()):
    t=s.studio_runs
    try:
        if job.mode in ('web','adaptive_web'):
            def eligible(row):
                with s.transaction(store,u) as c:
                    return (job.mode!='adaptive_web' or studio_adaptive.enabled() and configured().get(job.provider)==provider) and current(c)==version and company_available(c,row['company_id'],version) and web.website(c,row['company_id'],version)==row.get('website') and c.execute(select(t.c.id).where(t.c.id==ident,t.c.actor==u['sub'],t.c.state=='running')).first() is not None
            pdf_config=studio_pdf.configured()
            def running():
                with s.transaction(store,u) as c:
                    return (job.mode!='adaptive_web' or studio_adaptive.enabled() and configured().get(job.provider)==provider) and current(c)==version and c.execute(select(t.c.id).where(t.c.id==ident,t.c.actor==u['sub'],t.c.state=='running')).first() is not None
            from . import agent_studio
            if job.mode=='adaptive_web' and agent_studio.enabled():
                # Opt-in research agent; the legacy planner path below is unchanged.
                planner=None
                result=agent_studio.run(provider,rows,eligible,running)
            else:
                planner=studio_adaptive.Planner(provider,source_history) if job.mode=='adaptive_web' else None
                result=web.WebRun(approval,recent_hosts=recent_hosts,pdf_config=pdf_config,source_history=source_history,planner=planner).run(rows,eligible,run_guard=running)
            if planner:result['adaptive']=planner.report()
            for x in result['companies']:
                for f in x['facts']:
                    f['id']=hashlib.sha256(json.dumps([ident,x['company_id'],f],sort_keys=True).encode()).hexdigest()
                    f['checked']=stamp()
            result['next_cursor']=rows[-1]['company_id'] if rows else ''
            state='completed'
        else:
            result=model.evaluate(provider,rows,job.objective)
            for d in result['decisions']:
                d.update(local.get(d['candidate'],{}))
                d['evidence']=next(r for r in rows if r['candidate']==d['candidate'])
            result['model']=provider.model
            result['selected_provider']=provider.id
            if local:result['next_cursor']=local[rows[-1]['candidate']]['company_id']
            state='completed'
    except Exception:
        result={'reason':'Public web research unavailable' if job.mode in ('web','adaptive_web') else 'Model unavailable or response did not match contract'};state='failed'
    with s.transaction(store,u,write=True) as c:
        # A concurrent graph import invalidates the run's candidate identity scope.
        if job.mode in ('web','adaptive_web') and (current(c)!=version or web.configured()!=approval or (job.mode=='adaptive_web' and (not studio_adaptive.enabled() or configured().get(job.provider)!=provider)) or (state=='completed' and studio_pdf.configured()!=pdf_config)):
            result={'reason':'Graph version or source approval changed during run'};state='interrupted'
        if job.mode in ('web','adaptive_web') and state=='completed':
            for x in result['companies']:
                accepted=[];unresolved=0
                for f in x['facts']:
                    if f['field']=='company_relationship':
                        relation=studio_p2.resolve_relationship(c,x['company_id'],f,version)
                        if relation is None:unresolved+=1;continue
                        f=relation
                    accepted.append(f)
                x['facts']=accepted
                x['unresolved_relationships']=unresolved
                if not accepted and x['state']=='review_required':
                    x['state']='no_supported_evidence';x['next_action']='seek_alternate_approved_source'
            # Suppressed or already-known exact company names never count as discovery.
            candidates=result.get('discovery_candidates',[])
            # Include blocked companies in deduplication (never rediscover them).
            # The imported market graph, not the registry population, is queried.
            existing={web.name_key(label) for label in c.execute(select(market.nodes.c.label).where(
                market.nodes.c.version==version,market.nodes.c.kind=='research_company')).scalars()} if candidates else set()
            domains={web.origin(d['website']) for d in candidates}
            hosts=domains|{'www.'+d for d in domains}
            known_hosts={h.removeprefix('www.') for h in c.execute(select(market.claims.c.source_host).where(
                market.claims.c.version==version,market.claims.c.predicate=='website',market.claims.c.source_host.in_(hosts))).scalars() if h} if hosts else set()
            result['discovery_candidates']=[d for d in candidates if web.name_key(d['company']) not in existing and web.origin(d['website']) not in known_hosts]
        c.execute(update(t).where(t.c.id==ident,t.c.actor==u['sub'],t.c.state=='running').values(state=state,completed=stamp(),result_json=json.dumps(result)))
        return public(c.execute(select(t).where(t.c.id==ident)).mappings().one(),c)

def run(store,u,job,background=None):
    check(store,u)
    t=s.studio_runs
    with s.transaction(store,u,write=True) as c:
        interrupt(c,u)
        old=c.execute(select(t).where(t.c.actor==u['sub'],t.c.request_key==job.request_key)).mappings().first()
        if old:
            if old['request_json']!=job.model_dump_json():raise HTTPException(409,'Request key already used')
            return public(old,c)
        provider=None;approval=None;recent_hosts=set();source_history=[]
        if job.mode in ('web','adaptive_web'):
            approval=web.configured()
            if approval is None:raise HTTPException(409,'Configure current public web source approval first')
            if job.limit>web.MAX_COMPANIES:raise HTTPException(422,'Use at most three companies')
            if job.mode=='web':
                if job.provider!='public_web':raise HTTPException(422,'Use public_web')
            else:
                if not studio_adaptive.enabled():raise HTTPException(409,'Adaptive research not enabled')
                provider=configured().get(job.provider)
                if not studio_adaptive.eligible_provider(provider):raise HTTPException(409,'Configure an explicitly priced model provider')
        else:
            available=configured()
            if job.provider=='auto':
                if job.mode!='research':raise HTTPException(422,'Benchmark a specific model')
                provider=selection(c,u,available)
                if provider is None:raise HTTPException(409,'No eligible recent model benchmark')
            else:provider=available.get(job.provider)
            if provider is None:raise HTTPException(409,'Configure a model provider first')
        if c.execute(select(t.c.id).where(t.c.actor==u['sub'],t.c.state=='running')).first():raise HTTPException(409,'Another research run is active')
        day=(datetime.now(timezone.utc)-timedelta(hours=24)).isoformat(timespec='seconds')
        if c.execute(select(func.count()).select_from(t).where(t.c.actor==u['sub'],t.c.created>=day)).scalar_one()>=10:raise HTTPException(429,'Daily research run limit reached')
        if job.mode in ('web','adaptive_web'):
            source_history=[json.loads(r) for r in c.execute(select(t.c.result_json).where(
                t.c.actor==u['sub'],t.c.mode.in_(('web','adaptive_web')),t.c.state=='completed').order_by(t.c.created.desc(),t.c.id.desc()).limit(30)).scalars()]
            previous_web=c.execute(select(t.c.result_json).where(t.c.actor==u['sub'],t.c.mode.in_(('web','adaptive_web')),t.c.created>=day,t.c.state=='completed')).scalars()
            for receipt in previous_web:
                recent_hosts.update(json.loads(receipt).get('attempted_hosts',[]))
        version=None;local={}
        if job.mode=='benchmark':rows=model.benchmark()
        else:
            version=current(c)
            n=market.nodes
            criteria=(n.c.version==version,n.c.kind=='research_company',func.lower(n.c.industry_tags).contains('|'+job.sector+'|',autoescape=True),~n.c.id.in_(select(s.blocks.c.id)))
            query=select(n.c.id,n.c.label,n.c.employees_low,n.c.employees_high,n.c.revenue_low,n.c.revenue_high).where(*criteria)
            previous=c.execute(select(t.c.result_json).where(t.c.actor==u['sub'],(t.c.mode.in_(('web','adaptive_web')) if job.mode in ('web','adaptive_web') else t.c.mode==job.mode),t.c.sector==job.sector,t.c.state=='completed',t.c.graph_version==version).order_by(t.c.created.desc(),t.c.id.desc()).limit(1)).scalar()
            last=json.loads(previous).get('next_cursor','') if previous else ''
            window=job.limit*3 if job.mode in ('web','adaptive_web') else job.limit
            candidates=c.execute(query.where(n.c.id>last).order_by(n.c.id).limit(window)).mappings().all()
            if len(candidates)<window and last:
                candidates+=c.execute(query.where(n.c.id<=last).order_by(n.c.id).limit(window-len(candidates))).mappings().all()
            rows=[]
            for i,r in enumerate(candidates):
                if job.mode in ('web','adaptive_web'):
                    bounds={k:r[k] for k in ('employees_low','employees_high','revenue_low','revenue_high')}
                    apply_missing(c,u,bounds,r['id'],version)
                    rows.append({'company_id':r['id'],'company':r['label'],'sector':job.sector,'website':web.website(c,r['id'],version),
                                 'existing':{'employees':[bounds['employees_low'],bounds['employees_high']],'revenue_eur':[bounds['revenue_low'],bounds['revenue_high']]}})
                else:
                    cid=f'C{i+1}'
                    local[cid]={'company_id':r['id'],'company':r['label']}
                    row={'candidate':cid,**{k:r[k] for k in ('employees_low','employees_high','revenue_low','revenue_high')}}
                    apply_missing(c,u,row,r['id'],version)
                    rows.append(row)
            if job.mode in ('web','adaptive_web'):rows=studio_p2.prioritize(rows,recent_hosts,job.limit)
        ident=uuid4().hex;created=stamp()
        work=bool(rows) or bool(approval and approval.directories)
        v={'id':ident,'actor':u['sub'],'request_key':job.request_key,'request_json':job.model_dump_json(),'provider':job.provider,'mode':job.mode,'objective':job.objective,'sector':job.sector,'state':'running' if work else 'empty','created':created,'completed':None if work else created,'graph_version':version,'result_json':'{}'}
        c.execute(t.insert().values(**v))
        if not work:return public(v,c)
    args=(store,u,ident,job,provider,rows,local,version,approval,recent_hosts,source_history)
    if job.mode in ('web','adaptive_web') and background is not None:
        background.add_task(complete,*args)
        return public(v)
    return complete(*args)

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    run_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    fact_id:str=Field(pattern=r'^[a-f0-9]{64}$')
    decision:Literal['approved','rejected']
    expected_revision:int=Field(ge=0,le=100000)

def review(store,u,body):
    check(store,u)
    t=s.studio_evidence
    with s.transaction(store,u,write=True) as c:
        r=c.execute(select(s.studio_runs).where(s.studio_runs.c.id==body.run_id,s.studio_runs.c.actor==u['sub'],s.studio_runs.c.mode.in_(('web','adaptive_web')),s.studio_runs.c.state=='completed')).mappings().first()
        if not r:raise HTTPException(404,'Research run unavailable')
        if r['graph_version']!=current(c):raise HTTPException(409,'Graph changed; run research again')
        fact=None;company=None
        for item in json.loads(r['result_json']).get('companies',[]):
            for f in item['facts']:
                if f['id']==body.fact_id:fact=f;company=item['company_id']
        if not fact or not company_available(c,company,r['graph_version']):raise HTTPException(404,'Evidence unavailable')
        if fact['field']=='company_relationship' and not company_available(c,fact.get('counterparty_id'),r['graph_version']):
            raise HTTPException(404,'Evidence unavailable')
        old=c.execute(select(t).where(t.c.id==body.fact_id,t.c.actor==u['sub'])).mappings().first()
        revision=old['revision'] if old else 0
        if revision!=body.expected_revision:raise HTTPException(409,'Review changed; refresh')
        if old:c.execute(update(t).where(t.c.id==body.fact_id,t.c.actor==u['sub']).values(decision=body.decision,revision=revision+1,reviewed_at=stamp()))
        else:c.execute(t.insert().values(id=body.fact_id,actor=u['sub'],run_id=body.run_id,company_id=company,graph_version=r['graph_version'],fact_json=json.dumps(fact),decision=body.decision,revision=1,reviewed_at=stamp()))
        return {'decision':body.decision,'revision':revision+1}

def attach(app,store,admin):
    @app.get('/v1/sales/studio/config')
    def get_config(u=Depends(admin)):return config(store,u)
    @app.get('/v1/sales/studio/runs')
    def get_runs(u=Depends(admin)):return listing(store,u)
    @app.post('/v1/sales/studio/runs')
    def create_run(job:model.Job,background:BackgroundTasks,u=Depends(admin)):return run(store,u,job,background)
    @app.post('/v1/sales/studio/review')
    def review_fact(body:Review,u=Depends(admin)):return review(store,u,body)
