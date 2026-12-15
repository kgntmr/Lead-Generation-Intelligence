"""R04/A2+A4: website domain resolution without a search API.

Candidate domains come from approved list-page links and the legal name. A
domain is only proposed for a company when the site itself identifies that
company. R03 measured ~8% wrong-company matches for unverified domain guesses,
so a guess is never promoted on name similarity alone.

Basis, strongest first:
  * ``registration``: the site states this company's CRO number (or JSON-LD
    CRO identifier). Deterministic, conflict-free -> may be auto-accepted.
  * ``corroborated_address``: exact company branding and the registered Eircode
    in a company address context, independently matched against the CRO register.
  * ``corroborated_directories``: exact company branding, compatible activity
    and two independently approved publishers linking the same legal entity.
  * ``name_and_address``: weaker address evidence remains review-only.
A different explicit CRO number on the site is a conflict and blocks the domain.
"""
from __future__ import annotations
import hashlib,re,unicodedata
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from .mail_routing import valid_domain
from .store import legal_name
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

def eircode_digest(value):
    """Match only a complete Irish postal code; retain no raw street address."""
    if not isinstance(value,str):return None
    clean=re.sub(r'\s+','',value).upper()
    if not EIRCODE.fullmatch(clean):return None
    return hashlib.sha256(clean.encode('ascii')).hexdigest()

ACTIVITY={
    'manufacturing':r'\bmanufactur\w*|\bproduction\b|\bfabricat\w*|\bprocessing\b',
    'wholesale':r'\bwholesal\w*|\bdistribut\w*|\btrade supplier\b',
    'distribution':r'\bwholesal\w*|\bdistribut\w*|\blogistics\b',
}

def branded_name(soup,legal):
    want=legal_name(legal)
    if not want:return False
    values=[t.get_text(' ',strip=True) for t in soup.select('title,h1')[:20]]
    values.extend(t.get('content','') for t in soup.select('meta[property="og:site_name"]')[:5])
    for o,_ in organization_objects(soup):
        values.extend(o[k] for k in ('name','legalName') if isinstance(o.get(k),str))
    return any(legal_name(part)==want for v in values for part in re.split(r'\s+[|–—-]\s+|\s*\|\s*',v))

def company_address_blocks(soup,legal):
    values=[t.get_text(' ',strip=True) for t in soup.select('address,footer,[itemprop="address"]')[:30]]
    # Many genuine company contact pages use ordinary headings or labels
    # instead of semantic address markup. Read the bounded adjacent block,
    # never every Eircode on the page (e.g. delivery areas or customer lists).
    address_label=re.compile(r'^(?:our address|address|registered (?:office|address)|business address|'
                             r'contact details(?: of (?:the )?controller)?|head office)\s*:?\s*$',re.I)
    for heading in soup.select('h1,h2,h3,h4,h5,h6,strong,b,label,p')[:300]:
        if not address_label.fullmatch(heading.get_text(' ',strip=True)):
            continue
        for sibling in heading.find_next_siblings(limit=2):
            if sibling.name in {'h1','h2','h3','h4','h5','h6'}:break
            block=sibling.get_text(' ',strip=True)
            if 0<len(block)<=600:values.append(block)
        if heading.parent is not None and heading.parent.name not in {'html','body','main'}:
            block=heading.parent.get_text(' ',strip=True)
            if 0<len(block)<=600:values.append(block)
    for o,_ in organization_objects(soup):
        if not any(isinstance(o.get(k),str) and legal_name(o[k])==legal_name(legal) for k in ('name','legalName')):continue
        address=o.get('address')
        if isinstance(address,dict) and isinstance(address.get('postalCode'),str):values.append(address['postalCode'])
    return values


def registered_address_match(soup,url,legal,digest):
    return bool(digest and any(eircode_digest(m.group())==digest
        for v in company_address_blocks(soup,legal) for m in EIRCODE.finditer(v.upper())))


def street_tokens(value):
    """Normalize punctuation only; do not fuzzily collapse distinct premises."""
    return re.findall(r'[a-z0-9]+',unicodedata.normalize('NFKD',value)
                      .encode('ascii','ignore').decode().casefold())


def street_signature(lines):
    """Digest two substantive registered-office lines; never store the raw address.
    Short or generic locality-only values are intentionally insufficient.
    """
    lines=[x.strip() for x in lines if isinstance(x,str) and x.strip()]
    if len(lines)<2:return None
    words=street_tokens(' '.join(lines[:2]))
    if not 4<=len(words)<=20 or len(' '.join(words))<18:return None
    if not any(w in {'unit','road','street','park','estate','house','building','lane',
                     'avenue','court','way','business','industrial','suite','drive'}
               or w.isdigit() for w in words):return None
    return hashlib.sha256(' '.join(words).encode('ascii')).hexdigest(),len(words)


