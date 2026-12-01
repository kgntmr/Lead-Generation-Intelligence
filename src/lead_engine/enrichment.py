"""Offline, evidence-first enrichment. No collection from unapproved URLs, SMTP or outreach."""
from __future__ import annotations
import hashlib, io, re, unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from bs4 import BeautifulSoup
from pypdf import PdfReader
from email_validator import validate_email, EmailNotValidError
from sqlalchemy import select
from .store import claims, sources, snapshots, entities

EMAIL=re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}")
GENERIC={'info','sales','contact','enquiries','enquiry','office','admin','support','accounts','hello','reception','marketing','careers','hr','orders','service'}
FREE_DOMAINS={'gmail.com','outlook.com','hotmail.com','yahoo.com','icloud.com','proton.me','protonmail.com'}

def normalize_email(value):
    try:return validate_email(value,check_deliverability=False).normalized.lower()
    except EmailNotValidError:return None

def name_token(value):
    return re.sub(r'[^a-z0-9]','',unicodedata.normalize('NFKD',value.casefold()).encode('ascii','ignore').decode())

def patterns(first,last):
    f,l=name_token(first),name_token(last)
    if not f or len(l)<2:return {}
    return {'first.last':f+'.'+l,'firstlast':f+l,'f.last':f[0]+'.'+l,'flast':f[0]+l,'first':f,'firstl':f+l[0],'last.first':l+'.'+f,'first_last':f+'_'+l,'last':l}

def named_email(value,domain):
    value=normalize_email(value)
    if not value:return None
    local,dom=value.rsplit('@',1)
    if dom!=domain.lower() or dom in FREE_DOMAINS or local in GENERIC:return None
    return value

def mine_document(path,max_bytes=10_000_000,max_pages=80):
    path=Path(path)
    if path.stat().st_size>max_bytes:raise ValueError('Document exceeds byte budget')
    raw=path.read_bytes();suffix=path.suffix.lower()
    if suffix=='.pdf':
        reader=PdfReader(io.BytesIO(raw))
        if len(reader.pages)>max_pages:raise ValueError('Document exceeds page budget')
        blocks=[(f'page {i+1}',p.extract_text() or '') for i,p in enumerate(reader.pages)]
    elif suffix in {'.html','.htm'}:
        soup=BeautifulSoup(raw,'html.parser')
        for tag in soup(['script','style','noscript']):tag.decompose()
        blocks=[]
        for i,tag in enumerate(soup.select('p,li,tr,address,section,div')):
            if tag.find(['p','li','tr','address','section','div']):continue
            mails=' '.join(a.get('href','')[7:].split('?')[0] for a in tag.select('a[href^="mailto:"]'))
            blocks.append((f'HTML block {i}',tag.get_text(' ',strip=True)+' '+mails))
    elif suffix=='.txt':blocks=[(f'line {i+1}',line) for i,line in enumerate(raw.decode('utf-8-sig').splitlines())]
    else:raise ValueError('Supported documents: HTML, text and text PDFs')
    return hashlib.sha256(raw).hexdigest(),blocks

def document_candidates(blocks,first,last,domain):
    variants=set(patterns(first,last).values());full=name_token(first+' '+last);result=[]
    if not full or not variants:return result
    for locator,text in blocks:
        if full not in name_token(text):continue
        emails={v for e in EMAIL.findall(text) if (v:=named_email(e,domain))}
        # Multi-address blocks require review, never a confirmed association.
        for address in sorted(emails):
            if address.split('@')[0] in variants:
                result.append({'email':address,'locator':locator,'ambiguous':len(emails)>1,'status':'published_candidate','association_review_required':True})
    return result

def infer_candidates(first,last,domain,observations,min_examples=2):
    evidence=defaultdict(dict)
    for ob in observations:
        if not ob.get('source') or not ob.get('origin_family') or ob.get('status')!='accepted' or not ob.get('first') or not ob.get('last'):continue
        address=named_email(ob.get('email',''),domain)
        if not address:continue
        rules=[r for r,p in patterns(ob['first'],ob['last']).items() if p==address.split('@')[0]]
        if len(rules)==1:
            person=(name_token(ob['first']),name_token(ob['last']))
            if person==(name_token(first),name_token(last)):continue
            evidence[rules[0]][person]=ob
    result=[]
    for rule,examples in evidence.items():
        if len(examples)<min_examples:continue
        local=patterns(first,last).get(rule)
        address=named_email(local+'@'+domain,domain) if local else None
        if not address or address in {x['email'].lower() for x in examples.values()}:continue
        result.append({'email':address,'pattern':rule,'support_count':len(examples),'origin_families':sorted({x['origin_family'] for x in examples.values()}),'status':'inferred','mailbox_status':'not_tested'})
    return sorted(result,key=lambda r:(-r['support_count'],-len(r['origin_families']),r['email']))[:3]

def waterfall(stages,worker,limit=20,max_workers=4):
    """Sequential source tiers, bounded parallel tasks per tier. No implicit network client."""
    if limit<0 or max_workers<1:raise ValueError('Invalid research budget')
    result=[];seen=set()
    def run(task):
        try:return {'task':task,'status':'completed','result':worker(task)}
        except Exception as exc:return {'task':task,'status':'failed','error_type':type(exc).__name__}
    for stage,tasks in stages:
        batch=[]
        for task in tasks:
            if task in seen:continue
            if len(seen)>=limit:break
            seen.add(task);batch.append(task)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            result.extend({'stage':stage,**entry} for entry in pool.map(run,batch))
        if len(seen)>=limit:break
    return result

def rank_candidates(items):
    """Ordinal evidence ranking, not calibrated mailbox probability."""
    grouped=defaultdict(list)
    for x in items:
        if normalize_email(x.get('email','')):grouped[normalize_email(x['email'])].append(x)
    result=[]
    for address,records in grouped.items():
        families={x.get('origin_family') for x in records if x.get('origin_family')}
        published=any(x.get('status')=='published_candidate' for x in records)
        ambiguous=any(x.get('ambiguous',False) for x in records)
        score=(60 if published else 30)+min(20,5*len(families))-(20 if ambiguous else 0)
        result.append({'email':address,'score':score,'status':'published_candidate' if published else 'inferred','origin_families':sorted(families),'mailbox_status':'not_tested','review_required':True})
    return sorted(result,key=lambda x:(-x['score'],x['email']))[:3]
