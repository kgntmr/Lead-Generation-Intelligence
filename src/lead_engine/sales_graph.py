"""Owner graph over the private, single-workspace sales projection.

No contact values, raw claim tables, guessed links or activity notes are read.
Queries are bounded; search terms and IDs are POST bodies, never URLs.
"""
from datetime import date, timedelta
import json
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, literal, or_, select, union_all
from . import sales_store as s
from .store import digest, now

MANUAL={'referred_by':True,'reports_to':True,'collaborates_with':False,'co_engaged':False,'shared_thread':False}
TYPES=('works_at','assigned_to','contacted_by',*MANUAL)
MAX_NODES=150
MAX_EDGES=300

class Body(BaseModel):
    model_config=ConfigDict(extra='forbid')
class Search(Body):
    q:str=Field(default='',max_length=120)
class GraphQuery(Body):
    focus:str|None=Field(default=None,max_length=100)
    hops:Literal[1,2,'full']='full'
    offset:int=Field(default=0,ge=0,le=50000)
    companies:bool=True
    types:list[Literal['works_at','assigned_to','contacted_by','referred_by','reports_to','collaborates_with','co_engaged','shared_thread']]=Field(default_factory=lambda:list(TYPES),max_length=len(TYPES))
class Connection(Body):
    source:str=Field(max_length=100)
    target:str=Field(max_length=100)
    kind:Literal['referred_by','reports_to','collaborates_with','co_engaged','shared_thread']
    strength:int=Field(default=1,ge=1,le=5)
    provenance:str=Field(min_length=3,max_length=500)
    expected_version:int=Field(default=0,ge=0)
    active:bool=True
class History(Body):
    id:str=Field(min_length=1,max_length=80)

def public_id(ident):
    return 'stakeholder:'+digest(ident)[:32] if ident.startswith('member:') else ident

def blocked(col):return ~col.in_(select(s.blocks.c.id))

def eligible():
    a,p=s.accounts,s.contacts
    return select(p.c.id,p.c.person_id,p.c.account_id,p.c.name,p.c.title,p.c.evidence_json).join(a,a.c.id==p.c.account_id).where(
        a.c.active.is_(True),p.c.active.is_(True),p.c.expires_on>=s.today(),
        p.c.source_version.in_(select(s.imports.c.version).where(s.imports.c.reconciled_at >= (date.today()-timedelta(days=7)).isoformat())),
        blocked(a.c.id),blocked(p.c.id),blocked(p.c.person_id)).cte('graph_eligible')

def catalog(u,p):
    a,m=s.accounts,s.members
    # One stable person ID per professional, regardless of number of channels.
    people=select(p.c.person_id.label('id'),func.min(p.c.name).label('label'),literal('person').label('kind'),func.min(p.c.title).label('subtitle'),func.min(p.c.account_id).label('account_id')).group_by(p.c.person_id)
    companies=select(a.c.id,a.c.label,literal('company'),a.c.stage,a.c.id).where(a.c.active.is_(True),blocked(a.c.id))
    team=select((literal('member:')+m.c.subject),m.c.label,literal('stakeholder'),literal('Sales representative'),literal(None)).where(m.c.active.is_(True),m.c.subject!=u['sub'])
    owner=select(literal('member:'+u['sub']),literal('Workspace owner'),literal('stakeholder'),literal('Owner'),literal(None))
    return union_all(people,companies,team,owner).cte('graph_nodes')

def latest_manual():
    t=s.graph_connections
    rev=select(t.c.id,func.max(t.c.version).label('version')).group_by(t.c.id).subquery()
    return select(t).join(rev,and_(t.c.id==rev.c.id,t.c.version==rev.c.version)).where(t.c.active.is_(True)).cte('graph_manual')