def registered_street_match(soup,legal,signature):
    if not isinstance(signature,dict):return False
    digest=signature.get('digest'); n=signature.get('tokens')
    if not isinstance(digest,str) or not re.fullmatch(r'[0-9a-f]{64}',digest) or type(n)is not int or not 4<=n<=20:return False
    for block in company_address_blocks(soup,legal):
        words=street_tokens(block)[:300]
        if any(hashlib.sha256(' '.join(words[i:i+n]).encode('ascii')).hexdigest()==digest
               for i in range(len(words)-n+1)):
            return True
    return False


def explicit_site_operator(text,legal,url):
    """Match explicit first-party operator wording tied to this publisher."""
    phrase=' '.join(name_tokens(legal))
    host=(urlsplit(url).hostname or '').removeprefix('www.')
    if not phrase or not host:return False
    flat=' '.join(name_tokens(text))
    escaped=re.escape(phrase)
    host_words=re.escape(' '.join(street_tokens(host)))
    return bool(re.search(r'\b(?:this|the|our) (?:web ?site|site|online store) (?:is )?'
        r'(?:owned|operated|provided|managed) by '+escaped+r'\b'
        r'|\b'+escaped+r'(?: us we or our)? (?:owns|operates|provides|manages) '
        r'(?:(?:the )?https? (?:www )?'+host_words+r'|(?:this|the|our)) (?:web ?site|site|online store)\b',flat))


def verify_site(pages, legal, cro_number=None, address_tokens=(), *,
                registered_eircode=None, registered_street=None, sector=None, directory_evidence=()):
    """pages: iterable of (url, raw_bytes) from ONE candidate domain.

    Returns {'status': verified|proposed|unverified|conflict, 'basis', 'evidence'}.
    """
    want=str(cro_number).lstrip('0') if cro_number else None
    toks=name_tokens(legal);phrase=' '.join(toks)
    addr={a.casefold().replace(' ','') for a in address_tokens if a and len(a.strip())>=3}
    seen_numbers=set();name_hit=addr_hit=brand_hit=postal_hit=street_hit=activity_hit=None
    hosts=set()
    for url,raw in pages:
        text,soup=page_text(raw)
        host=valid_domain((urlsplit(url).hostname or '').removeprefix('www.'))
        if host:hosts.add(host)
        if branded_name(soup,legal) or explicit_site_operator(text,legal,url):brand_hit=brand_hit or url
        if registered_address_match(soup,url,legal,registered_eircode):postal_hit=postal_hit or url
        if registered_street_match(soup,legal,registered_street):street_hit=street_hit or url
        if sector in ACTIVITY and re.search(ACTIVITY[sector],text,re.I):activity_hit=activity_hit or url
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
    # Corroboration is never a substitute for conflicting explicit identifiers.
    # Require same-host pages and a first-party brand; a name in an article,
    # URL guess, or city match alone is insufficient.
    if want and len(hosts)==1 and brand_hit and name_hit:
        if postal_hit:
            return {'status':'verified','basis':'corroborated_address','evidence':sorted({brand_hit,name_hit,postal_hit})}
        if street_hit:
            return {'status':'verified','basis':'corroborated_unique_street','evidence':sorted({brand_hit,name_hit,street_hit})}
        host=next(iter(hosts))
        independent={d['publisher']:d['source_url'] for d in directory_evidence
                     if d.get('domain')==host and d.get('publisher') and d['publisher']!=host
                     and d.get('source_url')}
        if activity_hit and len(independent)>=2:
            return {'status':'verified','basis':'corroborated_directories','evidence':sorted({brand_hit,name_hit,activity_hit,*independent.values()})}
    if name_hit and addr_hit:return {'status':'proposed','basis':'name_and_address','evidence':sorted({name_hit,addr_hit})}
    return {'status':'unverified','basis':'name_only' if name_hit else 'no_identity_match','evidence':[name_hit] if name_hit else []}

def record_website(store, c, entity_id, domain, result, snapshot_id):
    """Write a website_domain claim. Registration or strong independent corroboration
    may be accepted; weaker name+address stays pending; anything else is
    not written (unverified domains never reach the contact stage)."""
    d=valid_domain(domain)
    if not d or result['status'] not in {'verified','proposed'}:return None
    locator='site_identity:'+result['basis']+':'+';'.join(result['evidence'])[:900]
    ident=store.claim(c,entity_id,'website_domain',d,snapshot_id,locator)
    if result['status']=='verified':store.review(c,ident,'accepted')
    return ident
