"""W12: isolated benchmark runner for the research agent.

    python -m lead_engine.agent_benchmark preflight
    python -m lead_engine.agent_benchmark run

Runs only in the isolated benchmark environment. Receipts are structured JSON
log lines (stdout) kept in that environment's private logs, never in GitHub.

The agent receives only each company's name, website and sector. Any other
cohort field (for example earlier baseline findings) is never passed to the
agent, never placed in a prompt and never logged. The cohort file's SHA-256
must match ``KLI_PILOT_COHORT_SHA`` before anything runs.
"""
from __future__ import annotations

import csv
import dataclasses
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx

from . import agent_discipline as discipline
from . import acquisition
from . import agent_evidence as evidence
from . import agent_records as records
from . import agent_research as research
from . import agent_web as web
from . import live_cro, studio_model
from .ingestion import csv_input

TARGETS = {'investigated': 20, 'employees': 16, 'revenue': 9, 'erp_system': 6,
           'provenance': 1.0}
DOCS = ('https://api-docs.deepseek.com/quick_start/pricing', 'https://api-docs.deepseek.com/guides/thinking_mode')
def _probe_pdf() -> bytes:
    """Minimal valid one-page PDF ("Employees in 2023: 81 staff.") for the document sandbox check."""
    stream = b'BT /F1 12 Tf 20 100 Td (Employees in 2023: 81 staff.) Tj ET'
    objects = [b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
               b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 144]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
               b'<</Length %d>>stream\n' % len(stream) + stream + b'\nendstream',
               b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>']
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n' % i + body + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    out += b''.join(b'%010d 00000 n \n' % o for o in offsets)
    out += b'trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, xref)
    return bytes(out)


PDF = _probe_pdf()
_print_lock = threading.Lock()


