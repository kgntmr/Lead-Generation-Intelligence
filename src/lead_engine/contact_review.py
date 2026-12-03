"""Explicit reviewer acceptance creates a new reviewed claim without rewriting evidence."""
import json
from sqlalchemy import select,text,update
from .store import claims,entities,now
from .titles import linkedin_reference
from .contact_export import fixed_line,company_profile
from .email_patterns import business_email as named_email
from .professional import fresh
from .production_store import audit_event

ALLOWED={'works_at','professional_profile','professional_email_candidate','professional_phone','professional_departure'}
COMPANY_ALLOWED={'business_channel','company_profile','mail_domain','company_identity_observation','company_redirect_candidate'}
def accept(store,claim_id,reviewer):
    if not reviewer:raise ValueError('Reviewer required')
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
        q=select(claims).where(claims.c.id==claim_id)
        if c.dialect.name=='postgresql':q=q.with_for_update()
        r=c.execute(q).mappings().one()
        if r['status']!='pending' or r['origin_status']=='inferred' or r['predicate'] not in ALLOWED|COMPANY_ALLOWED or store.blocked(c,r['subject_id'],r['object_id']):raise PermissionError('Claim not reviewable')
        from .contact_policy import claim_allowed
        from datetime import datetime,timezone,timedelta
        if not claim_allowed(c,r) or not timedelta(0)<=datetime.now(timezone.utc)-datetime.fromisoformat(r['observed_at'])<=timedelta(days=60):raise PermissionError('Stale or revoked evidence')
        v=json.loads(r['value_json'])
        if isinstance(v,dict) and v.get('published_on'):
            from datetime import date
            age=(date.today()-date.fromisoformat(v['published_on'])).days
            historical_domain=False
            if r['predicate']=='mail_domain':
                from .domain_context import parse
                historical_domain=parse(v)['temporal_status']=='historical'
            if age<0 or (age>365 and not historical_domain):raise PermissionError('Historical publication requires fresh role evidence')
        if r['predicate'] in COMPANY_ALLOWED:
            if r['object_id'] is not None:raise PermissionError('Invalid company association')
            if r['predicate']=='company_redirect_candidate':
                from .discovery_scope import clean_url
                if not isinstance(v,dict) or set(v)!={'status','target_url'} or v['status'] not in {301,302,303,307,308}:raise ValueError('Invalid redirect metadata')
                clean_url(v['target_url'])
            if r['predicate']=='company_identity_observation':
                from .company_identity import validate_observation
                company=c.execute(select(entities).where(entities.c.id==r['subject_id'],entities.c.kind=='legal_entity')).mappings().one()
                validate_observation(v,company)
            if r['predicate']=='mail_domain':
                from .mail_routing import valid_domain
                from .enrichment import FREE_DOMAINS
                from .domain_context import parse
                parse(v)
            if r['predicate']=='company_profile' and not company_profile(v):raise ValueError('Invalid company profile')
            if r['predicate']=='business_channel':
                if not isinstance(v,dict) or v.get('owner')!='company' or v.get('published') is not True:raise PermissionError('Unreviewed company channel')
                if v.get('kind') in {'switchboard','department_phone'}:
                    if not fixed_line(v.get('value')):raise ValueError('Invalid fixed business line')
                elif v.get('kind') in {'general_email','department_email'}:
                    import re
                    if not re.fullmatch(r'(?:finance|accounts|operations|info|sales|reception|office|contact|enquiries)@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',v.get('value','')):raise ValueError('Invalid company inbox')
                elif v.get('kind')=='contact_page':
                    from .discovery_scope import clean_url
                    from .email_intelligence import domains
                    from .discovery_scope import reviewed_websites
                    from urllib.parse import urlsplit
                    url=clean_url(v.get('value',''))
                    hosts=set(domains(store,c,r['subject_id']))|reviewed_websites(c,r['subject_id'])
                    if urlsplit(url).hostname.removeprefix('www.') not in hosts:raise PermissionError('Official contact page not established')
                else:raise ValueError('Invalid company channel')
            store.review(c,claim_id,'accepted');audit_event(c,reviewer,'company_contact_review',claim_id)
            return claim_id
        if r['predicate']!='works_at':
            roles=c.execute(select(claims).where(claims.c.subject_id==r['subject_id'],claims.c.object_id==r['object_id'],claims.c.predicate=='works_at')).mappings()
            from .email_intelligence import usable
            if not any(usable(c,x) for x in roles):raise PermissionError('Review current role first')
        if r['predicate']=='professional_profile':
            if not linkedin_reference(v.get('url')):raise ValueError('Invalid profile')
            v['identity_reviewed']=True
        elif r['predicate']=='professional_email_candidate':
            domains=c.execute(select(claims).where(claims.c.subject_id==r['object_id'],claims.c.predicate=='mail_domain')).mappings()
            from .domain_context import role_domains
            if not any(named_email(v.get('email',''),d) for d in role_domains(store,c,r['object_id'],r['subject_id'])):raise PermissionError('Work domain not established for reviewed employment scope')
            if v.get('origin') not in {'published','approved_provider'}:raise PermissionError('Unobserved channel')
            v['association_reviewed']=True
        elif r['predicate']=='professional_phone':
            if not fixed_line(v.get('value')) or v.get('owner')!='person' or v.get('published') is not True:raise PermissionError('Direct business line not established')
            v['association_reviewed']=True
        elif r['predicate']=='professional_departure':
            if v.get('explicit_departure') is not True:raise PermissionError('Explicit confirmed departure required')
        elif not isinstance(v.get('title'),str):raise ValueError('Missing role')
        else:
            from .domain_context import scope
            if any(v.get(k) is not None and not value for k,value in scope(v).items()):raise ValueError('Invalid employment scope')
        # Original snapshot/time preserved; reviewer explicitly confirms association.
        new=store.claim(c,r['subject_id'],r['predicate'],v,r['snapshot_id'],r['locator'],object_id=r['object_id'],status='accepted',valid_from=r['valid_from'],valid_to=r['valid_to'])
        if new==claim_id:store.review(c,claim_id,'accepted')
        else:
            c.execute(update(claims).where(claims.c.id==new).values(supersedes_id=claim_id))
            store.review(c,claim_id,'retracted')
        audit_event(c,reviewer,'professional_review',new)
        return new

