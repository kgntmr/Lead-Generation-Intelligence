"""W05/W06: adaptive discovery and website exploration for the research agent.

Reuses the approved keyless providers (``search_sources.Sources``), the shared
SQLite search quota (``search_manager.Budget``), pinned public-IP HTTPS
(``acquisition.fetch``), robots handling (``site_resolution``) and the
document sandbox. Nothing here widens those protections:

* only HTTPS hostnames resolving to public addresses are fetched;
* robots.txt is honoured per host; an unreachable robots file means no crawl;
* each host is paced (>= 1 s, crawl-delay honoured up to 30 s);
* social, people-search, login/account and personal-profile paths are never
  opened (company-only research);
* hosts other than the company's own website are fetched only when the owner
  approval explicitly enables independent public sources.

Search results are *locators*: a URL and title. Snippets are shown to the
model as orientation only and can never support a claim.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import acquisition
from . import agent_content as content
from .acquisition import AccessDenied, HTTPStatusError, checked_url
from .discovery_scope import BLOCKED_SEGMENTS
from .site_resolution import Approval, Budget, BudgetExhausted, SiteRobots, get_page, robots_rules

USER_AGENT = 'KomodoWorks-Research'
PURPOSE = 'public company market intelligence'
PROVIDERS = ('parallel', 'you', 'mwmbl')
OUTCOMES = ('provider_unavailable', 'auth_failure', 'quota_exhausted', 'empty', 'policy_excluded',
            'duplicate', 'locators_found', 'retrieval_failed', 'evidence_recovered')
MAX_HTML = 2_000_000
MAX_DOCUMENT = 10_000_000  # any download; HTML and text above MAX_HTML are refused once the type is known
MAX_SITEMAP_FETCHES = 3
ROBOTS_RETRY = ('robots_timeout', 'robots_network_error', 'robots_server_error')
ROBOTS_RETRY_TIMEOUT = 25
MAX_DENIALS = 2  # access refusals after which a host is not asked again for this company
SOCIAL = {'linkedin.com', 'facebook.com', 'instagram.com', 'x.com', 'twitter.com', 'tiktok.com', 'youtube.com',
          'reddit.com', 'pinterest.com', 'threads.net', 'glassdoor.com', 'glassdoor.ie', 'glassdoor.co.uk'}
PEOPLE_SEARCH = {'rocketreach.co', 'contactout.com', 'lusha.com', 'apollo.io', 'signalhire.com', 'hunter.io',
                 'pipl.com', 'spokeo.com', 'whitepages.com', '192.com', 'peoplefinders.com', 'theorg.com',
                 'truepeoplesearch.com', 'beenverified.com', 'clearbit.com', 'leadiq.com', 'adapt.io', 'uplead.com'}
AGGREGATORS = {'zoominfo.com', 'dnb.com', 'craft.co', 'owler.com', 'crunchbase.com', 'opencorporates.com',
               'solocheck.ie', 'vision-net.ie', 'companycheck.co.uk', 'endole.co.uk', 'globaldatabase.com',
               'kompass.com', 'emis.com', 'growjo.com', 'cbinsights.com', 'pitchbook.com', 'companieshouse.id',
               'bizdb.co.uk', 'irishcompanies.ie', 'goldenpages.ie', 'yell.com', 'europages.co.uk', 'europages.com',
               'datocapital.com', 'b2bhint.com', 'zaubacorp.com', 'tracxn.com', 'leadgenius.com', 'cylex.ie'}
NEWS = {'irishtimes.com', 'independent.ie', 'businesspost.ie', 'rte.ie', 'irishexaminer.com', 'thejournal.ie',
        'siliconrepublic.com', 'agriland.ie', 'echolive.ie', 'limerickleader.ie', 'connachttribune.ie',
        'businessandfinance.com', 'thinkbusiness.ie', 'irishnews.com', 'belfasttelegraph.co.uk', 'bbc.co.uk',
        'theirishfield.ie', 'farmersjournal.ie', 'hospitalityireland.com', 'checkout.ie', 'shelflife.ie',
        'irishbuildingmagazine.ie', 'constructionnews.ie', 'businesswire.com', 'prnewswire.com', 'globenewswire.com',
        'reuters.com', 'ft.com', 'bloomberg.com', 'insideireland.ie', 'galwaydaily.com', 'corkbeo.ie',
        'irishmirror.ie', 'businesslive.co.uk', 'manufacturingireland.ie', 'thecork.ie', 'kildarenow.com'}
GOVERNMENT = {'cro.ie', 'core.cro.ie', 'enterprise-ireland.com', 'idaireland.com', 'revenue.ie', 'etenders.gov.ie',
              'oireachtas.ie', 'pobal.ie', 'cso.ie', 'ted.europa.eu', 'localenterprise.ie', 'sfi.ie', 'seai.ie',
              'epa.ie', 'teagasc.ie', 'bordbia.ie', 'companieshouse.gov.uk', 'find-and-update.company-information.service.gov.uk'}
# Recruitment systems that host a company's own job pages. Readable only when the company's website links to them.
JOB_HOSTS = {'bamboohr.com', 'workable.com', 'lever.co', 'greenhouse.io', 'teamtailor.com', 'personio.com', 'personio.de',
             'smartrecruiters.com', 'recruitee.com', 'rezoomo.com', 'hirehive.com', 'candidatemanager.net', 'occupop.com',
             'myworkdayjobs.com', 'breezy.hr', 'applytojob.com', 'jobvite.com', 'icims.com', 'peoplehr.net', 'hrlocker.com'}
JOB_PAGE = re.compile(r'\b(?:jobs?|careers?|vacanc(?:y|ies)|join-us|work-with-us|current-openings|opportunities)\b', re.I)
SYSTEM_ROLE = re.compile(r'\b(?:erp|it|systems?|data|analyst|finance|financial|accounts?|accountant|accounting|planner|planning|'
                         r'supply|purchasing|buyer|procurement|stock|inventory|warehouse|logistics|production|operations)\b', re.I)
GOVERNMENT_SUFFIX = ('.gov.ie', '.gov.uk', '.gov', '.europa.eu', '.gov.au', '.gc.ca')
PRIVATE_SUFFIX = ('.local', '.internal', '.localhost', '.invalid', '.test', '.onion', '.lan', '.home.arpa')
PERSONAL_SEGMENTS = {'contact', 'contact-us', 'contactus', 'team', 'our-team', 'meet-the-team', 'the-team', 'people',
                     'our-people', 'staff', 'leadership', 'leadership-team', 'management-team', 'board',
                     'board-of-directors', 'directors', 'profile', 'profiles', 'author', 'authors', 'person',
                     'employee', 'employees-directory', 'wp-login.php'}
TRACKING = re.compile(r'^(?:utm_|fbclid$|gclid$|mc_|_hs|hsa_|ref$|ref_src$|igshid$|si$)', re.I)
CASE_STUDY = re.compile(r'case[-_ ]?stud|customer[-_ ]?stor|success[-_ ]?stor|testimonial|/customers?/|/clients?/|/references?/', re.I)
DOCUMENT = re.compile(r'\.(?:pdf|docx|pptx)$', re.I)
PAGINATION = re.compile(r'(?:^|[/?&_-])(?:page|p|paged|pg)[/=_-]?\d{1,3}(?:/|$)|^(?:next|older|more|›|»)\b', re.I)
GAP_TERMS = {
    'employees': r'about|company|careers|jobs|people-and-culture|culture|history|facts|who-we-are|news|annual|report|sustainab|esg|employ|staff|workforce',
    'revenue': r'annual|report|results|financial|accounts|investor|turnover|revenue|news|press|about|history|facts',
    'erp_system': r'erp|sap|dynamics|business-central|navision|netsuite|sage|oracle|epicor|infor|odoo|syspro|acumatica|case|stud|customer|success|partner|digital|technology|careers|jobs|vacanc|it-',
    'reporting_technology': r'power-bi|powerbi|bi-|analytics|reporting|dashboard|case|stud|careers|jobs|vacanc|digital',
    'business_activity': r'about|products|services|what-we-do|sectors|markets|capabilit|facilit',
    'historical_change': r'news|press|media|history|milestone|expan|invest|acqui|blog|updates',
    'company_relationship': r'about|group|parent|subsidiar|acqui|partner|brands|ownership|news',
}
_GAP_RE = {k: re.compile(v, re.I) for k, v in GAP_TERMS.items()}


# --------------------------------------------------------------------------- approval

@dataclass(frozen=True)
class AgentApproval:
    """Owner approval for agent research. Off unless configured.

    ``KW_RESEARCH_AGENT_APPROVAL`` = {"approved_by", "permission_ref",
    "expires_at", "independent_sources": bool, "search_providers": [...],
    "publishers": [host, ...]}. Independent sources stay off unless set.
    """
    approval: Approval
    independent: bool = False
    providers: tuple = ()
    publishers: tuple = ()


def configured(raw: str | None = None):
    raw = os.getenv('KW_RESEARCH_AGENT_APPROVAL') if raw is None else raw
    if not raw:
        return None
    try:
        d = json.loads(raw)
        if not isinstance(d, dict) or set(d) - {'approved_by', 'permission_ref', 'expires_at', 'independent_sources',
                                                 'search_providers', 'publishers'}:
            return None
        a = Approval(d['approved_by'], d['permission_ref'], d['expires_at'], 50, 800,
                     licence='owner-reviewed public company sources')
        a.validate()
        independent = d.get('independent_sources', False)
        providers = d.get('search_providers', [])
        publishers = d.get('publishers', [])
        if type(independent) is not bool or not isinstance(providers, list) or not isinstance(publishers, list):
            return None
        if any(p not in PROVIDERS for p in providers) or len(set(providers)) != len(providers):
            return None
        if len(publishers) > 50 or any(not isinstance(h, str) or not re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}', h)
                                       for h in publishers):
            return None
        return AgentApproval(a, independent, tuple(providers), tuple(publishers))
    except (KeyError, TypeError, ValueError, PermissionError):
        return None


# --------------------------------------------------------------------------- URL policy

def family(hostname: str) -> str:
    return (hostname or '').casefold().removeprefix('www.')


def _matches(hostname: str, hosts) -> bool:
    h = family(hostname)
    return any(h == d or h.endswith('.' + d) for d in hosts)


def normalize_url(url: str) -> str:
    """Canonical HTTPS URL or PermissionError. Drops fragments and tracking parameters."""
    if not isinstance(url, str) or len(url) > 1800:
        raise PermissionError('URL too long')
    url = url.strip()
    if url.startswith('http://'):
        url = 'https://' + url[7:]
    parts = urlsplit(url)
    parts = parts._replace(fragment='')
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.match(k)]
    q = urlencode(query)
    if len(q) > 300:
        raise PermissionError('Query too long')
    url = urlunsplit((parts.scheme, (parts.hostname or '').casefold(), parts.path or '/', q, ''))
    p = checked_url(url)
    try:
        ipaddress.ip_address(p.hostname)
    except ValueError:
        pass
    else:
        raise PermissionError('IP literal host')
    if p.hostname.endswith(PRIVATE_SUFFIX) or p.hostname.endswith('.'):
        raise PermissionError('Non-public host')
    if '..' in p.path.split('/') or re.search(r'[\x00-\x20<>"{}|^`]', p.path):
        raise PermissionError('Unsafe path')
    return url


def classify(url: str, company_host: str, approval: AgentApproval | None):
    """(source_type, excluded_reason or None)."""
    p = urlsplit(url)
    h = family(p.hostname)
    segments = {s.casefold() for s in p.path.split('/') if s}
    if _matches(h, SOCIAL):
        return 'social', 'social_profile_excluded'
    if _matches(h, PEOPLE_SEARCH):
        return 'people_search', 'people_search_excluded'
    if segments & BLOCKED_SEGMENTS:
        return 'restricted', 'non_public_path'
    if segments & PERSONAL_SEGMENTS:
        return 'personal', 'personal_data_path'
    if p.query and re.search(r'(?:^|&)(?:s|q|search|query)=', p.query):
        return 'search_page', 'site_search_page'
    first_party = bool(company_host) and (h == company_host or h.endswith('.' + company_host))
    if first_party:
        kind = 'first_party'
    elif h.endswith(GOVERNMENT_SUFFIX) or _matches(h, GOVERNMENT):
        kind = 'government'
    elif _matches(h, AGGREGATORS):
        kind = 'aggregator'
    elif _matches(h, NEWS) or re.search(r'/(?:news|press|article|story)/', p.path, re.I):
        kind = 'news'
    elif _matches(h, JOB_HOSTS):
        kind = 'company_jobs'
    elif CASE_STUDY.search(p.path):
        kind = 'case_study'
    else:
        kind = 'other'
    if not first_party:
        approved = approval is not None and (approval.independent or _matches(h, approval.publishers))
        if not approved:
            return kind, 'independent_source_not_approved'
    return kind, None


# --------------------------------------------------------------------------- frontier

@dataclass
class Source:
    sid: str
    url: str
    host: str
    source_type: str
    origin: str               # seed | record | directory | link | search | sitemap | pagination | redirect | model
    label: str = ''
    context: str = ''
    depth: int = 0
    score: float = 0.0
    status: str = 'pending'   # pending | opened | failed | excluded
    detail: str | None = None
    query: str | None = None  # Q-id of the locating search
    parent: str | None = None
    document: bool = False
    yielded: int = 0          # accepted claims citing this source


class Frontier:
    """Prioritised source candidates with stable S-ids for the model."""
    BASE = {'seed': 5.0, 'directory': 5.0, 'model': 4.0, 'search': 3.0, 'redirect': 3.0, 'link': 2.0, 'pagination': 2.0, 'sitemap': 1.5}
    TYPE = {'government': 2.0, 'case_study': 2.0, 'news': 1.5, 'first_party': 1.0, 'company_jobs': 1.5, 'aggregator': 0.5, 'other': 0.5}

    def __init__(self, company_host: str, approval: AgentApproval | None, max_items: int = 400):
        self.company_host = company_host
        self.approval = approval
        self.items: dict[str, Source] = {}
        self.keys: dict[str, str] = {}
        self.max_items = max_items
        self.excluded = 0

    @staticmethod
    def key(url: str) -> str:
        p = urlsplit(url)
        return family(p.hostname) + (p.path.rstrip('/') or '/') + ('?' + p.query if p.query else '')

    def add(self, url, origin, label='', context='', parent=None, depth=0, query=None):
        """Returns (Source or None, status) where status is new|duplicate|excluded:<reason>|invalid."""
        try:
            url = normalize_url(url)
        except (PermissionError, ValueError, TypeError):
            return None, 'invalid'
        k = self.key(url)
        if k in self.keys:
            return self.items[self.keys[k]], 'duplicate'
        kind, reason = classify(url, self.company_host, self.approval)
        if kind == 'company_jobs' and reason is None and not self._linked_by_company(url, parent):
            reason = 'job_page_not_linked_by_company'
        if reason:
            self.excluded += 1
            return None, 'excluded:' + reason
        if len(self.items) >= self.max_items:
            return None, 'excluded:frontier_full'
        sid = f'S{len(self.items) + 1}'
        item = Source(sid, url, family(urlsplit(url).hostname), kind, origin, content.redact(label or '')[:160],
                      content.redact(context or '')[:300], depth, 0.0, query=query, parent=parent,
                      document=bool(DOCUMENT.search(urlsplit(url).path)))
        self.items[sid] = item
        self.keys[k] = sid
        return item, 'new'

    def _linked_by_company(self, url, parent):
        """The company's own website links here, or a job page on the same host that it links to does."""
        source = self.items.get(parent or '')
        return source is not None and (source.source_type == 'first_party' or source.source_type == 'company_jobs'
                                       and source.host == family(urlsplit(url).hostname))

    def rescore(self, gaps):
        for item in self.items.values():
            text = ' '.join((urlsplit(item.url).path, item.label, item.context)).casefold()
            score = self.BASE.get(item.origin, 1.0) + self.TYPE.get(item.source_type, 0.5)
            score += min(4.0, sum(1.5 for g in gaps if g in _GAP_RE and _GAP_RE[g].search(text)))
            score += 1.5 if item.document else 0.0
            if item.source_type in ('first_party', 'company_jobs') and {'erp_system', 'reporting_technology'} & set(gaps):
                # Job adverts name the software in use; office and stock roles most often.
                score += (1.0 if JOB_PAGE.search(text) else 0.0) + (1.0 if JOB_PAGE.search(text) and SYSTEM_ROLE.search(text) else 0.0)
            score -= 0.5 * item.depth
            item.score = round(score, 2)

    def get(self, sid):
        return self.items.get(sid)

    def pending(self, limit=12):
        rows = [i for i in self.items.values() if i.status == 'pending']
        rows.sort(key=lambda i: (-i.score, int(i.sid[1:])))
        return rows[:limit]

    def to_json(self):
        return {'company_host': self.company_host, 'items': [asdict(i) for i in self.items.values()],
                'excluded': self.excluded}

    @classmethod
    def from_json(cls, data, approval):
        f = cls(data['company_host'], approval)
        for row in data['items']:
            item = Source(**row)
            f.items[item.sid] = item
            f.keys[cls.key(item.url)] = item.sid
        f.excluded = data.get('excluded', 0)
        return f


