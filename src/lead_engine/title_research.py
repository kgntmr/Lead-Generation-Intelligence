"""Finite title-first research for an owned lead request. Never accepts a claim."""
from collections import defaultdict, Counter
from contextlib import ExitStack
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
from threading import Lock
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, Table, Column, String, Integer, Text, DateTime, ForeignKey, select, update

from .demand import LeadRequest, requests, results
from .production_store import utcnow, aware, insert_once, source_policies
from .research_index import ResearchIndex, fingerprint
from .store import m, entities, key, sources
from .titles import CONCEPTS, role_seniority

runs = Table('title_research_runs', m,
    Column('request_id', ForeignKey('lead_requests.id', ondelete='CASCADE'), primary_key=True),
    Column('company_id', ForeignKey('entities.id'), primary_key=True),
    Column('state', String(32), nullable=False),
    Column('dispatched', Integer, nullable=False),
    Column('live', Boolean, nullable=False, default=False),
    Column('started_at', DateTime(timezone=True), nullable=False),
    Column('expires_at', DateTime(timezone=True), nullable=False),
    Column('payload', Text, nullable=False))

# P4.4: per-batch execution ledger. Intent is written before a provider call,
# 'dispatched' immediately before it, the result after it. An interrupted run
# resumes only when no call has an unknown outcome.
attempts = Table('title_research_attempts', m,
    Column('request_id', ForeignKey('lead_requests.id', ondelete='CASCADE'), primary_key=True),
    Column('company_id', ForeignKey('entities.id'), primary_key=True),
    Column('attempt', String(64), primary_key=True),
    Column('state', String(16), nullable=False),
    Column('remaining', Integer, nullable=False),
    Column('result', Text, nullable=False),
    Column('updated_at', DateTime(timezone=True), nullable=False),
    Column('expires_at', DateTime(timezone=True), nullable=False))
SPENT = ('dispatched', 'received', 'failed')
LEASE = timedelta(minutes=10)


class UnknownOutcome(Exception):
    """A provider call was sent and its outcome was never recorded."""


def attempt_key(provider, company, domain, job):
    return fingerprint([provider, company, domain, job.get('batch'), job.get('search_queries')])


def spent(c, request_id, company_id=None):
    q = select(attempts.c.attempt).where(attempts.c.request_id==request_id, attempts.c.state.in_(SPENT))
    if company_id is not None:
        q = q.where(attempts.c.company_id==company_id)
    return len(c.execute(q).all())


def recover(c, request_id):
    """Stale running companies: resume known-safe work, isolate unknown outcomes."""
    resumable = []
    stale = c.execute(select(runs.c.company_id).where(runs.c.request_id==request_id,
        runs.c.state=='running', runs.c.started_at<=utcnow()-LEASE, runs.c.expires_at>utcnow())).scalars().all()
    for company in stale:
        states = set(c.execute(select(attempts.c.state).where(attempts.c.request_id==request_id,
            attempts.c.company_id==company)).scalars())
        if 'dispatched' in states:
            c.execute(update(runs).where(runs.c.request_id==request_id,runs.c.company_id==company)
                      .values(state='interrupted', dispatched=spent(c,request_id,company), payload='{}'))
            continue
        c.execute(update(runs).where(runs.c.request_id==request_id,runs.c.company_id==company)
                  .values(started_at=utcnow()))
        resumable.append(company)
    return resumable


