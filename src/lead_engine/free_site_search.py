"""Zero-cost, credentialless web locator for bounded engineering pilots.

The search provider is a locator only. Nothing returned by search is a
qualification, ownership, or collection approval. Do not retain response
bodies, snippets, or search-result records. Verify the live publisher
independently using the normal first-party crawler. No billing credentials,
paid fallback, automated retries, or scraping a search-engine UI.
"""
import json
import re
from urllib.parse import urlsplit

from .discovery_scope import clean_url
from .mail_routing import valid_domain
from .publisher_discovery import EXCLUDED
from .site_identity import name_tokens

ENDPOINT = 'https://api.firecrawl.dev/v2/search'
MAX_QUERIES = 5
MAX_RESULTS = 10
MAX_RESPONSE = 1_000_000
# Known profiles, directories and corporate-register intermediaries are not
# first-party candidates. Unknown intermediaries must still pass the live
# site's independent first-party ownership checks.
DIRECTORIES = EXCLUDED | {'google.com','google.ie','bing.com','wikipedia.org',
    'solocheck.ie','vision-net.ie','irishcompanyinfo.com','companycheck.co.uk',
    'goldenpages.ie','kompass.com','crunchbase.com','opencorporates.com',
    'cro.ie','yell.com','europages.com','businesses.ie','maps.google.com'}


def query_for(label):
    label = ' '.join(re.findall(r"[\w&.'-]+", label, flags=re.UNICODE))[:125]
    if not label:
        raise ValueError('Missing company name')
    return label + ' Ireland official company website'


def candidate_links(rows, label):
    """Return at most three distinct candidate sites, never result content."""
    out, hosts = [], set()
    for row in rows[:MAX_RESULTS]:
        if not isinstance(row, dict):
            continue
        try:
            url = clean_url(row.get('url'))
            host = valid_domain((urlsplit(url).hostname or '').removeprefix('www.'))
            if not host or any(host == d or host.endswith('.'+d) for d in DIRECTORIES):
                continue
            if host not in hosts and len(hosts) >= 3:
                continue
            if url not in out:
                hosts.add(host)
                out.append(url)
        except (ValueError, TypeError, AttributeError, PermissionError):
            continue
    return out


class KeylessSearch:
    def __init__(self, *, client=None):
        self.client = client
        self.attempts = self.completed = 0
        self.failure = None

    def links(self, label):
        if self.failure or self.attempts >= MAX_QUERIES:
            return []
        import httpx
        self.attempts += 1
        owned = self.client is None
        client = self.client or httpx.Client(timeout=20, follow_redirects=False, trust_env=False)
        try:
            # Intentionally omit Authorization; this cannot draw on a paid
            # account. Search only, no scrape, enrichment or premium sources.
            with client.stream('POST', ENDPOINT, json={
                'query': query_for(label), 'limit': MAX_RESULTS,
                'sources': [{'type': 'web'}], 'country': 'IE',
                'safe': True, 'timeout': 15000, 'highlights': False,
                'enrichment': False, 'domainTools': False,
            }, headers={'Accept': 'application/json'}) as response:
                if response.status_code != 200:
                    self.failure = 'http_' + str(response.status_code)
                    return []
                buf = bytearray()
                for part in response.iter_bytes():
                    buf.extend(part)
                    if len(buf) > MAX_RESPONSE:
                        raise ValueError('Search response limit')
                data = json.loads(buf)
            if data.get('success') is not True:
                raise ValueError('Search unsuccessful')
            rows = data.get('data', {}).get('web')
            if not isinstance(rows, list):
                raise ValueError('Search response contract')
            self.completed += 1
            return candidate_links(rows, label)
        except (ValueError, TypeError, AttributeError, httpx.HTTPError):
            self.failure = 'unavailable'
            return []
        finally:
            if owned:
                client.close()

    def summary(self):
        return {'provider': 'firecrawl_keyless', 'queries': self.attempts,
                'completed': self.completed, 'failure': self.failure,
                'paid_requests': 0}
