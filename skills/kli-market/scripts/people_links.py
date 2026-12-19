"""Scoped, evidence-attributed professional people edges. Offline; no inferred acquaintance."""
import json,re
from collections import Counter
from urllib.parse import urlsplit
DIRECT={
 'co_founded_with':{'founding_statement'},
 'co_leads_with':{'joint_leadership_statement'},
 'co_director_with':{'director_register','joint_directorship_listing'},
 'worked_with':{'explicit_business_collaboration'},
 'reports_to':{'explicit_reporting_line'},
 'succeeded':{'explicit_succession','director_change_record'},
 'transaction_counterpart_with':{'named_transaction_roles'},
}
CONTEXT={'co_listed_leadership_with':{'named_leadership_listing'},
         'shared_project_context_with':{'named_project_participation'}}
TYPES={**DIRECT,**CONTEXT}
ASYMMETRIC={'reports_to','succeeded'}
BASES={'observed','corroborated','historical','conflicting'}
ACTIVE={'observed','accepted','pending'}

def check(ok,msg):
    if not ok: raise ValueError(msg)

def pair(a,b,p):
    return (a,b) if p in ASYMMETRIC else tuple(sorted((a,b)))

def validate(a,b,p,v,resolve):
    check(a!=b and p in TYPES,'Invalid professional relationship or self-link')
    r=v['reported']
    check(v['basis'] in BASES and isinstance(r,dict),'Relationship requires observed evidence, not prediction')
    check(r.get('source_reviewed') is True and r.get('evidence_kind') in TYPES[p],'Evidence classification missing or incompatible')
    check(isinstance(r.get('summary'),str) and bool(r['summary'].strip()),'Evidence summary required')
    check(isinstance(r.get('context_key'),str) and bool(re.fullmatch(r'[a-z0-9][a-z0-9._:-]{0,100}',r['context_key'])),'Stable business context key required')
    ids=r.get('context_company_ids')
    check(isinstance(ids,list) and 1<=len(ids)<=2 and all(isinstance(x,str) for x in ids),'One or two business contexts required')
    contexts=[]
    for x in ids:
        ident,kind=resolve(x)
        check(kind=='research_company','Context must be a business entity')
        contexts.append(ident)
    check(len(set(contexts))==len(contexts),'Duplicate context')
    check(p!='transaction_counterpart_with' or len(contexts)==2,'Transaction counterpart requires two business contexts')
    r={k:r[k] for k in ('source_reviewed','evidence_kind','summary','context_key')}
    r.update(context_company_ids=sorted(contexts),category='documented' if p in DIRECT else 'shared_context',symmetric=p not in ASYMMETRIC)
    a,b=pair(a,b,p)
    return a,b,r

def edge_identity(a,b,p,r):
    return p,*pair(a,b,p),tuple(sorted(r.get('context_company_ids',[]))),r.get('context_key','legacy')

def same_evidence(c,a,b,p,v,url):
    identity=edge_identity(a,b,p,v['reported'])
    for x,y,raw in c.execute("select subject_id,object_id,value_json from claims where predicate=? and locator=? and ((subject_id=? and object_id=?) or (subject_id=? and object_id=?))",(p,url,a,b,b,a)):
        old=json.loads(raw); r=old.get('reported')
        if not isinstance(r,dict) or not r.get('context_company_ids'):continue
        if edge_identity(x,y,p,r)==identity and all(old.get(k)==v.get(k) for k in ('as_of','basis')):return True
    return False

def visible(c,payload):
    v=json.loads(payload) if isinstance(payload,str) else payload
    r=v.get('reported')
    if not isinstance(r,dict) or not r.get('context_company_ids'):return True
    return all(c.execute("select 1 from entities where id=? and kind='research_company' and not exists(select 1 from suppressions where entity_id=entities.id)",(x,)).fetchone() for x in r['context_company_ids'])

