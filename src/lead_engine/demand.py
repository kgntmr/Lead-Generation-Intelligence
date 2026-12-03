"""On-demand, transactionally checkpointed graph search. No live network by default.

Results contain canonical IDs; qualification, suppression and channels are rechecked
at read time. Client or finite CLI advances a bounded batch, no idle polling.
"""
from datetime import datetime, timezone, timedelta
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, model_validator
from sqlalchemy import Table, Column, String, Text, Integer, ForeignKey, select, update, func, text
import json,re
from urllib.parse import urlsplit
from .store import m, entities, claims, suppressions, key, now
from .intelligence import ACCOUNT_KINDS, current, tokens
from .qualification import assessment_for
from .titles import CONCEPTS

SECTORS={'manufacturing','wholesale','distribution'}
DEFAULT_TITLES=['finance.cfo','finance.director','finance.controller','exec.md']
MAX_SCANNED=25000
BATCH=200
requests=Table('lead_requests',m,
    Column('id',String(80),primary_key=True),Column('actor',String(200),nullable=False),
    Column('request_json',Text,nullable=False),Column('state',String(24),nullable=False),
    Column('cursor',String(80),nullable=False),Column('scanned',Integer,nullable=False),
    Column('created_at',String(40),nullable=False),Column('updated_at',String(40),nullable=False))
results=Table('lead_request_results',m,
    Column('request_id',ForeignKey('lead_requests.id',ondelete='CASCADE'),primary_key=True),
    Column('entity_id',ForeignKey('entities.id'),primary_key=True),
    Column('status_at_discovery',String(24),nullable=False))

class LeadRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    query:str=Field(default='',max_length=200)
    count:int=Field(default=30,ge=1,le=100)
    sectors:list[Literal['manufacturing','wholesale','distribution']]=Field(default_factory=lambda:sorted(SECTORS),min_length=1,max_length=3)
    title_ids:list[str]=Field(default_factory=lambda:list(DEFAULT_TITLES),max_length=29)
    custom_titles:list[str]=Field(default_factory=list,max_length=10)
    match_mode:Literal['exact','equivalent','related']='equivalent'
    contacts_per_company:int=Field(default=2,ge=1,le=3)
    person_id:str|None=Field(default=None,pattern=r'^person:[a-f0-9]{32}$')
    department:list[Literal['finance','exec','ops','it','supply','commercial']]=Field(default_factory=list,max_length=6)
    seniority:list[Literal['c_suite','director','head','manager','owner','professional']]=Field(default_factory=list,max_length=6)
    location:Literal['IE']='IE'
    company_size:tuple[int,int]=(20,249)
    target_fields:list[Literal['role','profile','email','phone','company_channel','company_profile']]=Field(default_factory=lambda:['role','profile','email','phone','company_channel','company_profile'],min_length=1,max_length=6)
    free_only:bool=True
    account_ids:list[str]=Field(default_factory=list,max_length=100)
    only_new:bool=True
    include_provisional:bool=True
    request_key:str=Field(min_length=8,max_length=80,pattern=r'^[A-Za-z0-9_-]+$')
    @model_validator(mode='after')
    def valid(self):
        if not all(t in CONCEPTS for t in self.title_ids) or any(not 1<=len(t.strip())<=100 for t in self.custom_titles):
            raise ValueError('Invalid title selection')
        if any(not isinstance(i,str) or not re.fullmatch(r'[a-z_]+:[a-f0-9]{32}',i) for i in self.account_ids):raise ValueError('Invalid account ID')
        if not self.title_ids and not self.custom_titles:raise ValueError('Select a target title')
        if self.person_id and len(self.account_ids)!=1:raise ValueError('Professional scope requires one company')
        if not 20<=self.company_size[0]<=self.company_size[1]<=249:raise ValueError('Company size outside approved ICP')
        if not self.free_only:raise ValueError('Paid acquisition not enabled')
        if 'role' not in self.target_fields:raise ValueError('Role evidence is required')
        self.department=sorted(set(self.department));self.seniority=sorted(set(self.seniority));self.target_fields=sorted(set(self.target_fields))
        self.sectors=sorted(set(self.sectors)); self.title_ids=sorted(set(self.title_ids));self.custom_titles=sorted(set(t.strip() for t in self.custom_titles))
        return self

