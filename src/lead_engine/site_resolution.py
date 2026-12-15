"""W1 (completes frozen R04 A3/A4): automatic first-party site resolution.

No search API (D3). Candidate domains come from published recognition-list
links and the legal name (``site_identity.candidate_domains``). For each
candidate the worker reads robots.txt, prioritises relevant links found on the
site (including legal notices), and verifies ownership with ``site_identity.verify_site``:

* ``verified`` (CRO registration or independently corroborated identity) is accepted and
  unlocks the existing domain and contact stages through first-party manifests
  issued under the owner's standing approval (O3);
* ``proposed`` (name and address only) stays pending for a reviewer;
* ``unverified`` and ``conflict`` are never written as a website.

Every attempt is recorded as an observed ``site_resolution`` claim so repeat
runs do not refetch within the re-check window. All fetches go through the
pinned HTTPS fetcher with a hard per-run budget; nothing here is paid.

Privilege boundary (unchanged): issuing source permissions and accepting a
deterministic website or mail domain are owner operations. The contact worker
role can do neither, so this runs as a finite scheduled owner task
(``kw-site-resolution --pending``), never inside the contact worker.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urljoin
import hashlib, json, os, re
from sqlalchemy import select
from .acquisition import HTTPStatusError, RuntimePolicy, fetch as default_fetch
from .production_store import utcnow, aware
from .store import claims, entities, key, legal_name, sources, snapshots, runs
from .site_identity import candidate_domains, verify_site, record_website
from .mail_routing import valid_domain
from .discovery_scope import clean_url

PATHS = ('/', '/contact', '/contact-us', '/about', '/about-us', '/privacy-policy', '/terms-and-conditions')
MAX_SITE_PAGES = 10
MAX_CANDIDATE_DOMAINS = 6
MAX_LINKS = 100
LEGAL_PAGE = re.compile(r'privacy|legal|imprint|terms|conditions|company[-_ /]registration', re.I)
CONTACT_PAGE = re.compile(r'contact|about|our[-_ /]company|team|management|leadership|directors|who[-_ /]we[-_ /]are', re.I)
CONTACT_FIELDS = ['company_channel', 'email', 'pattern_examples', 'phone', 'profile', 'role']
PURPOSE = 'professional business contact research'
RECHECK = timedelta(days=30)
OWNERSHIP_RULE_VERSION = 3
USER_AGENT = 'KomodoWorks-Research'


@dataclass(frozen=True)
class Approval:
    """Owner's standing first-party approval (O3). Off unless configured."""
    approved_by: str
    permission_ref: str
    expires_at: str
    max_companies: int = 50
    max_fetches: int = 400
    recognition_lists: tuple = field(default_factory=tuple)
    licence: str = 'first-party public company pages'

    def validate(self):
        exp = datetime.fromisoformat(self.expires_at)
        if not self.approved_by.strip() or not self.permission_ref.strip() or exp.tzinfo is None or exp <= datetime.now(timezone.utc):
            raise PermissionError('First-party approval missing or expired')
        if type(self.max_companies) is not int or not 1 <= self.max_companies <= 100:
            raise PermissionError('Invalid company budget')
        if type(self.max_fetches) is not int or not 1 <= self.max_fetches <= 800:
            raise PermissionError('Invalid fetch budget')
        for item in self.recognition_lists:
            if set(item) != {'url', 'list_id', 'year'} or urlsplit(item['url']).scheme != 'https' or type(item['year']) is not int:
                raise PermissionError('Invalid recognition list approval')

    @classmethod
    def from_env(cls):
        raw = os.environ.get('KW_FIRST_PARTY_APPROVAL')
        if not raw:
            return None
        data = json.loads(raw)
        data['recognition_lists'] = tuple(data.get('recognition_lists', ()))
        a = cls(**data)
        a.validate()
        return a


class Budget:
    def __init__(self, limit):
        self.limit, self.used = limit, 0

    def take(self):
        if self.used >= self.limit:
            raise BudgetExhausted()
        self.used += 1


class BudgetExhausted(Exception):
    pass


def _policy(url, approval):
    return {'url': url, 'enabled': True, 'adapter': 'company_page', 'approved_by': approval.approved_by,
            'licence': approval.licence, 'purpose': PURPOSE, 'allowed_fields': json.dumps(['company_name']),
            'interval_seconds': 86400, 'expires_at': datetime.fromisoformat(approval.expires_at), 'record_redirect': True}


