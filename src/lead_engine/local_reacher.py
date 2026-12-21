"""One reviewed work address per invocation, sent to loopback Reacher only."""
import argparse
from datetime import datetime, timedelta
import json
import os
from types import SimpleNamespace

import httpx
from sqlalchemy import select, text

from .email_patterns import business_email
from .independent import eligible
from .mail_routing import check
from .production_store import utcnow, aware, verification_results
from .reacher_evidence import interpret
from .store import key, Store

PROVIDER = 'reacher-local'
ENDPOINT = 'http://127.0.0.1:18080/v0/check_email'


def _post(address, secret, *, transport=None):
    with httpx.Client(timeout=20, trust_env=False, follow_redirects=False, transport=transport) as client:
        with client.stream('POST', ENDPOINT, json={'to_email':address},
                           headers={'x-reacher-secret':secret,'Accept-Encoding':'identity'}) as response:
            if response.status_code != 200 or response.headers.get('content-encoding','identity') != 'identity':
                raise ValueError('Unexpected Reacher response')
            body = bytearray()
            for chunk in response.iter_raw():
                body.extend(chunk)
                if len(body)>65536:
                    raise ValueError('Oversized Reacher response')
            result = json.loads(body)
            if not isinstance(result,dict) or result.get('input') != address:
                raise ValueError('Mismatched Reacher response')
            return result


def assess(store, claim_id, secret, *, resolver=None, transport=None):
    if not secret or len(secret)<24 or not secret.isascii() or not secret.isalnum():
        raise PermissionError('Set KW_REACHER_SECRET to at least 24 alphanumeric characters')
    scope = SimpleNamespace(controlled_only=False, business_claim_ids=(claim_id,))
    def approved(c):
        return eligible(store,c,claim_id,scope)

    with store.engine.connect() as c:
        address = approved(c)
    domain = address.rsplit('@',1)[1]
    if business_email(address,domain) != address:
        raise PermissionError('Only named work addresses are eligible')
    route = check(domain,enabled=True,resolver=resolver,retries=0)
    if route['status'] != 'MAIL_ROUTING_PRESENT' or route['route_type'] != 'mx':
        return dict(mailbox='INCONCLUSIVE', routing=route['status'], dispatched=False)
    mode = 'contract' if transport or resolver else 'local'
    provider = PROVIDER if mode=='local' else PROVIDER+'-fixture'
    day = utcnow().date().isoformat()
    rid = key('verification_request',[claim_id,provider,day])
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':
            c.execute(text('SELECT pg_advisory_xact_lock(726104019)'))
        elif c.dialect.name=='sqlite':
            c.exec_driver_sql('BEGIN IMMEDIATE')
        else:
            raise RuntimeError('Unsupported database')
        if approved(c)!=address:
            raise PermissionError('Candidate changed')
        prior = c.execute(text("""SELECT state FROM verification_requests
            WHERE provider=:p AND candidate_claim=:claim AND state<>'completed'"""),
            dict(p=provider,claim=claim_id)).first()
        if prior:
            raise PermissionError('Previous attempt requires review')
        cached = c.execute(select(verification_results.c.result).where(
            verification_results.c.provider==provider,
            verification_results.c.candidate_claim==claim_id,
            verification_results.c.expires_at>utcnow()
        ).order_by(verification_results.c.checked_at.desc()).limit(1)).scalar_one_or_none()
        if cached:
            return dict(json.loads(cached),dispatched=False)
        count = c.execute(text("""SELECT count(*) FROM verification_requests
            WHERE provider=:p AND policy_version=:day"""),dict(p=provider,day=day)).scalar_one()
        if count>=25:
            raise PermissionError('Daily local check limit reached')
        c.execute(text("""INSERT INTO verification_requests
            (id,candidate_claim,provider,policy_version,state,reserved_cents,requested_at)
            VALUES(:id,:claim,:p,:day,'reserved',0,:stamp)"""),
            dict(id=rid,claim=claim_id,p=provider,day=day,stamp=utcnow().isoformat()))
    try:
        raw = _post(address,secret,transport=transport)
        stamp = utcnow()
        receipt = dict(checked_at=stamp.isoformat(),result=raw)
        status = interpret(address,receipt,'MX_PRESENT',now=stamp)
        expiry = stamp + timedelta(days=1 if status=='INCONCLUSIVE' else 30)
        result = dict(mailbox=status,mode=mode,independent=False,provider=provider,
                      checked_at=stamp.isoformat(),expires_at=expiry.isoformat())
        with store.engine.begin() as c:
            if approved(c)!=address:
                raise PermissionError('Candidate changed')
            c.execute(verification_results.insert().values(id=rid,candidate_claim=claim_id,
                      provider=provider,result=json.dumps(result),checked_at=stamp,expires_at=expiry))
            c.execute(text("""UPDATE verification_requests SET state='completed',result_json=:result
                WHERE id=:id AND state='reserved'"""),dict(id=rid,result=json.dumps(result)))
        return dict(result,dispatched=True)
    except Exception:
        with store.engine.begin() as c:
            c.execute(text("""UPDATE verification_requests SET state='review_required'
                WHERE id=:id AND state='reserved'"""),dict(id=rid))
        raise RuntimeError('Local check incomplete, review before retrying') from None


def history(store,claim_id):
    """Read existing receipts for one currently eligible reviewed claim.

    Uses the verifier's existing access, never crosses into sales graph IDs
    and never dispatches, resolves DNS, exports an address or changes a row.
    """
    from .studio_p3 import history_report
    scope=SimpleNamespace(controlled_only=False,business_claim_ids=(claim_id,))
    with store.engine.connect() as c:
        eligible(store,c,claim_id,scope)
        rows=c.execute(select(verification_results).where(
            verification_results.c.candidate_claim==claim_id,
            verification_results.c.provider.in_((PROVIDER,PROVIDER+'-fixture'))
        ).order_by(verification_results.c.checked_at.desc(),verification_results.c.id).limit(101)).mappings().all()
        receipts=[]
        for r in rows[:100]:
            v=json.loads(r['result'])
            if v.get('provider')!=r['provider'] or datetime.fromisoformat(v['checked_at'])!=aware(r['checked_at']) or datetime.fromisoformat(v['expires_at'])!=aware(r['expires_at']):
                raise ValueError('Conflicting receipt metadata')
            receipts.append({k:v[k] for k in ('provider','mode','mailbox','independent','checked_at','expires_at')})
        eligible(store,c,claim_id,scope)
    return history_report(receipts,truncated=len(rows)>100)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claim-id',required=True)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live',action='store_true',help='Allow Reacher to contact the employer mail server')
    mode.add_argument('--history',action='store_true',help='Read existing receipts only, never dispatch')
    parser.add_argument('--output',help='Private new history file')
    args=parser.parse_args()
    if args.history:
        if not args.output:parser.error('--history requires --output')
        from .contact_benchmark import write_private
        write_private(args.output, history(Store(create_schema=False),args.claim_id))
    else:
        if args.output:parser.error('--output is for --history only')
        print(json.dumps(assess(Store(create_schema=False),args.claim_id,os.getenv('KW_REACHER_SECRET'))))


if __name__=='__main__':
    main()
