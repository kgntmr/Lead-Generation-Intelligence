"""Versioned operational tables and durable, fenced research jobs."""
from datetime import datetime, timedelta, timezone
import secrets
from sqlalchemy import (Table, Column, String, Text, Integer, DateTime, Boolean, ForeignKey,
                        UniqueConstraint, Index, select, update, insert, and_, or_, func)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .store import m, entities, claims, sources, snapshots, Store, key, digest

UTC = timezone.utc

def utcnow():
    return datetime.now(UTC)

def aware(dt):
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt

source_policies = Table('source_policies', m,
    Column('id', String(80), primary_key=True), Column('source_id', ForeignKey('sources.id'), nullable=False),
    Column('version', Integer, nullable=False), Column('url', Text, nullable=False),
    Column('adapter', String(30), nullable=False), Column('approved_by', Text, nullable=False),
    Column('licence', Text, nullable=False), Column('purpose', Text, nullable=False),
    Column('allowed_fields', Text, nullable=False), Column('expires_at', DateTime(timezone=True), nullable=False),
    Column('enabled', Boolean, nullable=False), Column('interval_seconds', Integer, nullable=False),
    Column('next_due', DateTime(timezone=True), nullable=False), Column('etag', Text),
    Column('modified', Text), Column('last_success', DateTime(timezone=True)),
    UniqueConstraint('source_id', 'version'))
jobs = Table('research_jobs', m, Column('id', String(80), primary_key=True),
    Column('policy_id', ForeignKey('source_policies.id'), nullable=False),
    Column('state', String(20), nullable=False), Column('due_at', DateTime(timezone=True), nullable=False),
    Column('lease_until', DateTime(timezone=True)), Column('token', String(64)),
    Column('attempts', Integer, nullable=False, default=0), Column('error_code', String(80)),
    Column('result', Text), Column('created_at', DateTime(timezone=True), nullable=False))
Index('ix_job_due', jobs.c.state, jobs.c.due_at)
fetch_reservations = Table('fetch_reservations', m, Column('id', String(80), primary_key=True),
    Column('day', String(10), nullable=False), Column('job_id', ForeignKey('research_jobs.id'), nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False))
quotas = Table('daily_quotas', m, Column('day', String(10), primary_key=True), Column('used', Integer, nullable=False))
verification_results = Table('verification_results', m, Column('id', String(80), primary_key=True),
    Column('candidate_claim', ForeignKey('claims.id'), nullable=False), Column('provider', String(80), nullable=False),
    Column('result', Text, nullable=False), Column('checked_at', DateTime(timezone=True), nullable=False),
    Column('expires_at', DateTime(timezone=True), nullable=False))
audit = Table('audit_events', m, Column('id', String(80), primary_key=True), Column('actor', String(200), nullable=False),
    Column('action', String(80), nullable=False), Column('target', String(80), nullable=False),
    Column('at', DateTime(timezone=True), nullable=False))
NEW_TABLES = [source_policies, jobs, fetch_reservations, quotas, verification_results, audit]


def insert_once(c, table, row):
    builder = {'postgresql': pg_insert, 'sqlite': sqlite_insert}.get(c.dialect.name)
    if builder is None:
        raise RuntimeError('Unsupported database')
    pk = list(table.primary_key.columns)[0]
    statement = builder(table).values(**row).on_conflict_do_nothing().returning(pk)
    return int(c.execute(statement).scalar_one_or_none() is not None)


def schedule(c, now=None):
    now = now or utcnow()
    q = select(source_policies).where(source_policies.c.enabled.is_(True),source_policies.c.adapter!='professional_page',
        source_policies.c.expires_at > now, source_policies.c.next_due <= now).order_by(source_policies.c.next_due).limit(200)
    if c.dialect.name == 'postgresql':
        q = q.with_for_update(skip_locked=True)
    count = 0
    for p in c.execute(q).mappings():
        jid = key('job', [p['id'], aware(p['next_due']).isoformat()])
        count += insert_once(c, jobs, dict(id=jid, policy_id=p['id'], state='queued', due_at=now, attempts=0, created_at=now))
        c.execute(update(source_policies).where(source_policies.c.id == p['id']).values(next_due=now+timedelta(seconds=p['interval_seconds'])))
    return count


def lease(c, now=None, seconds=120, *, professional=False, job_ids=None):
    now = now or utcnow()
    scope=select(source_policies.c.id).where(source_policies.c.adapter=='professional_page' if professional else source_policies.c.adapter!='professional_page')
    stale=and_(jobs.c.state=='running',jobs.c.lease_until<=now,jobs.c.attempts>=3,jobs.c.policy_id.in_(scope))
    if job_ids is not None:stale=and_(stale,jobs.c.id.in_(job_ids))
    c.execute(update(jobs).where(stale).values(state='failed',error_code='lease_exhausted',token=None))
    eligible = or_(and_(jobs.c.state=='queued', jobs.c.due_at<=now), and_(jobs.c.state=='running',jobs.c.lease_until<=now))
    eligible=and_(eligible,jobs.c.policy_id.in_(scope))
    if job_ids is not None:eligible=and_(eligible,jobs.c.id.in_(job_ids))
    q = select(jobs).where(eligible,jobs.c.attempts<3).order_by(jobs.c.due_at,jobs.c.id).limit(1)
    if c.dialect.name=='postgresql': q=q.with_for_update(skip_locked=True)
    row = c.execute(q).mappings().first()
    if not row: return None
    token=secrets.token_hex(24)
    result=c.execute(update(jobs).where(jobs.c.id==row['id'],eligible,jobs.c.attempts==row['attempts']).values(state='running',token=token,lease_until=now+timedelta(seconds=seconds),attempts=row['attempts']+1))
    return {**row,'token':token,'attempts':row['attempts']+1} if result.rowcount==1 else None


def fenced(c, job, now=None):
    now=now or utcnow()
    q=select(jobs).where(jobs.c.id==job['id'],jobs.c.token==job['token'],jobs.c.state=='running',jobs.c.lease_until>now)
    if c.dialect.name=='postgresql':q=q.with_for_update()
    if not c.execute(q).first(): raise PermissionError('Lease lost')


def finish(c, job, state, *, result=None, error=None, now=None,retry_delay=None):
    now=now or utcnow();fenced(c,job,now)
    if state not in {'completed','blocked','failed','queued'}: raise ValueError('Invalid job state')
    c.execute(update(jobs).where(jobs.c.id==job['id']).values(state=state,token=None,lease_until=None,result=result,error_code=error,due_at=now+timedelta(seconds=60*job['attempts'] if retry_delay is None else min(300,max(1,retry_delay))) if state=='queued' else now))


def reserve_fetch(c,job,limit,now=None,*,resource=None):
    now=now or utcnow();fenced(c,job,now)
    day=now.date().isoformat();rid=key('fetch',[job['id'],job['attempts']] if resource is None else [job['id'],job['attempts'],resource])
    if c.execute(select(fetch_reservations.c.id).where(fetch_reservations.c.id==rid)).first(): raise PermissionError('Attempt already reserved')
    insert_once(c,quotas,dict(day=day,used=0))
    if not c.execute(update(quotas).where(quotas.c.day==day,quotas.c.used<limit).values(used=quotas.c.used+1)).rowcount: raise PermissionError('Fetch budget exhausted')
    c.execute(insert(fetch_reservations).values(id=rid,day=day,job_id=job['id'],created_at=now))


def audit_event(c,actor,action,target):
    c.execute(insert(audit).values(id=key('audit',secrets.token_hex(24)),actor=actor,action=action,target=target,at=utcnow()))
