"""Bounded company-only locator lookups. Returned links never trigger a fetch."""
import hashlib
import json
import re
from urllib.parse import urlsplit

import httpx
from .discovery_scope import clean_url, RELEVANT
from .store import legal_name
from .mail_routing import valid_domain
from .production_store import utcnow

CC = 'https://index.commoncrawl.org/'
GLEIF = 'https://api.gleif.org/api/v1/lei-records'
GDELT = 'https://api.gdeltproject.org/api/v2/doc/doc'
TED = 'https://api.ted.europa.eu/v3/notices/search'
SOURCES = ('commoncrawl','gleif','ted','gdelt')


def _read(client, calls, url, params=None, *, post=False):
    request = {'json':params} if post else {'params':params}
    call = dict(url=url,parameters=params,at=utcnow().isoformat())
    calls.append(call)
    with client.stream('POST' if post else 'GET',url,**request,follow_redirects=False,
                       headers={'Accept-Encoding':'identity'}) as response:
        call['status'] = response.status_code
        response.raise_for_status()
        if response.headers.get('content-encoding','identity') != 'identity':
            raise ValueError('Unexpected encoding')
        body = bytearray()
        for block in response.iter_raw():
            body.extend(block)
            if len(body)>2_000_000:
                raise ValueError('Oversized response')
        call['sha256'] = hashlib.sha256(body).hexdigest()
        return body


def _links(records,domain=None):
    seen=set()
    for r in records:
        try:
            url=clean_url(r['url'])
        except (ValueError,TypeError,KeyError,AttributeError,PermissionError):
            continue
        if urlsplit(url).path.lower() in ('/robots.txt','/ads.txt','/security.txt'):
            continue
        if domain and (urlsplit(url).hostname.removeprefix('www.')!=domain or not RELEVANT.search(urlsplit(url).path)):
            continue
        if url not in seen:
            seen.add(url)
            yield dict(url=url,observed=str(r.get('timestamp') or r.get('seendate') or '')[:24])
        if len(seen)>=20:
            break


def registrations(data,company,registration=None):
    """Match both the registrar and its ID when supplied. Preserve dated names separately."""
    for r in data['data'][:10]:
        a=r['attributes']
        e=a['entity']
        name=e['legalName']['name']
        if e.get('status')!='ACTIVE' or legal_name(name)!=legal_name(company):
            continue
        authority=(e.get('registeredAt') or {}).get('id')
        number=e.get('registeredAs')
        if registration and (authority,number)!=registration:
            continue
        names=[]
        for entry in (e.get('otherNames') or [])[:12]:
            value=entry.get('name')
            if isinstance(value,str) and 2<=len(value)<=200 and not re.search(r'[\r\n<>@]',value):
                names.append(dict(name=value,kind=entry.get('type','UNSPECIFIED')))
        yield dict(lei=r['id'],registered_name=name,authority=authority,registration=number,
                   registration_matched=bool(registration),other_names=names,
                   updated=(a.get('registration') or {}).get('lastUpdateDate'))


def _lookup(client,source,calls,company,domain,registration,*,collection=None):
    def get(url,params=None):
        return json.loads(_read(client,calls,url,params))
    if source=='commoncrawl':
        index=collection or get(CC+'collinfo.json')[0]['id']
        if not re.fullmatch(r'CC-MAIN-\d{4}-\d{2}',index):
            raise ValueError('Unknown crawl index')
        data=_read(client,calls,CC+index+'-index',dict(url=domain+'/*',output='json',
                   filter='status:200',collapse='urlkey',limit=200))
        return list(_links((json.loads(line) for line in data.splitlines()[:200] if line),domain))
    if source=='gleif':
        data=get(GLEIF,{'filter[entity.legalName]':company,'page[size]':10})
        return list(registrations(data,company,registration))
    if source=='gdelt':
        data=get(GDELT,dict(query=f'"{company}" (CFO OR CEO OR director OR appointed)',
                            mode='ArtList',format='json',maxrecords=20))
        return list(_links(data['articles'][:20]))
    if source=='ted':
        data=json.loads(_read(client,calls,TED,dict(query=f'winner-name ~ "{company}"',
            fields=['publication-number','winner-name','publication-date'],limit=10,page=1),post=True))
        if data.get('timedOut'):
            raise ValueError('Search timed out')
        notices=[]
        for row in data['notices'][:10]:
            number=row.get('publication-number')
            if not isinstance(number,str) or not re.fullmatch(r'\d{1,8}-\d{4}',number):
                continue
            names=row.get('winner-name') or []
            if isinstance(names,dict):
                names=list(names.values())
            if isinstance(names,str):
                names=[names]
            if any(legal_name(n)==legal_name(company) for n in names if isinstance(n,str)):
                notices.append(dict(url='https://ted.europa.eu/en/notice/-/detail/'+number,
                                    published=row.get('publication-date'),role='supplier'))
        return notices


def discover(client,company,domain,sources,registration=None):
    if (not valid_domain(domain) or not re.fullmatch(r"[\w &.,'’()-]{2,160}",company)
            or not legal_name(company) or not set(sources)<=set(SOURCES)):
        raise ValueError('Supply a plain company name, domain and known sources')
    runs=[]
    for source in dict.fromkeys(sources):
        calls=[]
        try:
            candidates=_lookup(client,source,calls,company,domain,registration)
            state='ok' if candidates else 'empty'
        except (ValueError,TypeError,IndexError,KeyError,AttributeError,httpx.HTTPError,RecursionError) as exc:
            candidates=[]
            state=type(exc).__name__
        runs.append(dict(source=source,calls=calls,state=state,candidates=candidates,review='pending'))
    return runs
