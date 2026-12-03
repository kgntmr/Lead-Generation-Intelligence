"""Professional source bindings, request-linked jobs and wake records."""
from alembic import op
from lead_engine.contact_queue import NEW_TABLES
from lead_engine.watchlists import subscriptions
revision='0005_contact_queue'
down_revision='0004_demand'
branch_labels=None
depends_on=None
def upgrade():
    for table in (*NEW_TABLES,subscriptions):table.create(op.get_bind(),checkfirst=True)
    c=op.get_bind()
    if c.dialect.name=='postgresql':
        c.exec_driver_sql("""CREATE FUNCTION kw_lock_source_policy() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$ BEGIN PERFORM pg_advisory_xact_lock(726104022); IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW; END $$""")
        c.exec_driver_sql('CREATE TRIGGER kw_lock_source_policies BEFORE INSERT OR UPDATE OR DELETE ON source_policies FOR EACH ROW EXECUTE FUNCTION kw_lock_source_policy()')
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