def emit(event: str, **data):
    line = json.dumps({'event': event, 'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), **data},
                      ensure_ascii=False, default=str)
    with _print_lock:
        print(line, flush=True)


def _schema(value, depth=0):
    """Shape only (keys and types), never values."""
    if isinstance(value, dict):
        return {k: _schema(v, depth + 1) for k, v in list(value.items())[:40]} if depth < 3 else 'object'
    if isinstance(value, list):
        return [_schema(value[0], depth + 1), f'len={len(value)}'] if value else []
    return type(value).__name__


def cohort():
    """Verified cohort -> list of {'case','company','website','sector'} (nothing else)."""
    raw = os.environ.get('KLI_PILOT_COHORT', '')
    expected = os.environ.get('KLI_PILOT_COHORT_SHA', '')
    digest = hashlib.sha256(raw.encode()).hexdigest()
    if not raw or not expected or not (digest == expected or digest.startswith(expected)):
        raise SystemExit(json.dumps({'event': 'cohort_rejected', 'reason': 'sha_mismatch_or_missing',
                                     'sha256_prefix': digest[:8]}))
    data = json.loads(raw)
    rows = data.get('cases') or data.get('companies') or data.get('cohort') if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise SystemExit(json.dumps({'event': 'cohort_rejected', 'reason': 'unrecognised_shape', 'schema': _schema(data)}))
    out = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise SystemExit(json.dumps({'event': 'cohort_rejected', 'reason': 'row_not_object'}))
        pick = lambda *keys: next((row[k] for k in keys if isinstance(row.get(k), str) and row[k].strip()), None)
        case = pick('case', 'case_id', 'candidate', 'id', 'company_id') or f'C{i:02d}'
        name = pick('company', 'name', 'company_name', 'legal_name', 'label')
        site = pick('website', 'url', 'domain', 'site', 'homepage')
        sector = pick('sector', 'industry', 'nace', 'segment') or ''
        if not name:
            raise SystemExit(json.dumps({'event': 'cohort_rejected', 'reason': 'missing_company_name',
                                         'schema': _schema(row)}))
        if site and not site.startswith('http'):
            site = 'https://' + site.strip('/') + '/'
        out.append({'case': case, 'company_id': case, 'company': name.strip(), 'website': site, 'sector': sector.strip()})
    _apply_sectors(out)
    return out, digest, _schema(rows[0]) if rows else {}


SECTOR_KEYS = ('sector', 'label', 'name', 'industry', 'segment', 'value')


def _sector_label(value):
    """A plain sector label from a mapping value; nothing else is passed on."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        return next((value[k].strip() for k in SECTOR_KEYS if isinstance(value.get(k), str) and value[k].strip()), None)
    return None


def _host(site):
    return (httpx.URL(site).host or '').removeprefix('www.') if site else ''


def sectors():
    """Parse KLI_PILOT_SECTORS -> {key: label}. Keys may be case ids, company names or website hosts."""
    raw = os.environ.get('KLI_PILOT_SECTORS', '')
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        raise SystemExit(json.dumps({'event': 'sectors_rejected', 'reason': 'not_json'}))
    if isinstance(data, dict) and isinstance(data.get('sectors') or data.get('cases') or data.get('mapping'), (dict, list)):
        data = data.get('sectors') or data.get('cases') or data.get('mapping')
    mapping = {}
    if isinstance(data, dict):
        for key, value in data.items():
            label = _sector_label(value)
            if label:
                mapping[str(key)] = label
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            label = _sector_label({k: v for k, v in item.items() if k in SECTOR_KEYS and k != 'name'}) \
                or _sector_label({'sector': item.get('sector')})
            for key in ('case', 'case_id', 'id', 'company_id', 'company', 'company_name', 'website', 'domain', 'url'):
                if label and isinstance(item.get(key), str) and item[key].strip():
                    mapping[item[key].strip()] = label
    if not mapping:
        raise SystemExit(json.dumps({'event': 'sectors_rejected', 'reason': 'unrecognised_shape', 'schema': _schema(data)}))
    return mapping


def _apply_sectors(rows):
    """Fill each row's sector from KLI_PILOT_SECTORS; every row must match when the mapping is set."""
    mapping = sectors()
    if mapping is None:
        return {'configured': False}
    folded = {k.casefold().strip(): v for k, v in mapping.items()}
    for key, value in list(folded.items()):
        h = _host(key if key.startswith('http') else 'https://' + key) if '.' in key and ' ' not in key else ''
        if h:
            folded.setdefault(h, value)
    unmatched = []
    for row in rows:
        keys = (row['case'], row['company'], _host(row['website']))
        label = next((folded[k.casefold()] for k in keys if k and k.casefold() in folded), None)
        if label is None:
            unmatched.append(row['case'])
        else:
            row['sector_source'] = 'KLI_PILOT_SECTORS'
            row['sector'] = label
    if unmatched:
        raise SystemExit(json.dumps({'event': 'sectors_rejected', 'reason': 'rows_without_sector',
                                     'cases': unmatched, 'mapping_entries': len(mapping)}))
    return {'configured': True, 'matched': len(rows)}


def provider():
    pid = os.environ.get('KW_RESEARCH_AGENT_PROVIDER', 'deepseek')
    p = studio_model.providers().get(pid)
    if p is None:
        raise SystemExit(json.dumps({'event': 'provider_missing', 'provider': pid}))
    return p


def _excerpt(text: str, words, width=160, limit=12):
    out = []
    for m in re.finditer('|'.join(map(re.escape, words)), text, re.I):
        out.append(re.sub(r'\s+', ' ', text[max(0, m.start() - width):m.end() + width]))
        if len(out) >= limit:
            break
    return out


def preflight():
    p = provider()
    emit('preflight_start', engine=research.ENGINE_VERSION, model=p.model, base_host=httpx.URL(p.base_url).host,
         declared_prices={'input': p.input_price, 'output': p.output_price, 'max_cost_per_call': p.max_cost,
                          'cached_input': (p.agent or {}).get('cached_input_price')}, agent_settings=p.agent,
         limits=research.Limits.from_env(p).__dict__, discipline=discipline.build().receipt())
    shapes = {}
    for name in ('KLI_PILOT_COHORT', 'KLI_PILOT_COHORT_SHA', 'KLI_PILOT_RUNNER', 'KLI_PILOT_SECTORS', 'KW_KLI_QUOTA_PATH',
                 'KW_STUDIO_WEB_APPROVAL', 'KLI_PILOT_COHORT_PATH'):
        value = os.environ.get(name)
        shapes[name] = None if value is None else {'length': len(value), 'sha256_prefix': hashlib.sha256(value.encode()).hexdigest()[:8],
                                                   'starts_with': (value[:1] if value[:1] in '[{"/' else 'other') if value else 'empty'}
    emit('environment_shapes', variables=shapes)
    with httpx.Client(timeout=20, follow_redirects=True, trust_env=False) as client:
        for url in DOCS:
            try:
                r = client.get(url)
                text = re.sub(r'<[^>]+>', ' ', r.text)
                pricing = text.find('PRICING')
                emit('provider_docs', url=url, status=r.status_code, sha256=hashlib.sha256(r.content).hexdigest(),
                     pricing_section=re.sub(r'\s+', ' ', text[pricing:pricing + 1400]) if pricing >= 0 else None,
                     excerpts=_excerpt(text, ['1M', 'per million', 'cache hit', 'cache miss', 'thinking', 'reasoning_effort',
                                              'deepseek-v4', 'discount', 'off-peak', 'UTC']))
            except httpx.HTTPError as exc:
                emit('provider_docs', url=url, failure=type(exc).__name__)
        headers = {'Authorization': f'Bearer {p.api_key}'}
        for path in ('/user/balance', '/models'):
            try:
                r = client.get(p.base_url + path, headers=headers)
                emit('provider_endpoint', path=path, status=r.status_code,
                     body=r.json() if r.headers.get('content-type', '').startswith('application/json') else None)
            except (httpx.HTTPError, ValueError) as exc:
                emit('provider_endpoint', path=path, failure=type(exc).__name__)
        for thinking in ('disabled', None):
            body = {'model': p.model, 'max_tokens': 32, 'stream': False,
                    'messages': [{'role': 'user', 'content': 'Reply with the JSON object {"ok":true}.'}],
                    'response_format': {'type': 'json_object'}}
            if thinking:
                body['thinking'] = {'type': thinking}
            try:
                r = client.post(p.base_url + '/chat/completions', headers=headers, json=body, timeout=60)
                data = r.json() if r.status_code == 200 else {}
                msg = ((data.get('choices') or [{}])[0].get('message') or {})
                emit('provider_probe', thinking=thinking, status=r.status_code,
                     error=None if r.status_code == 200 else r.text[:300],
                     reasoning_returned=bool(msg.get('reasoning_content')), content_chars=len(msg.get('content') or ''),
                     usage=data.get('usage'), model=data.get('model'))
            except (httpx.HTTPError, ValueError) as exc:
                emit('provider_probe', thinking=thinking, failure=type(exc).__name__)
    approval = web.configured()
    emit('approval', configured=approval is not None, independent=getattr(approval, 'independent', None),
         providers=getattr(approval, 'providers', None), quota_path=bool(os.environ.get('KW_KLI_QUOTA_PATH')))
    if approval and approval.providers:
        tool = web.SearchTool(approval)
        rows, attempts, outcome = tool.search('Enterprise Ireland annual report 2023', 'Enterprise Ireland',
                                              time.monotonic() + 60)
        tool.close()
        emit('search_probe', outcome=outcome, attempts=attempts, rows=len(rows))
    try:
        doc, failure = web.read_document(PDF, 'https://example.invalid/probe.pdf', 'pdf')
        emit('document_probe', ok=doc is not None, failure=failure, passages=len(doc.passages) if doc else 0)
    except Exception as exc:  # report, never crash the preflight
        emit('document_probe', ok=False, failure=type(exc).__name__)
    rows, digest, schema = cohort()
    emit('cohort', companies=len(rows), sha256_prefix=digest[:8], sha256=digest, schema=schema,
         passed_to_agent=['company', 'website', 'sector'],
         sectors={'from_mapping': sum(1 for r in rows if r.get('sector_source')),
                  'distinct': len({r['sector'] for r in rows}), 'missing': sum(1 for r in rows if not r['sector'])},
         cases=[r['case'] for r in rows])


ACCESS_HOSTS = ('https://core.cro.ie/', 'https://leap.epa.ie/')


def access_check():
    """Robots and homepage only, once per site: why a site can or cannot be read. No model or search calls."""
    approval = web.configured()
    if approval is None:
        raise SystemExit(json.dumps({'event': 'approval_missing'}))
    rows, digest, _ = cohort()
    targets = [(r['case'], r['website']) for r in rows] + [('PUBLIC', u) for u in ACCESS_HOSTS]
    emit('access_check_start', sites=len(targets), cohort_sha256_prefix=digest[:8])
    outcomes = {}
    for case, url in targets:
        if not url:
            emit('access_check', case=case, outcome='no_website')
            continue
        host = httpx.URL(url).host
        try:
            ips = acquisition.public_ips(host)
            addresses = {'ipv4': sum(':' not in ip for ip in ips), 'ipv6': sum(':' in ip for ip in ips)}
            # Before IPv4-first ordering the fetcher used the first address in plain text order.
            addresses['old_order_was_ipv6'] = ':' in sorted(ips)[0]
        except (OSError, PermissionError) as exc:
            addresses = {'failure': f'{type(exc).__name__}: {exc}'[:120]}
        fetcher = web.Fetcher(approval, deadline=time.monotonic() + 150, max_requests=12, company_host=web.family(host))
        began = time.monotonic()
        result = fetcher.get(url)
        doc, failure = (None, result.failure) if result.raw is None else web.prepare(result.raw, result.url)
        outcome = failure or 'opened'
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
        emit('access_check', case=case, url=url, final_url=result.url, outcome=outcome, status=result.status,
             robots=fetcher.reports, twin=fetcher.twins or None, addresses=addresses, requests=fetcher.requests,
             bytes=len(result.raw or b''), passages=len(doc.passages) if doc else 0, links=len(doc.links) if doc else 0,
             seconds=round(time.monotonic() - began, 1))
    emit('access_check_summary', outcomes=outcomes)


def source_check():
    """Which free sources can be used at all: fixed public hosts only. No cohort data, model or search calls."""
    approval = web.configured()
    if approval is None:
        raise SystemExit(json.dumps({'event': 'approval_missing'}))
    fetcher = lambda host='', n=12: web.Fetcher(approval, deadline=time.monotonic() + 240, max_requests=n, company_host=host)

    def attempt(source, check):
        try:
            emit('source_check', source=source, **check())
        except (OSError, ValueError, KeyError, StopIteration, httpx.HTTPError) as exc:
            emit('source_check', source=source, failure=f'{type(exc).__name__}: {exc}'[:300])

    def catalogue():
        with tempfile.TemporaryFile() as out:
            live_cro.download(live_cro.BASE + '/api/3/action/package_search?rows=50', out, 2_000_000)
            out.seek(0)
            packages = json.load(out)['result']['results']
        return {'packages': [{'name': p['name'], 'licence': p.get('license_id'), 'notes': (p.get('notes') or '')[:500],
                              'resources': [{k: r.get(k) for k in ('id', 'name', 'format', 'size', 'url', 'last_modified')}
                                            for r in p['resources']]} for p in packages]}

    def cro_file(dataset):
        pkg, resource, name = live_cro.DATASETS[dataset]
        allowed = live_cro.Approval(dataset, f'{live_cro.BASE}/dataset/{pkg}/resource/{resource}/download/{name}',
                                    approval.approval.approved_by, approval.approval.expires_at)
        with tempfile.NamedTemporaryFile() as out:
            receipt = live_cro.download(allowed.resource_url, out, live_cro.MAX_COMPRESSED, approval=allowed)
            out.flush()
            live_cro.validate_file(out.name, dataset)
            with csv_input(out.name) as reader:
                row = next(reader)
                shown = ('file_name', 'submission_num', 'submissions_accounts_to_date', 'company_status', 'nace_v2_code',
                         'company_reg_date', 'last_accounts_date')
                return {**receipt, 'columns': reader.fieldnames, 'sample': {k: row[k] for k in shown if k in row}}

    def tenders():
        f = fetcher()
        page = f.get(records.TENDER_PAGE)
        if page.raw is None:
            return {'failure': page.failure}
        text = page.raw.decode('utf-8', 'replace')
        links = list(dict.fromkeys(records.TENDER_FILE.findall(text)))
        licence = re.search(r'Creative Commons[^<]{0,60}|CC-BY[-\w.]*', text)
        if not links:
            return {'failure': 'no_file_link'}
        rules = f.rules('assets.gov.ie')
        if rules is None or not rules.can_fetch(links[0], web.USER_AGENT):
            return {'failure': 'robots', 'links': links, 'robots': f.reports}
        with tempfile.TemporaryFile() as out:
            receipt = records.stream(links[0], 'assets.gov.ie', out, 300_000_000, first=200_000)
            out.seek(0)
            head = out.read().decode('utf-8-sig', 'replace')
        reader = csv.reader(io.StringIO(head))
        return {**receipt, 'links': links, 'licence': licence and licence.group(), 'columns': next(reader), 'row': next(reader)}

    def ted():
        data, failure = records.ted_search('PFH Technology Group')
        return {'failure': failure} if failure else {'total': data.get('totalNoticeCount'),
                                                     'sample': json.dumps(data.get('notices', [])[:1])[:1500]}

    def reseller(site):
        host = httpx.URL(site).host
        f = fetcher(web.family(host))
        home = f.get(site)
        if home.raw is None:
            return {'failure': home.failure, 'robots': f.reports}
        doc, _ = web.prepare(home.raw, home.url)
        listed, missing = f.sitemap(httpx.URL(home.url).host)
        found = records.customer_pages(listed + [link['url'] for link in (doc.links if doc else [])])
        first = f.get(found[0]) if found else None
        page = web.prepare(first.raw, first.url)[0] if first is not None and first.raw is not None else None
        return {'sitemap_pages': len(listed), 'sitemap_failure': missing, 'customer_pages': len(found),
                'examples': [httpx.URL(u).path for u in found[:12]], 'first_page': page and page.title,
                'first_failure': first and first.failure}

    attempt('cro_catalogue', catalogue)
    for dataset in live_cro.DATASETS:
        attempt('cro_' + dataset, lambda: cro_file(dataset))
    attempt('etenders', tenders)
    attempt('ted', ted)
    for name, site in records.RESELLERS.items():
        attempt('reseller ' + name, lambda: reseller(site))
    emit('source_check_done')


def build_records():
    """Fill the local store of free public sources (KW_RESEARCH_RECORDS_PATH). No cohort data, model or search calls."""
    approval = web.configured()
    if approval is None:
        raise SystemExit(json.dumps({'event': 'approval_missing'}))
    fetcher_for = lambda site: web.Fetcher(approval, deadline=time.monotonic() + 420, max_requests=45,
                                           company_host=web.family(httpx.URL(site).host))

    def register(db):
        pkg, resource, name = live_cro.DATASETS['companies']
        allowed = live_cro.Approval('companies', f'{live_cro.BASE}/dataset/{pkg}/resource/{resource}/download/{name}',
                                    approval.approval.approved_by, approval.approval.expires_at)
        with tempfile.TemporaryFile() as meta, tempfile.NamedTemporaryFile() as out:
            live_cro.download(f'{live_cro.BASE}/api/3/action/package_show?id={pkg}', meta, 2_000_000, approval=allowed)
            meta.seek(0)
            live_cro.check_catalogue(meta.read(), allowed)
            receipt = live_cro.download(allowed.resource_url, out, live_cro.MAX_COMPRESSED, approval=allowed)
            out.flush()
            live_cro.validate_file(out.name, 'companies')
            return {**receipt, 'licence': allowed.licence, 'active_companies': records.load_register(db, out.name)}

    def tenders(db):
        f = fetcher_for('https://data.gov.ie/')
        page = f.get(records.TENDER_PAGE)
        if page.raw is None:
            raise PermissionError(page.failure)
        links = records.TENDER_FILE.findall(page.raw.decode('utf-8', 'replace'))
        rules = f.rules('assets.gov.ie')
        if not links or rules is None or not rules.can_fetch(links[0], web.USER_AGENT):
            raise PermissionError('tender file not offered or refused by robots')
        with tempfile.TemporaryFile() as out:
            receipt = records.stream(links[0], 'assets.gov.ie', out, 120_000_000)
            out.seek(0)
            raw = out.read()
        return {**receipt, 'url': links[0], 'sha256': hashlib.sha256(raw).hexdigest(), 'licence': 'CC-BY-4.0',
                'awards': records.load_awards(db, raw)}

    receipts = records.build(os.environ['KW_RESEARCH_RECORDS_PATH'], {
        'register': register, 'tenders': tenders, 'cases': lambda db: records.index_cases(db, fetcher_for)})
    for name, receipt in receipts.items():
        emit('records_built', source=name, receipt=receipt)


def coverage():
    """How many cohort companies each free source knows. No model or search calls; results stay in the private log."""
    approval, store = web.configured(), records.from_env()
    if approval is None or store is None:
        raise SystemExit(json.dumps({'event': 'approval_or_records_missing'}))
    rows, _, _ = cohort()
    totals = dict.fromkeys(('register', 'case_pages', 'careers_page', 'awards', 'notices'), 0)
    for r in rows:
        variants = evidence.name_variants(r['company'], r.get('aliases') or ())
        names = [r['company'], *(r.get('aliases') or ())]
        awards = store.awards(names)
        careers, failure = [], 'no_website'
        if r['website']:
            f = web.Fetcher(approval, deadline=time.monotonic() + 90, max_requests=8, company_host=web.family(httpx.URL(r['website']).host))
            page = f.get(r['website'])
            doc, failure = (None, page.failure) if page.raw is None else web.prepare(page.raw, page.url)
            careers = [l['url'] for l in (doc.links if doc else []) if web.JOB_PAGE.search(l['url'] + ' ' + l['anchor'])
                       and web.classify(l['url'], web.family(httpx.URL(page.url).host), approval)[1] is None]
        found = {'register': store.company(names), 'case_pages': [p['url'] for p in store.cases(variants)],
                 'careers_page': careers[:3], 'awards': awards, 'notices': [] if awards else store.notices(names)}
        for k, v in found.items():
            totals[k] += bool(v)
        emit('coverage', case=r['case'], homepage=failure or 'opened', **found)
    emit('coverage_summary', companies=len(rows), **totals)


def selected(rows):
    """Rows named in ``KW_RESEARCH_CASES`` (comma-separated case ids), in cohort order; all rows when unset.

    Applied after the full cohort hash was verified. An unknown case id stops the run.
    """
    wanted = {c.strip() for c in os.environ.get('KW_RESEARCH_CASES', '').split(',') if c.strip()}
    if not wanted:
        return rows
    unknown = sorted(wanted - {r['case'] for r in rows})
    if unknown:
        raise SystemExit(json.dumps({'event': 'cases_rejected', 'unknown': unknown}))
    return [r for r in rows if r['case'] in wanted]


def company_share(remaining: float, left: int, cap: float, headroom: float) -> float:
    """Spendable even share of what is left, plus one worst-case call reservation of headroom.

    Every model call reserves its worst case before it runs, so a company guard of exactly its fair
    share could never spend the last `headroom` of it. The run guard still bounds total spend.
    """
    return max(0.0, min(cap, remaining, remaining / max(left, 1) + headroom))


def run():
    p = provider()
    approval = web.configured()
    if approval is None:
        raise SystemExit(json.dumps({'event': 'approval_missing'}))
    verified = os.environ.get('KW_RESEARCH_PRICING_VERIFIED', '')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}:[a-z0-9_.:/ -]{3,120}', verified):
        raise SystemExit(json.dumps({'event': 'pricing_not_verified'}))
    budget = float(os.environ['KW_RESEARCH_RUN_BUDGET_USD'])
    rows, digest, _ = cohort()
    cohort_size, rows = len(rows), selected(rows)
    limits = research.Limits.from_env(p)
    spend = research.SpendGuard(budget, path=os.environ.get('KW_RESEARCH_SPEND_LEDGER'))
    journal = research.MethodJournal(os.environ.get('KW_RESEARCH_JOURNAL_PATH'))
    agent = research.Agent(p, approval, spend, limits=limits, journal=journal, records=records.from_env(),
                           log=lambda event, data: emit(event, **data))
    # Each company gets an even share of what is left when it starts (see company_share), so budget
    # an early finish does not use flows to later companies. KW_RESEARCH_COMPANY_BUDGET_USD caps it.
    per_company = min(budget, float(os.environ.get('KW_RESEARCH_COMPANY_BUDGET_USD', budget / len(rows) * 3)))
    queue = {'left': len(rows)}
    queue_lock = threading.Lock()
    workers = max(1, min(6, int(os.environ.get('KW_RESEARCH_CONCURRENCY', '4'))))
    emit('run_start', engine=research.ENGINE_VERSION, model=p.model, companies=len(rows), cohort_size=cohort_size,
         cases=[r['case'] for r in rows], cohort_sha256_prefix=digest[:8], budget_usd=budget, per_company_cap_usd=round(per_company, 4), limits=limits.__dict__, concurrency=workers,
         pricing_verified=verified, prices={'input': p.input_price, 'output': p.output_price,
                                            'cached_input': (p.agent or {}).get('cached_input_price'),
                                            'max_cost_per_call': p.max_cost},
         discipline=agent.discipline.receipt(), journal_start=journal.lessons(3))
    results = {}
    checkpoint_dir = os.environ.get('KW_RESEARCH_CHECKPOINT_DIR')

    def checkpoint(inv):
        if checkpoint_dir:
            path = os.path.join(checkpoint_dir, inv.investigation_id + '.json')
            with open(path + '.tmp', 'w', encoding='utf-8') as fh:
                json.dump(inv.to_json(), fh)
            os.replace(path + '.tmp', path)

    agent.checkpoint = checkpoint

    def one(row):
        emit('company_start', case=row['case'])
        company = {k: row[k] for k in ('company_id', 'company', 'website', 'sector')}
        with queue_lock:
            share = company_share(spend.remaining(), queue['left'], per_company, p.max_cost or 0.0)
            queue['left'] -= 1
        emit('company_budget', case=row['case'], share_usd=round(share, 6))
        try:
            child = research.SpendGuard(share, parent=spend)
        except ValueError:
            child = None
        inv = agent.investigate(company, existing={}, spend=child)
        m = _report('company_result', row['case'], inv)
        results[row['case']] = m
        return m

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, rows))
    summary = summarise(results)
    summary.update(duration_s=round(time.monotonic() - started, 1), spent_usd=round(spend.spent, 6),
                   model_calls=spend.calls, journal_end=journal.lessons(12))
    emit('run_summary', **summary)


