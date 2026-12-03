"""Durable wake receipts, stage failures and least-privilege company-channel policy."""
from alembic import op
from lead_engine.wake import commands
from lead_engine.contact_queue import stage_failures
revision='0011_remediation'
down_revision='0010_document_evidence'
branch_labels=None
depends_on=None

def upgrade():
    c=op.get_bind()
    for table in (commands,stage_failures):table.create(c,checkfirst=True)
    if c.dialect.name=='postgresql':
        # No source URL, person record, policy or private claim is returned.
        # The API receives a boolean for one company-owned fallback claim.
        # Exact locator or same-host, approved path-prefix scope only.
        c.exec_driver_sql("""CREATE FUNCTION public.kw_company_channel_allowed(wanted text)
        RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
        SELECT EXISTS (
          SELECT 1 FROM public.claims c JOIN public.entities e ON e.id=c.subject_id
          JOIN public.snapshots n ON n.id=c.snapshot_id JOIN public.sources s ON s.id=n.source_id
          WHERE c.id=wanted AND c.predicate='business_channel' AND c.status='accepted'
          AND c.object_id IS NULL AND e.kind IN ('legal_entity','trading_business','buying_account')
          AND c.origin_status<>'inferred' AND s.approved_local<>0
          AND NOT EXISTS(SELECT 1 FROM public.suppressions x WHERE x.entity_id=c.subject_id)
          AND (NOT EXISTS (SELECT 1 FROM public.source_policies p WHERE p.source_id=s.id AND p.adapter='professional_page')
          OR EXISTS (
             SELECT 1 FROM public.source_policies p
             JOIN public.professional_source_bindings b ON b.policy_id=p.id
             WHERE p.source_id=s.id AND p.adapter='professional_page' AND p.enabled
             AND p.expires_at>now() AND b.company_id=c.subject_id
             AND p.allowed_fields::jsonb ? 'company_channel'
             AND (
               (NOT EXISTS(SELECT 1 FROM public.professional_discovery_scopes q WHERE q.policy_id=p.id)
                AND (split_part(c.locator,' :: ',1)=p.url OR
                     split_part(c.locator,' :: ',1)=p.url||'/' OR
                     (position(' :: ' in c.locator)=0 AND c.locator NOT LIKE 'https://%')))
               OR EXISTS (
                 SELECT 1 FROM public.professional_discovery_scopes q,
                    LATERAL jsonb_array_elements_text(q.scope_json::jsonb->'paths') prefix(path)
                 WHERE q.policy_id=p.id AND position(' :: ' in c.locator)>0
                 AND split_part(c.locator,' :: ',1) ~ '^https://[a-z0-9.-]+/[A-Za-z0-9._~/-]*
          ))
        ) $$""")
        c.exec_driver_sql('REVOKE ALL ON FUNCTION public.kw_company_channel_allowed(text) FROM PUBLIC')
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')

                 AND split_part(split_part(c.locator,' :: ',1),'/',3)=split_part(p.url,'/',3)
                 AND (split_part(c.locator,' :: ',1)='https://'||split_part(p.url,'/',3)||prefix.path
                      OR left(split_part(c.locator,' :: ',1),length('https://'||split_part(p.url,'/',3)||prefix.path||'/'))='https://'||split_part(p.url,'/',3)||prefix.path||'/')
               )
             )
          ))
        ) $$""")
        c.exec_driver_sql('REVOKE ALL ON FUNCTION public.kw_company_channel_allowed(text) FROM PUBLIC')
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
