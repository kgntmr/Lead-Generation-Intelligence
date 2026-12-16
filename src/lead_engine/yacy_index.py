"""Publish only approved company labels, URLs and role keywords to private YaCy."""
import argparse
from html import escape
import json
import os
from pathlib import Path
import re

import httpx
from .contact_benchmark import read_json
from .discovery_scope import clean_url
from .find_contacts import validate
from .role_index import encode
from .titles import CONCEPTS

PUSH = 'http://127.0.0.1:18090/api/push_p.json'


def publish(company, domain, pages, secret, *, transport=None):
    domain = validate(company,domain,pages)
    if not secret or len(secret)<24:
        raise PermissionError('Provide the private YaCy administrator secret')
    if not pages or not re.fullmatch(r"[\w &.,'’()-]{2,160}",company):
        raise ValueError('Expected company and 1–8 approved HTML snapshots')
    labels = {key.replace('.',''):spec['label'] for key,spec in CONCEPTS.items()}
    labels['team'] = 'Leadership team'
    payload,files = {'commit':'true'}, {}
    urls = []
    for page in pages:
        url = clean_url(page['url'])
        if 'html' not in page or url in urls:
            raise ValueError('Provide distinct HTML pages')
        roles = ' '.join(labels[tag] for tag in sorted(set(encode(page['html']).split())))
        if not roles:
            continue
        i = len(urls)
        urls.append(url)
        payload.update({f'url-{i}':url,f'collection-{i}':'kli',f'contentType-{i}':'text/html'})
        title = escape(company)
        body = f'<html><title>{title}</title><body>{title} {escape(roles)}</body></html>'
        files[f'data-{i}'] = ('roles.html',body.encode(),'text/html')
    if not urls:
        return 0
    payload['count'] = str(len(urls))
    with httpx.Client(timeout=20,follow_redirects=False,trust_env=False,transport=transport,
                      auth=httpx.DigestAuth('admin',secret)) as client:
        with client.stream('POST',PUSH,data=payload,files=files) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body)>65536:
                    raise ValueError('Oversized index response')
            result = json.loads(body)
            if (result.get('countsuccess')!=len(urls) or result.get('countfail')!=0
                    or any(result.get(f'item-{i}',{}).get('url')!=url for i,url in enumerate(urls))):
                raise RuntimeError('Partial index import. Check YaCy before retrying.')
    return len(urls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('company')
    parser.add_argument('domain')
    parser.add_argument('pages',type=Path)
    parser.add_argument('--approved',action='store_true',required=True,
                        help='Confirm the company, URLs and role terms may be retained locally')
    args = parser.parse_args()
    count = publish(args.company,args.domain,read_json(args.pages),os.getenv('KLI_YACY_SECRET'))
    print(f'{count} company pages indexed')


if __name__=='__main__':
    main()
