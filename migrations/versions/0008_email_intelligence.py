"""Derived company patterns, private enrichment receipts and domain DNS cache."""
from alembic import op
from lead_engine.email_intelligence import NEW_TABLES
revision='0008_email_intelligence'
down_revision='0007_publisher_search'
branch_labels=None
depends_on=None
def upgrade():
    c=op.get_bind()
    for table in NEW_TABLES:table.create(c,checkfirst=True)
    # Receipts are derived and disposable, not the canonical evidence store.
    # Invalidate on relevant evidence mutation, source revocation or suppression.
    if c.dialect.name=='postgresql':
        c.exec_driver_sql("""CREATE FUNCTION kw_invalidate_email_receipts() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
        BEGIN
          DELETE FROM public.company_email_pattern_receipts;
          DELETE FROM public.email_enrichment_receipts;
          RETURN NULL;
        END $$""")
        c.exec_driver_sql('REVOKE ALL ON FUNCTION kw_invalidate_email_receipts() FROM PUBLIC')
        c.exec_driver_sql('CREATE TRIGGER kw_email_claim_insert AFTER INSERT ON claims FOR EACH ROW WHEN (NEW.predicate IN (\'works_at\',\'professional_email_candidate\',\'mail_domain\',\'website_domain\')) EXECUTE FUNCTION kw_invalidate_email_receipts()')
        c.exec_driver_sql('CREATE TRIGGER kw_email_claim_update AFTER UPDATE ON claims FOR EACH ROW WHEN (OLD.predicate IN (\'works_at\',\'professional_email_candidate\',\'mail_domain\',\'website_domain\') OR NEW.predicate IN (\'works_at\',\'professional_email_candidate\',\'mail_domain\',\'website_domain\')) EXECUTE FUNCTION kw_invalidate_email_receipts()')
        c.exec_driver_sql('CREATE TRIGGER kw_email_claim_delete AFTER DELETE ON claims FOR EACH ROW WHEN (OLD.predicate IN (\'works_at\',\'professional_email_candidate\',\'mail_domain\',\'website_domain\')) EXECUTE FUNCTION kw_invalidate_email_receipts()')
        for table in ('suppressions','source_policies','professional_discovery_scopes','sources'):
            c.exec_driver_sql(f'CREATE TRIGGER kw_email_invalidate_{table} AFTER INSERT OR UPDATE OR DELETE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION kw_invalidate_email_receipts()')
    elif c.dialect.name=='sqlite':
        for event,cond in [('INSERT',"NEW.predicate IN ('works_at','professional_email_candidate','mail_domain','website_domain')"),('UPDATE',"OLD.predicate IN ('works_at','professional_email_candidate','mail_domain','website_domain') OR NEW.predicate IN ('works_at','professional_email_candidate','mail_domain','website_domain')"),('DELETE',"OLD.predicate IN ('works_at','professional_email_candidate','mail_domain','website_domain')")]:
            c.exec_driver_sql(f'CREATE TRIGGER kw_email_claim_{event.lower()} AFTER {event} ON claims WHEN {cond} BEGIN DELETE FROM company_email_pattern_receipts; DELETE FROM email_enrichment_receipts; END')
        for table in ('suppressions','source_policies','professional_discovery_scopes','sources'):
            for event in ('INSERT','UPDATE','DELETE'):
                c.exec_driver_sql(f'CREATE TRIGGER kw_email_invalidate_{table}_{event.lower()} AFTER {event} ON {table} BEGIN DELETE FROM company_email_pattern_receipts; DELETE FROM email_enrichment_receipts; END')
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