# --------------------------------------------------------------------------- fetching

@dataclass
class Fetched:
    url: str
    raw: bytes | None = None
    failure: str | None = None
    redirect: str | None = None
    status: int | None = None      # HTTP status when known
    robots: str | None = None      # outcome of the robots.txt step


class _Robots(SiteRobots):
    """Per-host permission whose www/apex alias lookups use the fetcher's retry and reporting."""
    def __init__(self, domain, host, initial, approval, budget, fetcher, owner):
        super().__init__(domain, host, initial, approval, budget, fetcher)
        self.owner = owner

    def can_fetch(self, url, user_agent):
        host = urlsplit(url).hostname or ''
        if family(host) == self.domain and host not in self.rules:
            self.rules[host] = self.owner.load_robots(host)
        return super().can_fetch(url, user_agent)


class Fetcher:
    """Pinned, robots-aware, paced HTTP for one company investigation."""

    def __init__(self, approval: AgentApproval, *, deadline: float, max_requests: int = 70,
                 transport=None, guard=lambda: True, clock=time.monotonic, sleep=time.sleep, company_host: str = ''):
        self.approval = approval
        self.deadline = deadline
        self.company_host = company_host
        self.budget = Budget(max_requests)
        self.transport = transport or acquisition.fetch
        self.guard, self.clock, self.sleep = guard, clock, sleep
        self.robots: dict[str, SiteRobots | None] = {}
        self.reports: dict[str, dict] = {}     # exact host -> why its robots step ended as it did
        self.twins: dict[str, str] = {}        # unreachable company host -> working www/apex twin
        self.denials: dict[str, int] = {}
        self.page_text = content.PAGE_TEXT     # passage characters one page may show this turn
        self.timeout = None
        self.sitemaps: dict[str, list] = {}
        self.delays: dict[str, float] = {}
        self.last: dict[str, float] = {}
        self.max_bytes = MAX_HTML
        self.requests = 0

    def _fetch(self, p, runtime):
        if not self.guard():
            raise PermissionError('Research scope changed')
        if configured() != self.approval:
            raise PermissionError('Approval changed')
        host = family(urlsplit(p['url']).hostname)
        delay = max(1.0, self.delays.get(host, 1.0)) - (self.clock() - self.last.get(host, -1e9))
        if delay > 0:
            if self.clock() + delay >= self.deadline:
                raise TimeoutError('Source deadline')
            self.sleep(delay)
        self.last[host] = self.clock()
        self.requests += 1
        policy = {**p, 'purpose': PURPOSE, 'allowed_fields': json.dumps(['company_name', 'description'])}
        extra = {} if self.timeout is None else {'timeout': self.timeout}
        return self.transport(policy, acquisition.RuntimePolicy(live=True), max_bytes=self.max_bytes,
                              deadline=self.deadline, **extra)

    def load_robots(self, hostname: str, *, attempts=(None, ROBOTS_RETRY_TIMEOUT)):
        """Robots rules of one exact host. One slower retry, only when the host could not be reached."""
        initial, report = None, {}
        for timeout in attempts:
            report = {}
            self.max_bytes, self.timeout = MAX_HTML, timeout
            try:
                initial = robots_rules(hostname, self.approval.approval, self.budget, self._fetch, report)
            finally:
                self.timeout = None
            if initial is not None or report.get('outcome') not in ROBOTS_RETRY or self.clock() >= self.deadline:
                break
        if initial is not None:
            delay = initial.crawl_delay(USER_AGENT)
            if delay is not None and delay > 30:
                initial, report = None, {'outcome': 'robots_crawl_delay', 'status': 200, 'detail': str(delay)}
            elif delay is not None:
                self.delays[family(hostname)] = max(1.0, float(delay))
        self.reports[hostname] = report
        return initial

    def rules(self, hostname: str):
        key = family(hostname)
        if key not in self.robots:
            used, initial = hostname, self.load_robots(hostname)
            twin = key if hostname != key else 'www.' + key
            if initial is None and key == self.company_host and \
                    self.reports[hostname]['outcome'] in ('robots_timeout', 'robots_network_error'):
                # The company site may answer on only one of example.ie / www.example.ie.
                other = self.load_robots(twin, attempts=(None,))
                if other is not None:
                    used, initial = twin, other
                    self.twins[hostname] = twin
            self.robots[key] = None if initial is None else \
                _Robots(key, used, initial, self.approval.approval, self.budget, self._fetch, self)
            if initial is not None:
                self.sitemaps[key] = [u for u in list(initial.sitemaps)[:5] if isinstance(u, str)]
        return self.robots[key]

    def closed(self, url: str) -> str | None:
        """Why this host cannot be read any more in this investigation; None while it may be tried."""
        host = urlsplit(url).hostname or ''
        key = family(host)
        if key in self.robots and self.robots[key] is None:
            return self.reports.get(host, {}).get('outcome') or 'robots_unavailable'
        return 'host_closed' if self.denials.get(key, 0) >= MAX_DENIALS else None

    def get(self, url: str) -> Fetched:
        result = self._get(url)
        result.robots = self.reports.get(urlsplit(result.url).hostname or '', {}).get('outcome')
        return result

    def _get(self, url: str) -> Fetched:
        if self.clock() >= self.deadline:
            return Fetched(url, failure='deadline')
        host = urlsplit(url).hostname
        try:
            rules = self.rules(host)
            if rules is None:
                report = self.reports.get(host, {})
                return Fetched(url, failure=report.get('outcome') or 'robots_unavailable', status=report.get('status'))
            if host in self.twins:
                host = self.twins[host]
                url = urlunsplit(urlsplit(url)._replace(netloc=host))
            if not rules.can_fetch(url, USER_AGENT):
                return Fetched(url, failure=self._refusal(rules, host))
            self.max_bytes = MAX_DOCUMENT  # a PDF address need not end in .pdf, so the type is judged after download
            redirects = []
            raw, final = get_page(url, self.approval.approval, self.budget, self._fetch, rules=rules,
                                  redirect_candidates=redirects)
            if raw is None:
                if redirects:
                    return Fetched(final, failure='cross_site_redirect', redirect=redirects[0][1])
                target = urlsplit(final).hostname
                return Fetched(final, failure=self._refusal(rules, target) if target != host else 'not_retrieved')
            return Fetched(final, raw=raw, status=200)
        except BudgetExhausted:
            return Fetched(url, failure='request_budget_exhausted')
        except HTTPStatusError as exc:
            return Fetched(url, failure=f'http_{exc.status}', status=exc.status)
        except TimeoutError:
            return Fetched(url, failure='timeout')
        except AccessDenied as exc:
            key = family(host)
            self.denials[key] = self.denials.get(key, 0) + 1
            return Fetched(url, failure=f'access_denied_{exc.status}', status=exc.status)
        except PermissionError as exc:
            text = str(exc).casefold()
            reason = ('non_public_destination' if 'non-public' in text else
                      'scope_changed' if 'scope' in text or 'approval' in text else 'invalid_redirect')
            return Fetched(url, failure=reason)
        except ValueError as exc:
            return Fetched(url, failure='payload_too_large' if 'limit' in str(exc).casefold() else 'invalid_response')
        except OSError:
            return Fetched(url, failure='network_error')

    def _refusal(self, rules, host) -> str:
        """Tell a real robots refusal from a robots file that could not be read."""
        if rules.rules.get(host) is not None:
            return 'robots_disallowed'
        return self.reports.get(host, {}).get('outcome') or 'robots_unavailable'

    def sitemap(self, hostname: str, limit: int = MAX_SITEMAP_FETCHES) -> tuple[list[str], str | None]:
        """Page URLs from a host's sitemaps (robots-listed first, then /sitemap.xml)."""
        key = family(hostname)
        try:
            if self.rules(hostname) is None:
                return [], self.closed(f'https://{hostname}/')
        except BudgetExhausted:
            return [], 'request_budget_exhausted'
        candidates = [u for u in self.sitemaps.get(key, []) if family(urlsplit(u).hostname) == key]
        candidates += [f'https://{hostname}/sitemap.xml', f'https://{hostname}/sitemap_index.xml']
        pages, seen, fetched, last = [], set(), 0, None
        queue = list(dict.fromkeys(candidates))
        while queue and fetched < limit:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            result = self.get(url)
            fetched += 1
            if result.raw is None:
                last = result.failure
                continue
            found, nested = content.parse_sitemap(result.raw)
            pages.extend(u for u in found if family(urlsplit(u).hostname) == key)
            nested = sorted(nested, key=lambda u: 0 if re.search(r'page|post|news|press|case|report', u, re.I) else 1)
            queue = [u for u in nested if family(urlsplit(u).hostname) == key] + queue
            if pages and not nested:
                break
        return list(dict.fromkeys(pages))[:2000], (None if pages else last or 'no_sitemap')


