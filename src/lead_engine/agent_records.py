"""Free public sources looked up directly, before the research model starts.

Fixed hosts only, no accounts, no payment, no personal data. A source that
refuses us is dropped, never worked around.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import time
import zipfile
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

import httpx

from . import acquisition
from . import agent_content as content
from . import agent_evidence as evidence
from . import agent_web as web
from .ingestion import csv_input
from .store import legal_name

AGENT = 'KomodoWorks-Research/0.3'
# Irish business-software resellers whose public customer pages may name a researched company.
RESELLERS = {
    'ProStrategy': 'https://prostrategy.ie/', 'Premio': 'https://premio.ie/',
    'Simply Dynamics': 'https://www.simplydynamics.com/', 'Codec': 'https://www.codec.ie/',
    'Sysco Software': 'https://sysco-software.com/', 'myERP': 'https://www.myerp.ie/',
    'Diomac': 'https://www.diomac.com/', 'Intact': 'https://www.intactsoftware.com/',
    'Storm Technology': 'https://www.storm.ie/', 'Aptean': 'https://www.aptean.com/',
    'Version 1': 'https://www.version1.com/', 'TEKenable': 'https://www.tekenable.com/',
}
TENDER_PAGE = 'https://data.gov.ie/dataset/contract-notices-published-on-etenders'
TENDER_FILE = re.compile(r'https://assets\.gov\.ie/[\w./%-]+\.csv', re.I)
TED = 'https://api.ted.europa.eu/v3/notices/search'
_STORY = r'(?:case-?stud(?:y|ies)|(?:success|customer|client)(?:-success)?-?stor(?:y|ies)|testimonials?)'
_SECTION = rf'(?:[\w-]*{_STORY}[\w-]*|customer-success|cases|customers|clients|our-customers|our-clients)'
CUSTOMER_INDEX = re.compile(rf'/{_SECTION}/?$', re.I)
# A page below a customer section, or one whose own name says it: /acme-foods-case-study/
CUSTOMER_PAGE = re.compile(rf'/{_SECTION}/[\w%.-]+|/[\w%.]+-(?:[\w%.]+-)*{_STORY}/?$|/{_STORY}-[\w%.-]+/?$', re.I)
# The section page itself, possibly nested: /our-clients/success-stories/
GENERIC_INDEX = re.compile(rf'/(?:our-|client-|customer-|all-)*{_STORY}/?$', re.I)
OTHER_LANGUAGE = re.compile(r'^/(?!en\b)[a-z]{2}(?:-[a-z]{2})?/', re.I)


def customer_pages(urls):
    """Pages under a reseller's customer section (never the section's own index page)."""
    return [u for u in dict.fromkeys(urls) if CUSTOMER_PAGE.search(httpx.URL(u).path)
            and not GENERIC_INDEX.search(httpx.URL(u).path) and not OTHER_LANGUAGE.match(httpx.URL(u).path)
            and not re.search(r'/(?:page|tag|category|author)/', httpx.URL(u).path)]


def stream(url, host, output, cap, *, first=None, deadline=180, connection=acquisition.PinnedHTTPS):
    """Download one file from one named host to ``output``. No redirects. ``first`` stops early after that many bytes."""
    p = acquisition.checked_url(url)
    if p.hostname != host:
        raise PermissionError('Unexpected host')
    client = connection(host, acquisition.public_ips(host)[0])
    began, size = time.monotonic(), 0
    try:
        client.request('GET', p.path + ('?' + p.query if p.query else ''),
                       headers={'User-Agent': AGENT, 'Accept-Encoding': 'identity'})
        response = client.getresponse()
        if response.status != 200:
            raise PermissionError(f'HTTP {response.status}')
        if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
            raise PermissionError('Unsupported content encoding')
        length = int(response.getheader('Content-Length') or 0)
        if length > cap:
            raise ValueError('File too large')
        while block := response.read(64 * 1024):
            size += len(block)
            if size > cap:
                raise ValueError('File too large')
            if time.monotonic() - began > deadline:
                raise TimeoutError('Download deadline')
            output.write(block)
            if first and size >= first:
                break
        else:
            if length and size != length:
                raise ValueError('Incomplete file')
        return {'length': length or size, 'last_modified': response.getheader('Last-Modified')}
    finally:
        client.close()


def ted_search(company, *, limit=3, transport=None):
    """One keyless request to the official TED search API for notices naming ``company`` as winner."""
    name = re.sub(r'[^\w &.-]', ' ', company).strip()
    body = {'query': f'winner-name ~ "{name}" SORT BY publication-date DESC', 'limit': limit, 'page': 1,
            'fields': ['publication-number', 'notice-title', 'buyer-name', 'winner-name', 'publication-date']}
    with httpx.Client(timeout=20, follow_redirects=False, transport=transport, headers={'User-Agent': AGENT}) as client:
        r = client.post(TED, json=body)
    if r.status_code != 200 or len(r.content) > 1_000_000:
        return None, f'http_{r.status_code}: {r.text[:300]}'
    return json.loads(r.content), None


# --------------------------------------------------------------------------- local store

REGISTER_PAGE = 'https://opendata.cro.ie/dataset/companies'
LONG_FORMS = ((r'\bdesignated activity company\s*$', 'dac'), (r'\bpublic limited company\s*$', 'plc'),
              (r'\bunlimited company\s*$', 'uc'), (r'\bcompany limited by guarantee\s*$', ''), (r'\bclg\s*$', ''))
SCHEMA = '''
CREATE TABLE facts(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE companies(number TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL, status TEXT NOT NULL,
                       registered TEXT, nace TEXT, last_accounts TEXT);
CREATE INDEX companies_name ON companies(name_key);
CREATE TABLE awards(supplier_key TEXT NOT NULL, tender TEXT NOT NULL, buyer TEXT, title TEXT, awarded TEXT, value TEXT,
                    link TEXT, PRIMARY KEY(supplier_key, tender));
CREATE TABLE cases(url TEXT PRIMARY KEY, title TEXT NOT NULL, reseller TEXT NOT NULL, seen TEXT NOT NULL);
'''


def name_key(name: str) -> str:
    """Company name without its legal form: the register writes "DESIGNATED ACTIVITY COMPANY", people write "DAC"."""
    text = legal_name(name)
    for pattern, short in LONG_FORMS:
        text = re.sub(pattern, short, text).strip()
    return legal_name(text)


def _usable(name: str) -> bool:
    """One bare word such as "Keystone" could be any company: it needs its legal form to be looked up by name."""
    return ' ' in name_key(name) or name_key(name) != ' '.join(re.sub(r'[^\w]+', ' ', name.casefold()).split())


def suppliers(cell: str):
    """Keys of the suppliers named in one award row. Names may themselves contain commas, so the whole cell counts too."""
    return {k for part in (cell, *re.split(r'[;|\n]', cell), *re.split(r'[;|\n,]', cell)) if len(k := name_key(part)) >= 3}


def _iso(value: str) -> str:
    value = (value or '').strip()[:10]
    m = re.fullmatch(r'(\d\d)/(\d\d)/(\d{4})', value)
    return f'{m[3]}-{m[2]}-{m[1]}' if m else value


def load_register(db, path):
    """Active companies only: number, name, dates and activity code. Addresses are not kept."""
    def rows():
        with csv_input(path) as reader:
            for r in reader:
                number, name = r['company_num'].strip(), r['company_name'].strip()
                if r['company_status'].strip().casefold() == 'normal' and number.isdigit() and name:
                    yield (number, name[:300], name_key(name), 'Normal', _iso(r['company_reg_date']),
                           r['nace_v2_code'].strip(), _iso(r['last_accounts_date']))
    db.executemany('INSERT OR IGNORE INTO companies VALUES(?,?,?,?,?,?,?)', rows())
    return db.execute('SELECT count(*) FROM companies').fetchone()[0]


def load_awards(db, raw: bytes):
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1252', 'replace')
    reader = csv.DictReader(io.StringIO(text))
    value = next((c for c in reader.fieldnames or [] if c.startswith('Sum of Awarded Value')), None)
    if value is None or not {'Tender ID', 'Awarded Suppliers', 'Contracting Authority', 'Tender/Contract Name'} <= set(reader.fieldnames):
        raise ValueError('Unexpected tender file')
    def rows():
        for i, r in enumerate(reader, 2):
            if (r['Awarded Suppliers'] or '').strip():
                link = next((u for u in (r.get('TED CAN Link'), r.get('TED Notice Link')) if (u or '').startswith('https://ted.europa.eu/')), '')
                shown = (content.redact(content.normalize(r[c] or ''))[:300] for c in ('Contracting Authority', 'Tender/Contract Name'))
                rest = (*shown, _iso(r.get('Award Published') or r.get('Notice Published Date / Contract Created Date')), (r[value] or '').strip(), link)
                for k in suppliers(r['Awarded Suppliers']):
                    yield (k, r['Tender ID'].strip() or f'row {i}', *rest)
    db.executemany('INSERT OR IGNORE INTO awards VALUES(?,?,?,?,?,?,?)', rows())
    return db.execute('SELECT count(DISTINCT tender) FROM awards').fetchone()[0]


def build(path, sources):
    """Build the store beside the live file and swap it in. ``sources``: name -> loader(db) returning its receipt.

    A source that fails keeps the rows of the previous build."""
    path = Path(path)
    fresh = path.with_suffix('.new')
    fresh.unlink(missing_ok=True)
    tables = {'register': 'companies', 'tenders': 'awards', 'cases': 'cases'}
    receipts = {}
    with closing(sqlite3.connect(fresh)) as db:
        db.executescript(SCHEMA)
        for name, load in sources.items():
            try:
                receipts[name] = load(db)
                db.execute('INSERT INTO facts VALUES(?,?)', (name, json.dumps(receipts[name])))
                db.commit()
            except (OSError, ValueError, KeyError, zipfile.BadZipFile, httpx.HTTPError) as exc:
                db.rollback()
                receipts[name] = {'failure': f'{type(exc).__name__}: {exc}'[:300]}
                if path.exists():
                    db.execute('ATTACH ? AS old', (str(path),))
                    db.execute(f'INSERT INTO {tables[name]} SELECT * FROM old.{tables[name]}')
                    db.execute('INSERT INTO facts SELECT * FROM old.facts WHERE name=?', (name,))
                    db.commit()
                    db.execute('DETACH old')
    fresh.replace(path)
    return receipts


def index_cases(db, fetcher_for, pages=20):
    """Address and title of each reseller's public customer pages, within robots rules. At most ``pages`` opened each."""
    receipt, seen = {}, date.today().isoformat()
    for reseller, site in RESELLERS.items():
        fetcher = fetcher_for(site)
        home = fetcher.get(site)
        if home.raw is None:
            receipt[reseller] = {'pages': 0, 'failure': home.failure}
            continue
        host = httpx.URL(home.url).host
        titles, opened = {}, 0
        def links(raw, url):
            doc = web.prepare(raw, url)[0]
            return [(l['url'], l['anchor']) for l in (doc.links if doc else []) if web.family(httpx.URL(l['url']).host) == web.family(host)]
        listed, _ = fetcher.sitemap(host, limit=10)
        known = links(home.raw, home.url) + [(u, '') for u in listed]
        for url in list(dict.fromkeys(u for u, _ in known if CUSTOMER_INDEX.search(httpx.URL(u).path)))[:3]:
            opened += 1
            page = fetcher.get(url)
            if page.raw is not None:
                known += links(page.raw, page.url)
        for url in customer_pages(u for u, _ in known):
            slug = re.sub(r'[-_/%\d]+', ' ', httpx.URL(url).path.rstrip('/').rsplit('/', 1)[-1])
            titles[url] = next((a for u, a in known if u == url and len(a) > 3), '') + ' | ' + slug
        for url in list(titles)[:max(0, pages - opened)]:
            page = fetcher.get(url)
            doc = web.prepare(page.raw, page.url)[0] if page.raw is not None else None
            if doc and doc.title:
                titles[url] += ' | ' + doc.title
        db.executemany('INSERT OR REPLACE INTO cases VALUES(?,?,?,?)',
                       [(u, content.redact(t)[:400], reseller, seen) for u, t in titles.items()])
        sections = Counter(httpx.URL(u).path.strip('/').split('/')[0] for u, _ in known)
        receipt[reseller] = {'pages': len(titles), 'site_pages': len(set(u for u, _ in known)),
                             **({} if titles else {'sections': dict(sections.most_common(15))})}
    return receipt


