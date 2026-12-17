"""Private, employer-scoped research graph. Evidence never authorizes outreach."""
import argparse
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from sqlalchemy import select

from .contact_benchmark import read_json, write_private
from .contact_documents import plausible_name
from .discovery_scope import clean_url
from .email_patterns import business_email
from .employer_mentions import mentions
from .find_contacts import validate
from .profile_recovery import ROLES
from .research_evidence import employer_key, family, person_key
from .store import Store, claims, digest, entities, key, m, snapshots, sources, suppressions
from .titles import CONCEPTS, linkedin_reference, normalized

APP_ID = 0x4B4C4931
ACTIVE = ('pending', 'observed', 'accepted', 'inferred')
ROLE = ('employer_mention', 'candidate_role')


def _open(path):
    path = Path(path).absolute()
    if '?' in str(path) or '#' in str(path):
        raise ValueError('Expected a local private database path')
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        if os.fstat(fd).st_mode & 0o077:
            raise PermissionError('Use a private graph file')
    finally:
        os.close(fd)
    db = sqlite3.connect(path)
    try:
        db.execute('BEGIN IMMEDIATE')
        marker = db.execute('PRAGMA application_id').fetchone()[0]
        if marker != APP_ID:
            if marker or db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                raise ValueError('Use a separate KLI research graph')
            db.execute(f'PRAGMA application_id={APP_ID}')
        db.commit()
    finally:
        db.close()
    store = Store('sqlite:///'+str(path), create_schema=False)
    with store.engine.begin() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        m.create_all(c, tables=[entities, claims, sources, snapshots, suppressions])
    return store


def reference(url):
    profile = linkedin_reference(url)
    if profile:
        return profile.casefold()
    try:
        return clean_url(url)
    except (ValueError, PermissionError, TypeError, AttributeError):
        return None


def _name(name):
    parts = person_key(name)
    return parts if all(parts) else tuple(name.casefold().split())


def _pairs(people):
    """Review candidates only. Preserve distinct source identities and channels."""
    result = []
    for i, a in enumerate(people):
        for b in people[:i]:
            left, right = _name(a['name']), _name(b['name'])
            same_profile = bool(a['profile'] and a['profile'] == b['profile'])
            if same_profile:
                reason = 'conflicting_profile_names'
            elif left == right:
                reason = ('different_profiles' if a['profile'] and b['profile']
                          else 'same_name_check_identity')
            elif (left[0][0] == right[0][0] and set(a['roles']).intersection(b['roles'])
                  and (left[0] == right[0] and left[-1] == right[-1]
                       or SequenceMatcher(None, ''.join(left), ''.join(right)).ratio() >= .90)):
                reason = 'possible_variant'
            else:
                continue
            result.append(dict(ids=[b['id'], a['id']], reason=reason))
    return result