# --------------------------------------------------------------------------- documents

def read_document(raw: bytes, url: str, kind: str):
    """Parse a PDF/Office document in the network-isolated sandbox into passages."""
    from .document_sandbox import parse_document, parse_partial_pdf
    try:
        pages, total = parse_partial_pdf(raw) if kind == 'pdf' else (parse_document(raw, kind), None)
    except (ValueError, RuntimeError, OSError) as exc:
        text = str(exc).casefold()
        reason = ('document_timeout' if 'timed out' in text else
                  'document_sandbox_unavailable' if 'linux' in text or 'seccomp' in text else
                  'document_rejected')
        return None, reason
    doc = content.prepare_pages(pages, raw, url, kind)
    doc.pages_total = total if total is not None and total > len(pages) else None
    return (doc, None) if doc.passages else (None, 'document_without_text')


def prepare(raw: bytes, url: str):
    """Typed preparation of retrieved bytes -> (Document or None, failure)."""
    kind = content.sniff(raw)
    if kind in ('pdf', 'office_xml'):
        return read_document(raw, url, kind)
    if len(raw) > MAX_HTML:
        return None, 'payload_too_large'
    if kind == 'html':
        doc = content.prepare_html(raw, url)
    elif kind == 'text':
        doc = content.prepare_text(raw, url)
    elif kind == 'sitemap':
        return None, 'sitemap_not_page'
    else:
        return None, f'unsupported_{kind}'
    return (doc, None) if doc.passages or doc.links else (None, 'no_readable_content')


