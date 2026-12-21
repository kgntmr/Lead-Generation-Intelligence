"""Owner-only existing contact coverage and offline verification history.

No network, contact discovery, addresses, identifiers in Studio output, or
cross-graph matching. The existing sales projection remains authoritative.
"""
from datetime import date, datetime, timedelta, timezone
import json
from sqlalchemy import select
from . import market_research_store as market, sales_store as s
from .sales_import import ACTIVE, BAD, public_url, observed, channel_value

CHANNELS={'listed_mobile':'mobile','reported_work_email':'email'}
STATES=('current_projected','review_required','stale','historical','unresolved')
MAILBOX_STATES={'PROVIDER_REPORTED_VALID','REPORTED_INVALID','CATCH_ALL','INCONCLUSIVE'}


def coverage(c,ident,version,attributable,conflicting,*,on=None):
    """Count distinct people per evidence state; categories can overlap.

    Current coverage requires the exact existing eligible projection and
    contact-claim binding. Stale and unresolved claims are never promoted.
    """
    from .sales_graph import eligible
    today=on or date.today()
    blocks=select(s.blocks.c.id)
    n=market.nodes;rc=market.claims
    if not c.execute(select(n.c.id).where(n.c.id==ident,n.c.version==version,
        n.c.kind=='research_company',~n.c.id.in_(blocks))).first():
        return {k:{state:0 for state in STATES} for k in CHANNELS.values()}
    e=eligible()
    projected=set()
    for r in c.execute(select(e.c.person_id,e.c.channel,e.c.evidence_json).where(
        e.c.account_id==ident,e.c.person_id.in_(attributable),e.c.channel.in_(CHANNELS.values()),
        e.c.id.in_(select(s.contacts.c.id).where(s.contacts.c.source_version==version)))).mappings():
        try:
            cid=json.loads(r['evidence_json']).get('contact_claim_id')
            if isinstance(cid,str):projected.add((r['person_id'],r['channel'],cid))
        except (ValueError,TypeError,AttributeError):continue
    people={k:{state:set() for state in STATES} for k in CHANNELS.values()}
    rows=c.execute(select(rc.c.id,rc.c.subject_id,rc.c.predicate,rc.c.basis,rc.c.payload_json).join(n,n.c.id==rc.c.subject_id).where(
        rc.c.version==version,rc.c.object_id==ident,rc.c.predicate.in_(CHANNELS),rc.c.status.in_(ACTIVE),
        n.c.version==version,n.c.kind=='research_person',~rc.c.subject_id.in_(blocks))).mappings()
    for r in rows:
        kind=CHANNELS[r['predicate']];pid=r['subject_id'];state='unresolved'
        try:
            raw=json.loads(r['payload_json']);v=json.loads(raw['value_json'])
            if not isinstance(v,dict):continue
            val=v.get('reported')
            # Restricted/shared/private evidence is not part of this coverage.
            if BAD.search(str(v.get('caveat',''))) or isinstance(val,dict) and any(val.get(k) for k in
                ('restricted','shared','suppressed','wrong_employer','ambiguous','predicted')):continue
            if pid in conflicting:state='unresolved'
            elif r['basis']=='historical' or v.get('basis')=='historical':state='historical'
            elif r['basis'] in ('observed','corroborated') and v.get('basis') in ('observed','corroborated') and public_url(raw.get('locator')) and channel_value(kind,val):
                checked=date.fromisoformat(v['checked']);due=date.fromisoformat(v['review_due'])
                if checked<=today and bool(v.get('as_of')) and due>=checked:
                    if today>min(due,checked+timedelta(days=30)):state='stale'
                    elif observed(v,raw['locator'],today) and pid in attributable:
                        state='current_projected' if (pid,kind,r['id']) in projected else 'review_required'
        except (ValueError,TypeError,KeyError,AttributeError):pass
        people[kind][state].add(pid)
    return {k:{state:len(ids) for state,ids in values.items()} for k,values in people.items()}


def history_report(receipts,*,now=None,truncated=False):
    """Review sanitized local-workflow receipts, never dispatch or infer delivery."""
    now=now or datetime.now(timezone.utc)
    if type(truncated) is not bool or not isinstance(receipts,list) or len(receipts)>100:raise ValueError('History limit')
    entries=[];seen=set()
    for receipt in receipts:
        if not isinstance(receipt,dict) or set(receipt)!={'provider','mode','mailbox','independent','checked_at','expires_at'}:raise ValueError('Unexpected receipt')
        if (receipt['provider'],receipt['mode']) not in {('reacher-local','local'),('reacher-local-fixture','contract')} or receipt['independent'] is not False or receipt['mailbox'] not in MAILBOX_STATES:raise ValueError('Unexpected receipt scope')
        checked,expiry=(datetime.fromisoformat(receipt[k]) for k in ('checked_at','expires_at'))
        if checked.tzinfo is None or expiry.tzinfo is None or not checked<=now or not checked<expiry<=checked+timedelta(days=30):raise ValueError('Invalid receipt time')
        key=(receipt['provider'],checked)
        if key in seen:raise ValueError('Duplicate receipt')
        seen.add(key)
        entries.append(receipt|{'freshness':'current' if now<expiry else 'stale'})
    entries.sort(key=lambda r:datetime.fromisoformat(r['checked_at']),reverse=True)
    latest=next((r for r in entries if r['mode']=='local'),None)
    return {'receipts':entries,'truncated':truncated,'as_of':now.isoformat(),
            'local_result':latest['mailbox'] if latest and latest['freshness']=='current' else 'NOT_CURRENTLY_CHECKED',
            'review_required':not latest or latest['freshness']=='stale' or latest['mailbox']!='PROVIDER_REPORTED_VALID',
            'delivery_confirmed':False,'ownership_confirmed':False,'dispatched':False}
