"""Read-time source revocation and field-purpose checks for professional claims."""
import json
from sqlalchemy import select
from .store import sources,snapshots
from .production_store import source_policies,utcnow,aware

FIELD={'works_at':'role','professional_profile':'profile','professional_email_candidate':'email','professional_phone':'phone','professional_departure':'role','business_channel':'company_channel','company_profile':'company_profile'}
def claim_allowed(c,row):
    s=c.execute(select(sources).join(snapshots,snapshots.c.source_id==sources.c.id).where(snapshots.c.id==row['snapshot_id'])).mappings().first()
    if not s or not s['approved_local']:return False
    if row['predicate'] not in FIELD:return True
    policies=list(c.execute(select(source_policies).where(source_policies.c.source_id==s['id'],source_policies.c.adapter=='professional_page')).mappings())
    if not policies:return True # Explicitly approved local evidence intake, separately reviewed.
    from .contact_queue import bindings
    for p in policies:
        if not p['enabled'] or aware(p['expires_at'])<=utcnow() or FIELD[row['predicate']] not in json.loads(p['allowed_fields']):continue
        if c.execute(select(bindings.c.company_id).where(bindings.c.policy_id==p['id'],bindings.c.company_id==(row['object_id'] or row['subject_id']))).first():return True
    return False