# --------------------------------------------------------------------------- search

def _digest(provider: str, query: str) -> str:
    return hashlib.sha256(json.dumps(['agent-search-v1', provider, query.casefold()]).encode()).hexdigest()


QUERY_FORBIDDEN = re.compile(r'@|\b(?:email|e-mail|phone|mobile|linkedin|contact details|home address)\b', re.I)


def query_scope(query: str, company: str, website_host: str) -> str | None:
    """Company-only scope check. Returns a rejection reason or None."""
    q = query.casefold()
    if content.PHONE.search(query) or QUERY_FORBIDDEN.search(query):
        return 'personal_data_query'
    generic = {'ltd', 'limited', 'the', 'and', 'company', 'group', 'ireland', 'irish', 'dac', 'plc', 'uc', 'clg'}
    tokens = [t for t in re.findall(r'[a-z0-9]{3,}', company.casefold()) if t not in generic]
    stem = website_host.split('.')[0] if website_host else ''
    # Short names such as "B&G" have no 3-letter token: match the whole core name as a phrase.
    words = lambda text: ' ' + ' '.join(re.findall(r'[a-z0-9]+', text.casefold())) + ' '
    core = words(' '.join(w for w in re.findall(r'[\w&]+', company.casefold()) if w not in generic))
    if not any(t in q for t in tokens) and not (stem and stem in q) and not (core.strip() and core in words(query)):
        return 'query_not_about_company'
    return None


