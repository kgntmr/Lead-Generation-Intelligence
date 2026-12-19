"""Append-only outreach completion, read receipts and feedback."""
from alembic import op
from sqlalchemy import text
from lead_engine.sales_store import ACTIVITY_TABLES
from lead_engine.sales_policies import activity_statements

revision='0016_sales_activity'
down_revision='0015_sales_workspace'
branch_labels=depends_on=None

def upgrade():
    c=op.get_bind()
    for table in ACTIVITY_TABLES:
        table.create(c,checkfirst=True)
    if c.dialect.name=='postgresql':
        for table in ACTIVITY_TABLES:
            c.exec_driver_sql(f'ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY')
        # Existing production role is already provisioned; fresh installations
        # grant these permissions with the usual administrator provisioning.
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname='kw_sales_api'")).first():
            for sql in activity_statements():c.exec_driver_sql(sql)

def downgrade():
    raise RuntimeError('Restore verified backup instead of deleting sales activity')
