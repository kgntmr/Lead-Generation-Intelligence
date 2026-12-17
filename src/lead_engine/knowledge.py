"""Wave 2 knowledge ledger: classified, expiring and reviewable research evidence.

Offline core for P2.1-P2.6 on a private research graph store. Every function
that depends on time takes an explicit ``now`` so retention can be verified on
a controlled clock. Nothing here publishes, sends or promotes a prediction.

Retention categories (frozen programme, mandatory retention policy):

- incidental non-targets are discarded before storage;
- non-winning candidates keep only a request-keyed digest, at most 24 hours;
- reviewable candidates keep their details for at most seven days;
- reviewed evidence keeps an approved, claim-specific expiry. There is no
  default: a kind without an approved period cannot be accepted.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import hmac
import json
import uuid

from sqlalchemy import (Column, Float, Integer, MetaData, String, Table, Text, delete,
                        or_, select, update)

from .employer_identity import EmployerIdentity
from .research_evidence import person_key
from .store import digest, key

km = MetaData()
observations = Table(
    'knowledge_observations', km,
    Column('id', String(80), primary_key=True),
    Column('category', String(20), nullable=False),
    Column('kind', String(40), nullable=False),
    Column('request_id', String(80)),
    Column('subject', String(80), nullable=False),
    Column('company', String(80)),
    Column('value_json', Text, nullable=False),
    Column('locator', Text),
    Column('source_family', String(160)),
    Column('confidence', Float, nullable=False),
    Column('discovered_at', String(40), nullable=False),
    Column('expires_at', String(40), nullable=False),
    Column('review', String(20), nullable=False),
    Column('revision', Integer, nullable=False),
    Column('provenance_json', Text, nullable=False),
    Column('predicted', Integer, nullable=False))
decisions = Table(
    'knowledge_decisions', km,
    Column('id', String(80), primary_key=True),
    Column('observation_id', String(80), nullable=False),
    Column('revision', Integer, nullable=False),
    Column('actor', String(120), nullable=False),
    Column('action', String(20), nullable=False),
    Column('at', String(40), nullable=False),
    Column('result_json', Text, nullable=False))
links = Table(
    'knowledge_links', km,
    Column('id', String(80), primary_key=True),
    Column('left', String(80), nullable=False),
    Column('right', String(80), nullable=False),
    Column('relation', String(20), nullable=False),
    Column('state', String(20), nullable=False),
    Column('actor', String(120), nullable=False),
    Column('created_at', String(40), nullable=False),
    Column('reversed_at', String(40)))
attributions = Table(
    'knowledge_attributions', km,
    Column('id', String(80), primary_key=True),
    Column('observation_id', String(80), nullable=False),
    Column('origin', String(64), nullable=False),
    Column('engine', String(80), nullable=False),
    Column('family', String(160), nullable=False),
    Column('strategy', String(80), nullable=False),
    Column('extraction', String(80), nullable=False),
    Column('calls', Integer, nullable=False),
    Column('outcome', String(20), nullable=False))
requests = Table(
    'knowledge_requests', km,
    Column('request_id', String(80), primary_key=True),
    Column('opened_at', String(40), nullable=False))
suppressed = Table(
    'knowledge_suppressed', km,
    Column('subject', String(80), primary_key=True),
    Column('at', String(40), nullable=False))

NON_WINNING_MAX = timedelta(hours=24)
REVIEWABLE_MAX = timedelta(days=7)
REVIEW_SECTIONS = frozenset({'requested_title', 'probable_match', 'review_list',
                             'executive_fallback', 'operations_fallback', 'sheet_correction'})
OBSERVED_SOURCES = frozenset({'page', 'profile', 'registry', 'document'})
TRUSTED = ('accepted', 'corrected')
SINGLE_VALUED = frozenset({'legal_name', 'parent'})


class StaleRevision(Exception):
    """A decision referenced a revision that is no longer current."""


def iso(value):
    if value.tzinfo is None:
        raise ValueError('Use a timezone-aware clock')
    return value.isoformat(timespec='seconds')


def when(value):
    from datetime import timezone
    moment = datetime.fromisoformat(value if 'T' in value else value + 'T00:00:00')
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


class Retention:
    """Approved retention periods for reviewed evidence, by kind and source type."""
    def __init__(self, periods):
        self.periods = {}
        for scope, period in dict(periods).items():
            if not isinstance(period, timedelta) or period <= timedelta(0):
                raise ValueError('Retention periods must be positive')
            self.periods[scope] = period

    def period(self, kind, source):
        found = self.periods.get((kind, source), self.periods.get((kind, None)))
        if found is None:
            raise PermissionError('No approved retention period for this evidence')
        return found


def classify(item):
    """Explicit disposition for one discovered observation, decided before storage."""
    if not item.get('in_scope'):
        return 'discard'
    if item.get('section') in REVIEW_SECTIONS:
        return 'reviewable'
    return 'non_winning'


def independent(sources):
    """Distinct observed origin families. Duplicate origins count once."""
    return {s['family'] for s in sources if s.get('type') in OBSERVED_SOURCES and s.get('family')}


class Ledger:
    def __init__(self, store, secret, retention, *, authorise=None):
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError('Use a private keying secret of at least 32 bytes')
        self.store, self.secret, self.retention = store, secret, retention
        self.authorise = authorise or (lambda actor, row: False)
        km.create_all(store.engine)

    # -- storage helpers -------------------------------------------------
    def _tx(self):
        tx = self.store.engine.begin()
        return _Secure(tx)

    def _row(self, c, obs_id):
        row = c.execute(select(observations).where(observations.c.id == obs_id)).mappings().first()
        if row is None:
            raise KeyError('Unknown observation')
        return dict(row)

    def _blocked(self, c, *subjects):
        subjects = [s for s in subjects if s]
        return bool(subjects and c.execute(select(suppressed.c.subject).where(
            suppressed.c.subject.in_(subjects))).first())

    def keyed(self, request_id, name):
        """Request-specific keyed digest. Still personal data: never reused."""
        material = json.dumps([request_id, person_key(name)]).encode()
        return 'nw:' + hmac.new(self.secret, material, hashlib.sha256).hexdigest()[:40]

    # -- P2.1 classification and storage --------------------------------
    def record(self, item, *, request_id, now):
        """Classify and store one observation. Replays never extend a lifetime."""
        disposition = classify(item)
        if disposition == 'discard':
            return disposition, None
        stamp = iso(now)
        limit = item.get('policy_expires_at')
        sources = list(item.get('sources', ()))[:16]
        with self._tx() as c:
            self.store.put(c, requests, dict(request_id=request_id, opened_at=stamp))
            opened = c.execute(select(requests.c.opened_at).where(
                requests.c.request_id == request_id)).scalar_one()
            if disposition == 'non_winning':
                # The same-request window is 24 hours. After it, a purged digest
                # can never be recreated, so temporary identifiers are not reused.
                if now - when(opened) >= NON_WINNING_MAX:
                    return 'discard', None
                subject = self.keyed(request_id, item['name'])
                if self._blocked(c, subject, item.get('subject')):
                    return 'discard', None
                expires = now + NON_WINNING_MAX
                locator = item.get('safe_locator')
                row = dict(category='non_winning', kind=item['kind'], request_id=request_id,
                           subject=subject, company=item.get('company'), value_json='{}',
                           locator=locator, source_family=None, provenance_json='{}',
                           predicted=int(bool(item.get('predicted'))))
                ident = key('obs', ['non_winning', request_id, subject, item['kind'], locator])
            else:
                subject = item['subject']
                if self._blocked(c, subject):
                    return 'discard', None
                expires = now + REVIEWABLE_MAX
                value = item.get('value', {})
                family = sorted(independent(sources))
                row = dict(category='reviewable', kind=item['kind'], request_id=request_id,
                           subject=subject, company=item.get('company'),
                           value_json=json.dumps(value, sort_keys=True),
                           locator=item.get('locator'), source_family=family[0] if family else None,
                           provenance_json=json.dumps(dict(sources=sources), sort_keys=True),
                           predicted=int(bool(item.get('predicted'))))
                ident = key('obs', ['reviewable', request_id, subject, item['kind'], value,
                                    item.get('locator')])
            if limit:
                expires = min(expires, when(limit))
            row.update(id=ident, confidence=float(item.get('confidence', 0)), discovered_at=stamp,
                       expires_at=iso(expires), review='unreviewed', revision=1)
            self.store.put(c, observations, row)
            for origin in item.get('origins', ())[:16]:
                self._attribute(c, ident, origin)
        return disposition, ident

    def _attribute(self, c, obs_id, origin):
        # The underlying page is the independent origin. Engines that found the
        # same page share one origin; only a digest of its locator is kept.
        source = digest([origin['family'], origin.get('url', '')])
        self.store.put(c, attributions, dict(
            id=key('attr', [obs_id, source, origin['engine']]), observation_id=obs_id,
            origin=source, engine=origin['engine'], family=origin['family'],
            strategy=origin.get('strategy', 'unknown'),
            extraction=origin.get('extraction', 'unknown'),
            calls=int(origin.get('calls', 0)), outcome='unknown'))

    def live(self, c, now, *conditions):
        query = select(observations).where(observations.c.expires_at > iso(now), *conditions)
        hidden = select(suppressed.c.subject)
        return [dict(r) for r in c.execute(query.where(
            observations.c.subject.not_in(hidden)).order_by(observations.c.id)).mappings()]

    def trusted(self, *, now, kind=None, company=None, subject=None):
        """Reviewed, independently supported, unexpired facts only."""
        conditions = [observations.c.category == 'reviewed', observations.c.review.in_(TRUSTED),
                      observations.c.predicted == 0]
        if kind:
            conditions.append(observations.c.kind == kind)
        if company:
            conditions.append(observations.c.company == company)
        if subject:
            conditions.append(observations.c.subject == subject)
        with self.store.engine.connect() as c:
            rows = self.live(c, now, *conditions)
        return [dict(r, value=json.loads(r['value_json'])) for r in rows]

    def purge(self, *, now):
        """Retention cleanup that needs no further search."""
        stamp = iso(now)
        with self._tx() as c:
            gone = select(observations.c.id).where(or_(
                observations.c.expires_at <= stamp,
                observations.c.review.in_(('rejected', 'withdrawn'))))
            ids = [r[0] for r in c.execute(gone)]
            self._erase(c, ids)
        return len(ids)

    def _erase(self, c, ids):
        if not ids:
            return
        c.execute(delete(decisions).where(decisions.c.observation_id.in_(ids)))
        # Keep aggregate source performance, but with random tokens that cannot
        # be linked back to the erased person, request or locator.
        for obs_id in ids:
            rows = [dict(r) for r in c.execute(select(attributions).where(
                attributions.c.observation_id == obs_id)).mappings()]
            token, origins = 'erased:' + uuid.uuid4().hex, {}
            for r in rows:
                origin = origins.setdefault(r['origin'], uuid.uuid4().hex)
                c.execute(delete(attributions).where(attributions.c.id == r['id']))
                c.execute(attributions.insert().values(dict(
                    r, id='erased:' + uuid.uuid4().hex, observation_id=token, origin=origin)))
        c.execute(delete(observations).where(observations.c.id.in_(ids)))

    def withdraw(self, request_id):
        """Request closure or withdrawal ends temporary retention at once."""
        with self._tx() as c:
            ids = [r[0] for r in c.execute(select(observations.c.id).where(
                observations.c.request_id == request_id,
                observations.c.category.in_(('non_winning', 'reviewable'))))]
            self._erase(c, ids)
        return len(ids)

    def suppress(self, subject, *, now):
        """Revocation: erase every record of the subject and refuse new ones."""
        with self._tx() as c:
            self.store.put(c, suppressed, dict(subject=subject, at=iso(now)))
            ids = [r[0] for r in c.execute(select(observations.c.id).where(
                observations.c.subject == subject))]
            self._erase(c, ids)
            c.execute(delete(links).where(or_(links.c.left == subject, links.c.right == subject)))
        return len(ids)

    # -- P2.3 human feedback ---------------------------------------------
    def decide(self, obs_id, revision, action, actor, *, now, evidence=(), value=None):
        """Confirm, reject or correct one evidence record at its current revision."""
        if action not in ('confirm', 'reject', 'correct'):
            raise ValueError('Unknown review action')
        evidence = list(evidence)[:16]
        ident = key('decision', [obs_id, revision, action, evidence, value])
        with self._tx() as c:
            done = c.execute(select(decisions.c.result_json).where(decisions.c.id == ident)).first()
            if done:
                return json.loads(done[0])
            row = self._row(c, obs_id)
            if not self.authorise(actor, row):
                raise PermissionError('Not authorised to review this evidence')
            if self._blocked(c, row['subject']):
                raise PermissionError('Suppressed subject')
            if row['category'] == 'non_winning':
                raise PermissionError('Temporary candidates cannot be reviewed')
            if when(row['expires_at']) <= now:
                raise PermissionError('Expired evidence')
            if revision != row['revision']:
                raise StaleRevision('Evidence changed since this decision was prepared')
            sources = json.loads(row['provenance_json']).get('sources', [])
            changes = dict(revision=row['revision'] + 1)
            if action == 'reject':
                changes.update(review='rejected', value_json='{}', locator=None,
                               provenance_json='{}')
            else:
                if action == 'confirm':
                    if row['predicted']:
                        raise PermissionError('Predictions cannot become facts by confirmation')
                    support = independent(sources) | independent(evidence)
                    new = json.loads(row['value_json'])
                else:
                    support = independent(evidence) - independent(sources)
                    if value is None:
                        raise ValueError('A correction needs the corrected value')
                    new = value
                if not support:
                    raise PermissionError('Independent supporting evidence required')
                family = sorted(support)[0]
                source = next((s['type'] for s in [*evidence, *sources]
                               if s.get('family') == family), None)
                period = self.retention.period(row['kind'], source)
                changes.update(category='reviewed',
                               review='accepted' if action == 'confirm' else 'corrected',
                               value_json=json.dumps(new, sort_keys=True), source_family=family,
                               predicted=0, expires_at=iso(now + period),
                               provenance_json=json.dumps(dict(sources=[*sources, *evidence]),
                                                          sort_keys=True))
            c.execute(update(observations).where(observations.c.id == obs_id,
                                                 observations.c.revision == revision).values(**changes))
            outcome = dict(confirm='correct', correct='incorrect', reject='incorrect')[action]
            c.execute(update(attributions).where(attributions.c.observation_id == obs_id)
                      .values(outcome=outcome))
            result = dict(observation=obs_id, action=action, revision=changes['revision'],
                          review=changes.get('review'))
            self.store.put(c, decisions, dict(id=ident, observation_id=obs_id, revision=revision,
                                              actor=str(actor['id']), action=action, at=iso(now),
                                              result_json=json.dumps(result, sort_keys=True)))
        return result

    # -- P2.2 reversible identity resolution ------------------------------
    def link(self, left, right, relation, actor, *, now):
        """A reviewer's same-person or distinct-person link. Reversible."""
        if relation not in ('same', 'distinct'):
            raise ValueError('Unknown link relation')
        left, right = sorted((left, right))
        with self._tx() as c:
            for subject in (left, right):
                if subject.startswith('nw:') or self._blocked(c, subject):
                    raise PermissionError('Temporary or suppressed identifiers cannot be linked')
            if not self.authorise(actor, dict(subject=left, kind='identity_link')):
                raise PermissionError('Not authorised to link identities')
            ident = key('link', [left, right, relation, iso(now)])
            self.store.put(c, links, dict(id=ident, left=left, right=right, relation=relation,
                                          state='active', actor=str(actor['id']),
                                          created_at=iso(now), reversed_at=None))
        return ident

    def unlink(self, link_id, actor, *, now):
        with self._tx() as c:
            row = c.execute(select(links).where(links.c.id == link_id)).mappings().one()
            if not self.authorise(actor, dict(subject=row['left'], kind='identity_link')):
                raise PermissionError('Not authorised to reverse this link')
            c.execute(update(links).where(links.c.id == link_id, links.c.state == 'active')
                      .values(state='reversed', reversed_at=iso(now)))

    def _relation(self, left, right):
        left, right = sorted((left, right))
        with self.store.engine.connect() as c:
            row = c.execute(select(links.c.relation).where(
                links.c.left == left, links.c.right == right, links.c.state == 'active')
                .order_by(links.c.created_at.desc())).first()
        return row[0] if row else None

    def resolve(self, a, b, *, now):
        """same, distinct or review for two person records. Deterministic and symmetric."""
        for person in (a, b):
            if person['id'].startswith('nw:'):
                raise PermissionError('Temporary identifiers are never reused')
            expires = person.get('expires_at')
            if expires and when(expires) <= now:
                raise PermissionError('Expired identifiers are never reused')
        reviewed = self._relation(a['id'], b['id'])
        if reviewed:
            return reviewed
        if a.get('profile') and b.get('profile'):
            if a['profile'] != b['profile']:
                return 'distinct'
            return 'same' if person_key(a['name']) == person_key(b['name']) else 'review'
        if not _compatible(a['name'], b['name']):
            return 'distinct'
        employers = _employer(a, b)
        if employers == 'same':
            return 'same' if person_key(a['name']) == person_key(b['name']) else 'review'
        if employers == 'history':
            return 'review'
        return 'distinct'

    def canonical(self, subject):
        """Union of active same-person links, recomputed so reversals take effect."""
        with self.store.engine.connect() as c:
            edges = [(r['left'], r['right']) for r in c.execute(select(links).where(
                links.c.state == 'active', links.c.relation == 'same')).mappings()]
        group, frontier = {subject}, [subject]
        while frontier:
            node = frontier.pop()
            for left, right in edges:
                for here, there in ((left, right), (right, left)):
                    if here == node and there not in group:
                        group.add(there)
                        frontier.append(there)
        return min(group)

    # -- P2.4 persistent company intelligence ----------------------------
    def company(self, company_id, *, now):
        """Eligible reviewed intelligence for one exact company. Conflicts abstain."""
        facts = self.trusted(now=now, kind='company_fact', company=company_id)
        current = {}
        for fact in facts:
            v = fact['value']
            if v.get('valid_to') and when(v['valid_to']) <= now:
                continue
            current.setdefault(v['field'], []).append(v)
        result, review = {}, []
        for field, values in sorted(current.items()):
            distinct = {json.dumps(v['value'], sort_keys=True) for v in values}
            if field in SINGLE_VALUED and len(distinct) > 1:
                review.append(field)
                continue
            if field == 'email_convention':
                by_domain = {}
                for v in values:
                    by_domain.setdefault(v['value']['domain'], set()).add(v['value']['pattern'])
                conflicted = [d for d, patterns in by_domain.items() if len(patterns) > 1]
                review.extend('email_convention:' + d for d in sorted(conflicted))
                values = [v for v in values if v['value']['domain'] not in conflicted
                          and v['value'].get('observed_examples', 0) > 0]
            result[field] = sorted((v['value'] for v in values),
                                   key=lambda x: json.dumps(x, sort_keys=True))
        return dict(company=company_id, facts=result, review=sorted(review))

    def current_domain(self, company_id, domain, *, now):
        """Only a current reviewed domain can support current employment."""
        profile = self.company(company_id, now=now)['facts']
        return domain in {v for v in profile.get('domain', [])}

    # -- P2.5 source performance -----------------------------------------
    def performance(self, dimension):
        """Yield, reviewed accuracy, unresolved share, incremental evidence, calls per correct."""
        if dimension not in ('engine', 'family', 'strategy', 'extraction'):
            raise ValueError('Unknown dimension')
        with self.store.engine.connect() as c:
            rows = [dict(r) for r in c.execute(select(attributions)).mappings()]
        families = {}
        for r in rows:
            families.setdefault(r['observation_id'], set()).add(r['family'])
        table = {}
        for r in rows:
            name = r[dimension]
            stat = table.setdefault(name, dict(votes=set(), correct=set(), incorrect=set(),
                                               unknown=set(), incremental=set(), calls=0))
            vote = (r['observation_id'], r['origin'])
            if vote not in stat['votes']:
                stat['calls'] += r['calls']
            stat['votes'].add(vote)
            stat[r['outcome']].add(r['observation_id'])
            if families[r['observation_id']] == {r['family']}:
                stat['incremental'].add(r['observation_id'])
        report = {}
        for name, s in sorted(table.items()):
            found = {o for o, _ in s['votes']}
            reviewed = len(s['correct']) + len(s['incorrect'])
            report[name] = dict(
                discovered=len(found), independent_votes=len(s['votes']),
                correct=len(s['correct']), incorrect=len(s['incorrect']),
                unknown=len(s['unknown']),
                accuracy=round(len(s['correct']) / reviewed, 4) if reviewed else None,
                unresolved_share=round(len(s['unknown']) / len(found), 4) if found else None,
                incremental=len(s['incremental']),
                calls_per_correct=round(s['calls'] / len(s['correct']), 4) if s['correct'] else None)
        return report

    # -- P2.6 employment freshness ---------------------------------------
    def employment(self, person, *, now):
        """Current and historical roles from reviewed, dated employment evidence."""
        facts = self.trusted(now=now, kind='employment', subject=person)
        roles = [f for f in facts if f['value']['event'] == 'role']
        departures = [f['value'] for f in facts if f['value']['event'] == 'departure']
        current, historical = [], []
        for role in sorted(roles, key=lambda f: f['value']['start']):
            v = role['value']
            ended = v.get('end') or next(
                (d['date'] for d in sorted(departures, key=lambda d: d['date'])
                 if d['company'] == v['company'] and d['date'] >= v['start']), None)
            later = [r['value'] for r in roles if r['value']['company'] == v['company']
                     and r['value']['start'] > v['start'] and r['value']['title'] != v['title']]
            # The role ends at whichever came first: a later role at the same
            # employer (promotion) or a confirmed departure.
            ends = []
            if ended and ended <= iso(now):
                ends.append((ended, 'departure'))
            promoted = min((x['start'] for x in later), default=None)
            if promoted and promoted <= iso(now):
                ends.append((promoted, 'promotion'))
            if ends:
                end, reason = min(ends)
                historical.append(dict(v, end=end, reason=reason))
            else:
                current.append(v)
        return dict(person=person, current=current, historical=historical,
                    concurrent=len({r['company'] for r in current}) > 1)

    def assess(self, person, signals, *, now, stale_after=timedelta(days=180)):
        """Freshness checks. A missing page alone never establishes departure."""
        view = self.employment(person, now=now)
        actions = []
        for role in view['current']:
            confirmed = when(role.get('last_confirmed', role['start']))
            if now - confirmed > stale_after:
                actions.append(dict(action='recheck', reason='stale', company=role['company']))
        for s in signals:
            if s['type'] == 'page_missing':
                actions.append(dict(action='recheck', reason='page_missing', company=s['company']))
            elif s['type'] == 'departure' and s.get('dated') and s.get('source'):
                actions.append(dict(action='review', reason='departure', company=s['company']))
            elif s['type'] == 'role':
                held = [r for r in view['current'] if r['company'] == s['company']]
                gone = [r for r in view['historical'] if r['company'] == s['company']
                        and r['reason'] == 'departure']
                if held and all(r['title'] != s['title'] for r in held):
                    actions.append(dict(action='review', reason='promotion', company=s['company']))
                elif gone and not held:
                    actions.append(dict(action='review', reason='rehire', company=s['company']))
                elif view['current'] and not held:
                    actions.append(dict(action='review', reason='employer_change',
                                        company=s['company']))
        return actions

    def retire_channels(self, person, company, *, now):
        """After a confirmed departure, dependent contact channels return to review."""
        with self._tx() as c:
            rows = self.live(c, now, observations.c.subject == person,
                             observations.c.company == company,
                             observations.c.kind.in_(('published_email', 'published_phone')),
                             observations.c.review.in_(TRUSTED))
            for row in rows:
                c.execute(update(observations).where(observations.c.id == row['id']).values(
                    category='reviewable', review='unreviewed', revision=row['revision'] + 1,
                    expires_at=iso(min(when(row['expires_at']), now + REVIEWABLE_MAX))))
        return len(rows)


class _Secure:
    """Transaction that overwrites deleted SQLite content (no residual identifiers)."""
    def __init__(self, tx):
        self.tx = tx

    def __enter__(self):
        c = self.tx.__enter__()
        if c.dialect.name == 'sqlite':
            c.exec_driver_sql('PRAGMA secure_delete=ON')
        return c

    def __exit__(self, *exc):
        return self.tx.__exit__(*exc)


def _compatible(left, right):
    a, b = person_key(left), person_key(right)
    if not a or not b:
        return False
    if a == b:
        return True
    return a[-1] == b[-1] and a[0][:1] == b[0][:1] and (a[0].startswith(b[0]) or b[0].startswith(a[0]))


def _employer(a, b):
    """same, history or other. Subsidiaries and family names are different employers."""
    if a['employer_id'] == b['employer_id']:
        return 'same'
    identity = EmployerIdentity(a['employer'], a.get('aliases', ()))
    if identity.match(b['employer']) in ('exact', 'abbreviation', 'truncated'):
        return 'same'
    if b['employer_id'] in a.get('history', ()) or a['employer_id'] in b.get('history', ()):
        return 'history'
    return 'other'