def get_page(url, approval, budget, fetcher, *, rules=None, redirect_candidates=None):
    """Fetch one exact URL; follow one same-site redirect (apex <-> www)."""
    host = urlsplit(url).hostname
    for _ in range(2):
        if rules is not None and not rules.can_fetch(url, USER_AGENT):
            return None, url
        budget.take()
        raw, meta = fetcher(_policy(url, approval), RuntimePolicy(live=True))
        target = (meta or {}).get('redirect_target')
        if raw is not None or not target:
            return raw, url
        target = clean_url(target)
        t = urlsplit(target)
        if t.scheme != 'https' or (t.hostname or '').removeprefix('www.') != (host or '').removeprefix('www.'):
            # Never follow a cross-site redirect here. A homepage redirect can
            # provide an untrusted candidate, requiring its own robots check
            # and independent ownership verification before any contact use.
            if redirect_candidates is not None and (d := valid_domain((t.hostname or '').removeprefix('www.'))):
                redirect_candidates.append((d, target))
            return None, url
        url = target
    return None, url


def robots_rules(domain, approval, budget, fetcher):
    """RFC 9309: a 4xx (other than auth) robots response means no restrictions;
    an unreachable or erroring robots file means do not crawl."""
    from protego import Protego
    try:
        raw, _ = get_page(f'https://{domain}/robots.txt', approval, budget, fetcher)
    except HTTPStatusError as exc:
        if 400 <= exc.status < 500 and exc.status not in {401, 403, 429}:
            return Protego.parse('')
        return None
    except (PermissionError, OSError, ValueError, TimeoutError):
        return None
    if raw is None or len(raw) > 500000:
        return None
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeError:
        return None
    if '<html' in text[:500].casefold() or '\x00' in text:
        return Protego.parse('')
    return Protego.parse(text)


def link_priority(value):
    if LEGAL_PAGE.search(value):
        return 0
    if CONTACT_PAGE.search(value):
        return 1
    return None


