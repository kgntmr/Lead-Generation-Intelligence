"""W07: content preparation for the research agent.

Retrieved content → type identification → boilerplate removal → text and table
extraction with headings, dates and page locators → deduplication → privacy
redaction → evidence passages. Nothing is discarded by a fact-shaped regular
expression before the model sees it: every passage stays addressable through
``inspect_evidence``. Relevance ranking only orders what is shown first.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .discovery_scope import clean_url

MAX_PASSAGES = 600
MAX_PASSAGE = 700
MAX_LINKS = 300
PAGE_TEXT = 6000    # passage characters shown from one page
TURN_TEXT = 12000   # and from all pages read in one turn
EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
PHONE = re.compile(r'(?<![\w€£$.,])(?:\+\d{1,3}[\s().-]*\(?\d{1,4}\)?|\(?0\d{1,4}\)?)[\s.-]*\d{2,4}[\s.-]?\d{3,4}(?![\w%])')
BOILERPLATE = re.compile(r'(?:^|[\s_-])(cookie|consent|gdpr|navbar|nav|menu|breadcrumbs?|share|social|newsletter|subscribe|popup|modal|sidebar|widget|skip-link|search-form)(?:$|[\s_-])', re.I)
BLOCK_TAGS = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'li', 'tr', 'blockquote', 'dt', 'dd', 'figcaption', 'pre', 'td']
HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}

# Keyword families used only to ORDER passages for display, never to drop them.
FAMILIES = {
    'employees': r'employ|staff|workforce|headcount|people|jobs?\b|workers|personnel|team of|recruit',
    'revenue': r'turnover|revenue|sales of|sales were|€|\beur\b|£|\bgbp\b|million|\bm\b|profit|financial year|accounts',
    'erp_system': r'\berp\b|business central|dynamics|navision|\bnav\b|\bsap\b|sage|netsuite|oracle|epicor|infor\b|odoo|syspro|acumatica|\bifs\b|software|system|go[- ]live|went live|implement|migrat|digital',
    'reporting_technology': r'power bi|excel|reporting|dashboard|tableau|qlik|analytics|data warehouse|business intelligence|\bbi\b',
    'business_activity': r'manufactur|distribut|wholesale|import|export|supply|supplier|warehouse|facility|plant|site|products?|customers|markets?',
    'historical_change': r'founded|established|acqui|expan|invest|opened|new (?:site|facility|plant|warehouse)|jobs|growth|grew|milestone',
    'company_relationship': r'parent|subsidiar|group|acquired|partner|distributor|supplier|member|owned by|part of',
}
_FAMILY_RE = {k: re.compile(v, re.I) for k, v in FAMILIES.items()}
YEAR = re.compile(r'\b(19[5-9]\d|20[0-4]\d)\b')
NUMBER = re.compile(r'\d')


def redact(text: str) -> str:
    """Remove email addresses and phone numbers before any model call or storage."""
    return PHONE.sub('[phone]', EMAIL.sub('[email]', text))


def normalize(text: str) -> str:
    text = text.replace('\u00a0', ' ').replace('\u2019', "'").replace('\u2018', "'")
    text = text.replace('\u201c', '"').replace('\u201d', '"').replace('\u2013', '-').replace('\u2014', '-')
    return re.sub(r'\s+', ' ', text).strip()


def sniff(raw: bytes) -> str:
    head = raw[:1024].lstrip()
    if raw.startswith(b'%PDF-'):
        return 'pdf'
    if raw.startswith(b'PK\x03\x04'):
        return 'office_xml' if b'word/' in raw[:200000] or b'ppt/' in raw[:200000] else 'archive'
    if head[:5].lower() == b'<?xml' and (b'<urlset' in raw[:2000] or b'<sitemapindex' in raw[:2000]):
        return 'sitemap'
    if b'<html' in head.lower() or b'<!doctype html' in head.lower() or b'<body' in raw[:5000].lower():
        return 'html'
    try:
        raw[:2000].decode('utf-8')
        return 'text'
    except UnicodeDecodeError:
        return 'binary'


@dataclass
class Document:
    url: str
    sha256: str
    kind: str
    title: str = ''
    published: str | None = None
    passages: list = field(default_factory=list)  # {'id','text','heading','page'}
    links: list = field(default_factory=list)     # {'url','anchor','context'}
    pages_total: int | None = None                # set when only the first pages of a document were read

    def to_json(self, keep_passages: bool = True) -> dict:
        data = {'url': self.url, 'sha256': self.sha256, 'kind': self.kind, 'title': self.title,
                'published': self.published, 'passage_count': len(self.passages), 'pages_total': self.pages_total}
        if keep_passages:
            data['passages'] = self.passages
            data['links'] = self.links
        return data

    @classmethod
    def from_json(cls, data: dict) -> 'Document':
        return cls(data['url'], data['sha256'], data['kind'], data.get('title', ''), data.get('published'),
                   data.get('passages', []), data.get('links', []), data.get('pages_total'))


def _split(text: str) -> list[str]:
    if len(text) <= MAX_PASSAGE:
        return [text]
    out, current = [], ''
    for sentence in re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"€£])', text):
        while len(sentence) > MAX_PASSAGE:
            if current:
                out.append(current)
                current = ''
            out.append(sentence[:MAX_PASSAGE])
            sentence = sentence[MAX_PASSAGE:]
        if len(current) + len(sentence) + 1 > MAX_PASSAGE:
            out.append(current)
            current = sentence
        else:
            current = f'{current} {sentence}'.strip()
    if current:
        out.append(current)
    return out


def _date(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    return parsed.isoformat() if parsed <= date.today() else None


def _published(soup) -> str | None:
    for attrs in ({'property': 'article:published_time'}, {'name': 'date'}, {'name': 'pubdate'},
                  {'itemprop': 'datePublished'}, {'property': 'og:updated_time'}, {'name': 'dcterms.date'}):
        tag = soup.find('meta', attrs=attrs)
        if tag and (found := _date(tag.get('content'))):
            return found
    for script in soup.select('script[type="application/ld+json"]')[:10]:
        try:
            data = json.loads(script.string or '')
        except (ValueError, RecursionError):
            continue
        items = data if isinstance(data, list) else [data] + (data.get('@graph', []) if isinstance(data, dict) else [])
        for item in items[:30]:
            if isinstance(item, dict) and (found := _date(item.get('datePublished') or item.get('dateModified'))):
                return found
    tag = soup.find('time', attrs={'datetime': True})
    return _date(tag['datetime']) if tag else None


def _strip_boilerplate(soup) -> None:
    for tag in soup(['script', 'style', 'noscript', 'svg', 'iframe', 'form', 'nav', 'footer', 'header',
                     'aside', 'button', 'select', 'template']):
        tag.decompose()
    for tag in soup.find_all(attrs={'role': re.compile('navigation|banner|contentinfo|search', re.I)}):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        if getattr(tag, 'decomposed', False) or tag.parent is None:
            continue
        marker = ' '.join(tag.get('class') or []) + ' ' + (tag.get('id') or '')
        if marker.strip() and BOILERPLATE.search(marker) and not tag.find(['main', 'article']):
            tag.decompose()


def prepare_html(raw: bytes, url: str) -> Document:
    digest = hashlib.sha256(raw).hexdigest()
    soup = BeautifulSoup(raw, 'html.parser')
    title = normalize(soup.title.get_text(' ')) if soup.title else ''
    published = _published(soup)
    links, seen_links = [], set()
    heading_for_link = ''
    for el in soup.find_all(['a', 'h1', 'h2', 'h3']):
        if el.name != 'a':
            heading_for_link = normalize(el.get_text(' '))[:80]
            continue
        href = el.get('href')
        if not href or href.startswith(('mailto:', 'tel:', 'javascript:', '#')):
            continue
        try:
            target = clean_url(urljoin(url, href))
        except (ValueError, TypeError, PermissionError):
            continue
        if target in seen_links or target == url:
            continue
        seen_links.add(target)
        links.append({'url': target, 'anchor': redact(normalize(el.get_text(' ')))[:80], 'context': heading_for_link})
        if len(links) >= MAX_LINKS:
            break
    _strip_boilerplate(soup)
    root = soup.find('main') or soup.find('article') or soup.body or soup
    passages, seen_text, emitted = [], set(), set()
    heading = ''

    def emit(text, el_heading):
        text = redact(normalize(text))
        if len(text) < 20 or text.casefold() in seen_text:
            return
        seen_text.add(text.casefold())
        for chunk in _split(text):
            passages.append({'id': None, 'text': chunk, 'heading': el_heading, 'page': None})

    for el in root.find_all(['table'] + BLOCK_TAGS + ['div', 'section', 'span']):
        if len(passages) >= MAX_PASSAGES:
            break
        if any(id(p) in emitted for p in el.parents):
            continue
        if el.name in HEADINGS:
            heading = normalize(el.get_text(' '))[:120]
            emitted.add(id(el))
            continue
        if el.name == 'table':
            # Keep a table together so short rows retain their header context.
            rows = []
            for tr in el.find_all('tr')[:60]:
                cells = [normalize(c.get_text(' ')) for c in tr.find_all(['td', 'th'])]
                if any(cells):
                    rows.append(' | '.join(c for c in cells if c))
            if rows:
                emit(' ; '.join(rows), heading)
            emitted.add(id(el))
            continue
        if el.name in ('div', 'section', 'span', 'td'):
            # Text-bearing containers without nested block elements (common in page builders).
            if el.find(BLOCK_TAGS + ['div', 'section']) is not None:
                continue
        emit(el.get_text(' '), heading)
        emitted.add(id(el))
    if not passages:
        emit(root.get_text(' '), '')
    return Document(url, digest, 'html', redact(title)[:200], published, _number(passages), links)


def prepare_text(raw: bytes, url: str) -> Document:
    digest = hashlib.sha256(raw).hexdigest()
    text = raw.decode('utf-8', errors='replace')
    passages = []
    for block in re.split(r'\n\s*\n', text)[:MAX_PASSAGES]:
        block = redact(normalize(block))
        if len(block) >= 20:
            passages.extend({'id': None, 'text': c, 'heading': '', 'page': None} for c in _split(block))
    return Document(url, digest, 'text', '', None, _number(passages[:MAX_PASSAGES]), [])


def prepare_pages(pages, raw: bytes, url: str, kind: str = 'pdf') -> Document:
    """Page-referenced passages from the sandboxed document parser output."""
    digest = hashlib.sha256(raw).hexdigest()
    passages = []
    title = ''
    for label, body in pages:
        # PDF text breaks lines mid-sentence: rebuild paragraphs on blank lines
        # or sentence-ending lines.
        paragraph = []
        lines = body.splitlines()
        if not title:
            title = next((normalize(line) for line in lines if len(normalize(line)) > 8), '')[:200]
        for line in lines + ['']:
            stripped = line.strip()
            if stripped:
                paragraph.append(stripped)
            if not stripped or re.search(r'[.!?:]$', stripped) and sum(map(len, paragraph)) > 160:
                text = redact(normalize(' '.join(paragraph)))
                paragraph = []
                if len(text) >= 20:
                    passages.extend({'id': None, 'text': c, 'heading': '', 'page': label} for c in _split(text))
        if len(passages) >= MAX_PASSAGES:
            break
    return Document(url, digest, kind, redact(title), None, _number(passages[:MAX_PASSAGES]), [])


def parse_sitemap(raw: bytes) -> tuple[list[str], list[str]]:
    """Return (page URLs, nested sitemap URLs) from an XML sitemap."""
    soup = BeautifulSoup(raw[:2_000_000], 'html.parser')
    pages, nested = [], []
    for loc in soup.find_all('loc')[:2000]:
        try:
            value = clean_url(normalize(loc.get_text()))
        except (ValueError, TypeError, PermissionError):
            continue
        parent = loc.parent.name if loc.parent else ''
        (nested if parent == 'sitemap' else pages).append(value)
    return pages, nested[:5]


def _number(passages):
    for i, p in enumerate(passages, 1):
        p['id'] = f'P{i}'
    return passages


def relevance(passage: dict, gaps, company_tokens=()) -> float:
    text = passage['text']
    score = 0.0
    for family, pattern in _FAMILY_RE.items():
        hits = len(pattern.findall(text))
        if hits:
            score += min(hits, 3) * (3.0 if family in gaps else 0.5)
    if NUMBER.search(text):
        score += 1.0
    if YEAR.search(text):
        score += 0.5
    low = text.casefold()
    if company_tokens and any(t in low for t in company_tokens):
        score += 1.0
    if passage.get('heading') and any(_FAMILY_RE[g].search(passage['heading']) for g in gaps if g in _FAMILY_RE):
        score += 1.0
    return score


def ranked(document: Document, gaps, company_tokens=(), limit=40, max_chars=PAGE_TEXT):
    """Most relevant passages first, without dropping the rest from the store."""
    scored = sorted(document.passages, key=lambda p: (-relevance(p, gaps, company_tokens), int(p['id'][1:])))
    shown, total = [], 0
    for p in scored:
        if len(shown) >= limit or total + len(p['text']) > max_chars and shown:
            break
        shown.append(p)
        total += len(p['text'])
    return sorted(shown, key=lambda p: int(p['id'][1:]))


def search_passages(document: Document, keyword: str | None, offset: int = 0, limit: int = 40, max_chars=PAGE_TEXT):
    pool = document.passages
    if keyword:
        k = keyword.casefold()
        pool = [p for p in pool if k in p['text'].casefold() or k in (p.get('heading') or '').casefold()]
    window, total = [], 0
    for p in pool[offset:]:
        if len(window) >= limit or total + len(p['text']) > max_chars and window:
            break
        window.append(p)
        total += len(p['text'])
    return window, len(pool)


def host(url: str) -> str:
    return (urlsplit(url).hostname or '').removeprefix('www.')
