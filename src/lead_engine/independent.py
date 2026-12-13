"""ZeroBounce EU verifier integration. Explicit approved one-shot dispatch only."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
import hashlib, json, os
from sqlalchemy import select, text
from .acquisition import PinnedHTTPS, public_ips
from .store import claims, entities, key, now
from .intelligence import current
from .enrichment import normalize_email

PROVIDER='zerobounce-eu'
HOST='api-eu.zerobounce.net'
ENDPOINT='/v2/validate'
RISKY={'role_based','role_based_catch_all','accept_all','possible_trap','global_suppression','disposable','toxic','gold','alias_address','alternate'}

@dataclass(frozen=True)
class Approval:
    version: str
    approved_by: str
    dpa_reference: str
    expires_at: str
    max_requests: int=0
    max_cents: int=0
    per_request_cents: int=0
    enabled: bool=False
    controlled_only: bool=True
    controlled_addresses: tuple=()
    business_claim_ids: tuple=()
    processing_approval_ref: str=''

    def validate(self):
        exp=datetime.fromisoformat(self.expires_at)
        if not self.enabled or not self.version or len(self.version)>80 or not self.approved_by or not self.dpa_reference or exp.tzinfo is None or exp<=datetime.now(timezone.utc):
            raise PermissionError('Provider not approved or approval expired')
        if any(type(x) is not int or x<0 for x in (self.max_requests,self.max_cents,self.per_request_cents)) or not 1<=self.max_requests<=100 or self.per_request_cents<=0 or self.max_cents<self.per_request_cents:
            raise PermissionError('Explicit positive provider budget required')
        # Until the contact data-processing/privacy gate is passed, only authorised
        # controlled addresses can reach an external provider.
        if self.controlled_only and not self.controlled_addresses:raise PermissionError('Controlled address allowlist required')
        if not self.controlled_only and (not self.processing_approval_ref or not self.business_claim_ids or len(self.business_claim_ids)>100):raise PermissionError('Reviewed business-contact approval and explicit claim allowlist required')

    @classmethod
    def from_env(cls):
        """Owner approval (O4) from KW_ZEROBOUNCE_APPROVAL; absent means EUR 0.
        Used only by the verifier-role task, never by the contact worker."""
        raw=os.environ.get('KW_ZEROBOUNCE_APPROVAL')
        if not raw:return None
        data=json.loads(raw)
        for k in ('controlled_addresses','business_claim_ids'):data[k]=tuple(data.get(k,()))
        a=cls(**data);a.validate();return a

def normalize_response(raw,address,*,mode='contract'):
    if not isinstance(raw,dict) or normalize_email(str(raw.get('address','')))!=address:
        raise ValueError('Provider address mismatch')
    status=raw.get('status');sub=raw.get('sub_status','');catch=raw.get('catchall_domain')
    if status not in {'valid','invalid','catch-all','unknown','spamtrap','abuse','do_not_mail'}:
        raise ValueError('Unknown provider status')
    if catch is True or status=='catch-all' or sub in {'role_based_catch_all','accept_all','gold'}:
        mailbox='catch_all_unknown_mailbox';catch_state='yes'
    elif status=='valid' and catch is False and sub=='':
        mailbox='provider_reports_valid';catch_state='no'
    elif status=='invalid':
        mailbox='provider_reports_invalid';catch_state='no' if catch is False else 'unknown'
    elif status in {'spamtrap','abuse','do_not_mail'} or sub in RISKY:
        mailbox='do_not_use';catch_state='no' if catch is False else 'unknown'
    else:
        mailbox='unknown';catch_state='no' if catch is False else 'unknown'
    # Never retain extra enrichment fields returned by the verifier.
    return {'mailbox':mailbox,'catch_all':catch_state,'provider_status':status,
            'mode':mode,'independent':mode in {'external_controlled','external_approved_business'},'checked_at':now(),
            'expires_at':(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()}

def post(address,api_key):
    if not api_key:raise PermissionError('Provider credential unavailable')
    ip=public_ips(HOST)[0];client=PinnedHTTPS(HOST,ip)
    body=urlencode({'api_key':api_key,'email':address,'timeout':'10','activity_data':'false','verify_plus':'false'})
    try:
        client.request('POST',ENDPOINT,body=body,headers={'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json','Accept-Encoding':'identity'})
        response=client.getresponse()
        if response.status!=200 or response.getheader('Content-Encoding','identity').lower()!='identity':
            raise IOError('Provider request failed')
        data=response.read(65537)
        if len(data)>65536:raise ValueError('Oversize provider response')
        return json.loads(data)
    finally:
        client.close()

def eligible(store,c,claim_id,approval):
    r=c.execute(select(claims).where(claims.c.id==claim_id,claims.c.predicate=='professional_email_candidate')).mappings().one()
    if not current(r) or r['origin_status']=='inferred' or not r['object_id'] or store.blocked(c,r['subject_id'],r['object_id']):
        raise PermissionError('Candidate not eligible')
    p=c.execute(select(entities.c.kind).where(entities.c.id==r['subject_id'])).scalar_one()
    if p!='person':raise PermissionError('Invalid contact identity')
    address=normalize_email(json.loads(r['value_json'])['email'])
    if not address:raise PermissionError('Invalid address')
    if approval.controlled_only:
        if address not in approval.controlled_addresses:raise PermissionError('Controlled address not approved')
    else:
        from .professional import fresh
        from .contact_policy import claim_allowed
        v=json.loads(r['value_json'])
        if claim_id not in approval.business_claim_ids or not fresh(r) or not claim_allowed(c,r) or v.get('origin')!='published' or v.get('association_reviewed') is not True:raise PermissionError('Business contact not approved for independent assessment')
    # Require current accepted employment and mail-domain association.
    links=c.execute(select(claims).where(claims.c.subject_id==r['subject_id'],claims.c.object_id==r['object_id'],claims.c.predicate=='works_at')).mappings()
    from .professional import fresh
    from .email_intelligence import usable
    if not any(usable(c,x) for x in links):raise PermissionError('Current employer not established')
    domains=c.execute(select(claims).where(claims.c.subject_id==r['object_id'],claims.c.predicate=='mail_domain')).mappings()
    from .domain_context import role_domains,observations,eligible as eligible_domains
    # A controlled-address diagnostic is explicitly allowlisted and need not
    # carry a professional title. It may use only an unscoped current domain.
    # Actual business verification still requires reconciled current employment.
    approved_domains=eligible_domains(observations(store,c,r['object_id']),{}) if approval.controlled_only else role_domains(store,c,r['object_id'],r['subject_id'])
    if address.rsplit('@',1)[1] not in approved_domains:raise PermissionError('Mail domain not established')
    return address

def verify_once(store,claim_id,approval,*,transport=None,api_key=None):
    """No implicit retry; pending/possibly charged requests require review.
    Budget is a conservative reserved maximum, not a provider billing assertion.
    """
    approval.validate()
    rid=key('verification_request',[claim_id,PROVIDER,approval.version])
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104019)'))
        elif c.dialect.name=='sqlite':c.exec_driver_sql('BEGIN IMMEDIATE')
        else:raise RuntimeError('Unsupported database')
        address=eligible(store,c,claim_id,approval)
        # Follow a deterministic attempt chain under the same reservation lock.
        # An expired successful receipt stays immutable; its successor gets a
        # new reservation. Ambiguous submissions still require review.
        for _ in range(approval.max_requests+1):
            prior=c.execute(text('SELECT state,result_json FROM verification_requests WHERE id=:id'),{'id':rid}).mappings().first()
            if not prior:break
            if prior['state']!='completed':raise PermissionError('Prior request needs review; retry blocked')
            from .production_store import verification_results,aware,utcnow
            receipt=c.execute(select(verification_results).where(verification_results.c.id==rid,verification_results.c.candidate_claim==claim_id,verification_results.c.provider==PROVIDER)).mappings().first()
            if receipt is None:raise PermissionError('Completed request missing assessment receipt; review required')
            try:
                result=json.loads(prior['result_json'])
                if json.loads(receipt['result'])!=result:raise ValueError('Receipt mismatch')
                expiry=min(aware(receipt['expires_at']),datetime.fromisoformat(result['expires_at']))
                checked=aware(receipt['checked_at'])
                if expiry>checked+timedelta(days=30) or checked>utcnow():raise ValueError('Invalid assessment validity')
            except (ValueError,TypeError,KeyError,AttributeError):raise PermissionError('Invalid historical receipt requires review') from None
            if expiry>utcnow():return result
            rid=key('verification_refresh',[rid])
        else:raise PermissionError('Provider budget exhausted')
        count,cents=c.execute(text('SELECT COUNT(*),COALESCE(SUM(reserved_cents),0) FROM verification_requests WHERE provider=:p AND policy_version=:v'),{'p':PROVIDER,'v':approval.version}).one()
        if count>=approval.max_requests or cents+approval.per_request_cents>approval.max_cents:raise PermissionError('Provider budget exhausted')
        c.execute(text("""INSERT INTO verification_requests(id,candidate_claim,provider,policy_version,state,reserved_cents,requested_at)
          VALUES(:id,:claim,:provider,:version,'reserved',:cents,:time)"""),dict(id=rid,claim=claim_id,provider=PROVIDER,version=approval.version,cents=approval.per_request_cents,time=now()))
    try:
        approval.validate()
        with store.engine.begin() as c:
            if eligible(store,c,claim_id,approval)!=address:raise PermissionError('Candidate changed')
        raw=(transport or post)(address,api_key or os.environ.get('KW_ZEROBOUNCE_API_KEY'))
        result=normalize_response(raw,address,mode='contract' if transport else 'external_controlled' if approval.controlled_only else 'external_approved_business')
        result['response_sha256']=hashlib.sha256(json.dumps(raw,sort_keys=True).encode()).hexdigest()
        approval.validate()
        with store.engine.begin() as c:
            if eligible(store,c,claim_id,approval)!=address:raise PermissionError('Candidate changed')
            c.execute(text("UPDATE verification_requests SET state='completed',result_json=:result WHERE id=:id AND state='reserved'"),{'id':rid,'result':json.dumps(result)})
            from .production_store import verification_results,insert_once,utcnow
            checked=utcnow();insert_once(c,verification_results,dict(id=rid,candidate_claim=claim_id,provider=PROVIDER,result=json.dumps(result),checked_at=checked,expires_at=checked+timedelta(days=30)))
        return result
    except Exception:
        with store.engine.begin() as c:
            c.execute(text("UPDATE verification_requests SET state='review_required' WHERE id=:id AND state='reserved'"),{'id':rid})
        raise RuntimeError('Provider result unavailable; no automatic retry') from None


def verify_request(store,request_id,approval,*,transport=None):
    """Verifier-role task: verify only allowlisted claims belonging to this request's
    companies, within the approval's reserved budget. One attempt per claim;
    ambiguous results stay review_required (verify_once never retries)."""
    from .demand import results
    approval.validate()
    if approval.controlled_only:return {'state':'controlled_only','checked':0}
    with store.engine.connect() as c:
        companies=set(c.execute(select(results.c.entity_id).where(results.c.request_id==request_id)).scalars())
        ids=[i for i in approval.business_claim_ids if c.execute(select(claims.c.object_id).where(claims.c.id==i)).scalar_one_or_none() in companies]
    out={'state':'completed','checked':0,'skipped':0}
    for claim_id in ids[:approval.max_requests]:
        try:verify_once(store,claim_id,approval,transport=transport);out['checked']+=1
        except PermissionError as exc:
            if 'budget exhausted' in str(exc):out['state']='budget_exhausted';break
            out['skipped']+=1
        except RuntimeError:out['skipped']+=1
    return out


def main():
    import argparse
    from pathlib import Path
    from .store import Store
    parser=argparse.ArgumentParser(description='Explicit approved controlled mailbox verification')
    parser.add_argument('--approval',required=True,type=Path)
    target=parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--claim-id')
    target.add_argument('--request',help='Verify the approved claim allowlist for one request (verifier role)')
    parser.add_argument('--live',action='store_true')
    args=parser.parse_args()
    if not args.live:raise PermissionError('Explicit live flag required')
    data=json.loads(args.approval.read_text())
    for k in ('controlled_addresses','business_claim_ids'):data[k]=tuple(data.get(k,()))
    approval=Approval(**data)
    store=Store(create_schema=False)
    print(json.dumps(verify_request(store,args.request,approval) if args.request else verify_once(store,args.claim_id,approval)))

if __name__=='__main__':main()
