"""Independent verifier result contract. External calls remain disabled; controlled tests only."""
from dataclasses import dataclass
from datetime import timedelta
import json
from sqlalchemy import select
from .store import claims, key
from .production_store import verification_results, insert_once, utcnow
from .verification import interpret_provider, verify_address

@dataclass(frozen=True)
class ControlledVerifier:
    name: str
    check: object
    controlled_addresses: frozenset

    def verify(self, address):
        if address not in self.controlled_addresses:raise PermissionError('Only controlled test mailboxes')
        result=self.check(address)
        if not isinstance(result,dict):raise ValueError('Invalid verifier response')
        return {'syntax':verify_address(address)['syntax'],'mailbox':interpret_provider(result),'catch_all':'yes' if result.get('catch_all') is True else 'no' if result.get('catch_all') is False else 'unknown','independent':False,'mode':'controlled_contract_test'}


def record_controlled(store,c,claim_id,verifier):
    r=c.execute(select(claims).where(claims.c.id==claim_id,claims.c.predicate=='professional_email_candidate')).mappings().one()
    if store.blocked(c,r['subject_id'],r['object_id']) or r['origin_status']=='inferred' or r['status']!='accepted':raise PermissionError('Candidate not eligible')
    value=json.loads(r['value_json']);result=verifier.verify(value['email']);now=utcnow()
    ident=key('verification',[claim_id,verifier.name,now.isoformat()]);insert_once(c,verification_results,dict(id=ident,candidate_claim=claim_id,provider=verifier.name,result=json.dumps(result),checked_at=now,expires_at=now+timedelta(days=30)))
    return result
