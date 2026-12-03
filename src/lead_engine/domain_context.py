"""Exact-employer, temporal and scoped domain evidence.

Legacy string claims remain company-wide. Explicit region/unit observations
are not inherited by unrelated subsidiaries or unknown-scope professionals.
A retired domain is context, not a basis for a new address.
"""
from datetime import date,datetime
import json,re,unicodedata
from sqlalchemy import select
from .store import claims
from .mail_routing import valid_domain
from .enrichment import FREE_DOMAINS

def label(value):
    if isinstance(value,dict):value=value.get('name')
    if not isinstance(value,str):return None
    s=' '.join(unicodedata.normalize('NFKC',value).casefold().split())
    return s if 1<=len(s)<=100 and not re.search(r'[@<>\r\n]',s) else None

def scope(value):
    return {'business_unit':label(value.get('business_unit')),'region':label(value.get('region'))}

def matches_scope(association,target):
    return all(not association.get(k) or association[k]==target.get(k) for k in ('business_unit','region'))

def parse(value):
    if isinstance(value,str):value={'domain':value}
    if not isinstance(value,dict) or set(value)-{'domain','business_unit','region','valid_from','valid_to','published_on'}:raise ValueError('Invalid domain evidence')
    d=valid_domain(value.get('domain'))
    if not d or d in FREE_DOMAINS:raise ValueError('Invalid business domain')
    sc=scope(value)
    for k in sc:
        if value.get(k) is not None and not sc[k]:raise ValueError('Invalid domain scope')
    dates={}
    for k in ('valid_from','valid_to','published_on'):
        v=value.get(k)
        if v is not None:
            if not isinstance(v,str):raise ValueError('Invalid domain date')
            dates[k]=date.fromisoformat(v)
    if 'valid_from' in dates and 'valid_to' in dates and dates['valid_from']>dates['valid_to']:raise ValueError('Reversed domain interval')
    today=date.today()
    state='historical' if dates.get('valid_to',today)<today else 'future' if dates.get('valid_from',today)>today else 'current'
    return {'domain':d,**sc,**{k:v.isoformat() for k,v in dates.items()},'temporal_status':state}

def observations(store,c,company_id):
    from .email_intelligence import evidence,usable
    from .contact_policy import claim_allowed
    if store.blocked(c,company_id):return []
    rows=c.execute(select(claims).where(claims.c.subject_id==company_id,claims.c.object_id.is_(None),claims.c.predicate=='mail_domain',claims.c.status=='accepted').order_by(claims.c.id).limit(101)).mappings().all()
    if len(rows)>100:raise ValueError('Domain evidence budget exhausted')
    out=[]
    for r in rows:
        if r['origin_status']=='inferred' or not claim_allowed(c,r):continue
        try:
            raw=json.loads(r['value_json'])
            raw={'domain':raw} if isinstance(raw,str) else dict(raw)
            # Canonical graph validity is also authoritative. Intersect the
            # claim's validity with its published effective dates.
            for k,choose in [('valid_from',max),('valid_to',min)]:
                if r[k]:
                    value=datetime.fromisoformat(r[k]).date().isoformat()
                    raw[k]=choose(raw[k],value) if raw.get(k) else value
            v=parse(raw)
        except (ValueError,TypeError):continue
        if v['temporal_status']=='current' and not usable(c,r):v['temporal_status']='stale'
        out.append({**v,'evidence':evidence(c,r)})
    return out

def eligible(records,target=None):
    """For collection, target=None permits any current reviewed association.
    For a professional, require explicit matching unit/region when scoped.
    Historical associations veto equally scoped current claims unless an
    explicitly later start date establishes a renewed association.
    """
    target=scope(target) if target is not None else None
    result={}
    for r in records:
        if r['temporal_status']!='current' or (target is not None and not matches_scope(r,target)):continue
        historical=[x for x in records if x['domain']==r['domain'] and x['temporal_status']=='historical' and (matches_scope(x,r) if target is None else matches_scope(x,target))]
        if historical and any(not r.get('valid_from') or r['valid_from']<=x.get('valid_to','9999-12-31') for x in historical):continue
        result.setdefault(r['domain'],[]).append({**r['evidence'],'domain_scope':{k:r[k] for k in ('business_unit','region')},'valid_from':r.get('valid_from'),'valid_to':r.get('valid_to')})
    return result

def patterns(examples,domain,*,target=None,exclude_person=None):
    """Learn separately per evidenced region/unit. No global pooling of
    explicit scope records; unknown scope is its own conservative cohort."""
    from .email_patterns import learn
    groups={}
    for r in examples:
        sc=scope(r);marker=(sc['business_unit'],sc['region'])
        if target is not None and sc!=scope(target):continue
        groups.setdefault(marker,[]).append(r)
    out=[]
    for (unit,region),rows in sorted(groups.items(),key=lambda x:str(x[0])):
        for pattern in learn(rows,domain,exclude_person=exclude_person):
            out.append({**pattern,'business_unit':unit,'region':region})
    return out

def role_domains(store,c,company_id,person_id):
    """Same scope rule for manual review and provider assessment."""
    from .email_intelligence import company_roles
    roles,conflicts=company_roles(store,c,company_id)
    if person_id in conflicts or person_id not in roles:return {}
    return eligible(observations(store,c,company_id),roles[person_id])
