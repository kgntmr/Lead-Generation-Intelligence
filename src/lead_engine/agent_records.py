"""Free public sources looked up directly, before the research model starts.

Fixed hosts only, no accounts, no payment, no personal data. A source that
refuses us is dropped, never worked around.
"""
from __future__ import annotations

import json
import re
import time

import httpx

from . import acquisition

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
CUSTOMER_PAGE = re.compile(r'/(?:[\w-]*(?:case-?stud(?:y|ies)|success-?stor(?:y|ies)|customer-?stor(?:y|ies)|client-?stor(?:y|ies)'
                           r'|testimonials?)[\w-]*|cases|customers|clients|our-customers|our-clients)/[\w%.-]+', re.I)


def customer_pages(urls):
    """Pages under a reseller's customer section (never the section's own index page)."""
    return [u for u in dict.fromkeys(urls) if CUSTOMER_PAGE.search(httpx.URL(u).path)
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
