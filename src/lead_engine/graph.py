from __future__ import annotations
import json
from datetime import datetime,timezone
import networkx as nx
from sqlalchemy import select
from .store import entities, claims, snapshots, sources, suppressions

COMPANY_RELATIONS={'supplies','distributes_for','part_of','operates_as','represents_buying_account'}
def project(store,c,root_id=None,max_claims=5000):
    if max_claims<1 or max_claims>100000:raise ValueError('Invalid projection limit')
    hidden=set(c.execute(select(suppressions.c.entity_id)).scalars())
    g=nx.MultiDiGraph()
    q=select(claims,snapshots.c.source_id,sources.c.url,snapshots.c.sha256).join(snapshots,claims.c.snapshot_id==snapshots.c.id).join(sources,snapshots.c.source_id==sources.c.id).where(claims.c.status.in_(['observed','accepted','pending','inferred']))
    if root_id:q=q.where((claims.c.subject_id==root_id)|(claims.c.object_id==root_id))
    records=list(c.execute(q.order_by(claims.c.id).limit(max_claims+1)).mappings())
    g.graph.update(truncated=len(records)>max_claims,projection_limit=max_claims)
    for r in records[:max_claims]:
        if r['subject_id'] in hidden or r['object_id'] in hidden:continue
        for ident in (r['subject_id'],r['object_id']):
            if ident and ident not in g:
                obj=c.execute(select(entities).where(entities.c.id==ident)).mappings().one()
                g.add_node(ident,kind=obj['kind'],label=obj['label'])
        g.add_node(r['id'],kind='claim',label=r['predicate'],status=r['status'],value=r['value_json'],observed_at=r['observed_at'],locator=r['locator'])
        g.add_edge(r['subject_id'],r['id'],relation='HAS_CLAIM')
        if r['object_id']:g.add_edge(r['id'],r['object_id'],relation='CLAIMS_OBJECT')
        g.add_node(r['snapshot_id'],kind='snapshot',label=r['sha256']);g.add_edge(r['id'],r['snapshot_id'],relation='SUPPORTED_BY')
        sid='source:'+r['source_id'];g.add_node(sid,kind='source',label=r['source_id'],url=r['url']);g.add_edge(r['snapshot_id'],sid,relation='PUBLISHED_BY')
    return g

def company_neighbors(store,c,root,max_depth=2,max_new=10):
    if not 0<=max_depth<=2 or not 1<=max_new<=100:raise ValueError('Invalid expansion budget')
    if store.blocked(c,root):return []
    seen={root};frontier={root};result=[]
    for depth in range(1,max_depth+1):
        new=set()
        for r in c.execute(select(claims).where(claims.c.status=='accepted',claims.c.predicate.in_(COMPANY_RELATIONS),claims.c.subject_id.in_(frontier))).mappings():
            from .intelligence import current
            if not current(r):continue
            dest=r['object_id']
            if not dest or dest in seen or store.blocked(c,dest):continue
            kind=c.execute(select(entities.c.kind).where(entities.c.id==dest)).scalar_one()
            if kind not in {'legal_entity','trading_business','buying_account'}:continue
            seen.add(dest);new.add(dest);result.append({'entity_id':dest,'depth':depth,'via_claim':r['id']})
            if len(result)>=max_new:return result
        frontier=new
        if not frontier:break
    return result

def export_graph(g,path):
    from pathlib import Path
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.suffix=='.graphml':nx.write_graphml(g,path)
    else:path.write_text(json.dumps(nx.node_link_data(g,edges='edges'),ensure_ascii=False,indent=2),encoding='utf-8')
