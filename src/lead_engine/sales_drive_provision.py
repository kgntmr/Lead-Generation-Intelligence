"""One-time owner-authorized provisioning. Set both secrets through Railway."""
import os
import psycopg
from psycopg import sql

ROLE='kw_sales_import'
LOGIN='kw_sales_import_login'
TABLES=('sales_imports','sales_accounts','sales_contacts','sales_blocks')

def provision():
    dsn=os.environ['KW_MIGRATION_DATABASE_URL'].replace('postgresql+psycopg://','postgresql://',1)
    if dsn.startswith('postgres://'):dsn='postgresql://'+dsn.removeprefix('postgres://')
    password=os.environ['KLI_DRIVE_IMPORT_DB_PASSWORD']
    if len(password)<32:raise ValueError('Distinct private import credential required')
    with psycopg.connect(dsn) as conn, conn.cursor() as c:
        c.execute('SELECT rolname FROM pg_roles WHERE rolname IN (%s,%s)',(ROLE,LOGIN))
        if c.fetchall():raise RuntimeError('Importer role exists; use reviewed credential rotation')
        c.execute('CREATE ROLE kw_sales_import NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
        c.execute(sql.SQL('CREATE ROLE kw_sales_import_login LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}').format(sql.Literal(password)))
        c.execute('GRANT kw_sales_import TO kw_sales_import_login')
        c.execute('SELECT current_database()')
        c.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO kw_sales_import_login').format(sql.Identifier(c.fetchone()[0])))
        c.execute('GRANT USAGE ON SCHEMA public TO kw_sales_import')
        for table in TABLES:
            t=sql.Identifier('public',table)
            c.execute(sql.SQL('GRANT SELECT, INSERT ON {} TO kw_sales_import').format(t))
            c.execute(sql.SQL('ALTER TABLE {} ENABLE ROW LEVEL SECURITY').format(t))
            c.execute(sql.SQL('CREATE POLICY kw_import_scope ON {} FOR ALL TO kw_sales_import USING (true) WITH CHECK (true)').format(t))
        c.execute('GRANT UPDATE(reconciled_at) ON public.sales_imports TO kw_sales_import')
        c.execute('GRANT UPDATE(label,profile_json,fingerprint,source_version,active,approved,version,updated_at) ON public.sales_accounts TO kw_sales_import')
        c.execute('GRANT UPDATE(person_id,account_id,name,title,channel,value,evidence_json,expires_on,fingerprint,source_version,active,approved) ON public.sales_contacts TO kw_sales_import')
        # SECURITY DEFINER permits only the exact fixed table locks/read needed
        # for the transaction; no arbitrary SQL, mutation, or row details.
        c.execute("""CREATE FUNCTION public.kw_sales_import_live_blocks() RETURNS SETOF text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
            LOCK TABLE public.suppressions IN SHARE MODE;
            LOCK TABLE public.sales_blocks IN SHARE ROW EXCLUSIVE MODE;
            RETURN QUERY SELECT entity_id::text FROM public.suppressions;
        END $$""")
        c.execute('REVOKE ALL ON FUNCTION public.kw_sales_import_live_blocks() FROM PUBLIC')
        c.execute('GRANT EXECUTE ON FUNCTION public.kw_sales_import_live_blocks() TO kw_sales_import')
        from . import market_research_store as market
        c.execute("SELECT to_regclass('public.market_research_versions')")
        if c.fetchone()[0]:
            for statement in market.importer_statements():c.execute(statement)
    print('Restricted private sales import principal provisioned')

if __name__=='__main__':provision()
