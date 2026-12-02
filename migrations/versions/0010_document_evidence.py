"""Document provenance and corporate-identity evidence invalidation."""
from alembic import op
from lead_engine.document_evidence import documents
revision='0010_document_evidence'
down_revision='0009_reverse_discovery'
branch_labels=None
depends_on=None
def upgrade():
    c=op.get_bind()
    documents.create(c,checkfirst=True)
    if c.dialect.name=='postgresql':
        for event,ref in [('INSERT','NEW'),('DELETE','OLD')]:
            c.exec_driver_sql(f"CREATE TRIGGER kw_identity_{event.lower()} AFTER {event} ON claims FOR EACH ROW WHEN ({ref}.predicate='company_identity_observation') EXECUTE FUNCTION kw_invalidate_email_receipts()")
        c.exec_driver_sql("CREATE TRIGGER kw_identity_update AFTER UPDATE ON claims FOR EACH ROW WHEN (OLD.predicate='company_identity_observation' OR NEW.predicate='company_identity_observation') EXECUTE FUNCTION kw_invalidate_email_receipts()")
    else:
        for event,cond in [('INSERT',"NEW.predicate='company_identity_observation'"),('DELETE',"OLD.predicate='company_identity_observation'"),('UPDATE',"OLD.predicate='company_identity_observation' OR NEW.predicate='company_identity_observation'")]:
            c.exec_driver_sql(f'CREATE TRIGGER kw_identity_{event.lower()} AFTER {event} ON claims WHEN {cond} BEGIN DELETE FROM company_email_pattern_receipts; DELETE FROM email_enrichment_receipts; END')
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
