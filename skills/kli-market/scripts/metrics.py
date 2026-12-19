"""Private, deduplicated graph inventory. No contact values or verification claims."""
import json,re
from collections import defaultdict

FIELDS={
    'reported_work_email':'published_email',
    'predicted_work_email':'predicted_email',
    'affiliate_work_email':'affiliate_published_email',
    'affiliate_email_hypothesis':'affiliate_prediction',
    'related_entity_email_hypothesis':'related_prediction',
    'listed_mobile':'listed_mobile',
    'direct_office_phone':'direct_office_phone',
}

def channel(field,reported):
    if isinstance(reported,dict):
        reported=reported.get('address') or reported.get('number')
    if not isinstance(reported,str):return None
    if 'email' in field or 'prediction' in field:
        v=reported.strip().casefold()
        return v if re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',v) else None
    v=re.sub(r'[\s().-]','',reported)
    return v if re.fullmatch(r'\+?[0-9]{7,15}',v) else None

def inventory(c):
    active=dict(c.execute("select id,kind from entities where not exists(select 1 from suppressions where entity_id=entities.id)"))
    people=defaultdict(set);values=defaultdict(set);historical=defaultdict(set);pairs=defaultdict(set)
    for sub,obj,predicate,payload,status in c.execute("select subject_id,object_id,predicate,value_json,status from claims"):
        if predicate not in FIELDS or status not in ('observed','accepted','pending','inferred'):continue
        if active.get(sub)!='research_person' or (obj and active.get(obj)!='research_company'):continue
        try:v=json.loads(payload)
        except (ValueError,TypeError):continue
        field=FIELDS[predicate]
        addr=channel(field,v.get('reported'))
        if not addr:continue
        people[field].add(sub);values[field].add(addr)
        pairs[field].add((sub,obj,addr))
        if v.get('basis')=='historical':historical[field].add(sub)
    results={kind:dict(people=len(people[kind]),distinct_values=len(values[kind]),person_company_value_links=len(pairs[kind]),explicit_historical_people=len(historical[kind])) for kind in sorted(set(FIELDS.values()))}
    return dict(companies=list(active.values()).count('research_company'),people=list(active.values()).count('research_person'),channels=results,email_union_people=len(people['published_email']|people['predicted_email']),warning="Inventory only, not qualified or verified leads. Historical, undated, shared/restricted, secondary and out-of-profile findings may remain; review explicit role, purpose, scope, fit and freshness separately. Affiliate and related-company hypotheses excluded from email union; a person with competing predictions counts once. No mailbox or phone reachability asserted.")

