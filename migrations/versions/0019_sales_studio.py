"""Owner-scoped research job records; no graph writes."""
from alembic import op
from sqlalchemy import text
from lead_engine.sales_store import STUDIO_TABLES
from lead_engine.sales_policies import studio_statements

revision='0019_sales_studio'
down_revision='0018_sales_graph'
branch_labels=depends_on=None

def upgrade():
    c=op.get_bind()
    for table in STUDIO_TABLES:
        table.create(c,checkfirst=True)
        if c.dialect.name=='postgresql':
            c.exec_driver_sql(f'ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY')
    if c.dialect.name=='postgresql' and c.execute(text("SELECT 1 FROM pg_roles WHERE rolname='kw_sales_api'")).first():
        for sql in studio_statements():c.exec_driver_sql(sql)

def downgrade():
    raise RuntimeError('Restore verified backup rather than deleting research records')