def lock(c,actor):
    if c.dialect.name=='postgresql':
        # The same actor's requests serialize even when different tabs submit.
        c.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:actor, 48117))'),{'actor':actor})
    elif c.dialect.name=='sqlite':c.exec_driver_sql('BEGIN IMMEDIATE')
    else:raise RuntimeError('Unsupported backend')

def find_request(c,actor,ident):
    row=c.execute(select(requests).where(requests.c.id==ident,requests.c.actor==actor)).mappings().first()
    if not row:raise KeyError('Request unavailable')
    return dict(row)

def submit(store,actor,body):
    ident=key('lead_request',[actor,body.request_key])
    value=body.model_dump_json()
    with store.engine.begin() as c:
        lock(c,actor)
        prior=c.execute(select(requests).where(requests.c.id==ident)).mappings().first()
        if prior:
            if LeadRequest.model_validate_json(prior['request_json'])!=body:raise ValueError('Request key already used with different parameters')
            return ident
        if c.execute(select(func.count()).select_from(requests).where(requests.c.actor==actor,requests.c.state.in_(['queued','running']))).scalar_one()>=3:
            raise ValueError('Finish or cancel an existing request')
        c.execute(requests.insert().values(id=ident,actor=actor,request_json=value,state='queued',cursor='',scanned=0,created_at=now(),updated_at=now()))
    return ident

def candidate(store,c,row,body):
    ident=row['id']
    if store.blocked(c,ident):return None
    evidence=list(c.execute(select(claims).where(claims.c.subject_id==ident,
        claims.c.predicate.in_(['registry_observation','qualification_evidence','description','technology','business_event']),
        claims.c.status.in_(['accepted','observed']))).mappings())
    sectors=set();terms=[row['label']]; evidence_ids=[];unknown_activity=False;other_modern_activity=False
    for r in evidence:
        if r['status']=='accepted' and not current(r):continue
        v=json.loads(r['value_json'])
        if r['predicate']=='registry_observation' and isinstance(v,dict):
            if str(v.get('status','')).casefold()!='normal':continue
            if v.get('sector_candidate') in SECTORS:sectors.add(v['sector_candidate']);evidence_ids.append(r['id'])
            elif 'nace_rev2' in v and not v['nace_rev2']:unknown_activity=True;evidence_ids.append(r['id'])
            elif v.get('nace_rev2'):other_modern_activity=True
        elif r['predicate']=='qualification_evidence' and current(r) and isinstance(v,dict):
            if v.get('sector') in SECTORS and v.get('country')=='IE':sectors.add(v['sector']);evidence_ids.append(r['id'])
        elif current(r) and isinstance(v,str):terms.append(v[:2000])
    explicit_unknown=bool(ident in body.account_ids and body.include_provisional and unknown_activity and not sectors and not other_modern_activity)
    if not sectors.intersection(body.sectors) and not explicit_unknown:return None
    q=tokens(body.query)
    if q and not q.issubset(tokens(' '.join(terms)+' '+' '.join(sectors))):return None
    a=assessment_for(store,c,ident)
    if a['status'] in {'ineligible','suppressed'}:return None
    if tuple(body.company_size)!=(20,249):
        sizes=[]
        for r in evidence:
            if r['predicate']=='qualification_evidence' and current(r):
                v=json.loads(r['value_json'])
                if isinstance(v,dict) and type(v.get('employees_min')) in (int,float) and type(v.get('employees_max')) in (int,float):
                    sizes.append((v['employees_min'],v['employees_max']))
        if sizes and all(hi<body.company_size[0] or lo>body.company_size[1] for lo,hi in sizes):return None
        if not sizes or any(lo<body.company_size[0] or hi>body.company_size[1] for lo,hi in sizes):
            a={'status':'provisional','reasons':['requested employee interval not established']}
    if explicit_unknown and a['status']=='qualified':a={'status':'provisional','reasons':['registry activity unknown; independent sector review required']}
    if a['status']!='qualified' and not body.include_provisional:return None
    return {'id':ident,'company':row['label'],'qualification':a,'sector_candidates':sorted(sectors),'evidence_ids':evidence_ids}