def relevant_links(raw, base, domain):
    """Bounded, same-site, public navigation only; never execute scripts."""
    from bs4 import BeautifulSoup
    from .public_document import kind
    if kind(raw) != 'html':
        return []
    found = {}
    for a in BeautifulSoup(raw, 'html.parser').select('a[href]')[:1500]:
        href = a.get('href')
        if not isinstance(href, str):
            continue
        priority = link_priority(href + ' ' + a.get_text(' ', strip=True)[:300])
        if priority is None:
            continue
        try:
            url = clean_url(urljoin(base, href))
            p = urlsplit(url)
            if (p.hostname or '').removeprefix('www.') != domain:
                continue
            # Only web pages, not arbitrary linked files or download endpoints.
            if re.search(r'\.(?:pdf|zip|docx?|xlsx?|png|jpe?g|svg|mp4)
    from .demand import results
    q = (select(entities).join(results, results.c.entity_id == entities.c.id)
         .where(results.c.request_id == request_id, entities.c.kind == 'legal_entity')
         .order_by(results.c.status_at_discovery.desc(), entities.c.id).limit(limit))
    return [dict(r) for r in c.execute(q).mappings()]


def recently_attempted(c, company_id):
    cutoff = utcnow() - RECHECK
    q=select(claims.c.observed_at,claims.c.value_json).where(claims.c.subject_id==company_id,
                                                           claims.c.predicate=='site_resolution')
    for observed, raw in c.execute(q):
        value=json.loads(raw)
        if value.get('rule_version')==OWNERSHIP_RULE_VERSION and aware(datetime.fromisoformat(observed) if isinstance(observed,str) else observed)>cutoff:
            return True
    return False


def recognition_evidence(c, company):
    """Only fresh, exact-name, approved directory/list records; never guesses."""
    from .professional import fresh
    q=(select(claims,sources.c.url.label('publisher_url'),sources.c.approved_local)
       .join(snapshots,snapshots.c.id==claims.c.snapshot_id)
       .join(sources,sources.c.id==snapshots.c.source_id)
       .where(claims.c.subject_id==company['id'],claims.c.predicate=='recognition',
              claims.c.status.in_(['observed','accepted']),sources.c.approved_local==1).limit(100))
    out=[]
    for row in c.execute(q).mappings():
        if not fresh({**row,'status':'accepted'},max_days=365):continue
        value=json.loads(row['value_json'])
        if not isinstance(value.get('listed_name'),str) or legal_name(value['listed_name'])!=legal_name(company['label']):continue
        link=value.get('website_link')
        if not isinstance(link,str):continue
        try:
            u,p=urlsplit(link),urlsplit(row['publisher_url'])
            if u.scheme not in {'http','https'} or p.scheme!='https' or u.username or u.password or p.username or p.password:continue
            domain=valid_domain((u.hostname or '').removeprefix('www.'))
            publisher=valid_domain((p.hostname or '').removeprefix('www.'))
            if not domain or not publisher or domain==publisher or domain.endswith('.'+publisher) or publisher.endswith('.'+domain):continue
            # Collapse ordinary subdomains to prevent one publisher from counting twice.
            parts=publisher.split('.')
            root='.'.join(parts[-3:] if len(parts)>2 and parts[-2] in {'co','org','ac','gov','com','net'} and len(parts[-1])==2 else parts[-2:])
            out.append({'domain':domain,'publisher':root,'source_url':row['publisher_url'],'claim_id':row['id'],'link':link})
        except (ValueError,TypeError):continue
    return out


def registry_identity(c,company):
    """Use only the latest approved CRO snapshot; stale addresses cannot verify."""
    from .professional import fresh
    latest=c.execute(select(runs.c.snapshot_id).where(runs.c.source_id=='S01')
                     .order_by(runs.c.finished_at.desc(),runs.c.snapshot_id.desc()).limit(1)).scalar_one_or_none()
    if not latest:return {},[]
    q=select(claims).where(claims.c.subject_id==company['id'],claims.c.snapshot_id==latest,
                           claims.c.predicate.in_(['registry_site_identity','registry_observation']),
                           claims.c.status.in_(['observed','accepted']))
    postal=set();sectors=set();proof=[];current_name=False
    for row in c.execute(q).mappings():
        if not fresh({**row,'status':'accepted'}):continue
        value=json.loads(row['value_json'])
        if str(value.get('registration'))!=str(company['native_id']).removeprefix('CRO:'):continue
        if row['predicate']=='registry_site_identity':
            digest=value.get('registered_eircode')
            if isinstance(digest,str) and re.fullmatch(r'[0-9a-f]{64}',digest):postal.add(digest);proof.append(row['id'])
        elif value.get('status')=='Normal' and isinstance(value.get('legal_name'),str) and legal_name(value['legal_name'])==legal_name(company['label']):
            current_name=True;proof.append(row['id'])
            if value.get('sector_candidate') in {'manufacturing','wholesale','distribution'}:sectors.add(value['sector_candidate'])
    if not current_name:return {},[]
    return {'registered_eircode':next(iter(postal)) if len(postal)==1 else None,
            'sector':next(iter(sectors)) if len(sectors)==1 else None},proof


def prior_conflicts(c,company_id):
    rows=c.execute(select(claims.c.value_json).where(claims.c.subject_id==company_id,
                                                   claims.c.predicate=='site_resolution')).scalars()
    return {v.get('domain') for raw in rows if (v:=json.loads(raw)).get('status')=='conflict'}


def _source(store, c, label, url, domain):
    sid = key('fp', [url])
    store.source(c, sid, label, url, True, origin_family=domain)
    return sid


GENERIC = {'finance', 'accounts', 'operations', 'info', 'sales', 'reception', 'office', 'contact', 'enquiries'}
EMAIL = re.compile(r'([A-Za-z0-9._%+-]{1,64})@([A-Za-z0-9.-]+\.[A-Za-z]{2,})')


def published_inbox(pages, site):
    """Locator of a generic inbox published on the verified site at its own domain."""
    for url, raw in pages:
        text = raw.decode('utf-8', 'ignore')
        for m in EMAIL.finditer(text):
            if m.group(1).lower() in GENERIC and m.group(2).lower().removeprefix('www.') == site:
                return url + ' :: published generic inbox'
    return None


def register_first_party(store, company_id, domain, urls, approval):
    """Issue exact-URL manifests for a verified first-party site (O3)."""
    from .contact_queue import register
    issued = 0
    plans = [(f'https://{domain}/', ['mail_domain_discovery'])] + [(u, CONTACT_FIELDS) for u in urls]
    for url, fields in plans:
        manifest = {'company_id': company_id, 'source_id': key('fpm', [company_id, url, fields[0]]), 'url': url,
                    'approved_by': approval.approved_by, 'licence': approval.licence, 'purpose': PURPOSE,
                    'expires_at': approval.expires_at, 'allowed_fields': fields, 'domain': domain,
                    'permission_ref': approval.permission_ref, 'version': 1}
        try:
            register(store, manifest, defer_prerequisites=True)
            issued += 1
        except ValueError as exc:
            if 'version must increase' not in str(exc):
                raise
    return issued


def resolve_company(store, company, approval, budget, fetcher):
    label, cid = company['label'], company['id']
    cro = company['native_id'].removeprefix('CRO:') if (company['native_id'] or '').startswith('CRO:') else None
    with store.engine.connect() as c:
        from .discovery_scope import reviewed_websites
        from .company_identity import reviewed_aliases
        if store.blocked(c, cid) or reviewed_websites(c, cid):
            return 'already_resolved'
        if recently_attempted(c, cid):
            return 'recently_attempted'
        directories = recognition_evidence(c, company)
        links = [d['link'] for d in directories]
        aliases = reviewed_aliases(c, cid)
        identity, registry_proof = registry_identity(c, company)
        conflicts = prior_conflicts(c, cid)
    outcome = 'no_candidate'
    candidates = candidate_domains(label, links)
    for alias in aliases:
        for domain in candidate_domains(alias):
            if domain not in candidates:
                candidates.append(domain)
    visited = set()
    while candidates and len(visited) < MAX_CANDIDATE_DOMAINS:
        domain = candidates.pop(0)
        if domain in visited:
            continue
        visited.add(domain)
        host = domain
        rules = robots_rules(host, approval, budget, fetcher)
        if rules is None:
            host = 'www.' + domain
            rules = robots_rules(host, approval, budget, fetcher)
        if rules is None:
            outcome = 'robots_unavailable' if outcome == 'no_candidate' else outcome
            continue
        redirect_candidates = []
        pages, contact_urls = discover_pages(domain, rules, approval, budget, fetcher, seeds=links,
                                             start_host=host, redirect_candidates=redirect_candidates)
        for other, url in reversed(redirect_candidates):
            if other not in visited:
                if other in candidates:
                    candidates.remove(other)
                candidates.insert(0, other)
                links.append(url)
        if not pages:
            outcome = 'unreachable' if outcome in {'no_candidate', 'robots_unavailable'} else outcome
            continue
        result = verify_site(pages, label, cro_number=cro, **identity, directory_evidence=directories)
        proof=[]
        if result['basis']=='corroborated_address':
            proof=registry_proof
            result['evidence'].append('https://opendata.cro.ie/dataset/companies')
        elif result['basis']=='corroborated_directories':
            proof=registry_proof+[d['claim_id'] for d in directories if d['domain']==domain]
        if domain in conflicts and result['basis']!='registration':
            result={'status':'conflict','basis':'prior_registration_conflict','evidence':result['evidence']}
            proof=[]
        sha = hashlib.sha256(b''.join(r for _, r in pages)).hexdigest()
        with store.engine.begin() as c:
            sid = _source(store, c, label, f'https://{domain}/', domain)
            snap = store.snapshot(c, sid, sha, len(pages))
            record_website(store, c, cid, domain, result, snap)
            store.claim(c, cid, 'site_resolution', {'domain': domain, 'status': result['status'], 'basis': result['basis'],
                                                     'pages': len(pages), 'checked_at': utcnow().isoformat(),
                                                     'rule_version': OWNERSHIP_RULE_VERSION, 'corroborating_claim_ids': sorted(set(proof)),
                                                     'evidence_urls': result['evidence'], 'visited_urls': [u for u, _ in pages]},
                        snap, 'site_resolution:' + domain, status='observed')
        if result['status'] == 'verified':
            final_host = (urlsplit(pages[0][0]).hostname or domain)
            site = valid_domain(final_host.removeprefix('www.')) or domain
            urls = sorted({u for u in contact_urls if (urlsplit(u).hostname or '').removeprefix('www.') == site})
            inbox = published_inbox([(u, raw) for u, raw in pages if u in contact_urls], site)
            if inbox:
                with store.engine.begin() as c:
                    # Deterministic: the independently verified site itself publishes a
                    # generic inbox on its own domain (same rule as A2's
                    # registration auto-accept). Anything weaker stays pending.
                    cl = store.claim(c, cid, 'mail_domain', site, snap, inbox, status='pending')
                    store.review(c, cl, 'accepted')
            register_first_party(store, cid, site, urls, approval)
            return 'verified'
        if result['status'] == 'proposed':
            return 'review_required'
        outcome = result['status']
    if outcome != 'already_resolved':
        with store.engine.begin() as c:
            # Record the empty attempt so the re-check window applies.
            sid = _source(store, c, label, 'https://site-resolution.invalid/' + cid.replace(':', '-'), 'site-resolution')
            snap = store.snapshot(c, sid, hashlib.sha256(cid.encode()).hexdigest())
            store.claim(c, cid, 'site_resolution', {'domain': None, 'status': outcome, 'basis': None,
                                                     'pages': 0, 'checked_at': utcnow().isoformat(), 'rule_version': OWNERSHIP_RULE_VERSION},
                        snap, 'site_resolution:none', status='observed')
    return outcome


def resolve_request(store, request_id, approval, *, fetcher=None):
    approval.validate()
    fetcher = fetcher or default_fetch
    budget = Budget(approval.max_fetches)
    with store.engine.connect() as c:
        companies = request_companies(c, request_id, approval.max_companies)
    counts, details = {}, []
    for company in companies:
        before = budget.used
        try:
            outcome = resolve_company(store, company, approval, budget, fetcher)
        except BudgetExhausted:
            outcome = 'budget_exhausted'
        counts[outcome] = counts.get(outcome, 0) + 1
        details.append({'company': company['label'], 'outcome': outcome, 'fetches': budget.used-before})
        if outcome == 'budget_exhausted':
            break
    return {'companies': len(companies), 'companies_attempted': len(details),
            'fetches': budget.used, 'outcomes': counts, 'company_outcomes': details}


def import_recognition(store, approval, *, fetcher=None):
    """Fetch the owner-approved recognition lists and attach recognition claims."""
    from .recognition import parse_list, resolve_entries
    approval.validate()
    fetcher = fetcher or default_fetch
    budget = Budget(approval.max_fetches)
    out = []
    for item in approval.recognition_lists:
        host = urlsplit(item['url']).hostname
        rules = robots_rules(host, approval, budget, fetcher)
        if rules is None or not rules.can_fetch(item['url'], USER_AGENT):
            out.append({'list_id': item['list_id'], 'state': 'robots_disallowed'})
            continue
        raw, final = get_page(item['url'], approval, budget, fetcher)
        if raw is None:
            out.append({'list_id': item['list_id'], 'state': 'unavailable'})
            continue
        with store.engine.begin() as c:
            sid = key('rl', [item['url']])
            store.source(c, sid, item['list_id'], item['url'], True, origin_family=host)
            snap = store.snapshot(c, sid, hashlib.sha256(raw).hexdigest())
            stats, review = resolve_entries(store, c, parse_list(raw, final), snap, list_id=item['list_id'], year=item['year'])
        out.append({'list_id': item['list_id'], 'state': 'imported', **stats, 'review_items': len(review)})
    return out


def pending_requests(c, days=7, limit=50):
    """Completed selections from the last week whose research cannot start yet."""
    from .demand import requests
    cutoff = utcnow() - timedelta(days=days)
    rows = c.execute(select(requests.c.id, requests.c.created_at).where(requests.c.state == 'completed').order_by(requests.c.created_at.desc()).limit(500)).all()
    out = []
    for ident, created in rows:
        created = datetime.fromisoformat(created) if isinstance(created, str) else created
        if aware(created) < cutoff:
            continue
        out.append(ident)
        if len(out) >= limit:
            break
    return out


def main():
    import argparse
    from .store import Store
    p = argparse.ArgumentParser(description='Owner task: resolve first-party sites for selected companies (no search)')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--request')
    g.add_argument('--pending', action='store_true', help='All completed selections from the last 7 days')
    p.add_argument('--recognition', action='store_true', help='Also import the approved recognition lists first')
    a = p.parse_args()
    approval = Approval.from_env()
    if approval is None:
        raise PermissionError('KW_FIRST_PARTY_APPROVAL is not configured')
    store = Store(create_schema=False)
    if a.recognition:
        print(json.dumps({'recognition': import_recognition(store, approval)}))
    with store.engine.connect() as c:
        ids = [a.request] if a.request else pending_requests(c)
    for ident in ids:
        print(json.dumps({'request': ident, **resolve_request(store, ident, approval)}))


if __name__ == '__main__':
    main()
, p.path, re.I):
                continue
            found[url] = min(found.get(url, priority), priority)
        except (PermissionError, ValueError, TypeError):
            continue
    return sorted(found.items(), key=lambda item: (item[1], item[0]))[:MAX_LINKS]


