"""Private operational projection; separate from research claims and requests."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from sqlalchemy import (Table, Column, String, Text, Integer, Boolean, ForeignKey,
                        Index, CheckConstraint, select, update, text)
from .store import m, Store, now
from . import market_research_store as market

members = Table('sales_members', m,
    Column('subject', String(200), primary_key=True),
    Column('label', String(120), nullable=False),
    Column('active', Boolean, nullable=False),
    Column('version', Integer, nullable=False),
    Column('updated_at', String(40), nullable=False))
imports = Table('sales_imports', m,
    Column('version', Integer, primary_key=True),
    Column('digest', String(64), nullable=False, unique=True),
    Column('imported_at', String(40), nullable=False),
    Column('reconciled_at', String(40), nullable=False),
    Column('counts_json', Text, nullable=False))
accounts = Table('sales_accounts', m,
    Column('id', String(80), primary_key=True),
    Column('label', String(240), nullable=False),
    Column('profile_json', Text, nullable=False),
    Column('fingerprint', String(64), nullable=False),
    Column('source_version', ForeignKey('sales_imports.version'), nullable=False),
    Column('active', Boolean, nullable=False),
    Column('approved', Boolean, nullable=False),
    Column('assignee', ForeignKey('sales_members.subject')),
    Column('priority', Integer, nullable=False, default=2),
    Column('stage', String(32), nullable=False, default='new'),
    Column('version', Integer, nullable=False, default=1),
    Column('updated_at', String(40), nullable=False))
Index('ix_sales_assignee', accounts.c.assignee, accounts.c.active, accounts.c.approved)
contacts = Table('sales_contacts', m,
    Column('id', String(80), primary_key=True),
    Column('account_id', ForeignKey('sales_accounts.id'), nullable=False),
    Column('person_id', String(80), nullable=False),
    Column('name', String(240), nullable=False),
    Column('title', String(240), nullable=False),
    Column('channel', String(24), nullable=False),
    Column('value', String(320), nullable=False),
    Column('evidence_json', Text, nullable=False),
    Column('expires_on', String(10), nullable=False),
    Column('fingerprint', String(64), nullable=False),
    Column('source_version', ForeignKey('sales_imports.version'), nullable=False),
    Column('active', Boolean, nullable=False),
    Column('approved', Boolean, nullable=False))
Index('ix_sales_contact_account', contacts.c.account_id, contacts.c.active, contacts.c.approved)
blocks = Table('sales_blocks', m,
    Column('id', String(80), primary_key=True),
    Column('kind', String(24), nullable=False),
    Column('at', String(40), nullable=False))
activities = Table('sales_activities', m,
    Column('id', String(80), primary_key=True),
    Column('account_id', ForeignKey('sales_accounts.id'), nullable=False),
    Column('actor', String(200), nullable=False),
    Column('kind', String(32), nullable=False),
    Column('outcome', String(32), nullable=False),
    Column('contact_id', ForeignKey('sales_contacts.id')),
    Column('note', Text, nullable=False),
    Column('at', String(40), nullable=False),
    Column('payload_hash', String(64), nullable=False))
Index('ix_sales_activity_account', activities.c.account_id, activities.c.at)
tasks = Table('sales_tasks', m,
    Column('id', String(80), primary_key=True),
    Column('account_id', ForeignKey('sales_accounts.id'), nullable=False),
    Column('assignee', ForeignKey('sales_members.subject'), nullable=False),
    Column('due_at', String(40), nullable=False),
    Column('label', String(160), nullable=False),
    Column('state', String(16), nullable=False),
    Column('version', Integer, nullable=False),
    Column('created_at', String(40), nullable=False))
Index('ix_sales_task_due', tasks.c.assignee, tasks.c.state, tasks.c.due_at)
audit = Table('sales_audit', m,
    Column('id', String(80), primary_key=True),
    Column('actor', String(200), nullable=False),
    Column('action', String(40), nullable=False),
    Column('target', String(200), nullable=False),
    Column('at', String(40), nullable=False),
    Column('reason', Text, nullable=False))
corrections = Table('sales_correction_reviews', m,
    Column('id', ForeignKey('sales_activities.id'), primary_key=True),
    Column('reviewer', String(200), nullable=False),
    Column('decision', String(24), nullable=False),
    Column('reason', Text, nullable=False),
    Column('at', String(40), nullable=False))
# Migration 0015 uses TABLES; keep its historical table set unchanged.
TABLES = (members, imports, accounts, contacts, blocks, activities, tasks, audit, corrections)
outreach = Table('sales_outreach_completions', m,
    Column('activity_id', ForeignKey('sales_activities.id'), primary_key=True),
    Column('method', String(16), nullable=False),
    Column('task_id', ForeignKey('sales_tasks.id'), unique=True),
    CheckConstraint("method IN ('call','email','meeting','other','note')", name='ck_sales_outreach_method'))
reads = Table('sales_activity_reads', m,
    Column('activity_id', ForeignKey('sales_activities.id'), primary_key=True),
    Column('reviewer', String(200), primary_key=True),
    Column('at', String(40), nullable=False))
feedback = Table('sales_activity_feedback', m,
    Column('id', String(80), primary_key=True),
    Column('activity_id', ForeignKey('sales_activities.id'), nullable=False),
    Column('author', String(200), nullable=False),
    Column('note', Text, nullable=False),
    Column('at', String(40), nullable=False))
Index('ix_sales_feedback_activity', feedback.c.activity_id, feedback.c.at)
ACTIVITY_TABLES = (outreach, reads, feedback)
# Local sales identities are deliberately independent of the owner identity provider.
credentials = Table('sales_employee_credentials', m,
    Column('subject', ForeignKey('sales_members.subject'), primary_key=True),
    Column('email', String(254), nullable=False, unique=True),
    Column('password_hash', String(160)),
    Column('invite_digest', String(64), unique=True),
    Column('invite_expires', String(40)),
    Column('generation', Integer, nullable=False),
    Column('updated_at', String(40), nullable=False))
AUTH_TABLES = (credentials,)
# Append-only versioned owner relationships. No contact values or credentials.
graph_connections = Table('sales_graph_connections', m,
    Column('id', String(80), primary_key=True),
    Column('version', Integer, primary_key=True),
    Column('source', String(240), nullable=False),
    Column('target', String(240), nullable=False),
    Column('kind', String(32), nullable=False),
    Column('strength', Integer, nullable=False),
    Column('provenance', String(500), nullable=False),
    Column('active', Boolean, nullable=False),
    Column('at', String(40), nullable=False),
    CheckConstraint('strength BETWEEN 1 AND 5', name='ck_sales_graph_strength'),
    CheckConstraint('source <> target', name='ck_sales_graph_distinct'),
    CheckConstraint("kind IN ('referred_by','reports_to','collaborates_with','co_engaged','shared_thread')", name='ck_sales_graph_kind'))
Index('ix_sales_graph_source', graph_connections.c.source)
Index('ix_sales_graph_target', graph_connections.c.target)
GRAPH_TABLES = (graph_connections,)
studio_runs = Table('sales_studio_runs', m,
    Column('id', String(32), primary_key=True),
    Column('actor', String(200), nullable=False),
    Column('request_key', String(80), nullable=False),
    Column('request_json', Text, nullable=False),
    Column('provider', String(40), nullable=False),
    Column('mode', String(20), nullable=False),
    Column('objective', String(30), nullable=False),
    Column('sector', String(30), nullable=False),
    Column('state', String(20), nullable=False),
    Column('created', String(40), nullable=False),
    Column('completed', String(40)),
    Column('graph_version', Integer),
    Column('result_json', Text, nullable=False),
    CheckConstraint("state IN ('running','completed','failed','empty','interrupted')",name='ck_studio_state'))
Index('ix_studio_actor_key',studio_runs.c.actor,studio_runs.c.request_key,unique=True)
studio_evidence = Table('sales_studio_evidence', m,
    Column('id', String(64), primary_key=True),
    Column('actor', String(200), nullable=False),
    Column('run_id', ForeignKey('sales_studio_runs.id'), nullable=False),
    Column('company_id', String(80), nullable=False),
    Column('graph_version', Integer, nullable=False),
    Column('fact_json', Text, nullable=False),
    Column('decision', String(16), nullable=False),
    Column('revision', Integer, nullable=False),
    Column('reviewed_at', String(40), nullable=False),
    CheckConstraint("decision IN ('approved','rejected')",name='ck_studio_evidence_decision'))
Index('ix_studio_evidence_company',studio_evidence.c.actor,studio_evidence.c.company_id)
STUDIO_TABLES = (studio_runs,studio_evidence)


def today():
    return date.today().isoformat()

def timestamp(value):
    """Use UTC-aware canonical strings so due comparisons are lexical and stable."""
    d = datetime.fromisoformat(value)
    if d.tzinfo is None or d.utcoffset() is None:
        raise ValueError('A timezone is required')
    d = d.astimezone(timezone.utc)
    if not datetime.now(timezone.utc)-timedelta(days=1) <= d <= datetime.now(timezone.utc)+timedelta(days=366):
        raise ValueError('Date outside scheduling window')
    return d.isoformat(timespec='seconds')

def scope_identity(store, identity):
    # The original upstream owner remains the only administrator. An enrolled or
    # revoked employee never falls back to broadly privileged legacy lead_user.
    if 'owner' in identity['roles']:
        return identity
    with store.engine.connect() as c:
        membership = c.execute(select(members.c.active).where(members.c.subject==identity['sub'])).first()
    if membership is None:
        return identity
    from fastapi import HTTPException
    if not membership.active or not set(identity['roles']) & {'lead_user','sales'}:
        raise HTTPException(403, 'Sales workspace access revoked or unavailable')
    return {**identity, 'roles':['sales_rep']}

def check_sales_principal(store, core):
    if store.engine.dialect.name != 'postgresql':
        raise RuntimeError('Sales projection requires PostgreSQL')
    with store.engine.connect() as c, core.engine.connect() as k:
        # Keep personal values out of the core API role. Both principals must
        # address the same database, for immediate role revocation.
        ident = 'SELECT current_database(), inet_server_addr()::text, inet_server_port()'
        if c.execute(text(ident)).one() != k.execute(text(ident)).one():
            raise RuntimeError('Sales projection must use the same database')
        if not c.execute(text("""SELECT NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)
            AND pg_has_role(current_user,'kw_sales_api','MEMBER')
            AND NOT pg_has_role(current_user,'kw_api','MEMBER')
            AND NOT pg_has_role(current_user,'kw_worker','MEMBER')
            AND NOT pg_has_role(current_user,'kw_contact_reader','MEMBER')
            AND NOT pg_has_role(current_user,'kw_contact_worker','MEMBER')
            AND NOT pg_has_role(current_user,'kw_contact_reviewer','MEMBER')
            AND NOT pg_has_role(current_user,'kw_contact_verifier','MEMBER')
            AND NOT has_schema_privilege(current_user,'public','CREATE')
            AND NOT has_table_privilege(current_user,'public.claims','SELECT')
            AND NOT has_table_privilege(current_user,'public.entities','SELECT')
            AND NOT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND pg_has_role(current_user,tableowner,'MEMBER'))
            FROM pg_roles WHERE rolname=current_user""")).scalar_one():
            raise RuntimeError('Unsafe sales runtime role')
        names={r[0] for r in c.execute(text("SELECT relname FROM pg_class JOIN pg_namespace n ON n.oid=relnamespace WHERE n.nspname='public' AND relrowsecurity AND relname LIKE 'sales_%'"))}
        if names != {t.name for t in TABLES + ACTIVITY_TABLES + AUTH_TABLES + GRAPH_TABLES + STUDIO_TABLES}:
            raise RuntimeError('Sales row-level security missing')
        for table in market.READ_TABLES:
            if not c.execute(text("SELECT has_table_privilege(current_user,:name,'SELECT') AND NOT has_table_privilege(current_user,:name,'INSERT') AND NOT has_table_privilege(current_user,:name,'UPDATE') AND NOT has_table_privilege(current_user,:name,'DELETE') AND (SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:name))"),{'name':'public.'+table.name}).scalar_one():raise RuntimeError('Unsafe market research grant')
        if c.execute(text("SELECT has_table_privilege(current_user,'public.market_research_archives','SELECT')")).scalar_one():raise RuntimeError('Unsafe archive access')
        if not c.execute(text("""SELECT has_table_privilege(current_user,'public.sales_employee_credentials','SELECT')
            AND has_table_privilege(current_user,'public.sales_employee_credentials','INSERT')
            AND has_table_privilege(current_user,'public.sales_employee_credentials','UPDATE')
            AND NOT has_table_privilege(current_user,'public.sales_employee_credentials','DELETE')""")).scalar_one():
            raise RuntimeError('Unsafe sales credential grant')
        if not c.execute(text("""SELECT has_table_privilege(current_user,'public.sales_studio_runs','SELECT')
            AND has_table_privilege(current_user,'public.sales_studio_runs','INSERT')
            AND has_table_privilege(current_user,'public.sales_studio_runs','UPDATE')
            AND NOT has_table_privilege(current_user,'public.sales_studio_runs','DELETE')""")).scalar_one():
            raise RuntimeError('Unsafe studio grant')
        if not c.execute(text("""SELECT has_table_privilege(current_user,'public.sales_studio_evidence','SELECT')
            AND has_table_privilege(current_user,'public.sales_studio_evidence','INSERT')
            AND has_table_privilege(current_user,'public.sales_studio_evidence','UPDATE')
            AND NOT has_table_privilege(current_user,'public.sales_studio_evidence','DELETE')""")).scalar_one():
            raise RuntimeError('Unsafe studio evidence grant')
        for table in ACTIVITY_TABLES + GRAPH_TABLES:
            if not c.execute(text("""SELECT has_table_privilege(current_user,:name,'SELECT')
                AND has_table_privilege(current_user,:name,'INSERT')
                AND NOT has_table_privilege(current_user,:name,'UPDATE')
                AND NOT has_table_privilege(current_user,:name,'DELETE')"""),{'name':'public.'+table.name}).scalar_one():
                raise RuntimeError('Unsafe sales accountability grant')

@contextmanager
def transaction(store, identity, *, write=False):
    """One bounded request with transaction-local RLS context, no client actor IDs."""
    with store.engine.begin() as c:
        if c.dialect.name == 'postgresql':
            c.execute(text("SELECT set_config('kw.sales_subject', :sub, true), set_config('kw.sales_owner', :owner, true)"),
                {'sub':identity['sub'],'owner':'1' if 'owner' in identity['roles'] else '0'})
            # Serialise with the private import and operational writes; avoid
            # approval/suppression/reassignment races. Read locks are shared.
            lock='pg_advisory_xact_lock' if write else 'pg_advisory_xact_lock_shared'
            c.execute(text(f'SELECT {lock}(726104025)'))
        elif write:
            c.exec_driver_sql('BEGIN IMMEDIATE')
        if 'owner' not in identity['roles']:
            member=c.execute(select(members.c.version).where(members.c.subject==identity['sub'],members.c.active.is_(True))).first()
            if not member:
                from fastapi import HTTPException
                raise HTTPException(403,'Sales workspace access revoked')
            if 'employee_generation' in identity:
                if c.dialect.name=='postgresql':
                    c.execute(text("SELECT set_config('kw.sales_auth_subject',:sub,true)"),{'sub':identity['sub']})
                auth=c.execute(select(credentials.c.generation,credentials.c.password_hash).where(credentials.c.subject==identity['sub'])).first()
                if not auth or not auth.password_hash or auth.generation!=identity['employee_generation'] or member.version!=identity['employee_member_version']:
                    from fastapi import HTTPException
                    raise HTTPException(401,'Employee session ended')
        yield c