def _report(event: str, case: str, inv) -> dict:
    m = research.metrics(inv)
    claims = [{'claim': c['cid'], 'field': c['field'], 'summary': research.evidence.describe(c),
               'classification': c['classification'], 'estimate': c['estimate'], 'conflicts': c['conflicts'],
               'corrections': c['corrections'], 'corroborations': len(c['corroborations']),
               'provenance': {k: c['provenance'][k] for k in ('url', 'source_type', 'origin', 'passage', 'page',
                                                              'quote', 'document_sha256', 'published')}}
              for c in inv.ledger['claims']]
    emit(event, case=case, metrics=m, claims=claims,
         journal=[{k: e[k] for k in ('turn', 'action', 'rationale', 'args', 'outcome')} for e in inv.journal],
         searches=[{k: r[k] for k in ('qid', 'query', 'purpose', 'outcome', 'attempts', 'evidence')}
                   for r in inv.searches], strategy=inv.strategy)
    return m


def smoke():
    """Pre-launch check that the live loop receives observations and continues (brief, Step 4).

    One company that is NOT part of the cohort, given in ``KW_RESEARCH_SMOKE_COMPANY``
    ({"company","website","sector"}), with tight limits from ``KW_RESEARCH_SMOKE_LIMITS``
    and its own small budget (``KW_RESEARCH_SMOKE_BUDGET_USD``, default 0.10, never above the
    run budget). The cohort is not read.
    """
    p = provider()
    approval = web.configured()
    if approval is None:
        raise SystemExit(json.dumps({'event': 'approval_missing'}))
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}:[a-z0-9_.:/ -]{3,120}', os.environ.get('KW_RESEARCH_PRICING_VERIFIED', '')):
        raise SystemExit(json.dumps({'event': 'pricing_not_verified'}))
    try:
        target = json.loads(os.environ.get('KW_RESEARCH_SMOKE_COMPANY', ''))
        company = {'company_id': 'SMOKE', 'company': target['company'].strip(), 'website': target.get('website'),
                   'sector': target.get('sector') or ''}
    except (ValueError, KeyError, AttributeError, TypeError):
        raise SystemExit(json.dumps({'event': 'smoke_company_missing'}))
    budget = min(float(os.environ.get('KW_RESEARCH_SMOKE_BUDGET_USD', '0.10')),
                 float(os.environ['KW_RESEARCH_RUN_BUDGET_USD']))
    limits = _tighten(research.Limits.from_env(p), json.loads(os.environ.get('KW_RESEARCH_SMOKE_LIMITS') or '{}'))
    spend = research.SpendGuard(budget, path=os.environ.get('KW_RESEARCH_SPEND_LEDGER'))
    agent = research.Agent(p, approval, spend, limits=limits, journal=research.MethodJournal(None), records=records.from_env(),
                           log=lambda event, data: emit(event, **data))
    emit('smoke_start', engine=research.ENGINE_VERSION, model=p.model, budget_usd=budget, limits=limits.__dict__,
         discipline=agent.discipline.receipt())
    started = time.monotonic()
    inv = agent.investigate(company, existing={})
    m = _report('smoke_result', 'SMOKE', inv)
    emit('smoke_summary', duration_s=round(time.monotonic() - started, 1), spent_usd=round(spend.spent, 6),
         model_calls=spend.calls, turns=inv.turn, termination=inv.termination,
         actions_after_first_turn=sum(1 for e in inv.journal if e.get('turn', 0) > 1),
         loop_continued=inv.turn > 1, metrics=m)


