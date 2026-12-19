"""Private live graph prospect selection; never use for blind evaluation."""
import datetime as dt
import hashlib
import json

def select(c, date, limit=3):
    """Return all eligible seed records; prioritize stale company follow-ups.

    Seed records are pending provenance, not resolved identities or qualified
    leads. Separate seed companies from other companies; never use a historic
    benchmark journal as the recurring selection boundary.
    """
    day=dt.date.fromisoformat(date)
    if not 1<=limit<=25:
        raise ValueError('Limit must be 1..25 per pool')
    blocked={row[0] for row in c.execute('select entity_id from suppressions')}
    companies=dict(c.execute("select id,label from entities where kind='research_company'"))
    companies={k:v for k,v in companies.items() if k not in blocked}
    latest={}
    excluded=set()
    last={}
    for sub,obj,predicate,payload,stamp in c.execute(
        'select subject_id,object_id,predicate,value_json,observed_at from claims order by observed_at,rowid'
    ):
        for company in (sub,obj):
            if company in companies and sub not in blocked and obj not in blocked:
                last[company]=max(last.get(company,''),stamp[:10])
        if predicate!='prospect_seed':
            continue
        v=json.loads(payload).get('reported',{})
        if not isinstance(v,dict) or not v.get('seed_id'):
            continue
        sid=v['seed_id']
        if sub not in companies or obj in blocked:
            excluded.add(sid)
            continue
        latest[sid]=dict(seed_id=sid,company_id=sub,company=companies[sub],
                         person_id=obj,input_name=v.get('input_name',''),
                         resolution=v.get('resolution','unresolved'),
                         role_status=v.get('role_status','unknown'),
                         scope=v.get('scope','unknown'),next_step=v.get('next_step',''))
    seeds=[v for sid,v in latest.items() if sid not in excluded]
    all_seed_companies={v['company_id'] for v in latest.values()}
    # A linked suppressed seed must not resurface through another rotation pool.
    all_seed_companies.update(row[0] for row in c.execute(
        "select subject_id from claims where predicate='prospect_seed'"))
    def tie(ident):
        return hashlib.sha256((date+'|'+ident).encode()).hexdigest()
    def sort_key(v):
        return (last.get(v['company_id'],''),
                0 if v.get('resolution') in ('unresolved','probable','historical') else 1,
                tie(v['company_id']))
    for v in seeds:
        v['last_checked']=last.get(v['company_id'])
    seeds.sort(key=sort_key)
    rotation=[]
    seen=set()
    for v in seeds:
        # Keep out-of-market seeds visible in the inventory, but not routine
        # default Irish research. Scope conflicts remain reviewable.
        if v['scope'].startswith('UK target;') or v['company_id'] in seen:
            continue
        rotation.append(v)
        seen.add(v['company_id'])
        if len(rotation)==limit:
            break
    others=[dict(company_id=k,company=v,last_checked=last.get(k))
            for k,v in companies.items() if k not in all_seed_companies]
    others.sort(key=sort_key)
    return dict(date=str(day),seed_count=len(seeds),
                unresolved_seeds=sum(x['resolution']=='unresolved' for x in seeds),
                probable_seeds=sum(x['resolution']=='probable' for x in seeds),
                seeds=seeds,seed_rotation=rotation,other_rotation=others[:limit])
