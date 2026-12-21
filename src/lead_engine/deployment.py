"""Fail-closed production database checks; no credentials in diagnostics."""
from sqlalchemy import text

REVISION='0019_sales_studio'
RLS_TABLES=('entities','claims','company_search_documents','title_research_runs','title_research_attempts','sales_members')

def check_runtime(c):
    if c.dialect.name!='postgresql':raise RuntimeError('Production requires PostgreSQL')
    role=c.execute(text("""SELECT NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)
      AND pg_has_role(current_user,'kw_api','MEMBER')
      AND NOT pg_has_role(current_user,'kw_worker','MEMBER')
      AND NOT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND pg_has_role(current_user,tableowner,'MEMBER'))
      AND NOT has_schema_privilege(current_user,'public','CREATE')
      AND NOT has_table_privilege(current_user,'public.verification_requests','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_contacts','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_outreach_completions','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_activity_feedback','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_activity_reads','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_employee_credentials','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_graph_connections','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_studio_runs','SELECT')
      AND NOT has_table_privilege(current_user,'public.sales_studio_evidence','SELECT')
      AND NOT has_table_privilege(current_user,'public.market_research_nodes','SELECT')
      AND NOT has_table_privilege(current_user,'public.market_research_claims','SELECT')
      AND NOT has_table_privilege(current_user,'public.market_research_archives','SELECT')
      AND has_column_privilege(current_user,'public.sales_members','active','SELECT')
      AND NOT has_table_privilege(current_user,'public.source_policies','UPDATE')
      AND NOT has_column_privilege(current_user,'public.title_research_runs','payload','SELECT')
      AND NOT has_column_privilege(current_user,'public.claims','value_json','UPDATE')
      FROM pg_roles WHERE rolname=current_user""")).scalar_one()
    if not role:raise RuntimeError('Unsafe runtime role')
    revision=c.execute(text('SELECT version_num FROM public.alembic_version')).scalar_one()
    if revision!=REVISION:raise RuntimeError('Database migration required')
    rows=c.execute(text("""SELECT relname,relrowsecurity FROM pg_class
      JOIN pg_namespace n ON n.oid=relnamespace
      WHERE n.nspname='public' AND relname IN ('entities','claims','company_search_documents','title_research_runs','title_research_attempts','sales_members')""")).all()
    if dict(rows)!={t:True for t in RLS_TABLES}:raise RuntimeError('Required row-level security missing')
    return True
