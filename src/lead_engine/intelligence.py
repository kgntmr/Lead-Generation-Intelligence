"""Conservative account discovery and evidence-backed event hypotheses."""
import json, re, math
from collections import Counter
from datetime import datetime, timezone
from sqlalchemy import select, and_, or_, func
from .store import entities, claims, suppressions, legal_name
from .production_store import utcnow, aware
from .qualification import assessment_for
from .graph import company_neighbors

ACCOUNT_KINDS=('legal_entity','trading_business','buying_account','discovery_candidate')
PUBLIC_FIELDS={'registry_observation','qualification_evidence','description','event_title','company_name','legal_id','resource_url','technology','business_event'}
EVENT_RULES=(('erp_change',r'\b(erp|business central|dynamics 365|sap)\b.*\b(migration|implement|rollout|upgrade)', 'Investigate integration and reconciliation needs'),('expansion',r'\b(expansion|new warehouse|new factory|distribution centre)\b','Investigate operational reporting'),('acquisition',r'\b(acquisition|acquires|merger)\b','Investigate consolidation reporting'),('finance_hiring',r'\b(hiring|recruit|vacancy)\b.*\b(finance|reporting|data analyst)\b','Investigate reporting workflow'))

def tokens(value):return set(re.findall(r'[a-z0-9]{2,}',value.casefold()))

def current(row, now=None):
    now=now or utcnow()
    if row['status']!='accepted':return False
    try:
        start=aware(datetime.fromisoformat(row['valid_from'])) if row['valid_from'] else None
        end=aware(datetime.fromisoformat(row['valid_to'])) if row['valid_to'] else None
        return (start is None or start<=now) and (end is None or end>now)
    except (ValueError,TypeError):return False


def accounts(c,limit=50,after=''):
    return list(c.execute(select(entities.c.id,entities.c.label,entities.c.kind).where(entities.c.kind.in_(ACCOUNT_KINDS),entities.c.id>after,~entities.c.id.in_(select(suppressions.c.entity_id))).order_by(entities.c.id).limit(limit)).mappings())


def dossier(store,c,ident):
    if store.blocked(c,ident):return None
    row=c.execute(select(entities).where(entities.c.id==ident,entities.c.kind.in_(ACCOUNT_KINDS))).mappings().first()
    if not row:return None
    records=c.execute(select(claims).where(claims.c.subject_id==ident,claims.c.predicate.in_(PUBLIC_FIELDS),claims.c.status.in_(['accepted','observed']),claims.c.object_id.is_(None)).order_by(claims.c.observed_at.desc()).limit(100)).mappings()
    # No raw excerpts, contact values or arbitrary claim fields in the API projection.
    observations=[]
    for r in records:
        if r['status']=='accepted' and not current(r):continue
        value=json.loads(r['value_json'])
        if r['predicate']=='registry_observation' and isinstance(value,dict):value={k:value[k] for k in ('registration','status','sector_candidate','nace_rev2') if k in value}
        elif r['predicate']=='qualification_evidence' and isinstance(value,dict):value={k:value[k] for k in ('country','sector','turnover_eur','employees_min','employees_max','period_end','headcount_date','scope') if k in value}
        elif r['predicate'] in {'description','event_title','company_name','technology','business_event'}:
            # Unreviewed free text might contain personal data; do not expose it.
            if not isinstance(value,str) or not current(r):continue
        else:continue
        observations.append({'id':r['id'],'field':r['predicate'],'value':value,'status':r['status'],'observed_at':r['observed_at'],'locator':r['locator'],'snapshot_id':r['snapshot_id']})
    return {'id':ident,'company':row['label'],'kind':row['kind'],'qualification':assessment_for(store,c,ident),'claims':observations}


def signals(store,c,ident,now=None):
    now=now or utcnow();out=[];seen=set()
    if store.blocked(c,ident):return out
    for r in c.execute(select(claims).where(claims.c.subject_id==ident,claims.c.predicate.in_(['business_event','event_title']),claims.c.status=='accepted')).mappings():
        if not current(r,now):continue
        value=json.loads(r['value_json'])
        if not isinstance(value,str):continue
        try:age=(now-datetime.fromisoformat(r['observed_at'])).days
        except (ValueError,TypeError):continue
        if age<0 or age>180:continue
        for kind,rule,hypothesis in EVENT_RULES:
            if not re.search(rule,value,re.I):continue
            k=(kind,' '.join(sorted(tokens(value))))
            if k in seen:continue
            seen.add(k);out.append({'type':kind,'observed_at':r['observed_at'],'event_date':None,'stage':'unknown','evidence_id':r['id'],'hypothesis':hypothesis,'intent_confirmed':False,'priority':round(100*math.exp(-age/90),1)})
    return sorted(out,key=lambda x:(-x['priority'],x['evidence_id']))


def search(store,c,query,limit=20,semantic=None):
    """Lexical baseline + optional injected local embedding scorer; bounded candidate set.
    Semantic scorer must return similarity values aligned with company text only.
    """
    q=tokens(query)
    if not q:return []
    # Preselect over the whole account population instead of slicing by arbitrary ID.
    # Semantic-only expansion is bounded to 5,000 rows until a persistent vector index is built.
    base=select(entities.c.id,entities.c.label,entities.c.kind).where(entities.c.kind.in_(ACCOUNT_KINDS),~entities.c.id.in_(select(suppressions.c.entity_id)))
    terms=sorted(q)[:20]
    if semantic is None:
        name_matches=[func.lower(entities.c.label).contains(t,autoescape=True) for t in terms]
        description_ids=select(claims.c.subject_id).where(claims.c.predicate=='description',claims.c.status=='accepted',or_(*[func.lower(claims.c.value_json).contains(t,autoescape=True) for t in terms]))
        base=base.where(or_(*name_matches,entities.c.id.in_(description_ids)))
    rows=list(c.execute(base.order_by(entities.c.id).limit(5000)).mappings()); ids=[r['id'] for r in rows]
    descriptions={}
    for r in c.execute(select(claims).where(claims.c.subject_id.in_(ids),claims.c.predicate=='description',claims.c.status=='accepted')).mappings():
        if current(r):
            v=json.loads(r['value_json'])
            if isinstance(v,str):descriptions.setdefault(r['subject_id'],[]).append(v[:2000])
    texts=[r['label']+' '+' '.join(descriptions.get(r['id'],[])[:3]) for r in rows]
    sem=semantic(query,texts) if semantic and texts else [0]*len(texts)
    if len(sem)!=len(texts) or any(not math.isfinite(float(x)) for x in sem):raise ValueError('Invalid semantic scores')
    ranked=[]
    for r,txt,s in zip(rows,texts,sem):
        matches=q&tokens(txt);score=len(matches)/len(q)+0.4*max(0,min(1,float(s)))
        if score>0:ranked.append({'id':r['id'],'company':r['label'],'score':round(score,4),'matched_terms':sorted(matches),'semantic_used':semantic is not None,'qualification':'requires_independent_review'})
    return sorted(ranked,key=lambda r:(-r['score'],r['id']))[:limit]


def identity_candidates(c,name,registration=None,limit=20):
    if registration:
        q=select(entities).where(entities.c.kind=='legal_entity',entities.c.native_id=='CRO:'+registration)
    else:
        q=select(entities).where(entities.c.kind=='legal_entity',entities.c.name_key==legal_name(name))
    return [{'id':r['id'],'label':r['label'],'resolution':'exact_registration' if registration else 'review_required'} for r in c.execute(q.where(~entities.c.id.in_(select(suppressions.c.entity_id))).limit(limit)).mappings()]
