"""Read-time source revocation and field-purpose checks for professional claims."""
import json
from sqlalchemy import select
from .store import sources,snapshots
from .production_store import source_policies,utcnow,aware

FIELD={'works_at':'role','professional_profile':'profile','professional_email_candidate':'email','professional_phone':'phone','professional_departure':'role','professional_role_change':'role','business_channel':'company_channel','company_profile':'company_profile','mail_domain':'mail_domain_discovery','company_identity_observation':'company_identity_discovery','company_redirect_candidate':'company_identity_discovery'}
def claim_allowed(c,row):
    s=c.execute(select(sources).join(snapshots,snapshots.c.source_id==sources.c.id).where(snapshots.c.id==row['snapshot_id'])).mappings().first()
    if not s or not s['approved_local']:return False
    if row['predicate'] not in FIELD:return True
    policies=list(c.execute(select(source_policies).where(source_policies.c.source_id==s['id'],source_policies.c.adapter=='professional_page')).mappings())
    if not policies:return True # Explicitly approved local evidence intake, separately reviewed.
    from .discovery_scope import read_scope,in_scope,split_locator,reviewed_websites,validate_fields
    from .contact_queue import bindings
    document,_=split_locator(row['locator'])
    for p in policies:
        if not p['enabled'] or aware(p['expires_at'])<=utcnow() or FIELD[row['predicate']] not in json.loads(p['allowed_fields']):continue
        binding=c.execute(select(bindings).where(bindings.c.policy_id==p['id'],bindings.c.company_id==(row['object_id'] or row['subject_id']))).mappings().first()
        if not binding:continue
        scope=read_scope(c,p['id'])
        fields=set(json.loads(p['allowed_fields']))
        websites=set() if fields=={'company_identity_discovery'} else reviewed_websites(c,binding['company_id'])
        try:validate_fields(p['url'],scope,binding['domain'],websites,fields)
        except (ValueError,PermissionError):continue
        if row['predicate']=='mail_domain' and binding['domain'] not in websites:continue
        if document is None and scope is not None:continue
        if in_scope(p['url'],scope,document or p['url']):return True
    return False
