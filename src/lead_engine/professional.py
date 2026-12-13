"""Private reviewed role/profile projection. No online personal-data collection."""
from urllib.parse import urlsplit
from datetime import datetime,timezone,timedelta
import json
from sqlalchemy import select
from .store import entities,claims
from .intelligence import current
from .titles import match_title,linkedin_reference

def fresh(r,max_days=60):
    if not current(r) or r['origin_status']=='inferred':return False
    try:return timedelta(0) <= datetime.now(timezone.utc)-datetime.fromisoformat(r['observed_at']) <= timedelta(days=max_days)
    except (ValueError,TypeError):return False

def reviewed_people(store,c,company_id,target_ids,mode='equivalent',custom=(),*,approved=False,limit=3,only_person_id=None,department=(),seniority=()):
    """Call only from an approved private operator context, not company-only API."""
    if not approved:raise PermissionError('Explicit professional-data approval required')
    if not 1<=limit<=3:raise ValueError('Contact limit')
    if store.blocked(c,company_id):return []
    query=select(claims,entities.c.label).join(entities,entities.c.id==claims.c.subject_id).where(
        claims.c.object_id==company_id,claims.c.predicate=='works_at',claims.c.status=='accepted',entities.c.kind=='person')
    if only_person_id:query=query.where(claims.c.subject_id==only_person_id)
    roles=c.execute(query).mappings()
    from .contact_policy import claim_allowed
    from .email_intelligence import usable
    role_groups={}
    for r in roles:
        if usable(c,r):role_groups.setdefault(r['subject_id'],[]).append(r)
    roles=[]
    for group in role_groups.values():
        vals=[json.loads(r['value_json']) for r in group]
        if not all(isinstance(v,dict) and isinstance(v.get('title'),str) for v in vals):continue
        if len({v['title'] for v in vals})==1:roles.append(group[0]);continue
        # W1/A6: on a title conflict the company's own verified site wins when
        # every first-party observation agrees; otherwise the conflict stays
        # unresolved (never silently merged).
        from .freshness import precedence
        from .discovery_scope import reviewed_websites,split_locator
        sites=reviewed_websites(c,company_id)
        obs=[{'url':split_locator(r['locator'])[0] or '','date':v.get('evidence_date') or v.get('published_on'),'row':r,'title':v['title']} for r,v in zip(group,vals)]
        ranked=precedence(obs,sites)
        first=[o for o in ranked if any((urlsplit(o['url']).hostname or '').removeprefix('www.')==d for d in sites)]
        if first and len({o['title'] for o in first})==1:roles.append(first[0]['row'])
    out={}
    for role in roles:
        if not fresh(role) or store.blocked(c,role['subject_id'],company_id):continue
        value=json.loads(role['value_json'])
        if not isinstance(value,dict) or not isinstance(value.get('title'),str):continue
        match=match_title(value['title'],target_ids,mode,custom)
        if not match:continue
        from .titles import CONCEPTS,role_seniority
        concept=match.get('concept')
        if department and (not concept or CONCEPTS[concept]['function'] not in department):continue
        if seniority and role_seniority(value['title'],concept) not in seniority:continue
        profiles=[]
        for r in c.execute(select(claims).where(claims.c.subject_id==role['subject_id'],claims.c.object_id==company_id,claims.c.predicate=='professional_profile',claims.c.status=='accepted')).mappings():
            if not fresh(r) or not claim_allowed(c,r):continue
            val=json.loads(r['value_json'])
            if not isinstance(val,dict) or val.get('identity_reviewed') is not True:continue
            link=linkedin_reference(val.get('url'))
            if link:profiles.append((link,r['id']))
        urls={x[0] for x in profiles}
        item={'person_id':role['subject_id'],'name':role['label'],'title':value['title'],'role_evidence':role['id'],'match':match,
              'linkedin_url':next(iter(urls)) if len(urls)==1 else None,
              'linkedin_evidence':[i for u,i in profiles] if len(urls)==1 else [],
              'mailbox_status':'not_tested'}
        # Conflicting current employment claims are not automatically reconciled.
        if role['subject_id'] in out and out[role['subject_id']] and out[role['subject_id']]['title']!=item['title']:
            out[role['subject_id']]=None
        elif role['subject_id'] not in out:out[role['subject_id']]=item
    order={'exact':0,'custom_exact':0,'equivalent':1,'related':2}
    ordered=sorted((x for x in out.values() if x),key=lambda x:(order[x['match']['match']],x['person_id']))
    # Only deduplicate on reviewed profile AND exact current name/title.
    # An ambiguous/no-profile record is preserved for conflict reporting.
    from .email_patterns import person_token
    from .titles import normalized
    seen=set();unique=[]
    for x in ordered:
        marker=(person_token(x['name']),normalized(x['title']),x['linkedin_url']) if x['linkedin_url'] else None
        from .research_controls import active
        if marker and marker in seen and active('entity_reconciliation'):continue
        if marker:seen.add(marker)
        unique.append(x)
    return unique[:limit]
