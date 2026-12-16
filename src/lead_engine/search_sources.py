"""Fixed public and loopback search adapters. No key, paid fallback or arbitrary URL."""
from contextlib import ExitStack
from html import unescape
import json
import re
from urllib.parse import urlsplit

import httpx

from .find_contacts import _excerpts
from .discovery_scope import clean_url
from .free_site_search import KeylessSearch
from .mail_routing import valid_domain
from .public_locators import _read, _lookup, _links, CC
from .research_index import fingerprint
from .search_manager import Batch, LOCATORS

MWMBL = 'https://api.mwmbl.org/api/v2/search/'
SEARXNG = 'http://127.0.0.1:18088/search'
WAYBACK = 'https://web.archive.org/cdx/search/cdx'
YACY = 'http://127.0.0.1:18090/yacysearch.json'


class YouSearch(KeylessSearch):
    # The free profile URL redirects to this fixed path. Never follow redirects.
    endpoint = 'https://api.you.com/mcp/free'
    tool = 'you-search'

    def _rows(self, result):
        web = self._records(result)['web']
        if not isinstance(web,list):
            raise ValueError('Missing web results')
        rows = []
        for hit in web[:10]:
            parts = hit.get('snippets') or [hit.get('description')]
            rows.append(dict(url=hit.get('url'),title=hit.get('title'),excerpts=parts))
        return rows


def _text(value):
    if not isinstance(value,str):
        return ''
    return unescape(re.sub(r'<[^>]{1,250}>','',value[:20000])).strip()


def _results(records):
    if not isinstance(records,list):
        raise ValueError('Invalid search response')
    rows = []
    for r in records[:10]:
        if not isinstance(r,dict):
            continue
        description = r.get('content')
        rows.append(dict(url=r.get('url'),
                         title=_text(r.get('title')),excerpts=[_text(description)]))
    return _excerpts(rows)


def _wayback(client, domain):
    params = dict(url=domain+'/*',output='json',fl='original,timestamp',
                  filter='statuscode:200',collapse='urlkey',limit=200)
    table = json.loads(_read(client,[],WAYBACK,params))
    if not isinstance(table,list) or (table and table[0]!=['original','timestamp']):
        raise ValueError('Invalid archive schema')
    # Only the surviving HTTPS employer URL can be proposed for review.
    return list(_links((dict(url=url,timestamp=stamp) for url,stamp in table[1:201]),domain))


def _public(rows):
    for record in rows:
        try:
            url = urlsplit(record['url'])
            if (not valid_domain(url.hostname) or len(record['url'])>2048 or
                    re.search(r'[\s\\]',record['url'])):
                continue
        except (ValueError,TypeError,KeyError):
            continue
        if record.get('excerpt',' ').strip() or 'excerpt' not in record:
            yield record


class Sources(ExitStack):
    """One bounded run. Loopback calls always bypass proxy configuration."""
    def __init__(self, *, transport=None, index=None):
        super().__init__()
        self.index = index
        def client(local):
            return self.enter_context(httpx.Client(timeout=15,trust_env=not local,
                follow_redirects=False,transport=transport,headers={'Accept-Encoding':'identity'}))
        self.web = client(False)
        self.local = client(True)
        self.parallel = KeylessSearch(client=self.web)
        self.you = YouSearch(client=self.web)

    def __call__(self, provider, company, domain, job):
        query = job['search_queries'][0] if provider not in LOCATORS else None
        try:
            if provider in ('parallel','you'):
                engine = self.you if provider=='you' else self.parallel
                args = (dict(query=query,count=10) if provider=='you' else
                        {k:v for k,v in job.items() if k!='batch'})
                rows = engine._search(args,_excerpts)
                if engine.failure:
                    return Batch([],engine.failure)
            elif provider=='mwmbl':
                data = json.loads(_read(self.web,[],MWMBL,dict(q=query)))
                rows = _results(data['results'])
            elif provider=='searxng':
                data = json.loads(_read(self.local,[],SEARXNG,dict(q=query,format='json',
                                       categories='general',language='en-IE')))
                if data.get('unresponsive_engines') and not data['results']:
                    return Batch([],'upstream_unavailable')
                rows = _results(data['results'])
            elif provider=='wayback':
                rows = _wayback(self.web,domain)
            elif provider in ('commoncrawl','gdelt'):
                collection = None
                if provider=='commoncrawl' and self.index is not None:
                    # Only the public collection id is reused across companies.
                    key = fingerprint([CC,'collection-v1'])
                    prior = self.index.get(key)
                    if prior:
                        collection = prior['collection']
                    else:
                        collection = json.loads(_read(self.web,[],CC+'collinfo.json'))[0]['id']
                        if not re.fullmatch(r'CC-MAIN-\d{4}-\d{2}',collection):
                            raise ValueError('Unknown crawl index')
                        self.index.put(key,dict(collection=collection,search=None,rows=[]))
                rows = _lookup(self.web,provider,[],company,domain,None,collection=collection)
            elif provider=='yacy':
                data = json.loads(_read(self.local,[],YACY,dict(query=company,resource='local',
                                       maximumRecords=10,verify='false',contentdom='text')))
                rows = []
                for item in data['channels'][0]['items'][:10]:
                    try:
                        url = clean_url(item['link'])
                    except (ValueError,TypeError,KeyError,AttributeError,PermissionError):
                        continue
                    if urlsplit(url).hostname.removeprefix('www.')==domain:
                        rows.append(dict(url=url,observed=str(item.get('pubDate',''))[:40]))
            else:
                raise ValueError('Unknown provider')
            return Batch(list(_public(rows)))
        except httpx.HTTPStatusError as exc:
            value = exc.response.headers.get('retry-after','')
            pause = int(value) if re.fullmatch(r'\d{1,8}',value) else 0
            return Batch([],f'http_{exc.response.status_code}',pause)
        except httpx.HTTPError:
            return Batch([],'transport_error')
        except (KeyError,IndexError,ValueError,TypeError,RecursionError,AttributeError):
            return Batch([],'invalid_response')