def fallback(store,c,ident):
    """Only accepted company-owned channels, never personal phones/emails."""
    from .professional import fresh
    from .contact_policy import claim_allowed
    if store.blocked(c,ident):return []
    opts=[]
    for r in c.execute(select(claims).where(claims.c.subject_id==ident,claims.c.object_id.is_(None),claims.c.predicate=='business_channel',claims.c.status=='accepted')).mappings():
        if not fresh(r):continue
        if c.dialect.name=='postgresql':
            # Narrow boolean function: the company API cannot read professional
            # source policies or underlying private source rows.
            if not c.execute(text('SELECT public.kw_company_channel_allowed(:id)'),{'id':r['id']}).scalar_one():continue
        elif not claim_allowed(c,r):continue
        try:
            v=json.loads(r['value_json'])
            if v.get('owner')!='company' or v.get('published') is not True:continue
            kind,val=v.get('kind'),v.get('value','')
            if kind in {'department_phone','switchboard'} and re.fullmatch(r'\+353[1-9]\d{6,8}',val) and not re.match(r'\+3538',val):pass
            elif kind in {'department_email','general_email'} and re.fullmatch(r'(?:finance|accounts|operations|info|sales|reception|office|contact|enquiries)@[a-zA-Z0-9.-]+\.[A-Za-z]{2,}',val,re.I):pass
            elif kind=='contact_page':
                p=urlsplit(val)
                if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443) or p.query or p.fragment:continue
            else:continue
            opts.append({'kind':kind,'value':val,'evidence_id':r['id'],'observed_at':r['observed_at'],'locator':r['locator'],'owner':'company'})
        except (ValueError,TypeError,AttributeError):continue
    order={'department_phone':0,'department_email':1,'switchboard':2,'general_email':3,'contact_page':4}
    return sorted(opts,key=lambda x:(order[x['kind']],x['evidence_id']))[:5]

def step(store,actor,ident):
    with store.engine.begin() as c:
        lock(c,actor);r=find_request(c,actor,ident)
        if r['state'] not in {'queued','running'}:return
        body=LeadRequest.model_validate_json(r['request_json'])
        # Refresh prior results at each checkpoint. Keep no stale qualified count.
        kept=c.execute(select(results.c.entity_id,results.c.status_at_discovery).where(results.c.request_id==ident)).all()
        counts={'qualified':0,'provisional':0}
        for eid,_ in kept:
            e=c.execute(select(entities).where(entities.c.id==eid)).mappings().first()
            fresh=candidate(store,c,e,body) if e else None
            if not fresh:c.execute(results.delete().where(results.c.request_id==ident,results.c.entity_id==eid));continue
            kind='qualified' if fresh['qualification']['status']=='qualified' else 'provisional'
            counts[kind]+=1
            c.execute(results.update().where(results.c.request_id==ident,results.c.entity_id==eid).values(status_at_discovery=kind))
        q=select(entities).where(entities.c.kind.in_(ACCOUNT_KINDS),entities.c.id>r['cursor'],~entities.c.id.in_(select(suppressions.c.entity_id)))
        if body.account_ids:q=q.where(entities.c.id.in_(body.account_ids))
        if body.only_new:
            previous=select(results.c.entity_id).join(requests,requests.c.id==results.c.request_id).where(requests.c.actor==actor,requests.c.id!=ident)
            q=q.where(~entities.c.id.in_(previous))
        rows=list(c.execute(q.order_by(entities.c.id).limit(BATCH)).mappings())
        scanned=r['scanned'];cursor=r['cursor']
        for row in rows:
            if counts['qualified']>=body.count or scanned>=MAX_SCANNED:break
            scanned+=1;cursor=row['id'];item=candidate(store,c,row,body)
            if not item:continue
            kind='qualified' if item['qualification']['status']=='qualified' else 'provisional'
            if counts[kind]>=body.count:continue
            c.execute(results.insert().values(request_id=ident,entity_id=row['id'],status_at_discovery=kind));counts[kind]+=1
        done=counts['qualified']>=body.count or scanned>=MAX_SCANNED or len(rows)<BATCH
        c.execute(update(requests).where(requests.c.id==ident).values(state='completed' if done else 'running',cursor=cursor,scanned=scanned,updated_at=now()))

