"""One-time owner-authorised provisioning, separate from existing logins."""
import os
import psycopg
from psycopg import sql
from lead_engine.sales_policies import sql_statements

def provision():
    dsn=os.environ['KW_MIGRATION_DATABASE_URL'].replace('postgresql+psycopg://','postgresql://',1)
    if dsn.startswith('postgres://'):dsn='postgresql://'+dsn.removeprefix('postgres://')
    password=os.environ['KW_SALES_API_DB_PASSWORD']
    if len(password)<24:raise ValueError('Distinct strong private sales credential required')
    with psycopg.connect(dsn) as c:
        with c.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname='kw_sales_api_login'")
            if cur.fetchone():raise RuntimeError('Sales login already exists; use reviewed credential rotation')
            for statement in sql_statements():cur.execute(statement)
            cur.execute(sql.SQL("CREATE ROLE kw_sales_api_login LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}").format(sql.Literal(password)))
            cur.execute('GRANT kw_sales_api TO kw_sales_api_login')
            cur.execute('SELECT current_database()')
            cur.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO kw_sales_api_login').format(sql.Identifier(cur.fetchone()[0])))
    print('Restricted sales runtime principal provisioned')
if __name__=='__main__':provision()