def discover_pages(domain, rules, approval, budget, fetcher, *, seeds=(), start_host=None, redirect_candidates=None):
    """Prefer discovered evidence pages over guessed paths; finite exploration."""
    start_host = start_host or domain
    home = f'https://{start_host}/'
    pending = {home: -2}
    for seed in seeds:
        try:
            url = clean_url(seed)
            if (urlsplit(url).hostname or '').removeprefix('www.') == domain:
                pending.setdefault(url, -1)
        except (PermissionError, ValueError, TypeError):
            continue
    # Reserve fallback paths for sites without useful navigation.
    for path in PATHS[1:]:
        pending.setdefault(f'https://{start_host}{path}', 3)
    seen, pages, contact_urls = set(), [], set()
    while pending and len(seen) < MAX_SITE_PAGES:
        url = min(pending, key=pending.get)
        priority = pending.pop(url)
        if url in seen:
            continue
        seen.add(url)
        if not rules.can_fetch(url, USER_AGENT):
            continue
        try:
            raw, final = get_page(url, approval, budget, fetcher, rules=rules,
                                  redirect_candidates=redirect_candidates if url == home else None)
        except (PermissionError, OSError, ValueError, TimeoutError):
            continue
        if raw is None:
            if url == home and redirect_candidates:
                break
            continue
        if final != url and final in seen:
            continue
        if final != url:
            pending.pop(final, None)
            seen.add(final)
        pages.append((final, raw))
        if priority != 0 and not LEGAL_PAGE.search(urlsplit(final).path):
            contact_urls.add(final)
        for link, rank in relevant_links(raw, final, domain):
            if link not in seen:
                pending[link] = min(pending.get(link, rank), rank)
        if len(pending) > MAX_LINKS:
            pending = dict(sorted(pending.items(), key=lambda item: item[1])[:MAX_LINKS])
    return pages, contact_urls


