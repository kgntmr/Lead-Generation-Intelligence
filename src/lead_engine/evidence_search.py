"""Generate private company research leads for review, without fetching returned links."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
import httpx
from .company_identity import identity_observations
from .contact_benchmark import read_json, write_private
from .contact_pages import extract_domain_observations
from .discovery_scope import clean_url, RELEVANT
from .find_contacts import validate
from .public_locators import discover, SOURCES
from .role_index import encode, priority, terms_for
from .store import legal_name
from .titles import CONCEPTS


def directory(raw,company):
    """Match labelled, saved FSAI/DAFM-style premises tables. No address inheritance."""
    soup=BeautifulSoup(raw,'html.parser')
    for table in soup.select('table')[:10]:
        rows=table.select('tr')[:5001]
        if not rows:
            continue
        def cells(row):
            return [' '.join(cell.stripped_strings)[:200] for cell in row.select('td,th')]
        headings=[re.sub(r'[^a-z]','',v.casefold()) for v in cells(rows[0])]
        def column(*labels):
            return next((i for i,h in enumerate(headings) if h in labels),None)
        name=column('premisestradingname','tradingname','establishmentname')
        approval=column('approvalnumber','approvalno')
        county=column('county','premisescounty')
        if name is None or approval is None:
            continue
        for i,row in enumerate(rows[1:],2):
            values=cells(row)
            if len(values)!=len(headings) or legal_name(values[name])!=legal_name(company):
                continue
            yield dict(name=values[name],approval=values[approval],
                       county=values[county] if county is not None else None,row=i,review='pending')


def analyse(company,domain,pages,cro=None):
    import tldextract
    from cleanco import basename
    from trafilatura import extract

    domain=validate(company,domain,pages)
    suffix=tldextract.TLDExtract(suffix_list_urls=(),cache_dir=None,include_psl_private_domains=True)
    terms=terms_for([k for k in CONCEPTS if k.startswith(('finance.','exec.','ops.'))])
    company_stem=basename(company)
    output=dict(company=company,domain=domain,review='pending',version='locators-1',
                suffix_proposal=company_stem if company_stem!=company else None,pages=[])
    for page in pages:
        if 'html' not in page:
            raise ValueError('HTML snapshots required')
        html=page['html']
        raw=html.encode()
        entry=dict(url=page['url'],sha256=sha256(raw).hexdigest(),
                   score=priority(encode(html),terms),domains=[],identity=[],links=[])
        for _,value,locator in extract_domain_observations(raw,company):
            association=value if isinstance(value,dict) else dict(domain=value)
            mail=association['domain']
            if mail==domain:
                continue
            family=suffix(mail).top_domain_under_public_suffix
            entry['domains'].append(dict(association=association,locator=locator,
                    same_registrable_domain=bool(family and family==suffix(domain).top_domain_under_public_suffix)))
        for _,value,locator in identity_observations(raw,company,cro):
            entry['identity'].append(dict(observation=value,locator=locator))
        soup=BeautifulSoup(html,'html.parser')
        for loc in soup.select('url > loc, sitemap > loc')[:1500]:
            try:
                url=clean_url(loc.get_text(strip=True))
            except (ValueError,PermissionError):
                continue
            if (urlsplit(url).hostname.removeprefix('www.')==domain and RELEVANT.search(urlsplit(url).path)
                    and url not in entry['links']):
                entry['links'].append(url)
                if len(entry['links'])>=20:
                    break
        if re.search(r'/(news|press|media|article)/',urlsplit(page['url']).path,re.I):
            text=extract(html,include_comments=False,include_tables=False) or ''
            from html import escape
            entry['article_score']=priority(encode(escape(text)),terms)
        output['pages'].append(entry)
    output['pages'].sort(key=lambda row:(-row['score'],row['url']))
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('company')
    parser.add_argument('domain')
    parser.add_argument('output',type=Path)
    parser.add_argument('--pages',type=Path)
    parser.add_argument('--directory',type=Path,help='Saved public premises table, HTML')
    parser.add_argument('--cro',help='Irish company registration number for local legal notices')
    parser.add_argument('--registration',nargs=2,metavar=('AUTHORITY','NUMBER'),help='GLEIF registrar code and company number')
    parser.add_argument('--source',action='append',choices=SOURCES,default=[])
    args=parser.parse_args()
    if args.output.exists() or not (args.pages or args.source or args.directory):
        parser.error('Choose a new output file and at least one source or snapshot')
    if args.cro and not re.fullmatch(r'\d{1,10}',args.cro):
        parser.error('Invalid CRO number')
    report=analyse(args.company,args.domain,read_json(args.pages) if args.pages else [],args.cro)
    if args.directory:
        with args.directory.open('rb') as stream:
            raw=stream.read(5_000_001)
        if len(raw)>5_000_000:
            parser.error('Directory exceeds 5 MB')
        report['directory']=dict(sha256=sha256(raw).hexdigest(),matches=list(directory(raw,args.company))[:20])
    runs=[]
    if args.source:
        with httpx.Client(timeout=14,follow_redirects=False) as client:
            runs=discover(client,args.company,report['domain'],args.source,
                          tuple(args.registration) if args.registration else None)
    report['runs']=runs
    write_private(args.output,report)
    print(f"{len(report['pages'])} local pages, {sum(len(r['calls']) for r in runs)} source requests")
    if any(r['state'] not in {'ok','empty'} for r in runs):
        raise SystemExit('Incomplete search. Partial evidence saved.')


if __name__=='__main__':
    main()