class Records:
    """Read-only lookups in the local store. Safe to share between threads (one connection per lookup)."""

    def __init__(self, path, *, ted=ted_search):
        self.path, self.ted = Path(path), ted

    def _rows(self, sql, args=()):
        with closing(sqlite3.connect(f'file:{self.path}?mode=ro', uri=True)) as db:
            return db.execute(sql, args).fetchall()

    def source(self, name):
        rows = self._rows('SELECT value FROM facts WHERE name=?', (name,))
        return json.loads(rows[0][0]) if rows else {}

    @staticmethod
    def _keys(names):
        return list(dict.fromkeys(name_key(n) for n in names if n and _usable(n)))

    def company(self, names):
        """The one active registered company with this exact name, or None when there is none or more than one."""
        keys = self._keys(names)
        if not keys:
            return None
        rows = self._rows(f'SELECT DISTINCT number,name,registered,nace,last_accounts FROM companies WHERE name_key IN ({",".join("?" * len(keys))})', keys)
        return dict(zip(('number', 'name', 'registered', 'nace', 'last_accounts'), rows[0])) if len(rows) == 1 else None

    def awards(self, names, limit=3):
        keys = self._keys(names)
        rows = self._rows(f'SELECT DISTINCT tender,buyer,title,awarded,value,link FROM awards WHERE supplier_key IN ({",".join("?" * len(keys))}) '
                          'ORDER BY awarded DESC LIMIT ?', (*keys, limit)) if keys else []
        return [dict(zip(('tender', 'buyer', 'title', 'awarded', 'value', 'link'), r)) for r in rows]

    def notices(self, names, limit=3):
        """EU notices whose named winner is exactly this company: one keyless request."""
        keys = self._keys(names)
        if not keys:
            return []
        try:
            data, failure = self.ted(names[0], limit=10)
        except (httpx.HTTPError, ValueError, OSError):
            return []
        text = lambda v: next((x for group in v.values() for x in (group if isinstance(group, list) else [group])), '') if isinstance(v, dict) else str(v or '')
        found = []
        for n in (data or {}).get('notices', []) if failure is None else []:
            winners = n.get('winner-name') or {}
            named = [x for group in (winners.values() if isinstance(winners, dict) else [winners]) for x in (group if isinstance(group, list) else [group])]
            number = str(n.get('publication-number') or '')
            if re.fullmatch(r'\d+-\d{4}', number) and any(name_key(str(x)) in keys for x in named):
                title = n.get('notice-title') or {}
                title = title.get('eng', title) if isinstance(title, dict) else title
                found.append({'tender': number, 'buyer': content.redact(text(n.get('buyer-name')))[:300],
                              'title': content.redact(text(title))[:300], 'awarded': str(n.get('publication-date') or '')[:10],
                              'value': '', 'link': f'https://ted.europa.eu/en/notice/-/detail/{number}'})
        return found[:limit]

    def cases(self, variants, limit=3):
        """Reseller customer pages whose title or address names the company. Addresses are always lower case,
        so they are capitalised first: a shortened name counts only where it is written as a name."""
        rows = self._rows('SELECT url,title,reseller FROM cases ORDER BY url')
        return [dict(zip(('url', 'title', 'reseller'), r)) for r in rows
                if evidence.identity(r[1] + ' | ' + re.sub(r'[-_/]+', ' ', httpx.URL(r[0]).path).title(), variants)][:limit]

    def documents(self, names):
        """Official records of one company as readable documents: [(url, label, Document)]."""
        out = []
        if found := self.company(names):
            text = (f"{found['name']} is an active company on the Irish companies register, number {found['number']}, "
                    f"registered on {found['registered'] or 'an unknown date'}."
                    + (f" Registered activity code (NACE Rev. 2): {found['nace']}." if found['nace'] else '')
                    + (f" Last accounts filed are made up to {found['last_accounts']}." if found['last_accounts'] else '')
                    + ' Matched by exact company name only.')
            out.append((REGISTER_PAGE, 'Irish companies register entry', _record(REGISTER_PAGE, found['name'], [text], self.source('register'))))
        awards, page = self.awards(names), TENDER_PAGE
        if not awards:
            awards = self.notices(names)
            page = awards[0]['link'] if awards else page
        if awards:
            texts = [f"{names[0]} is named as a supplier on a public contract award by {a['buyer']}: \"{a['title']}\" "
                     f"({a['awarded'] or 'undated'}, notice {a['tender']})."
                     + (f" Total contract value for all named suppliers: {a['value']} euro." if a['value'] not in ('', '0') else '')
                     for a in awards]
            out.append((page, 'Public contract awards', _record(page, names[0], texts, self.source('tenders'))))
        return out


def _record(url, title, texts, receipt):
    sha = receipt.get('sha256') or hashlib.sha256('\n'.join(texts).encode()).hexdigest()
    return content.Document(url, sha, 'record', title, None,
                            [{'id': f'P{i}', 'text': t, 'heading': '', 'page': None} for i, t in enumerate(texts, 1)], [])


def from_env():
    path = os.environ.get('KW_RESEARCH_RECORDS_PATH')
    return Records(path) if path and Path(path).is_file() else None