def _tighten(limits, overrides: dict):
    """Apply smoke overrides that only lower a limit; anything else is ignored."""
    lower = {key: value for key, value in (overrides if isinstance(overrides, dict) else {}).items()
             if key in limits.__dataclass_fields__ and isinstance(value, int) and not isinstance(value, bool)
             and 0 < value <= getattr(limits, key)}
    return dataclasses.replace(limits, **lower)


def summarise(results: dict) -> dict:
    ms = list(results.values())
    has = lambda f: sum(1 for m in ms if m['claims_by_field'].get(f))
    terminations = {}
    for m in ms:
        reason = (m['termination'] or {}).get('reason')
        terminations[reason] = terminations.get(reason, 0) + 1
    total_claims = sum(m['claims_total'] for m in ms)
    measured = {
        'investigated': sum(1 for m in ms if m['model_calls'] > 0 and (m['termination'] or {}).get('reason') not in
                            ('provider_failure', 'budget_exhausted', 'error')),
        'employees': has('employees'), 'revenue': has('revenue'), 'erp_system': has('erp_system'),
        'provenance': 1.0 if all(m['provenance_complete'] for m in ms) else 0.0,
    }
    met = {k: measured[k] >= v for k, v in TARGETS.items()}  # unsupported claims are judged by manual review
    agg = lambda key: sum(m[key] for m in ms)
    merge = lambda key: {k: sum(m[key].get(k, 0) for m in ms) for k in {k for m in ms for k in m[key]}}
    return {'companies': len(ms), 'targets': TARGETS, 'measured': measured, 'targets_met': met,
            'terminations': terminations, 'model_calls': agg('model_calls'), 'repair_calls': agg('repair_calls'),
            'malformed': agg('malformed'), 'searches': agg('searches'), 'pages_opened': agg('pages_opened'),
            'pages_attempted': agg('pages_attempted'), 'documents_read': agg('documents_read'),
            'claims_total': total_claims, 'validator_accepted': agg('validator_accepted'), 'claims_independent': agg('claims_independent'),
            'claims_estimates': agg('claims_estimates'), 'claims_with_conflicts': agg('claims_with_conflicts'),
            'corroborations': agg('corroborations'), 'corrections': agg('corrections'),
            'claims_by_field': merge('claims_by_field'), 'search_outcomes': merge('search_outcomes'),
            'provider_outcomes': merge('provider_outcomes'), 'fetch_failures': merge('fetch_failures'),
            'rejections': merge('rejections'), 'sources_opened_by_type': merge('sources_opened_by_type'),
            'sources_opened_by_origin': merge('sources_opened_by_origin'),
            'tokens': {k: sum(m['usage'][k] for m in ms) for k in ('prompt_tokens', 'completion_tokens', 'cache_hit',
                                                                   'cache_miss')},
            'cost_usd': round(sum(m['usage']['cost'] for m in ms), 6),
            'elapsed_s_by_company': sorted(m['elapsed_s'] for m in ms),
            'companies_with_any_claim': sum(1 for m in ms if m['claims_total'])}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    command = argv[0] if argv else 'preflight'
    if command == 'preflight':
        preflight()
    elif command == 'run':
        run()
    elif command == 'smoke':
        smoke()
    elif command == 'access-check':
        access_check()
    elif command == 'source-check':
        source_check()
    elif command == 'build-records':
        build_records()
    elif command == 'coverage':
        coverage()
    else:
        raise SystemExit('usage: python -m lead_engine.agent_benchmark preflight|access-check|source-check|build-records|coverage|smoke|run')


if __name__ == '__main__':
    main()