def request_companies(c, request_id, limit):
    from .demand import results
    q = (select(entities).join(results, results.c.entity_id == entities.c.id)
         .where(results.c.request_id == request_id, entities.c.kind == 'legal_entity')
         .order_by(results.c.status_at_discovery.desc(), entities.c.id).limit(limit))
    return [dict(r) for r in c.execute(q).mappings()]


def recently_attempted(c, company_id):
    cutoff = utcnow() - RECHECK
    q=select(claims.c.observed_at,claims.c.value_json).where(claims.c.subject_id==company_id,
                                                           claims.c.predicate=='site_resolution')
    for observed, raw in c.execute(q):
        value=json.loads(raw)
        if value.get('rule_version')==OWNERSHIP_RULE_VERSION and aware(datetime.fromisoformat(observed) if isinstance(observed,str) else observed)>cutoff:
            return True
    return False


def recognition_evidence(c, company):
    """Only fresh, exact-name, approved directory/list records; never guesses."""
    from .professional import fresh
    q=(select(claims,sources.c.url.label('publisher_url'),sources.c.approved_local)
       .join(snapshots,snapshots.c.id==claims.c.snapshot_id)
       .join(sources,sources.c.id==snapshots.c.source_id)
       .where(claims.c.subject_id==company['id'],claims.c.predicate=='recognition',
              claims.c.status.in_(['observed','accepted']),sources.c.approved_local==1).limit(100))
    out=[]
    for row in c.execute(q).mappings():
        if not fresh({**row,'status':'accepted'},max_days=365):continue
        value=json.loads(row['value_json'])
        if not isinstance(value.get('listed_name'),str) or legal_name(value['listed_name'])!=legal_name(company['label']):continue
        link=value.get('website_link')
        if not isinstance(link,str):continue
        try:
            u,p=urlsplit(link),urlsplit(row['publisher_url'])
            if u.scheme not in {'http','https'} or p.scheme!='https' or u.username or u.password or p.username or p.password:continue
            domain=valid_domain((u.hostname or '').removeprefix('www.'))
            publisher=valid_domain((p.hostname or '').removeprefix('www.'))
            if not domain or not publisher or domain==publisher or domain.endswith('.'+publisher) or publisher.endswith('.'+domain):continue
            # Collapse ordinary subdomains to prevent one publisher from counting twice.
            parts=publisher.split('.')
            root='.'.join(parts[-3:] if len(parts)>2 and parts[-2] in {'co','org','ac','gov','com','net'} and len(parts[-1])==2 else parts[-2:])
            out.append({'domain':domain,'publisher':root,'source_url':row['publisher_url'],'claim_id':row['id'],'link':link})
        except (ValueError,TypeError):continue
    return out