def retire_role(store,role_id,departure_id,reviewer):
    """Only explicit reviewed departure evidence can end a relationship."""
    from .contact_policy import claim_allowed
    if not reviewer:raise ValueError('Reviewer required')
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
        old=c.execute(select(claims).where(claims.c.id==role_id,claims.c.predicate=='works_at')).mappings().one()
        departure=c.execute(select(claims).where(claims.c.id==departure_id,claims.c.predicate=='professional_departure')).mappings().one()
        if not fresh(old) or not fresh(departure) or not claim_allowed(c,departure) or store.blocked(c,old['subject_id'],old['object_id']):raise PermissionError('Explicit current departure evidence required')
        if (old['subject_id'],old['object_id'])!=(departure['subject_id'],departure['object_id']):raise PermissionError('Departure identity mismatch')
        value=json.loads(departure['value_json'])
        if not isinstance(value,dict) or value.get('explicit_departure') is not True:raise PermissionError('No confirmed departure')
        c.execute(update(claims).where(claims.c.subject_id==old['subject_id'],claims.c.object_id==old['object_id'],claims.c.predicate.in_(ALLOWED-{'professional_departure'}),claims.c.status=='accepted').values(status='retracted',valid_to=now(),reviewed_at=now()))
        audit_event(c,reviewer,'professional_departure',role_id)

def replace_role(store,old_id,new_id,reviewer):
    """Explicit independent review of a replacement at the same employer.

    Two accepted observations alone never establish a transition. Preserve
    both source claims and create a separate immutable reviewed evidence edge.
    """
    from .contact_policy import claim_allowed
    from .titles import normalized
    if not reviewer or old_id==new_id:raise ValueError('Distinct reviewed roles required')
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
        old=c.execute(select(claims).where(claims.c.id==old_id,claims.c.predicate=='works_at')).mappings().one()
        new=c.execute(select(claims).where(claims.c.id==new_id,claims.c.predicate=='works_at')).mappings().one()
        if (old['subject_id'],old['object_id'])!=(new['subject_id'],new['object_id']) or not new['object_id']:
            raise PermissionError('Role replacement identity mismatch')
        if store.blocked(c,old['subject_id'],old['object_id']) or not all(fresh(r) and claim_allowed(c,r) and r['reviewed_at'] for r in (old,new)):
            raise PermissionError('Current reviewed role evidence required')
        old_title=json.loads(old['value_json']).get('title');new_title=json.loads(new['value_json']).get('title')
        if not isinstance(old_title,str) or not isinstance(new_title,str) or normalized(old_title)==normalized(new_title) or new['observed_at']<old['observed_at']:
            raise ValueError('Distinct newer role evidence required')
        active=[r for r in c.execute(select(claims).where(claims.c.subject_id==old['subject_id'],claims.c.object_id==old['object_id'],claims.c.predicate=='works_at',claims.c.status=='accepted')).mappings() if fresh(r) and claim_allowed(c,r)]
        if {r['id'] for r in active}!={old_id,new_id}:raise PermissionError('Ambiguous current role evidence')
        stamp=now()
        event=store.claim(c,new['subject_id'],'professional_role_change',
            {'previous_role_claim':old_id,'new_role_claim':new_id,'explicit_replacement':True},
            new['snapshot_id'],new['locator'],object_id=new['object_id'],status='accepted')
        c.execute(update(claims).where(claims.c.id==old_id).values(status='retracted',valid_to=stamp,reviewed_at=stamp))
        # Reassess role-scoped communication evidence after a replacement.
        c.execute(update(claims).where(claims.c.subject_id==old['subject_id'],claims.c.object_id==old['object_id'],
            claims.c.predicate.in_(['professional_email_candidate','professional_phone']),claims.c.status=='accepted').values(status='retracted',valid_to=stamp,reviewed_at=stamp))
        audit_event(c,reviewer,'professional_role_replaced',event)
        return event


def main():
    import argparse
    from .store import Store
    p=argparse.ArgumentParser(description='Accept one independently reviewed professional claim')
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument('--claim-id');group.add_argument('--replace-role',nargs=2,metavar=('OLD','NEW'))
    p.add_argument('--reviewer',required=True)
    a=p.parse_args();store=Store(create_schema=False)
    print(replace_role(store,*a.replace_role,a.reviewer) if a.replace_role else accept(store,a.claim_id,a.reviewer))
if __name__=='__main__':main()
