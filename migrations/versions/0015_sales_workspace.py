"""Isolated sales operations projection; no production data seeded."""
from alembic import op
from lead_engine.sales_store import TABLES

revision='0015_sales_workspace'
down_revision='0014_title_attempts'
branch_labels=depends_on=None

def upgrade():
    c=op.get_bind()
    for table in TABLES:
        table.create(c,checkfirst=True)
    if c.dialect.name=='postgresql':
        # Never require CREATEROLE during deployment. Runtime memberships
        # and dedicated grants are separate administrator provisioning.
        for table in TABLES:
            c.exec_driver_sql(f'ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY')
        c.exec_driver_sql("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_api') THEN
            GRANT SELECT(subject,active) ON sales_members TO kw_api;
            CREATE POLICY kw_sales_membership_lookup ON sales_members FOR SELECT TO kw_api USING (true);
            END IF; END $$""")

def downgrade():
    raise RuntimeError('Restore verified backup instead of deleting sales activity')