def registry_identity(c,company):
    """Use only the latest approved CRO snapshot; stale addresses cannot verify."""
    from .professional import fresh
    latest=c.execute(select(runs.c.snapshot_id).where(runs.c.source_id=='S01')
                     .order_by(runs.c.finished_at.desc(),runs.c.snapshot_id.desc()).limit(1)).scalar_one_or_none()
    if not latest:return {},[]
    q=select(claims).where(claims.c.subject_id==company['id'],claims.c.snapshot_id==latest,
                           claims.c.predicate.in_(['registry_site_identity','registry_observation']),
                           claims.c.status.in_(['observed','accepted']))
    postal=set();sectors=set();proof=[];current_name=False
    for row in c.execute(q).mappings():
        if not fresh({**row,'status':'accepted'}):continue
        value=json.loads(row['value_json'])
        if str(value.get('registration'))!=str(company['native_id']).removeprefix('CRO:'):continue
        if row['predicate']=='registry_site_identity':
            digest=value.get('registered_eircode')
            if isinstance(digest,str) and re.fullmatch(r'[0-9a-f]{64}',digest):postal.add(digest);proof.append(row['id'])
        elif value.get('status')=='Normal' and isinstance(value.get('legal_name'),str) and legal_name(value['legal_name'])==legal_name(company['label']):
            current_name=True;proof.append(row['id'])
            if value.get('sector_candidate') in {'manufacturing','wholesale','distribution'}:sectors.add(value['sector_candidate'])
    if not current_name:return {},[]
    return {'registered_eircode':next(iter(postal)) if len(postal)==1 else None,
            'sector':next(iter(sectors)) if len(sectors)==1 else None},proof