def edge_catalog(p,n):
    a,act=s.accounts,s.activities
    # Role evidence only: no named email, phone or raw contact value in the projection.
    work=select(p.c.person_id.label('source'),p.c.account_id.label('target'),literal('works_at').label('kind'),literal(1).label('weight'),func.max(p.c.evidence_json).label('proof'),literal('').label('at'),literal('').label('manual_id'),literal(0).label('version')).group_by(p.c.person_id,p.c.account_id)
    assigned=select(a.c.id,literal('member:')+a.c.assignee,literal('assigned_to'),literal(1),literal('Account assignment'),a.c.updated_at,literal(''),literal(0)).where(a.c.assignee.is_not(None),a.c.active.is_(True),blocked(a.c.id))
    # Recorded activity references a specific eligible contact; a shared account alone is not a relationship.
    activity=select(p.c.person_id,literal('member:')+act.c.actor,literal('contacted_by'),func.count(),literal('Recorded contact activity'),func.max(act.c.at),literal(''),literal(0)).join(act,and_(act.c.contact_id==p.c.id,act.c.account_id==p.c.account_id)).where(act.c.kind=='contact').group_by(p.c.person_id,act.c.actor)
    t=latest_manual()
    manual=select(t.c.source,t.c.target,t.c.kind,t.c.strength,t.c.provenance,t.c.at,t.c.id,t.c.version)
    all_edges=union_all(work,assigned,activity,manual).cte('graph_edges')
    src=n.alias('source_node');dst=n.alias('target_node')
    return select(all_edges).join(src,src.c.id==all_edges.c.source).join(dst,dst.c.id==all_edges.c.target).cte('graph_valid_edges')

def internal_ids(c,n,ids):
    # Opaque stakeholder handles do not reveal identity-provider subject strings.
    result={i:i for i in ids if not i.startswith(('stakeholder:','member:'))}
    requested={i for i in ids if i.startswith('stakeholder:')}
    if requested:
        for (ident,) in c.execute(select(n.c.id).where(n.c.kind=='stakeholder')):
            if public_id(ident) in requested:result[public_id(ident)]=ident
    return result

def node(row):
    return {'id':public_id(row['id']),'label':row['label'],'kind':row['kind'],'subtitle':row['subtitle'],'account_id':row['account_id']}

def edge(row):
    kind=row['kind'];proof=row['proof'];source={'kind':'owner recorded' if row['manual_id'] else 'sales projection','detail':proof}
    if kind=='works_at':
        try:
            r=json.loads(proof).get('role',{});url=urlsplit(r.get('source',''))
            source={'kind':'published role evidence','detail':url.hostname or 'Role evidence recorded','checked':r.get('checked'),'period':r.get('period'),'basis':r.get('basis')}
        except (ValueError,TypeError,AttributeError):source={'kind':'sales projection','detail':'Attributed employer record'}
    return {'id':row['manual_id'] or digest([row['source'],row['target'],kind])[:32], 'source':public_id(row['source']),'target':public_id(row['target']),'kind':kind,'directed':MANUAL.get(kind,True),'weight':row['weight'],'provenance':source,'at':row['at'] or None,'manual':bool(row['manual_id']),'version':row['version']}

