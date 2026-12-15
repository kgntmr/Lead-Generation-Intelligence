"""R04/A2+A4: website domain resolution without a search API.

Candidate domains come from approved list-page links and the legal name. A
domain is only proposed for a company when the site itself identifies that
company. R03 measured ~8% wrong-company matches for unverified domain guesses,
so a guess is never promoted on name similarity alone.

Basis, strongest first:
  * ``registration``: the site states this company's CRO number (or JSON-LD
    CRO identifier). Deterministic, conflict-free -> may be auto-accepted.
  * ``name_and_address``: the full legal name plus an address token (Eircode
    or registered town) appears. Proposed for reviewer acceptance only.
A different explicit CRO number on the site is a conflict and blocks the domain.
"""
from __future__ import annotations
import re,unicodedata
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from .mail_routing import valid_domain
from .company_identity import organization_objects, cro_id

SUFFIX=re.compile(r'\b(?:limited|ltd|teoranta|teo|dac|plc|uc|unlimited company|unlimited|company|co|group|holdings|ireland)\b')
CRO_TEXT=re.compile(r'(?:company\s+(?:registration\s+)?(?:no|number)|registered\s+(?:in\s+ireland\s*(?:no|number)?|no|number)|reg(?:istration)?\.?\s*(?:no|number)|cro(?:\s*(?:no|number))?)\.?\s*[:#]?\s*([0-9]{4,7})\b',re.I)
EIRCODE=re.compile(r'\b[ACDEFHKNPRTVWXY][0-9][0-9W]\s?[0-9ACDEFHKNPRTVWXY]{4}\b',re.I)

def name_tokens(name):
    base=unicodedata.normalize('NFKD',name).encode('ascii','ignore').decode().casefold()
    base=re.sub(r"[’'`]",'',base);base=re.sub(r'[^a-z0-9& ]+',' ',base).replace('&',' and ')
    return [t for t in SUFFIX.sub(' ',base).split() if t]

def candidate_domains(legal, links=(), limit=6):
    """List-page links first (as published), then at most a few name guesses."""
    out=[]
    for link in links:
        try:host=(urlsplit(link).hostname or '').removeprefix('www.')
        except ValueError:continue
        if (d:=valid_domain(host)) and d not in out:out.append(d)
    toks=name_tokens(legal)
    if toks:
        joined=''.join(toks)
        for d in (joined+'.ie',joined+'.com',('-'.join(toks))+'.ie') if len(toks)>1 else (joined+'.ie',joined+'.com'):
            if (v:=valid_domain(d)) and v not in out:out.append(v)
    return out[:limit]

def page_text(raw):
    soup=BeautifulSoup(raw,'html.parser')
    # Decompose descendants before their ancestors: BeautifulSoup clears the
    # attributes of every descendant when a parent is decomposed.
    for t in reversed(soup(['script','style','noscript'])):
        if t.name!='script' or t.get('type')!='application/ld+json':t.decompose()
    return ' '.join(soup.get_text(' ').split()),soup

def verify_site(pages, legal, cro_number=None, address_tokens=()):
    """pages: iterable of (url, raw_bytes) from ONE candidate domain.

    Returns {'status': verified|proposed|unverified|conflict, 'basis', 'evidence'}.
    """
    want=str(cro_number).lstrip('0') if cro_number else None
    toks=name_tokens(legal);phrase=' '.join(toks)
    addr={a.casefold().replace(' ','') for a in address_tokens if a and len(a.strip())>=3}
    seen_numbers=set();name_hit=addr_hit=None
    for url,raw in pages:
        text,soup=page_text(raw)
        for o,loc in organization_objects(soup):
            if (n:=cro_id(o)):seen_numbers.add((n.lstrip('0'),url+'#'+loc))
        for mt in CRO_TEXT.finditer(text):seen_numbers.add((mt.group(1).lstrip('0'),url))
        flat=' '.join(name_tokens(text))
        if phrase and re.search(r'(?:^| )'+re.escape(phrase)+r'(?: |$)',flat):name_hit=name_hit or url
        low=text.casefold().replace(' ','')
        if addr and any(a in low for a in addr):addr_hit=addr_hit or url
    numbers={n for n,_ in seen_numbers}
    if want and want in numbers:
        if numbers-{want}:return {'status':'conflict','basis':'multiple_registrations','evidence':sorted(u for _,u in seen_numbers)}
        return {'status':'verified','basis':'registration','evidence':sorted(u for n,u in seen_numbers if n==want)}
    if want and numbers:return {'status':'conflict','basis':'other_registration','evidence':sorted(u for _,u in seen_numbers)}
    if name_hit and addr_hit:return {'status':'proposed','basis':'name_and_address','evidence':sorted({name_hit,addr_hit})}
    return {'status':'unverified','basis':'name_only' if name_hit else 'no_identity_match','evidence':[name_hit] if name_hit else []}

def record_website(store, c, entity_id, domain, result, snapshot_id):
    """Write a website_domain claim. Only a registration match is accepted
    automatically; name+address stays pending for a reviewer; anything else is
    not written (unverified domains never reach the contact stage)."""
    d=valid_domain(domain)
    if not d or result['status'] not in {'verified','proposed'}:return None
    locator='site_identity:'+result['basis']+':'+';'.join(result['evidence'])[:900]
    ident=store.claim(c,entity_id,'website_domain',d,snapshot_id,locator)
    if result['status']=='verified':store.review(c,ident,'accepted')
    return ident
