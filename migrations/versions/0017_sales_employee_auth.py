"""Independent employee identities and one-time password setup."""
from alembic import op
from sqlalchemy import text
from lead_engine.sales_store import AUTH_TABLES
from lead_engine.sales_policies import auth_statements

revision='0017_sales_employee_auth'
down_revision='0016_sales_activity'
branch_labels=depends_on=None
depends_on=None

def upgrade():
    c=op.get_bind()
    for table in AUTH_TABLES:table.create(c,checkfirst=True)
    if c.dialect.name=='postgresql':
        for table in AUTH_TABLES:c.exec_driver_sql(f'ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY')
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname='kw_sales_api'")).first():
            for sql in auth_statements():c.exec_driver_sql(sql)

def downgrade():
    raise RuntimeError('Restore verified backup instead of deleting employee credentials')
