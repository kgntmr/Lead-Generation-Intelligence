"""Conservative title taxonomy; curated seed, not a full ESCO/O*NET import."""
import re, unicodedata
from urllib.parse import urlsplit

# ID, canonical label, aliases, related IDs. Group scope is retained separately.
SEED = [
('finance.cfo','Chief Financial Officer','CFO|Group CFO|Group Chief Financial Officer','finance.director finance.head'),
('finance.director','Finance Director','Director of Finance|Group Finance Director|FD','finance.cfo finance.head finance.controller'),
('finance.controller','Financial Controller','Group Financial Controller|Financial Comptroller|FC','finance.director finance.manager'),
('finance.head','Head of Finance','Head of Financial Management','finance.director finance.cfo'),
('finance.manager','Finance Manager','Financial Manager','finance.controller finance.accountant'),
('finance.accountant','Management Accountant','','finance.manager'),
('exec.md','Managing Director','MD|Group Managing Director|Country Managing Director','exec.ceo exec.gm'),
('exec.ceo','Chief Executive Officer','CEO|Group CEO','exec.md'),
('exec.owner','Business Owner','Proprietor','exec.founder exec.md'),
('exec.founder','Founder','Co-founder','exec.owner'),
('exec.gm','General Manager','GM','exec.md'),
('ops.coo','Chief Operating Officer','COO','ops.director'),
('ops.director','Operations Director','Director of Operations','ops.coo ops.head'),
('ops.head','Head of Operations','','ops.director ops.manager'),
('ops.manager','Operations Manager','','ops.head ops.plant'),
('ops.plant','Plant Manager','Factory Manager','ops.manager ops.production'),
('ops.production','Production Manager','Manufacturing Manager','ops.plant'),
('it.cio','Chief Information Officer','CIO','it.director'),
('it.director','IT Director','Director of IT|Director of Information Technology','it.cio it.manager'),
('it.manager','IT Manager','Information Technology Manager','it.systems it.erp'),
('it.erp','ERP Manager','Enterprise Resource Planning Manager','it.systems'),
('it.systems','Business Systems Manager','','it.erp it.manager'),
('supply.director','Supply Chain Director','Director of Supply Chain','supply.manager'),
('supply.manager','Supply Chain Manager','','supply.director supply.logistics'),
('supply.logistics','Logistics Manager','','supply.manager supply.warehouse'),
('supply.warehouse','Warehouse Manager','','supply.logistics'),
('supply.procurement','Procurement Manager','Purchasing Manager','supply.manager'),
('commercial.director','Commercial Director','Director of Commercial Operations','commercial.sales'),
('commercial.sales','Sales Director','Director of Sales','commercial.director'),
]
CONCEPTS={i:{'id':i,'label':label,'aliases':a.split('|') if a else [],'related':r.split(),'function':i.split('.')[0]} for i,label,a,r in SEED}
def normalized(s):
    return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',s).casefold()))
def match_title(actual,targets,mode='equivalent',custom=()):
    title=normalized(actual)
    if not title or re.search(r'\b(former|retired|ex|assistant|deputy|acting|interim|aspiring)\b',title):
        return None
    if mode not in {'exact','equivalent','related'}:raise ValueError('Unknown match mode')
    if title in {normalized(t) for t in custom}:return {'match':'custom_exact','scope':'as_reported'}
    for t in targets:
        if t not in CONCEPTS:raise ValueError('Unknown title')
        concept=CONCEPTS[t]
        if title==normalized(concept['label']):return {'match':'exact','concept':t,'scope':'as_reported'}
        if mode!='exact':
            # Ambiguous abbreviations need contextual review, not automatic match.
            aliases={normalized(x) for x in concept['aliases'] if normalized(x) not in {'fd','fc','gm','md'}}
            if title in aliases:
                return {'match':'equivalent','concept':t,'scope':'group' if title.startswith('group ') else 'as_reported'}
    # Compound roles must consist entirely of independently recognized
    # occupational titles. A modifier anywhere in the compound remains a veto.
    if mode!='exact':
        segments=[x.strip() for x in re.split(r'\s+(?:and|&)\s+|\s*[/;]\s*',actual,flags=re.I)]
        if len(segments)>1 and all(segments):
            all_matches=[match_title(x,list(CONCEPTS),'equivalent') for x in segments]
            if all(all_matches):
                for part in segments:
                    found=match_title(part,targets,mode,custom)
                    if found:return {**found,'compound':True}
    if mode=='related':
        for t in targets:
            for r in CONCEPTS[t]['related']:
                other=CONCEPTS[r]
                aliases={normalized(other['label']),*(normalized(a) for a in other['aliases'] if normalized(a) not in {'fd','fc','gm','md'})}
                if title in aliases:return {'match':'related','concept':r,'scope':'group' if title.startswith('group ') else 'as_reported'}
    return None

def linkedin_reference(url):
    """Validate shape only; never guess URL or claim identity association."""
    try:
        p=urlsplit(url)
        if p.scheme!='https' or p.hostname not in {'www.linkedin.com','linkedin.com','ie.linkedin.com'} or p.username or p.password or p.port not in (None,443):return None
        if not re.fullmatch(r'/in/[A-Za-z0-9][A-Za-z0-9._%\-]{1,199}/?',p.path):return None
        if '%' in p.path:return None
        return 'https://www.linkedin.com'+p.path.rstrip('/')
    except (ValueError,TypeError):return None

def role_seniority(actual,concept=None):
    if concept in {'exec.owner','exec.founder'}:return 'owner'
    if concept in {'finance.cfo','exec.ceo','ops.coo','it.cio'}:return 'c_suite'
    title=normalized(actual)
    if 'director' in title:return 'director'
    if title.startswith('head of '):return 'head'
    if 'manager' in title:return 'manager'
    return 'professional' if concept else None