def change(store,actor,ident,action):
    with store.engine.begin() as c:
        lock(c,actor);r=find_request(c,actor,ident)
        if action=='cancel' and r['state'] in {'queued','running'}:state='cancelled'
        elif action=='resume' and r['state']=='cancelled':state='queued'
        else:raise ValueError('Invalid state transition')
        c.execute(update(requests).where(requests.c.id==ident).values(state=state,updated_at=now()))

def status(store,actor,ident):
    with store.engine.connect() as c:
        r=find_request(c,actor,ident);body=LeadRequest.model_validate_json(r['request_json'])
        out={'qualified':[],'provisional':[]}
        for e in c.execute(select(entities).join(results,results.c.entity_id==entities.c.id).where(results.c.request_id==ident).order_by(entities.c.id)).mappings():
            item=candidate(store,c,e,body)
            if not item:continue
            item['contacts']=fallback(store,c,item['id']) if 'company_channel' in body.target_fields else []
            item['people_status']='named_contact_processing_disabled'
            item['linkedin_status']='unavailable'
            item['requested_titles']=body.title_ids
            out['qualified' if item['qualification']['status']=='qualified' else 'provisional'].append(item)
        return {'id':ident,'state':r['state'],'scanned':r['scanned'],'target':body.count,'qualified':out['qualified'][:body.count],'provisional':out['provisional'][:body.count],'mode':'existing_graph_only','live_discovery':False,'paid_requests':0,'requested_title_ids':body.title_ids,'custom_titles':body.custom_titles,'match_mode':body.match_mode}
)
    department:list[Literal['finance','exec','ops','it','supply','commercial']]=Field(default_factory=list,max_length=6)
    seniority:list[Literal['c_suite','director','head','manager','owner','professional']]=Field(default_factory=list,max_length=6)
    location:Literal['IE']='IE'
    company_size:tuple[int,int]=(20,249)
    target_fields:list[Literal['role','profile','email','phone','company_channel','company_profile']]=Field(default_factory=lambda:['role','profile','email','phone','company_channel','company_profile'],min_length=1,max_length=6)
    free_only:bool=True
    account_ids:list[str]=Field(default_factory=list,max_length=100)
    only_new:bool=True
    include_provisional:bool=True
    request_key:str=Field(min_length=8,max_length=80,pattern=r'^[A-Za-z0-9_-]+$')
    @model_validator(mode='after')
    def valid(self):
        if not all(t in CONCEPTS for t in self.title_ids) or any(not 1<=len(t.strip())<=100 for t in self.custom_titles):
            raise ValueError('Invalid title selection')
        if any(not isinstance(i,str) or not re.fullmatch(r'[a-z_]+:[a-f0-9]{32}',i) for i in self.account_ids):raise ValueError('Invalid account ID')
        if not self.title_ids and not self.custom_titles:raise ValueError('Select a target title')
        self.sectors=sorted(set(self.sectors)); self.title_ids=sorted(set(self.title_ids));self.custom_titles=sorted(set(t.strip() for t in self.custom_titles))
        return self

def lock(c,actor):
    if c.dialect.name=='postgresql':
        # The same actor's requests serialize even when different tabs submit.
        c.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:actor, 48117))'),{'actor':actor})
    elif c.dialect.name=='sqlite':c.exec_driver_sql('BEGIN IMMEDIATE')
    else:raise RuntimeError('Unsupported backend')

def find_request(c,actor,ident):
    row=c.execute(select(requests).where(requests.c.id==ident,requests.c.actor==actor)).mappings().first()
    if not row:raise KeyError('Request unavailable')
    return dict(row)