def prior_conflicts(c,company_id):
    rows=c.execute(select(claims.c.value_json).where(claims.c.subject_id==company_id,
                                                   claims.c.predicate=='site_resolution')).scalars()
    return {v.get('domain') for raw in rows if (v:=json.loads(raw)).get('status')=='conflict'}


def _source(store, c, label, url, domain):
    sid = key('fp', [url])
    store.source(c, sid, label, url, True, origin_family=domain)
    return sid


GENERIC = {'finance', 'accounts', 'operations', 'info', 'sales', 'reception', 'office', 'contact', 'enquiries'}
EMAIL = re.compile(r'([A-Za-z0-9._%+-]{1,64})@([A-Za-z0-9.-]+\.[A-Za-z]{2,})')


def published_inbox(pages, site):
    """Locator of a generic inbox published on the verified site at its own domain."""
    for url, raw in pages:
        text = raw.decode('utf-8', 'ignore')
        for m in EMAIL.finditer(text):
            if m.group(1).lower() in GENERIC and m.group(2).lower().removeprefix('www.') == site:
                return url + ' :: published generic inbox'
    return None


def register_first_party(store, company_id, domain, urls, approval):
    """Issue exact-URL manifests for a verified first-party site (O3)."""
    from .contact_queue import register
    issued = 0
    plans = [(f'https://{domain}/', ['mail_domain_discovery'])] + [(u, CONTACT_FIELDS) for u in urls]
    for url, fields in plans:
        manifest = {'company_id': company_id, 'source_id': key('fpm', [company_id, url, fields[0]]), 'url': url,
                    'approved_by': approval.approved_by, 'licence': approval.licence, 'purpose': PURPOSE,
                    'expires_at': approval.expires_at, 'allowed_fields': fields, 'domain': domain,
                    'permission_ref': approval.permission_ref, 'version': 1}
        try:
            register(store, manifest, defer_prerequisites=True)
            issued += 1
        except ValueError as exc:
            if 'version must increase' not in str(exc):
                raise
    return issued


def resolve_company(store, company, approval, budget, fetcher):
    label, cid = company['label'], company['id']
    cro = company['native_id'].removeprefix('CRO:') if (company['native_id'] or '').startswith('CRO:') else None
    with store.engine.connect() as c:
        from .discovery_scope import reviewed_websites
        if store.blocked(c, cid) or reviewed_websites(c, cid):
            return 'already_resolved'
        if recently_attempted(c, cid):
            return 'recently_attempted'
        directories = recognition_evidence(c, company)
        links = [d['link'] for d in directories]
        identity, registry_proof = registry_identity(c, company)
        conflicts = prior_conflicts(c, cid)
    outcome = 'no_candidate'
    for domain in candidate_domains(label, links):
        rules = robots_rules(domain, approval, budget, fetcher)
        if rules is None:
            outcome = 'robots_unavailable' if outcome == 'no_candidate' else outcome
            continue
        pages = []
        for path in PATHS:
            url = f'https://{domain}{path}'
            if not rules.can_fetch(url, USER_AGENT):
                continue
            try:
                raw, final = get_page(url, approval, budget, fetcher)
            except BudgetExhausted:
                raise
            except (PermissionError, OSError, ValueError, TimeoutError):
                continue
            if raw is not None:
                pages.append((final, raw))
        if not pages:
            outcome = 'unreachable' if outcome in {'no_candidate', 'robots_unavailable'} else outcome
            continue
        result = verify_site(pages, label, cro_number=cro, **identity, directory_evidence=directories)
        proof=[]
        if result['basis']=='corroborated_address':
            proof=registry_proof
            result['evidence'].append('https://opendata.cro.ie/dataset/companies')
        elif result['basis']=='corroborated_directories':
            proof=registry_proof+[d['claim_id'] for d in directories if d['domain']==domain]
        if domain in conflicts and result['basis']!='registration':
            result={'status':'conflict','basis':'prior_registration_conflict','evidence':result['evidence']}
            proof=[]
        sha = hashlib.sha256(b''.join(r for _, r in pages)).hexdigest()
        with store.engine.begin() as c:
            sid = _source(store, c, label, f'https://{domain}/', domain)
            snap = store.snapshot(c, sid, sha, len(pages))
            record_website(store, c, cid, domain, result, snap)
            store.claim(c, cid, 'site_resolution', {'domain': domain, 'status': result['status'], 'basis': result['basis'],
                                                     'pages': len(pages), 'checked_at': utcnow().isoformat(),
                                                     'rule_version': OWNERSHIP_RULE_VERSION, 'corroborating_claim_ids': sorted(set(proof))},
                        snap, 'site_resolution:' + domain, status='observed')
        if result['status'] == 'verified':
            final_host = (urlsplit(pages[0][0]).hostname or domain)
            site = valid_domain(final_host.removeprefix('www.')) or domain
            urls = sorted({u for u, _ in pages if (urlsplit(u).hostname or '').removeprefix('www.') == site})
            inbox = published_inbox(pages, site)
            if inbox:
                with store.engine.begin() as c:
                    # Deterministic: the independently verified site itself publishes a
                    # generic inbox on its own domain (same rule as A2's
                    # registration auto-accept). Anything weaker stays pending.
                    cl = store.claim(c, cid, 'mail_domain', site, snap, inbox, status='pending')
                    store.review(c, cl, 'accepted')
            register_first_party(store, cid, site, urls, approval)
            return 'verified'
        if result['status'] == 'proposed':
            return 'review_required'
        outcome = result['status']
    if outcome != 'already_resolved':
        with store.engine.begin() as c:
            # Record the empty attempt so the re-check window applies.
            sid = _source(store, c, label, 'https://site-resolution.invalid/' + cid.replace(':', '-'), 'site-resolution')
            snap = store.snapshot(c, sid, hashlib.sha256(cid.encode()).hexdigest())
            store.claim(c, cid, 'site_resolution', {'domain': None, 'status': outcome, 'basis': None,
                                                     'pages': 0, 'checked_at': utcnow().isoformat(), 'rule_version': OWNERSHIP_RULE_VERSION},
                        snap, 'site_resolution:none', status='observed')
    return outcome


