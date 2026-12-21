"""Owner-only Research Studio: persistent bounded company assessment and benchmark."""
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import Depends, HTTPException
from sqlalchemy import select, update, func
from . import sales_store as s, market_research_store as market, studio_model as model

def stamp():return datetime.now(timezone.utc).isoformat(timespec='seconds')

def check(store,u):
    if 'owner' not in u['roles']:raise HTTPException(403,'Owner access required')
    if store is None:raise HTTPException(503,'Sales workspace not enabled')

def configured():
    try:return model.providers()
    except (ValueError,TypeError):return {}

def config(store,u):
    check(store,u)
    return {'providers':[{'id':p.id,'label':p.label,'model':p.model} for p in configured().values()],
            'max_companies':model.MAX_COMPANIES,'daily_limit':10}

def listing(store,u):
    check(store,u)
    with s.transaction(store,u) as c:
        rows=c.execute(select(s.studio_runs).where(s.studio_runs.c.actor==u['sub']).order_by(s.studio_runs.c.created.desc(),s.studio_runs.c.id.desc()).limit(30)).mappings()
        return {'items':[public(r) for r in rows]}

def public(r):
    return {k:r[k] for k in ('id','provider','mode','objective','sector','state','created','completed','graph_version')}|{'result':json.loads(r['result_json'])}

def run(store,u,job):
    check(store,u)
    t=s.studio_runs
    with s.transaction(store,u,write=True) as c:
        old=c.execute(select(t).where(t.c.actor==u['sub'],t.c.request_key==job.request_key)).mappings().first()
        if old:
            if old['request_json']!=job.model_dump_json():raise HTTPException(409,'Request key already used')
            return public(old)
        provider=configured().get(job.provider)
        if provider is None:raise HTTPException(409,'Configure a model provider first')
        cutoff=(datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat(timespec='seconds')
        c.execute(update(t).where(t.c.actor==u['sub'],t.c.state=='running',t.c.created<cutoff).values(state='interrupted',completed=stamp()))
        if c.execute(select(t.c.id).where(t.c.actor==u['sub'],t.c.state=='running')).first():raise HTTPException(409,'Another research run is active')
        day=(datetime.now(timezone.utc)-timedelta(hours=24)).isoformat(timespec='seconds')
        if c.execute(select(func.count()).select_from(t).where(t.c.actor==u['sub'],t.c.created>=day)).scalar_one()>=10:raise HTTPException(429,'Daily model run limit reached')
        version=None;local={}
        if job.mode=='benchmark':rows=model.benchmark()
        else:
            version=c.execute(select(func.max(market.versions.c.version))).scalar()
            n=market.nodes
            criteria=(n.c.version==version,n.c.kind=='research_company',func.lower(n.c.industry_tags).contains('|'+job.sector+'|',autoescape=True),~n.c.id.in_(select(s.blocks.c.id)))
            query=select(n.c.id,n.c.label,n.c.employees_low,n.c.employees_high,n.c.revenue_low,n.c.revenue_high).where(*criteria)
            previous=c.execute(select(t.c.result_json).where(t.c.actor==u['sub'],t.c.mode=='research',t.c.sector==job.sector,t.c.state=='completed',t.c.graph_version==version).order_by(t.c.created.desc(),t.c.id.desc()).limit(1)).scalar()
            last=json.loads(previous).get('next_cursor','') if previous else ''
            candidates=c.execute(query.where(n.c.id>last).order_by(n.c.id).limit(job.limit)).mappings().all()
            if len(candidates)<job.limit and last:
                candidates+=c.execute(query.where(n.c.id<=last).order_by(n.c.id).limit(job.limit-len(candidates))).mappings().all()
            rows=[]
            for i,r in enumerate(candidates):
                cid=f'C{i+1}'
                local[cid]={'company_id':r['id'],'company':r['label']}
                rows.append({'candidate':cid,**{k:r[k] for k in ('employees_low','employees_high','revenue_low','revenue_high')}})
        ident=uuid4().hex;created=stamp()
        v={'id':ident,'actor':u['sub'],'request_key':job.request_key,'request_json':job.model_dump_json(),'provider':provider.id,'mode':job.mode,'objective':job.objective,'sector':job.sector,'state':'running' if rows else 'empty','created':created,'completed':None if rows else created,'graph_version':version,'result_json':'{}'}
        c.execute(t.insert().values(**v))
        if not rows:return public(v)
    # No DB transaction/lock while a potentially slow provider is running.
    try:
        result=model.evaluate(provider,rows,job.objective)
        for d in result['decisions']:
            d.update(local.get(d['candidate'],{}))
            d['evidence']=next(r for r in rows if r['candidate']==d['candidate'])
        result['model']=provider.model
        if local:result['next_cursor']=local[rows[-1]['candidate']]['company_id']
        state='completed'
    except Exception:
        # Never log provider response bodies, prompts, or credentials.
        result={'reason':'Model unavailable or response did not match contract'};state='failed'
    with s.transaction(store,u,write=True) as c:
        c.execute(update(t).where(t.c.id==ident,t.c.actor==u['sub'],t.c.state=='running').values(state=state,completed=stamp(),result_json=json.dumps(result)))
        return public(c.execute(select(t).where(t.c.id==ident)).mappings().one())

def attach(app,store,admin):
    @app.get('/v1/sales/studio/config')
    def get_config(u=Depends(admin)):return config(store,u)
    @app.get('/v1/sales/studio/runs')
    def get_runs(u=Depends(admin)):return listing(store,u)
    @app.post('/v1/sales/studio/runs')
    def create_run(job:model.Job,u=Depends(admin)):return run(store,u,job)