SEARCH_FILLER = {'or', 'and', 'the', 'of', 'in', 'a', 'for', 'ireland', 'ltd', 'limited', 'dac', 'plc', 'uc', 'clg', 'company'}


# Words that ask the same question. Any other word (a place, publisher, site:, name variant) is a real change.
SEARCH_TOPICS = {
    '#employees': 'employee employees employs employing staff workforce headcount',
    '#revenue': 'turnover revenue revenues sales profit profits results',
    '#filings': 'accounts financial financials statement statements annual report reports filing filings',
    '#systems': 'erp sap sage dynamics navision nav netsuite oracle infor epicor intact power_bi business_central microsoft_dynamics '
                'software system systems reporting excel spreadsheet spreadsheets tableau qlik technology digital',
    '#jobs': 'job jobs career careers vacancy vacancies hiring recruitment recruiting',
    '#growth': 'expansion expands expanding investment invests investing growth facility new_facility new_plant',
    '#structure': 'group parent parent_company subsidiary subsidiaries owner owned ownership part_of acquired acquisition acquires',
    '#activity': 'product products brand brands range service services customer customers market markets',
}
TOPIC_OF = {w: topic for topic, words in SEARCH_TOPICS.items() for w in words.split()}
SEARCH_PHRASES = re.compile(r'\b(power bi|business central|microsoft dynamics|new facility|new plant|parent company|part of)\b')