def resolve_request(store, request_id, approval, *, fetcher=None):
    approval.validate()
    fetcher = fetcher or default_fetch
    budget = Budget(approval.max_fetches)
    with store.engine.connect() as c:
        companies = request_companies(c, request_id, approval.max_companies)
    counts = {}
    for company in companies:
        try:
            outcome = resolve_company(store, company, approval, budget, fetcher)
        except BudgetExhausted:
            counts['budget_exhausted'] = counts.get('budget_exhausted', 0) + 1
            break
        counts[outcome] = counts.get(outcome, 0) + 1
    return {'companies': len(companies), 'fetches': budget.used, 'outcomes': counts}


def import_recognition(store, approval, *, fetcher=None):
    """Fetch the owner-approved recognition lists and attach recognition claims."""
    from .recognition import parse_list, resolve_entries
    approval.validate()
    fetcher = fetcher or default_fetch
    budget = Budget(approval.max_fetches)
    out = []
    for item in approval.recognition_lists:
        host = urlsplit(item['url']).hostname
        rules = robots_rules(host, approval, budget, fetcher)
        if rules is None or not rules.can_fetch(item['url'], USER_AGENT):
            out.append({'list_id': item['list_id'], 'state': 'robots_disallowed'})
            continue
        raw, final = get_page(item['url'], approval, budget, fetcher)
        if raw is None:
            out.append({'list_id': item['list_id'], 'state': 'unavailable'})
            continue
        with store.engine.begin() as c:
            sid = key('rl', [item['url']])
            store.source(c, sid, item['list_id'], item['url'], True, origin_family=host)
            snap = store.snapshot(c, sid, hashlib.sha256(raw).hexdigest())
            stats, review = resolve_entries(store, c, parse_list(raw, final), snap, list_id=item['list_id'], year=item['year'])
        out.append({'list_id': item['list_id'], 'state': 'imported', **stats, 'review_items': len(review)})
    return out


def pending_requests(c, days=7, limit=50):
    """Completed selections from the last week whose research cannot start yet."""
    from .demand import requests
    cutoff = utcnow() - timedelta(days=days)
    rows = c.execute(select(requests.c.id, requests.c.created_at).where(requests.c.state == 'completed').order_by(requests.c.created_at.desc()).limit(500)).all()
    out = []
    for ident, created in rows:
        created = datetime.fromisoformat(created) if isinstance(created, str) else created
        if aware(created) < cutoff:
            continue
        out.append(ident)
        if len(out) >= limit:
            break
    return out


def main():
    import argparse
    from .store import Store
    p = argparse.ArgumentParser(description='Owner task: resolve first-party sites for selected companies (no search)')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--request')
    g.add_argument('--pending', action='store_true', help='All completed selections from the last 7 days')
    p.add_argument('--recognition', action='store_true', help='Also import the approved recognition lists first')
    a = p.parse_args()
    approval = Approval.from_env()
    if approval is None:
        raise PermissionError('KW_FIRST_PARTY_APPROVAL is not configured')
    store = Store(create_schema=False)
    if a.recognition:
        print(json.dumps({'recognition': import_recognition(store, approval)}))
    with store.engine.connect() as c:
        ids = [a.request] if a.request else pending_requests(c)
    for ident in ids:
        print(json.dumps({'request': ident, **resolve_request(store, ident, approval)}))


if __name__ == '__main__':
    main()
