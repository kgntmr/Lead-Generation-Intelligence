"""Validate complete KLI archive and reconcile graph alongside the sales receipt."""
import hashlib,io,json,re,sqlite3,zipfile
from urllib.parse import urlsplit
from sqlalchemy import select
from . import market_research_store as m
from .store import now
from .sales_drive_bundle import MAX_BYTES,sha

NAME=re.compile(r'kli-market-v([1-9][0-9]{0,9})-([0-9a-f]{64})\.zip\Z')
RELATIONS={'candidate_role':'research_role','co_director_with':'co_director_with','co_listed_leadership_with':'co_listed_leadership_with','co_founded_with':'co_founded_with','co_leads_with':'co_leads_with','worked_with':'worked_with','transaction_counterpart_with':'transaction_counterpart_with','succeeded':'succeeded','market_company_link':'company_relationship','documented_project':'documented_project','subsidiary':'subsidiary','association_member':'association_member','erp_partner':'erp_partner','parent_company':'parent_company','group_member_of':'group_member_of','distributor':'distributor','supplier':'supplier','acquired_by':'acquired_by','commercial_partner':'commercial_partner','group_membership':'group_membership','reports_to':'research_reports_to','reported_to':'research_reports_to','collaborated_with':'research_collaboration'}
UNDIRECTED={'documented_project','co_director_with','co_listed_leadership_with','co_founded_with','co_leads_with','worked_with','transaction_counterpart_with','research_collaboration'}