def search_signature(query: str, company: str = '') -> frozenset:
    """What a query asks for, ignoring word order, OR, legal suffixes, 'Ireland', years and synonyms.

    Words of the company's own name are kept as they are ("Acme Systems" is not a systems search)."""
    words_of = lambda text: re.findall(r'\w+', text.casefold())
    name = set(words_of(company))
    text = SEARCH_PHRASES.sub(lambda m: m.group().replace(' ', '_'), query.casefold())
    return frozenset(w if w in name else TOPIC_OF.get(w, w) for w in words_of(text)
                     if w not in SEARCH_FILLER and not re.fullmatch(r'(?:19|20)\d\d', w))


def same_search(new: str, old: str, company: str = '') -> bool:
    """Same question, or the old one with a single keyword dropped from a longer list."""
    a, b, name = search_signature(new, company), search_signature(old, company), set(re.findall(r'\w+', company.casefold()))
    return a == b or a < b and len(b - a) == 1 and len(b - name) >= 4 and not (b - a) & name


def known_publisher(hostname: str) -> bool:
    """Public registers, news titles and data aggregators: hosts whose name says nothing about a researched company."""
    h = family(hostname)
    return h.endswith(GOVERNMENT_SUFFIX) or _matches(h, GOVERNMENT | NEWS | AGGREGATORS)