def graph(c,u,body):
    p=eligible();n=catalog(u,p);e=edge_catalog(p,n)
    base=select(n).where(n.c.kind!='company' if not body.companies else literal(True))
    edge_base=select(e).where(e.c.kind.in_(body.types))
    if not body.companies:edge_base=edge_base.where(~e.c.kind.in_(('works_at','assigned_to')))
    focus=internal_ids(c,n,[body.focus]).get(body.focus) if body.focus else None
    if body.focus and (not focus or not c.execute(base.where(n.c.id==focus)).first()):raise HTTPException(404,'Graph node unavailable')
    next_offset=None
    if body.hops=='full':
        rows=c.execute(base.where(n.c.kind=='person').order_by(n.c.label,n.c.id).offset(body.offset).limit(41)).mappings().all()
        selected={r['id'] for r in rows[:40]}
        if len(rows)>40:next_offset=body.offset+40
        if focus:selected.add(focus)
        if not selected and not body.offset:
            selected=set(c.execute(select(n.c.id).where(n.c.kind=='stakeholder').limit(20)).scalars())
        iterations=2
    else:
        if not focus:raise HTTPException(422,'Choose a focus person first')
        selected={focus};iterations=body.hops
    frontier=set(selected);truncated=False
    for _ in range(iterations):
        if not frontier:break
        rows=c.execute(edge_base.where(or_(e.c.source.in_(frontier),e.c.target.in_(frontier))).order_by(e.c.kind,e.c.source,e.c.target).limit(MAX_EDGES+1)).mappings().all()
        if len(rows)>MAX_EDGES:truncated=True
        fresh=set()
        for r in rows[:MAX_EDGES]:
            for id_ in (r['source'],r['target']):
                if id_ not in selected:
                    if len(selected)>=MAX_NODES:truncated=True;continue
                    selected.add(id_);fresh.add(id_)
        frontier=fresh
    nodes=[node(r) for r in c.execute(base.where(n.c.id.in_(selected)).order_by(n.c.kind,n.c.label,n.c.id)).mappings()]
    allowed={r['id'] for r in nodes}
    refs=c.execute(edge_base.where(e.c.source.in_(selected),e.c.target.in_(selected)).order_by(e.c.kind,e.c.source,e.c.target).limit(MAX_EDGES+1)).mappings().all()
    truncated=truncated or len(refs)>MAX_EDGES
    edges=[edge(r) for r in refs[:MAX_EDGES] if public_id(r['source']) in allowed and public_id(r['target']) in allowed]
    return {'nodes':nodes,'edges':edges,'next':next_offset,'truncated':truncated,'offset':body.offset,'focus':body.focus}

def attach(app,store,admin,log):
    @app.post('/v1/sales/graph/search')
    def search(body:Search,u=Depends(admin)):
        with s.transaction(store,u) as c:
            n=catalog(u,eligible());q=body.q.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
            filt=or_(n.c.label.ilike('%'+q+'%',escape='\\'),n.c.subtitle.ilike('%'+q+'%',escape='\\'))
            return {'items':[node(r) for r in c.execute(select(n).where(filt).order_by(n.c.kind,n.c.label,n.c.id).limit(20)).mappings()]}
    @app.post('/v1/sales/graph/query')
    def query(body:GraphQuery,u=Depends(admin)):
        with s.transaction(store,u) as c:return graph(c,u,body)
    @app.post('/v1/sales/graph/connection')
    def connection(body:Connection,u=Depends(admin)):
        with s.transaction(store,u,write=True) as c:
            n=catalog(u,eligible());ids=internal_ids(c,n,[body.source,body.target]);a=ids.get(body.source);b=ids.get(body.target)
            if not a or not b or a==b:raise HTTPException(422,'Choose two different people')
            valid=c.execute(select(n.c.id).where(n.c.id.in_([a,b]),n.c.kind.in_(['person','stakeholder']))).all()
            if len(valid)!=2:raise HTTPException(404,'Graph person unavailable')
            if not MANUAL[body.kind]:a,b=sorted((a,b))
            ident='graph:'+digest([a,b,body.kind])[:32];t=s.graph_connections
            previous=c.execute(select(t).where(t.c.id==ident).order_by(t.c.version.desc()).limit(1)).mappings().first()
            v=previous['version'] if previous else 0
            if v!=body.expected_version:raise HTTPException(409,'Connection changed; refresh and try again')
            if not body.active and not previous:raise HTTPException(404,'Connection unavailable')
            proof=body.provenance.strip()
            if len(proof)<3:raise HTTPException(422,'Document a source or context')
            c.execute(t.insert().values(id=ident,version=v+1,source=a,target=b,kind=body.kind,strength=body.strength,provenance=proof,active=body.active,at=now()))
            log(c,u,'graph_connection',ident,'Owner connection revision')
            return {'id':ident,'version':v+1,'active':body.active}
    @app.post('/v1/sales/graph/history')
    def history(body:History,u=Depends(admin)):
        with s.transaction(store,u) as c:
            n=catalog(u,eligible());t=s.graph_connections
            available=select(n.c.id)
            rows=c.execute(select(t).where(t.c.id==body.id,t.c.source.in_(available),t.c.target.in_(available)).order_by(t.c.version.desc()).limit(25)).mappings()
            return {'items':[{k:r[k] for k in ('version','strength','provenance','at','active')} for r in rows]}