def submit(store,actor,body):
    ident=key('lead_request',[actor,body.request_key])
    value=body.model_dump_json()
    with store.engine.begin() as c:
        lock(c,actor)
        prior=c.execute(select(requests).where(requests.c.id==ident)).mappings().first()
        if prior:
            if prior['request_json']!=value:raise ValueError('Request key already used with different parameters')
            return ident
        if c.execute(select(func.count()).select_from(requests).where(requests.c.actor==actor,requests.c.state.in_(['queued','running']))).scalar_one()>=3:
            raise ValueError('Finish or cancel an existing request')
        c.execute(requests.insert().values(id=ident,actor=actor,request_json=value,state='queued',cursor='',scanned=0,created_at=now(),updated_at=now()))
    return ident

def candidate(store,c,row,body):
    ident=row['id']
    if store.blocked(c,ident):return None
    evidence=list(c.execute(select(claims).where(claims.c.subject_id==ident,
        claims.c.predicate.in_(['registry_observation','qualification_evidence','description','technology','business_event']),
        claims.c.status.in_(['accepted','observed']))).mappings())
    sectors=set();terms=[row['label']]; evidence_ids=[];unknown_activity=False;other_modern_activity=False
    for r in evidence:
        if r['status']=='accepted' and not current(r):continue
        v=json.loads(r['value_json'])
        if r['predicate']=='registry_observation' and isinstance(v,dict):
            if str(v.get('status','')).casefold()!='normal':continue
            if v.get('sector_candidate') in SECTORS:sectors.add(v['sector_candidate']);evidence_ids.append(r['id'])
            elif 'nace_rev2' in v and not v['nace_rev2']:unknown_activity=True;evidence_ids.append(r['id'])
            elif v.get('nace_rev2'):other_modern_activity=True
        elif r['predicate']=='qualification_evidence' and current(r) and isinstance(v,dict):
            if v.get('sector') in SECTORS and v.get('country')=='IE':sectors.add(v['sector']);evidence_ids.append(r['id'])
        elif current(r) and isinstance(v,str):terms.append(v[:2000])
    explicit_unknown=bool(ident in body.account_ids and body.include_provisional and unknown_activity and not sectors and not other_modern_activity)
    if not sectors.intersection(body.sectors) and not explicit_unknown:return None
    q=tokens(body.query)
    if q and not q.issubset(tokens(' '.join(terms)+' '+' '.join(sectors))):return None
    a=assessment_for(store,c,ident)
    if a['status'] in {'ineligible','suppressed'}:return None
    if explicit_unknown and a['status']=='qualified':a={'status':'provisional','reasons':['registry activity unknown; independent sector review required']}
    if a['status']!='qualified' and not body.include_provisional:return None
    return {'id':ident,'company':row['label'],'qualification':a,'sector_candidates':sorted(sectors),'evidence_ids':evidence_ids}

def fallback(store,c,ident):
    """Only accepted company-owned channels, never personal phones/emails."""
    opts=[]
    for r in c.execute(select(claims).where(claims.c.subject_id==ident,claims.c.object_id.is_(None),claims.c.predicate=='business_channel',claims.c.status=='accepted')).mappings():
        if not current(r) or r['origin_status']=='inferred':continue
        try:
            age=(datetime.now(timezone.utc)-datetime.fromisoformat(r['observed_at'])).days
            v=json.loads(r['value_json'])
            if age<0 or age>60 or v.get('owner')!='company' or v.get('published') is not True:continue
            kind,val=v.get('kind'),v.get('value','')
            if kind in {'department_phone','switchboard'} and re.fullmatch(r'\+353[1-9]\d{6,8}',val) and not re.match(r'\+3538',val):pass
            elif kind in {'department_email','general_email'} and re.fullmatch(r'(?:finance|accounts|operations|info|sales|reception|office|contact|enquiries)@[a-zA-Z0-9.-]+\.[A-Za-z]{2,}',val,re.I):pass
            elif kind=='contact_page':
                p=urlsplit(val)
                if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443) or p.query or p.fragment:continue
            else:continue
            opts.append({'kind':kind,'value':val,'evidence_id':r['id'],'observed_at':r['observed_at'],'locator':r['locator'],'owner':'company'})
        except (ValueError,TypeError,AttributeError):continue
    order={'department_phone':0,'department_email':1,'switchboard':2,'general_email':3,'contact_page':4}
    return sorted(opts,key=lambda x:(order[x['kind']],x['evidence_id']))[:5]