def parse(name,archive):
    match=NAME.fullmatch(name)
    if not match or len(archive)>MAX_BYTES or sha(archive)!=match[2]:raise ValueError('Full graph identity mismatch')
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        if sorted(z.namelist())!=['SHA256','market.sqlite','runs.json'] or sum(i.file_size for i in z.infolist())>MAX_BYTES:raise ValueError('Full graph archive format')
        data=z.read('market.sqlite')
        if sha(data)!=z.read('SHA256').decode().strip():raise ValueError('Full graph checksum mismatch')
        json.loads(z.read('runs.json'))
    c=sqlite3.connect(':memory:');c.row_factory=sqlite3.Row
    try:
        c.deserialize(data);c.execute('PRAGMA trusted_schema=OFF');c.execute('PRAGMA query_only=ON')
        if c.execute('PRAGMA application_id').fetchone()[0]!=0x4B4C4931 or [tuple(r) for r in c.execute('PRAGMA integrity_check')]!=[('ok',)] or c.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Full graph integrity failure')
        # Only known ordinary tables, no views or virtual tables. Raw archive is data only.
        expected={'entities','claims','sources','snapshots','suppressions','market_profiles','market_segments','market_events'}
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if tables!=expected:raise ValueError('Unexpected graph schema')
        entities={r['id']:dict(r) for r in c.execute('SELECT * FROM entities')}
        if any(r['kind'] not in ('research_person','research_company') for r in entities.values()):raise ValueError('Unknown graph entity kind')
        rows=[];titles={}
        for r in c.execute('SELECT * FROM claims ORDER BY id'):
            raw=dict(r);v=json.loads(r['value_json']);v=v if isinstance(v,dict) else {};basis=v.get('basis') or 'unspecified';basis=basis if isinstance(basis,str) and len(basis)<=32 else 'unspecified';p=r['predicate'];rel=RELATIONS.get(p)
            if not r['object_id'] or r['subject_id']==r['object_id'] or r['status'] not in ('accepted','observed','pending') or basis in ('predicted','conflicting','hypothesis'):rel=None
            if rel and p!='candidate_role':
                expected_person=p in RELATIONS and p not in ('market_company_link','erp_partner','parent_company','group_member_of','distributor','supplier','acquired_by','commercial_partner','group_membership','documented_project','subsidiary','association_member')
                if expected_person and not all(entities[i]['kind']=='research_person' for i in (r['subject_id'],r['object_id'])):rel=None
                if not expected_person and not all(entities[i]['kind']=='research_company' for i in (r['subject_id'],r['object_id'])):rel=None
            if rel=='company_relationship' and isinstance(v.get('reported'),dict):
                rel={'erp_partner':'erp_partner','distributor':'distributor','documented_project':'documented_project','parent':'parent_company','subsidiary':'subsidiary','association_member':'association_member','supplier':'supplier'}.get(v['reported'].get('type'),'company_relationship')
            if rel=='research_role' and not (entities[r['subject_id']]['kind']=='research_person' and entities[r['object_id']]['kind']=='research_company'):rel=None
            if rel=='research_role' and basis in ('observed','corroborated') and isinstance(v.get('title'),str):
                rank=(str(v.get('checked') or ''),r['id']);old=titles.get(r['subject_id'])
                if old is None or rank>old[0]:titles[r['subject_id']]=(rank,v['title'][:240])
            try:host=urlsplit(r['locator']).hostname or 'Recorded source'
            except (ValueError,TypeError):host='Recorded source'
            rows.append({'id':r['id'],'subject_id':r['subject_id'],'object_id':r['object_id'],'predicate':p,'status':r['status'],'basis':basis,'relation_kind':rel,'directed':rel not in UNDIRECTED,'source_host':host,'checked':str(v.get('checked') or '')[:40] or None,'period':str(v.get('as_of') or '')[:500] or None,'payload_json':json.dumps(raw,ensure_ascii=False,sort_keys=True)})
        nodes=[{'id':i,'kind':r['kind'],'label':r['label'],'title':titles.get(i,(None,'Research identity'))[1] if r['kind']=='research_person' else 'Research company','payload_json':json.dumps(r,ensure_ascii=False,sort_keys=True)} for i,r in entities.items()]
        # Exact latest classification; unknowns stay null, and no inferred point values.
        segments={}
        for company,data in c.execute('SELECT company,data FROM market_segments ORDER BY revision'):
            val=json.loads(data)
            if isinstance(val,dict):segments[company]=val
        def bounds(val,maximum):
            if isinstance(val,list) and len(val)==2 and type(val[0]) is int and 0<=val[0]<=maximum and (val[1] is None or (type(val[1]) is int and val[0]<=val[1]<=maximum)):return val
            return [None,None]
        for n in nodes:
            seg=segments.get(n['id'],{}) if n['kind']=='research_company' else {}
            tags=list(dict.fromkeys(x.strip() for x in seg.get('industries',[]) if isinstance(x,str) and 0<len(x.strip())<=120 and '|' not in x)) if isinstance(seg.get('industries'),list) else []
            el,eh=bounds(seg.get('employees'),2**31-1);rl,rh=bounds(seg.get('revenue_eur'),2**63-1)
            n.update(industry=tags[0] if tags else '',industry_tags='|'+'|'.join(t.casefold() for t in tags)+'|',employees_low=el,employees_high=eh,revenue_low=rl,revenue_high=rh,classification_json=json.dumps({k:seg[k] for k in ('industries','subindustry','checked','sources') if k in seg},ensure_ascii=False))
        counts={'people':sum(r['kind']=='research_person' for r in nodes),'companies':sum(r['kind']=='research_company' for r in nodes),'claims':len(rows),'relationship_claims':sum(bool(r['relation_kind']) for r in rows)}
        return {'version':int(match[1]),'digest':match[2],'archive':archive,'nodes':nodes,'claims':rows,'counts':counts}
    finally:c.close()

def write(c,snapshot,version,fingerprint):
    if snapshot['version']!=version or snapshot['digest']!=fingerprint:raise ValueError('Graph/sales identity mismatch')
    previous=c.execute(select(m.versions).order_by(m.versions.c.version.desc()).limit(1)).mappings().first()
    if previous and previous['version']==version and previous['digest']==fingerprint:return 'already_imported'
    if previous and previous['version']>=version:raise ValueError('Stale or conflicting research version')
    if c.execute(select(m.versions.c.version).where(m.versions.c.digest==fingerprint)).first():raise ValueError('Duplicate graph under different version')
    c.execute(m.versions.insert().values(version=version,digest=fingerprint,counts_json=json.dumps(snapshot['counts'],sort_keys=True),imported_at=now()))
    c.execute(m.archives.insert().values(version=version,archive=snapshot['archive']))
    if c.dialect.name=='postgresql':from sqlalchemy.dialects.postgresql import insert
    elif c.dialect.name=='sqlite':from sqlalchemy.dialects.sqlite import insert
    else:raise ValueError('Unsupported graph store')
    for table,key in [(m.nodes,'nodes'),(m.claims,'claims')]:
        for row in snapshot[key]:
            values={**row,'version':version};stmt=insert(table).values(**values)
            c.execute(stmt.on_conflict_do_update(index_elements=[table.c.id],set_={k:stmt.excluded[k] for k in values if k!='id'}))
    return 'imported'