class ResearchGraph:
    def __init__(self, path, company, domain):
        self.domain = validate(company, domain, [])
        self.company = company
        label = employer_key(company)
        if not label or not re.fullmatch(r"[\w &.,'’()-]{2,160}", company):
            raise ValueError('Expected a company name')
        self.native = digest([label, self.domain])
        self.root = key('research_company', self.native)
        self.store = _open(path)
        with self.store.engine.begin() as c:
            self.guard(c)
            self.store.entity(c, 'research_company', self.native, company)

    def guard(self, c):
        if self.store.blocked(c, self.root):
            raise PermissionError('Company suppressed in research graph')

    def _record(self, c, predicate, value, url, person=None, *, status='pending', sha=None):
        url = reference(url)
        if not url or self.store.blocked(c, person):
            return
        host = urlsplit(url).hostname
        source = key('src', url)
        self.store.source(c, source, host, url, approved_local=True, origin_family=family(host))
        # Search references fingerprint only the normalized observation, never snippets.
        snap = self.store.snapshot(c, source, sha or digest([predicate, value, person, self.root]))
        self.store.claim(c, person or self.root, predicate, value, snap, url,
                         object_id=self.root if person else None, status=status)

    def _person(self, c, name, concept, url, profile=None):
        if not plausible_name(name) or not (concept in CONCEPTS or concept.startswith('custom:')):
            raise ValueError('Unrecognized professional identity')
        # A profile with a contradictory name stays separate. Without a profile
        # a mention is scoped to one employer, source URL and role.
        anchor = ['profile', profile] if profile else ['mention', url, concept]
        native = digest([self.root, _name(name), anchor])
        return self.store.entity(c, 'research_person', native, name)

    def _page(self, c, page, resolve=None):
        url = clean_url(page['url'])
        sha = digest(page)
        self._record(c, 'employer_page', dict(domain=self.domain), url, sha=sha)
        for mention in mentions(page, self.company, resolve=resolve):
            profile = reference(mention['profile']) if mention['profile'] else None
            pid = self._person(c, mention['name'], mention['concept'], url, profile)
            self._record(c, 'employer_mention', dict(mention, profile=profile), url, pid, sha=sha)

    def _candidate(self, c, row, matcher=None):
        name = row['contact_first_name']+' '+row['contact_last_name']
        role, title = row['role_concept'], row['contact_job_title']
        expected = ROLES.get(title.casefold())
        if matcher is not None:
            if not isinstance(title, str) or not 1 <= len(title) <= 120:
                raise ValueError('Invalid job title')
            match = matcher.classify(title)
            if (row['identity_confidence'] not in ('high','medium')
                    or not normalized(title) or row['title_match'] not in
                    ('exact','equivalent','related','executive_fallback','operations_fallback')):
                raise ValueError('Invalid identity candidate')
            expected = match.get('concept') or 'custom:'+normalized(title)
        if (row['company_domain'] != self.domain or row['review'] != 'pending'
                or expected != role or not expected):
            raise ValueError('Invalid scoped candidate')
        profile = linkedin_reference(row['contact_linkedin_profile_url'])
        profile = profile.casefold() if profile else None
        refs = {reference(u) for u in row['identity_sources'][:32]} - {None}
        if profile:
            refs.add(profile)
        if not refs:
            return
        pid = self._person(c, name, role, min(refs), profile)
        value = dict(name=name, title=title, concept=role, profile=profile)
        for url in sorted(refs):
            self._record(c, 'candidate_role', value, url, pid)
        for field, attr, predicate in [('contact_email_address','email_sources','published_email'),
                                       ('contact_phone_number','phone_sources','published_phone')]:
            channel = row[field]
            if not channel:
                continue
            if attr == 'email_sources':
                if row.get('email_origin') != 'published' or not business_email(channel, self.domain):
                    continue
            elif not re.fullmatch(r'[+0-9(). -]{6,32}', channel):
                continue
            for src in row[attr][:8]:
                if reference(src) and urlsplit(src).hostname.removeprefix('www.') == self.domain:
                    self._record(c, predicate, dict(channel=channel), src, pid)
        for guess in row.get('email_hypotheses', [])[:3]:
            address = business_email(guess['email'], self.domain)
            if address and guess.get('origin') == 'predicted':
                self._record(c, 'email_prediction', dict(channel=address), profile or min(refs),
                             pid, status='inferred')

    def collect(self, pages=(), reports=(), *, identity=None):
        validate(self.company, self.domain, list(pages))
        with self.store.engine.begin() as c:
            c.exec_driver_sql('BEGIN IMMEDIATE')
            self.guard(c)
            def resolve(title):
                from .reconcile_v2 import concept
                return ROLES.get(title.casefold()) or concept(identity.matcher, title)
            for page in pages:
                self._page(c, page, resolve if identity else None)
            for report in reports:
                if (report.get('domain') != self.domain or report.get('company') != self.company
                        or report.get('id') != digest_id(self.domain)
                        or 'reference_sha256' in report or 'predictions' in report
                        or (report.get('search') or {}).get('replay')
                        or len(report['rows']) > 3):
                    raise ValueError('Expected a finder report for this exact employer')
                matcher = None
                if report.get('identity_v2'):
                    from .identity_v2 import Options, for_graph
                    config = report['identity_v2']
                    matcher = (identity or Options(config['requested_titles'], mode=config['match_mode'])).matcher
                    report = for_graph(report)
                for row in report['rows']:
                    self._candidate(c, row, matcher)
                if matcher:
                    for section in ('executive_fallback', 'operations_fallback'):
                        for row in report['sections'][section]:
                            self._candidate(c, row, matcher)
                for link in report.get('locators', [])[:100]:
                    url = reference(link['url'])
                    if url and urlsplit(url).hostname.removeprefix('www.') == self.domain:
                        self._record(c, 'page_lead', dict(provider=link['source'],
                                     observed=link.get('observed')), url)
                for url in report.get('unresolved_profiles', [])[:130]:
                    if linkedin_reference(url):
                        self._record(c, 'unresolved_reference', dict(employment='unknown'), url)
                for flag in report.get('manual_review', [])[:100]:
                    if flag.get('review') == 'employment_conflict' and plausible_name(flag['name']):
                        self._record(c, 'departure_report', dict(name=flag['name'],
                                     departure=date.fromisoformat(flag['departure']).isoformat()), flag['source'])

    def records(self, c):
        self.guard(c)
        hidden = select(suppressions.c.entity_id)
        query = select(claims, snapshots.c.sha256).join(
            snapshots, claims.c.snapshot_id == snapshots.c.id).where(
            (claims.c.subject_id == self.root) | (claims.c.object_id == self.root),
            claims.c.status.in_(ACTIVE), claims.c.subject_id.not_in(hidden))
        for row in c.execute(query.order_by(claims.c.id)).mappings():
            yield dict(id=row['id'], subject=row['subject_id'], predicate=row['predicate'],
                       status=row['status'], value=json.loads(row['value_json']),
                       source=row['locator'], sha256=row['sha256'], recorded=row['observed_at'])

    def view(self):
        with self.store.engine.connect() as c:
            records = list(self.records(c))
        people = {}
        for r in records:
            if r['predicate'] not in ROLE:
                continue
            v, pid = r['value'], r['subject']
            p = people.setdefault(pid, dict(id=pid, name=v['name'], profile=v['profile'], roles=set()))
            p['roles'].add(v['concept'])
        members = sorted(people.values(), key=lambda p:p['id'])
        for p in members:
            p['roles'] = sorted(p['roles'])
        review = _pairs(members)
        review.extend(dict(ids=[p['id']], reason='multiple_roles') for p in members if len(p['roles'])>1)
        return dict(company=self.company, domain=self.domain, company_id=self.root, people=members,
                    review=review, claims=records)

    def observations(self):
        """Only recent first-party cards and past departures. Never feed predictions back."""
        now = datetime.now(timezone.utc)
        observations = []
        with self.store.engine.connect() as c:
            for r in self.records(c):
                v = r['value']
                age = now - datetime.fromisoformat(r['recorded'])
                if r['status']=='inferred' or age < timedelta(0):
                    continue
                if r['predicate'] == 'departure_report':
                    if date.fromisoformat(v['departure']) > now.date():
                        continue
                elif not (r['predicate'] == 'employer_mention' and v['kind']=='card'
                          and not v['published'] and age <= timedelta(days=30)):
                    continue
                observations.append(dict(domain=self.domain, predicate=r['predicate'],
                                         value=v, source=r['source']))
        return observations

    def hint(self, function):
        """Only recent employer cards can prioritize a taxonomy term. No person data leaves."""
        prefix = dict(finance='finance.', executive='exec.', operations='ops.', it='it.')[function]
        now = datetime.now(timezone.utc)
        with self.store.engine.connect() as c:
            rows = list(self.records(c))
        departures = {_name(r['value']['name']) for r in rows if r['predicate']=='departure_report'}
        roles = set()
        for r in rows:
            v = r['value']
            if (r['predicate'] == 'employer_mention' and v['kind']=='card'
                    and not v['published'] and v['concept'].startswith(prefix)
                    and _name(v['name']) not in departures
                    and timedelta(0) <= now-datetime.fromisoformat(r['recorded']) <= timedelta(days=30)):
                roles.add(v['concept'])
        return next((k for k in CONCEPTS if k in roles), None)


def digest_id(domain):
    from hashlib import sha256
    return sha256(domain.encode()).hexdigest()[:24]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('company')
    parser.add_argument('domain')
    parser.add_argument('output', type=Path)
    parser.add_argument('--knowledge', type=Path, required=True)
    parser.add_argument('--pages', type=Path)
    parser.add_argument('--report', type=Path, action='append', default=[])
    args = parser.parse_args()
    if args.output.exists() or args.output.resolve() == args.knowledge.resolve():
        parser.error('Use a fresh private output path')
    graph = ResearchGraph(args.knowledge, args.company, args.domain)
    graph.collect(read_json(args.pages) if args.pages else [], [read_json(p) for p in args.report])
    write_private(args.output, graph.view())