def step(store,actor,ident):
    with store.engine.begin() as c:
        lock(c,actor);r=find_request(c,actor,ident)
        if r['state'] not in {'queued','running'}:return
        body=LeadRequest.model_validate_json(r['request_json'])
        # Refresh prior results at each checkpoint. Keep no stale qualified count.
        kept=c.execute(select(results.c.entity_id,results.c.status_at_discovery).where(results.c.request_id==ident)).all()
        counts={'qualified':0,'provisional':0}
        for eid,_ in kept:
            e=c.execute(select(entities).where(entities.c.id==eid)).mappings().first()
            fresh=candidate(store,c,e,body) if e else None
            if not fresh:c.execute(results.delete().where(results.c.request_id==ident,results.c.entity_id==eid));continue
            kind='qualified' if fresh['qualification']['status']=='qualified' else 'provisional'
            counts[kind]+=1
            c.execute(results.update().where(results.c.request_id==ident,results.c.entity_id==eid).values(status_at_discovery=kind))
        q=select(entities).where(entities.c.kind.in_(ACCOUNT_KINDS),entities.c.id>r['cursor'],~entities.c.id.in_(select(suppressions.c.entity_id)))
        if body.account_ids:q=q.where(entities.c.id.in_(body.account_ids))
        if body.only_new:
            previous=select(results.c.entity_id).join(requests,requests.c.id==results.c.request_id).where(requests.c.actor==actor,requests.c.id!=ident)
            q=q.where(~entities.c.id.in_(previous))
        rows=list(c.execute(q.order_by(entities.c.id).limit(BATCH)).mappings())
        scanned=r['scanned'];cursor=r['cursor']
        for row in rows:
            if counts['qualified']>=body.count or scanned>=MAX_SCANNED:break
            scanned+=1;cursor=row['id'];item=candidate(store,c,row,body)
            if not item:continue
            kind='qualified' if item['qualification']['status']=='qualified' else 'provisional'
            if counts[kind]>=body.count:continue
            c.execute(results.insert().values(request_id=ident,entity_id=row['id'],status_at_discovery=kind));counts[kind]+=1
        done=counts['qualified']>=body.count or scanned>=MAX_SCANNED or len(rows)<BATCH
        c.execute(update(requests).where(requests.c.id==ident).values(state='completed' if done else 'running',cursor=cursor,scanned=scanned,updated_at=now()))

def change(store,actor,ident,action):
    with store.engine.begin() as c:
        lock(c,actor);r=find_request(c,actor,ident)
        if action=='cancel' and r['state'] in {'queued','running'}:state='cancelled'
        elif action=='resume' and r['state']=='cancelled':state='queued'
        else:raise ValueError('Invalid state transition')
        c.execute(update(requests).where(requests.c.id==ident).values(state=state,updated_at=now()))

def status(store,actor,ident):
    with store.engine.connect() as c:
        r=find_request(c,actor,ident);body=LeadRequest.model_validate_json(r['request_json'])
        out={'qualified':[],'provisional':[]}
        for e in c.execute(select(entities).join(results,results.c.entity_id==entities.c.id).where(results.c.request_id==ident).order_by(entities.c.id)).mappings():
            item=candidate(store,c,e,body)
            if not item:continue
            item['contacts']=fallback(store,c,item['id'])
            item['people_status']='named_contact_processing_disabled'
            item['linkedin_status']='unavailable'
            item['requested_titles']=body.title_ids
            out['qualified' if item['qualification']['status']=='qualified' else 'provisional'].append(item)
        return {'id':ident,'state':r['state'],'scanned':r['scanned'],'target':body.count,'qualified':out['qualified'][:body.count],'provisional':out['provisional'][:body.count],'mode':'existing_graph_only','live_discovery':False,'paid_requests':0,'requested_title_ids':body.title_ids,'custom_titles':body.custom_titles,'match_mode':body.match_mode}
