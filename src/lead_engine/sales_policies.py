"""RLS and least privilege for the operational sales projection.

The core API may read membership only; it cannot read the new contact values.
The dedicated projection principal cannot read original research claims.
"""
OWNER="current_setting('kw.sales_owner', true) = '1'"
ACTOR="current_setting('kw.sales_subject', true)"
# RLS relies on the server's transaction-scoped identity. The runtime has no
# migration/import privileges. Explicit application predicates also apply.
ACCOUNT=f"({OWNER} OR (assignee={ACTOR} AND active AND approved))"
MEMBER=f"({OWNER} OR subject={ACTOR})"
def linked(table):
    return f"EXISTS (SELECT 1 FROM sales_accounts a WHERE a.id={table}.account_id AND a.assignee={ACTOR} AND a.active AND a.approved)"
CONTACT=f"({OWNER} OR (active AND approved AND expires_on >= CURRENT_DATE::text AND {linked('sales_contacts')}))"
ACTIVITY=f"({OWNER} OR (actor={ACTOR} AND {linked('sales_activities')}))"
TASK=f"({OWNER} OR (assignee={ACTOR} AND {linked('sales_tasks')}))"

def activity_statements():
    # The activity lookup inherits its RLS, so employees see only their own
    # events for still-authorised accounts; owners can review historical events.
    for table in ('sales_outreach_completions','sales_activity_reads','sales_activity_feedback'):
        yield f'REVOKE ALL ON {table} FROM PUBLIC,kw_sales_api'
        yield f'GRANT SELECT,INSERT ON {table} TO kw_sales_api'
        yield f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY'
        for name in ('kw_sales_read','kw_sales_insert'):
            yield f'DROP POLICY IF EXISTS {name} ON {table}'
        event=f"EXISTS (SELECT 1 FROM sales_activities a WHERE a.id={table}.activity_id AND a.actor={ACTOR})"
        if table=='sales_activity_reads':
            read=write=f"({OWNER} AND reviewer={ACTOR})"
        elif table=='sales_activity_feedback':
            read=f"({OWNER} OR {event})"
            write=f"({OWNER} AND author={ACTOR})"
        else:
            read=write=f"({OWNER} OR {event})"
        yield f'CREATE POLICY kw_sales_read ON {table} FOR SELECT TO kw_sales_api USING ({read})'
        yield f'CREATE POLICY kw_sales_insert ON {table} FOR INSERT TO kw_sales_api WITH CHECK ({write})'


def auth_statements():
    t='sales_employee_credentials'
    # Authentication transactions set exactly one server-derived lookup value.
    # The unauthenticated caller never controls RLS settings or member roles.
    subject="subject=current_setting('kw.sales_auth_subject',true)"
    lookup=f"({OWNER} OR {subject} OR email=nullif(current_setting('kw.sales_auth_email',true),'') OR invite_digest=nullif(current_setting('kw.sales_auth_invite',true),''))"
    yield f'REVOKE ALL ON {t} FROM PUBLIC,kw_sales_api'
    yield f'GRANT SELECT,INSERT,UPDATE ON {t} TO kw_sales_api'
    yield f'ALTER TABLE {t} ENABLE ROW LEVEL SECURITY'
    for name in ('kw_auth_read','kw_auth_insert','kw_auth_update'):
        yield f'DROP POLICY IF EXISTS {name} ON {t}'
    yield f'CREATE POLICY kw_auth_read ON {t} FOR SELECT TO kw_sales_api USING ({lookup})'
    yield f'CREATE POLICY kw_auth_insert ON {t} FOR INSERT TO kw_sales_api WITH CHECK ({OWNER})'
    yield f'CREATE POLICY kw_auth_update ON {t} FOR UPDATE TO kw_sales_api USING ({OWNER} OR {subject}) WITH CHECK ({OWNER} OR {subject})'


def graph_statements():
    t='sales_graph_connections'
    yield f'REVOKE ALL ON {t} FROM PUBLIC,kw_sales_api'
    yield f'GRANT SELECT,INSERT ON {t} TO kw_sales_api'
    yield f'ALTER TABLE {t} ENABLE ROW LEVEL SECURITY'
    yield f'DROP POLICY IF EXISTS kw_graph_owner ON {t}'
    yield f'CREATE POLICY kw_graph_owner ON {t} FOR ALL TO kw_sales_api USING ({OWNER}) WITH CHECK ({OWNER})'