class Approval(BaseModel):
    """Server-side opt-in for private research. Chat cannot supply provider settings."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    approved_by: str = Field(min_length=1)
    permission_ref: str = Field(min_length=1)
    expires_at: datetime
    providers: list[Literal['mwmbl','parallel','you','searxng']] = Field(max_length=4)
    per_company: int = Field(default=3, ge=1, le=5, strict=True)
    max_queries: int = Field(default=50, ge=1, le=100, strict=True)
    mx: bool = Field(default=False, strict=True)


def approval():
    raw = os.getenv('KW_KLI_RESEARCH_APPROVAL')
    if not raw:
        return None
    try:
        config = Approval.model_validate_json(raw)
    except ValueError:
        return None
    if config.expires_at.tzinfo and config.expires_at > utcnow():
        return config
    return None


def approval_digest(config):
    return fingerprint(config.model_dump(mode='json')) if config else None


def require_wake_approval(wake, config):
    if not config or not wake or wake.title_approval_digest != approval_digest(config):
        raise PermissionError('Missing or mismatched title research approval')


def check_wake_approval(store, request_id):
    """Refuse an identity v2 wake before any worker acquisition begins."""
    from .contact_queue import wakes
    with store.engine.connect() as c:
        row = c.execute(select(requests.c.request_json, wakes.c.title_approval_digest)
            .outerjoin(wakes, wakes.c.request_id == requests.c.id)
            .where(requests.c.id == request_id)).first()
    if row and LeadRequest.model_validate_json(row.request_json).identity_v2:
        require_wake_approval(row, approval())


class Quotas(ResearchIndex):
    # Only use the shared SQLite quota ledger. Do not copy private candidate
    # reports into a cross-user cache. Replays use the request-owned DB record.
    def get(self, key):
        return None

    def put(self, key, report):
        pass


class Capture:
    def __init__(self, body, config, companies):
        self.body, self.config, self.companies = body, config, companies
        self.pages = defaultdict(list)
        self.lock = Lock()
        self.remaining = 32_000_000

    def add(self, company, domain, policy, pages):
        with self.lock:
            entries = self.pages[company,domain]
            for url, raw in pages:
                if len(entries)<8 and len(raw)<=self.remaining:
                    self.remaining -= len(raw)
                    entries.append((policy,dict(url=url,html=raw.decode('utf-8','replace'))))


def prepare(store, request_id):
    from .contact_queue import wakes
    with store.engine.begin() as c:
        row = c.execute(select(requests.c.request_json).where(requests.c.id==request_id)).scalar_one()
        body = LeadRequest.model_validate_json(row)
        if not body.identity_v2:
            return None
        config = approval()
        wake = c.execute(select(wakes.c.state, wakes.c.title_approval_digest)
                         .where(wakes.c.request_id == request_id)).first()
        require_wake_approval(wake, config)
        if wake.state == 'cancelled':
            return None
        # Expire the personal payload, retain an idempotency receipt. An interrupted
        # invocation cannot safely be retried after an unknown provider outcome.
        c.execute(update(runs).where(runs.c.expires_at<=utcnow(),runs.c.state!='expired')
                  .values(payload='{}',state='expired'))
        c.execute(update(attempts).where(attempts.c.expires_at<=utcnow(),attempts.c.result!='{}')
                  .values(result='{}'))
        companies = []
        ids = c.execute(select(results.c.entity_id).where(results.c.request_id==request_id)
                        .order_by(results.c.status_at_discovery=='provisional',results.c.entity_id).limit(100)).scalars().all()
        for company in ids:
            if store.blocked(c,company):
                continue
            if insert_once(c,runs,dict(request_id=request_id,company_id=company,
                    started_at=utcnow(),expires_at=min(config.expires_at,utcnow()+timedelta(days=7)),
                    state='running',dispatched=0,payload='{}')):
                companies.append(company)
        companies += [company for company in recover(c,request_id)
                      if company not in companies and not store.blocked(c,company)]
        return Capture(body,config,companies) if companies else None


def progress(c, request_id):
    rows = c.execute(select(runs.c.state,runs.c.dispatched,runs.c.started_at,runs.c.live).where(
        runs.c.request_id==request_id,runs.c.expires_at>utcnow())).all()
    if not rows:
        return None
    counts = Counter('interrupted' if r.state=='running' and
                     utcnow()-aware(r.started_at)>timedelta(minutes=10) else r.state for r in rows)
    state = ('running' if counts['running'] else 'completed' if counts['completed']==len(rows)
             else 'partial' if counts['completed'] or counts['partial'] else 'blocked' if counts['blocked']==len(rows)
             else 'failed')
    return dict(state=state,companies=dict(counts),searches=sum(r.dispatched for r in rows),
                live=any(r.live for r in rows))


def employer(store,c,cid):
    from .domain_context import observations,eligible
    from .company_identity import reviewed_aliases
    company = c.execute(select(entities.c.label).where(
        entities.c.id==cid,entities.c.kind=='legal_entity')).scalar_one_or_none()
    if not company or store.blocked(c,cid):
        return None
    # Never choose between subsidiaries or infer a domain from the business name.
    domains = eligible(observations(store,c,cid),target={})
    if len(domains)!=1:
        return None
    aliases = [a for a in reviewed_aliases(c,cid) if re.fullmatch(r"[\w &.,'’()-]{2,100}",a)]
    return dict(company=company,domain=next(iter(domains)),aliases=sorted(set(aliases))[:5])


def policies_valid(c,cid,domain,policies):
    from .contact_queue import bindings
    from .discovery_scope import read_scope, reviewed_websites, validate_fields, in_scope
    for pid, urls in policies.items():
        p = c.execute(select(source_policies).join(bindings,bindings.c.policy_id==source_policies.c.id)
            .join(sources,sources.c.id==source_policies.c.source_id).where(
                bindings.c.company_id==cid,bindings.c.domain==domain,source_policies.c.id==pid,
                source_policies.c.enabled.is_(True),source_policies.c.expires_at>utcnow(),
                source_policies.c.adapter=='professional_page',sources.c.approved_local==1,
                sources.c.url==source_policies.c.url)).mappings().first()
        if not p:
            return False
        fields = set(json.loads(p['allowed_fields']))
        scope = read_scope(c,pid)
        try:
            validate_fields(p['url'],scope,domain,reviewed_websites(c,cid),fields)
        except (ValueError, PermissionError):
            return False
        if not {'role','profile','email','phone'} <= fields or not all(in_scope(p['url'],scope,u) for u in urls):
            return False
    return True


def allowed(store,c,cid,person):
    from .contact_queue import bindings
    name = person['name'].casefold()
    ids = [key('person',['title_research',cid,name])]
    # Also honour suppressions on the source-scoped identities used by collect().
    for sid in c.execute(select(source_policies.c.source_id).join(bindings,
            bindings.c.policy_id==source_policies.c.id).where(bindings.c.company_id==cid)).scalars():
        ids.append(key('person',sid+':'+key('candidate',[cid,name,person['title'].casefold()])))
    return not store.blocked(c,cid,*ids)


def project_rows(report,body):
    seen = set()
    for section, group in [('main',report['rows']), *report['sections'].items()]:
        if section=='review':
            continue
        count = 0
        for row in group:
            title,role = row['contact_job_title'],row['role_concept']
            if body.department and role.split('.')[0] not in body.department:
                continue
            if body.seniority and role_seniority(title,role) not in body.seniority:
                continue
            name = row['contact_first_name']+' '+row['contact_last_name']
            if name.casefold() in seen or count>=body.contacts_per_company:
                continue
            seen.add(name.casefold())
            count += 1
            targets = body.target_fields
            profile = row['contact_linkedin_profile_url'] if 'profile' in targets else ''
            published = row['contact_email_address'] if 'email' in targets else ''
            guesses = row.get('email_hypotheses',[]) if 'email' in targets and not published else []
            yield dict(section=section,name=name,title=title,requested=row['requested_title'],
                match=row['title_match'],confidence=row['identity_label'],profile=profile,
                phone=row['contact_phone_number'] if 'phone' in targets else '',
                published=published,predicted=guesses[0]['email'] if guesses else '',
                mailbox='NOT_CHECKED',routing=row['routing'] if 'email' in targets else '',
                sources=[url for url in row['identity_sources'] if 'profile' in targets
                         or 'linkedin.com' not in url.lower()][:6])


def observations(store,c,cid,domain,options=None):
    """Existing reviewed first-party graph evidence only, never previous guesses."""
    from .email_intelligence import company_roles
    from .profile_recovery import source_host
    from .reconcile_v2 import concept
    roles,conflicts = company_roles(store,c,cid)
    for pid,role in roles.items():
        source = role['evidence']['url']
        observed = datetime.fromisoformat(role['evidence']['observed_at'])
        if (pid in conflicts or not source or source_host(source)!=domain
                or role['evidence'].get('published_on') or utcnow()-aware(observed)>timedelta(days=30)):
            continue
        proof = fingerprint([role['role_id'],role['name'],role['title'],source,
                             role['evidence']['snapshot_hash']])
        if options is None:
            yield proof
            continue
        value = dict(kind='card',published=None,name=role['name'],title=role['title'],
                     concept=concept(options.matcher,role['title']))
        yield proof,dict(predicate='employer_mention',value=value,source=source,domain=domain)


def run(store,request_id,capture,fetch,*,fixture=False):
    from .identity_v2 import Options
    from .find_contacts import find
    from .search_manager import managed
    from .search_sources import Sources
    from .contact_queue import wakes

    body,config = capture.body,capture.config
    options = Options(body.custom_titles+[CONCEPTS[t]['label'] for t in body.title_ids],mode=body.match_mode)
    deadline = time.monotonic()+180
    with store.engine.connect() as c:
        remaining = max(0, config.max_queries-spent(c,request_id))
    index = None

    def active(c):
        return (approval()==config and c.execute(select(wakes.c.state).where(
            wakes.c.request_id==request_id)).scalar_one()!='cancelled')

    for cid in capture.companies:
        with store.engine.connect() as c:
            dispatched = prior_calls = spent(c,request_id,cid)
            expires = c.execute(select(runs.c.expires_at).where(runs.c.request_id==request_id,
                runs.c.company_id==cid)).scalar_one()
        payload = {}
        state = 'failed'

        def ledger(key, **values):
            with store.engine.begin() as c:
                if not insert_once(c,attempts,dict(dict(request_id=request_id,company_id=cid,attempt=key,
                        result='{}',updated_at=utcnow(),expires_at=expires),**values)):
                    c.execute(update(attempts).where(attempts.c.request_id==request_id,
                        attempts.c.company_id==cid,attempts.c.attempt==key)
                        .values(updated_at=utcnow(),**values))

        def recorded(*args):
            from .search_manager import Batch
            with store.engine.connect() as c:
                row = c.execute(select(attempts.c.state,attempts.c.result).where(
                    attempts.c.request_id==request_id,attempts.c.company_id==cid,
                    attempts.c.attempt==attempt_key(*args))).first()
            if row is None or row.state=='intended':
                return None
            if row.state=='dispatched':
                raise UnknownOutcome('Provider outcome unknown')
            return Batch(**json.loads(row.result))
        try:
            with store.engine.connect() as c:
                if not active(c):
                    return
                scope = employer(store,c,cid)
                if not scope:
                    state = 'blocked'
                    continue
                company,domain = scope['company'],scope['domain']
                pages,policies = [],defaultdict(list)
                for pid,page in capture.pages.pop((cid,domain),[]):
                    pages.append(page)
                    policies[pid].append(page['url'])
                if not policies_valid(c,cid,domain,policies):
                    state = 'blocked'
                    continue
                proofs = dict(observations(store,c,cid,domain,options))
                prior = list(proofs.values())

            def guard():
                if time.monotonic()>=deadline:
                    raise TimeoutError('Title research time budget exhausted')
                with store.engine.connect() as c:
                    if not active(c) or employer(store,c,cid)!=scope or not policies_valid(c,cid,domain,policies):
                        raise PermissionError('Research scope changed')

            opts = dict(identity=options,method='targeted',reviewed=scope['aliases'],research='email' in body.target_fields)
            if config.providers and (remaining or prior_calls) and time.monotonic()<deadline:
                if index is None:
                    index = Quotas(Path(os.environ['KW_KLI_QUOTA_PATH']))
                with ExitStack() as stack:
                    if fixture and fetch is None:
                        raise PermissionError('Fixture cannot call live search')
                    source = fetch or stack.enter_context(Sources(index=index))

                    def dispatch(*args):
                        nonlocal remaining,dispatched
                        guard()
                        if remaining<=0:
                            raise PermissionError('Request search budget exhausted')
                        key = attempt_key(*args)
                        ledger(key,state='intended',remaining=remaining)
                        ledger(key,state='dispatched',remaining=remaining)
                        remaining -= 1
                        dispatched += 1
                        try:
                            batch = source(*args)
                        except Exception as exc:
                            ledger(key,state='failed',remaining=remaining,
                                   result=json.dumps(dict(rows=[],failure=type(exc).__name__)))
                            raise
                        ledger(key,state='received',remaining=remaining,result=json.dumps(
                            dict(rows=batch.rows,failure=batch.failure,retry_after=batch.retry_after)))
                        return batch

                    class Evidence:
                        def observations(self):
                            return prior

                    graph = Evidence()
                    graph.company,graph.domain = company,domain
                    guard()
                    resolver = source.web if config.mx and not fetch and 'email' in body.target_fields else None
                    report = managed(company,domain,pages,index=index,providers=config.providers,fetch=dispatch,
                        resolver=resolver,knowledge=graph,recorded=recorded,
                        budget=min(config.per_company,remaining+prior_calls),**opts)
                state = 'partial' if report['search']['failure'] else 'completed'
            elif pages:
                report = find(company,domain,pages,observations=prior,**opts)
                state = 'partial' if config.providers else 'completed'
            else:
                state = 'blocked'
                continue
            with store.engine.connect() as c:
                if not active(c) or employer(store,c,cid)!=scope or not policies_valid(c,cid,domain,policies):
                    raise PermissionError('Research scope changed')
                people = [r for r in project_rows(report,body) if allowed(store,c,cid,r)]
            payload = dict(scope=scope,policies=policies,proofs=list(proofs),approval=approval_digest(config),
                people=people,runs=[{k:v for k,v in event.items() if k in
                    ('source','batch','reason','count','state','sha256','queries')}
                    for event in report['methodology']['runs']])
        except UnknownOutcome:
            state,payload = 'interrupted',{}
        except PermissionError:
            state = 'blocked'
        except Exception as exc:
            state = 'failed'
            payload = {'error':type(exc).__name__}
        finally:
            with store.engine.begin() as c:
                if not active(c):
                    state,payload = 'blocked',{}
                c.execute(update(runs).where(runs.c.request_id==request_id,runs.c.company_id==cid)
                    .values(state=state,dispatched=dispatched,live=bool(dispatched and fetch is None),
                            payload=json.dumps(payload)))
                # Raw provider rows are only needed to resume this run.
                c.execute(update(attempts).where(attempts.c.request_id==request_id,
                    attempts.c.company_id==cid).values(result='{}'))


def projected(store,request_id,ids):
    """Read only after API ownership and current selection checks, via the contact reader."""
    config = approval()
    if not config:
        return []
    output = []
    with store.engine.connect() as c:
        for record in c.execute(select(runs).where(runs.c.request_id==request_id,
                runs.c.company_id.in_(ids),runs.c.expires_at>utcnow(),
                runs.c.state.in_(['completed','partial'])).order_by(runs.c.company_id)).mappings():
            data = json.loads(record['payload'])
            cid = record['company_id']
            if data['approval'] != approval_digest(config):
                continue
            scope = employer(store,c,cid)
            if scope!=data['scope'] or not policies_valid(c,cid,scope['domain'],data['policies']):
                continue
            if data['proofs'] and not set(data['proofs']).issubset(observations(store,c,cid,scope['domain'])):
                continue
            for person in data['people']:
                if allowed(store,c,cid,person):
                    output.append(dict(company=scope['company'],domain=scope['domain'],**person))
    return output