@dataclass
class SearchRecord:
    qid: str
    query: str
    purpose: str | None
    provider: str | None = None
    outcome: str = 'empty'
    attempts: list = field(default_factory=list)   # [{'provider','outcome','detail'}]
    locators: list = field(default_factory=list)   # S-ids
    excluded: int = 0
    duplicates: int = 0
    evidence: int = 0


class SearchTool:
    """Provider failover through the shared quota ledger. Never pays, never retries a failure."""

    def __init__(self, approval: AgentApproval, *, quota_path: str | None = None, sources=None, quota=None):
        self.approval = approval
        self.quota_path = quota_path if quota_path is not None else os.getenv('KW_KLI_QUOTA_PATH')
        self._sources = sources
        self._quota = quota
        self.disabled: dict[str, str] = {}

    def _clients(self):
        if self._sources is None:
            from .search_sources import Sources
            self._sources = Sources()
        if self._quota is None and self.quota_path:
            from .search_manager import Budget as Quota
            from .title_research import Quotas
            self._quota = Quota(Quotas(self.quota_path))
        return self._sources, self._quota

    def close(self):
        if self._sources is not None and hasattr(self._sources, 'close'):
            self._sources.close()

    def search(self, query: str, company: str, deadline: float, clock=time.monotonic):
        """Returns (rows [{'url','title','snippet'}], attempts, outcome)."""
        attempts = []
        if not self.approval.providers:
            return [], [{'provider': None, 'outcome': 'provider_unavailable', 'detail': 'no_provider_approved'}], 'provider_unavailable'
        try:
            sources, quota = self._clients()
        except (OSError, ValueError, sqlite3.Error) as exc:
            return [], [{'provider': None, 'outcome': 'provider_unavailable', 'detail': type(exc).__name__}], 'provider_unavailable'
        if quota is None:
            return [], [{'provider': None, 'outcome': 'quota_exhausted', 'detail': 'quota_ledger_not_configured'}], 'quota_exhausted'
        from .free_site_search import MAX_QUERIES
        from .search_manager import Batch
        for provider in self.approval.providers:
            if clock() >= deadline:
                attempts.append({'provider': provider, 'outcome': 'provider_unavailable', 'detail': 'deadline'})
                break
            if provider in self.disabled:
                attempts.append({'provider': provider, 'outcome': self.disabled[provider], 'detail': 'disabled_this_run'})
                continue
            engine = getattr(sources, provider, None)
            if engine is not None and getattr(engine, 'attempts', 0) >= MAX_QUERIES:
                attempts.append({'provider': provider, 'outcome': 'quota_exhausted', 'detail': 'per_run_query_cap'})
                continue
            digest = _digest(provider, query)
            try:
                quota.pace(provider)
                refusal = quota.reserve(provider, digest)
            except (OSError, ValueError, sqlite3.Error):
                attempts.append({'provider': provider, 'outcome': 'provider_unavailable', 'detail': 'quota_ledger_error'})
                continue
            if refusal == 'duplicate':
                attempts.append({'provider': provider, 'outcome': 'duplicate', 'detail': 'same_query_recently'})
                continue
            if refusal:
                outcome = 'quota_exhausted' if refusal.endswith('limit') else 'provider_unavailable'
                attempts.append({'provider': provider, 'outcome': outcome, 'detail': refusal})
                continue
            job = {'objective': ('Find public web pages that state facts about the company ' + company[:120] +
                                 ': ' + query[:200])[:400], 'search_queries': [query[:200]]}
            try:
                batch = sources(provider, company, None, job)
            except Exception as exc:  # provider adapters raise varied transport errors
                batch = Batch([], 'transport_error:' + type(exc).__name__)
            try:
                quota.finish(provider, digest, batch)
            except (OSError, ValueError, sqlite3.Error):
                pass
            if batch.failure:
                f = batch.failure
                outcome = ('auth_failure' if f in ('http_401', 'http_403') else
                           'quota_exhausted' if f in ('http_429', 'http_402') else 'provider_unavailable')
                if outcome in ('auth_failure', 'quota_exhausted'):
                    self.disabled[provider] = outcome
                attempts.append({'provider': provider, 'outcome': outcome, 'detail': f[:60]})
                continue
            rows = []
            for r in batch.rows[:10]:
                if isinstance(r, dict) and isinstance(r.get('url'), str):
                    snippet = content.redact(content.normalize(r.get('excerpt') or ''))[:280]
                    rows.append({'url': r['url'], 'title': content.redact(r.get('title') or '')[:160], 'snippet': snippet})
            attempts.append({'provider': provider, 'outcome': 'locators_found' if rows else 'empty', 'detail': None})
            if rows:
                return rows, attempts, 'locators_found'
            # An empty answer from one provider is a result, not a failure: try the next.
        if any(a['outcome'] == 'empty' for a in attempts):
            return [], attempts, 'empty'
        priority = ('auth_failure', 'quota_exhausted', 'duplicate', 'provider_unavailable')
        outcomes = {a['outcome'] for a in attempts}
        return [], attempts, next((o for o in priority if o in outcomes), 'provider_unavailable')


def link_kind(link: dict) -> str:
    text = (link.get('anchor') or '') + ' ' + urlsplit(link['url']).path
    return 'pagination' if PAGINATION.search(text.strip()) else 'link'