def studio_statements(tables=('sales_studio_runs','sales_studio_evidence')):
    for t in tables:
        yield f'REVOKE ALL ON {t} FROM PUBLIC,kw_sales_api'
        yield f'GRANT SELECT,INSERT,UPDATE ON {t} TO kw_sales_api'
        yield f'ALTER TABLE {t} ENABLE ROW LEVEL SECURITY'
        yield f'DROP POLICY IF EXISTS kw_studio_owner ON {t}'
        yield f'CREATE POLICY kw_studio_owner ON {t} FOR ALL TO kw_sales_api USING ({OWNER} AND actor={ACTOR}) WITH CHECK ({OWNER} AND actor={ACTOR})'


def sql_statements():
    from . import market_research_store as market
    yield """DO $$ BEGIN
      IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_sales_api') THEN
        CREATE ROLE kw_sales_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
      END IF;
      END $$"""
    yield 'ALTER ROLE kw_sales_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS'
    yield 'GRANT USAGE ON SCHEMA public TO kw_sales_api'
    for table,privs,using in (
        ('sales_members','SELECT,INSERT,UPDATE',MEMBER),
        ('sales_imports','SELECT',f"({OWNER} OR {ACTOR} IS NOT NULL)"),
        ('sales_accounts','SELECT,UPDATE',ACCOUNT),
        ('sales_contacts','SELECT,UPDATE',CONTACT),
        ('sales_blocks','SELECT,INSERT',f"({OWNER} OR {ACTOR} IS NOT NULL)"),
        ('sales_activities','SELECT,INSERT',ACTIVITY),
        ('sales_tasks','SELECT,INSERT,UPDATE',TASK),
        ('sales_audit','INSERT',f"({OWNER} OR actor={ACTOR})"),
        ('sales_correction_reviews','SELECT,INSERT',OWNER),
    ):
        yield f'REVOKE ALL ON {table} FROM PUBLIC,kw_sales_api'
        # Original private source data is not accessible; projected fields are
        # grant-limited below. No DELETE or import-table writes for API.
        if table=='sales_accounts':
            yield f'GRANT SELECT ON {table} TO kw_sales_api'
            yield f'GRANT UPDATE(approved,assignee,priority,stage,version,updated_at) ON {table} TO kw_sales_api'
        elif table=='sales_contacts':
            yield f'GRANT SELECT ON {table} TO kw_sales_api'
            yield f'GRANT UPDATE(approved) ON {table} TO kw_sales_api'
        else:
            yield f'GRANT {privs} ON {table} TO kw_sales_api'
        yield f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY'
        yield f'DROP POLICY IF EXISTS kw_sales_scope ON {table}'
        yield f'CREATE POLICY kw_sales_scope ON {table} FOR ALL TO kw_sales_api USING ({using}) WITH CHECK ({using})'
    yield "DO $$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_api') THEN GRANT SELECT(subject,active) ON sales_members TO kw_api; END IF; END $$"
    yield 'DROP POLICY IF EXISTS kw_sales_membership_lookup ON sales_members'
    yield """DO $$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_api') THEN
        CREATE POLICY kw_sales_membership_lookup ON sales_members FOR SELECT TO kw_api USING (true);
        END IF; END $$"""

    yield from activity_statements()
    yield from auth_statements()
    # Fresh bootstrap may provision after migrations; earlier revisions do not yet have this table.
    yield "DO $$ BEGIN IF to_regclass('public.sales_graph_connections') IS NOT NULL THEN " + "; ".join(graph_statements()) + "; END IF; END $$"
    for table in ('sales_studio_runs','sales_studio_evidence'):
        yield "DO $$ BEGIN IF to_regclass('public."+table+"') IS NOT NULL THEN " + "; ".join(studio_statements((table,))) + "; END IF; END $$"
    yield "DO $$ BEGIN IF to_regclass('public.market_research_versions') IS NOT NULL THEN " + "; ".join(market.owner_statements()) + "; END IF; END $$"

def apply(c):
    for sql in sql_statements():
        c.exec_driver_sql(sql)
