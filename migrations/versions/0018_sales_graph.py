"""Owner-only append-only graph connection revisions."""
from alembic import op
from sqlalchemy import text
from lead_engine.sales_store import GRAPH_TABLES
from lead_engine.sales_policies import graph_statements
from lead_engine import market_research_store as market

revision='0018_sales_graph'
down_revision='0017_sales_employee_auth'
branch_labels=depends_on=None

def upgrade():
    c=op.get_bind()
    for table in GRAPH_TABLES + market.TABLES:table.create(c,checkfirst=True)
    if c.dialect.name=='postgresql':
        for table in GRAPH_TABLES + market.TABLES:c.exec_driver_sql(f'ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY')
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname='kw_sales_api'")).first():
            for sql in (*graph_statements(),*market.owner_statements()):c.exec_driver_sql(sql)
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname='kw_sales_import'")).first():
            for sql in market.importer_statements():c.exec_driver_sql(sql)

def downgrade():
    raise RuntimeError('Restore verified backup instead of deleting owner relationships')
