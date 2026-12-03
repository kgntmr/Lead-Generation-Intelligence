"""A separate restricted read-only database principal for contact export."""
from sqlalchemy import text
from .store import Store

def open_reader(url):
    reader=Store(url,create_schema=False)
    if reader.engine.dialect.name!='postgresql':raise RuntimeError('Private contact reader requires PostgreSQL')
    with reader.engine.connect() as c:
        ok=c.execute(text("""SELECT NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)
        AND pg_has_role(current_user,'kw_contact_reader','MEMBER')
        AND NOT pg_has_role(current_user,'kw_api','MEMBER')
        AND NOT pg_has_role(current_user,'kw_worker','MEMBER')
        AND NOT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND pg_has_role(current_user,tableowner,'MEMBER'))
        AND NOT has_schema_privilege(current_user,'public','CREATE')
        AND NOT has_table_privilege(current_user,'public.claims','INSERT')
        AND NOT has_column_privilege(current_user,'public.claims','status','UPDATE')
        AND NOT has_table_privilege(current_user,'public.verification_requests','SELECT')
        AND (SELECT relrowsecurity FROM pg_class WHERE oid='public.claims'::regclass)
        AND (SELECT relrowsecurity FROM pg_class WHERE oid='public.entities'::regclass)
        FROM pg_roles WHERE rolname=current_user""")).scalar_one()
        if not ok:raise RuntimeError('Unsafe contact reader role')
    return reader