def records(c):
    active=dict(c.execute("select id,label from entities where not exists(select 1 from suppressions where entity_id=entities.id)"))
    q="""select a.id,a.label,b.id,b.label,f.predicate,f.value_json,f.locator,f.status
    from claims f join entities a on a.id=f.subject_id join entities b on b.id=f.object_id
    where a.kind='research_person' and b.kind='research_person'"""
    for a,an,b,bn,p,raw,url,status in c.execute(q):
        if a not in active or b not in active or a==b or status not in ACTIVE or not url.startswith('https://') or not visible(c,raw):continue
        v=json.loads(raw);r=v.get('reported')
        structured=isinstance(r,dict) and p in TYPES and r.get('context_company_ids') and r.get('category') in ('documented','shared_context') and r.get('source_reviewed') is True
        if not structured and p!='co_founded_with':continue
        r=r if structured else {}
        ids=r.get('context_company_ids',[])
        if v.get('basis') not in BASES and structured:continue
        yield dict(subject_id=a,subject=an,object_id=b,object=bn,predicate=p,category=r.get('category','legacy_review_needed'),context_company_ids=ids,context_companies=[active[x] for x in ids],context_key=r.get('context_key','legacy'),evidence_kind=r.get('evidence_kind','legacy'),summary=r.get('summary','Existing co-founder claim; structured source review required.'),source=url,as_of=v.get('as_of','legacy / unknown'),basis=v.get('basis','legacy'),checked=v.get('checked',''),review_due=v.get('review_due',''),status=status,caveat=v.get('caveat','Legacy scope not normalized; no inference of current relationship or referral.'),symmetric=p not in ASYMMETRIC)

def inventory(c,filters=(),include_records=False):
    rows=list(records(c))
    if filters:
        wanted={x.casefold() for x in filters}
        rows=[r for r in rows if any(r[k].casefold() in wanted for k in ('subject','subject_id','object','object_id'))]
    pairs=lambda r:tuple(sorted((r['subject_id'],r['object_id'])))
    supported=[r for r in rows if r['basis']!='conflicting']
    normalized=[r for r in supported if r['category']!='legacy_review_needed']
    norm_keys={(pairs(r),r['predicate']) for r in normalized}
    legacy=[r for r in supported if r['category']=='legacy_review_needed' and (pairs(r),r['predicate']) not in norm_keys]
    direct=[r for r in normalized if r['category']=='documented']
    context=[r for r in normalized if r['category']=='shared_context']
    types={edge_identity(r['subject_id'],r['object_id'],r['predicate'],r) for r in normalized}
    report=dict(evidence_rows=len(rows),distinct_pairs=len({pairs(r) for r in supported}),documented_pairs=len({pairs(r) for r in direct}),shared_context_pairs=len({pairs(r) for r in context}),legacy_only_pairs=len({pairs(r) for r in legacy}),people_linked=len({r[k] for r in supported for k in ('subject_id','object_id')}),historical_pairs=len({pairs(r) for r in supported if r['basis']=='historical'}),conflicting_rows=len(rows)-len(supported),typed_edges=len(types),by_type=dict(Counter(t[0] for t in types)),warning='Evidence inventory only, not personal acquaintance, introduction permission, current affiliation or commercial opportunity. Historical and contextual sets may overlap; pair counts deduplicate evidence.')
    if include_records:report['records']=rows
    return report

def queries(person,company,other=None):
    def q(s):
        check(isinstance(s,str) and bool(s.strip()) and not any(x in s for x in ('"','\n','\r')),'Invalid search label')
        return '"'+s.strip()+'"'
    base=q(person)+' '+q(company)
    joint=base+' '+q(other) if other else base
    return [joint+' ("co-founder" OR "co-founded" OR "jointly" OR "works alongside")',
            joint+' ("board" OR "director" OR "leadership team" OR "reports to")',
            joint+' ("appointed" OR "succeeded" OR "formerly" OR "acquisition")',
            joint+' ("case study" OR "project" OR "partner" OR "contract")',
            joint+' ("association" OR "committee" OR "conference" OR "panel")']
