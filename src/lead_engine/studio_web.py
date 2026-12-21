"""Bounded public company research, using the existing pinned HTTPS acquisition policy.

No person/contact extraction, arbitrary client URLs, model-directed network calls,
raw-page storage or automatic merges into the imported research graph.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
import re
import time
from urllib.parse import urlsplit, urljoin

from bs4 import BeautifulSoup
from sqlalchemy import select
from . import acquisition, market_research_store as market, sales_store as s
from .discovery_scope import clean_url
from .site_resolution import Approval, Budget, BudgetExhausted, SiteRobots, robots_rules

MAX_COMPANIES=3
MAX_FETCHES=18
MAX_PAGE=1_000_000
MAX_FACTS=12
PAGE_PATH=re.compile(r'/(?:[^/]+/){0,2}(?:about(?:-us)?|company|our-company|who-we-are|company-profile|facts(?:-and-figures)?|annual-report|financial-results|sustainability)(?:/|\.html?)?$',re.I)
# Only conventional corporate document filenames; linked PDFs are not
# permission to open contact lists, staff directories or arbitrary downloads.
PDF_PATH=re.compile(r'/(?:[^/]+/){0,6}(?:[a-z0-9_-]*[-_])?(?:annual[-_ ]report|financial[-_ ]results|company[-_ ]profile|sustainability[-_ ]report)(?:[-_ ][a-z0-9_-]+)?\.pdf$',re.I)
ORG_TYPES={'Organization','Corporation','LocalBusiness','ManufacturingBusiness','WholesaleStore'}
STAFF=re.compile(r'\b(?:we(?: currently)? employ|our workforce consists of)\s+(\d{1,3}(?:,\d{3})*|\d{1,6})\s+(?:employees|people|staff)\b',re.I)
REVENUE=re.compile(r'\bour annual (?:turnover|revenue)\s+(?:is|was|of)\s+€\s*(\d{1,6}(?:\.\d{1,2})?)\s*(million|billion)\b',re.I)
# Deliberately excludes open-ended or estimated numeric strings.
ERP_PRODUCTS={
    'microsoft dynamics 365 business central':'Microsoft Dynamics 365 Business Central',
    'dynamics 365 business central':'Microsoft Dynamics 365 Business Central',
    'microsoft dynamics nav':'Microsoft Dynamics NAV','sap business one':'SAP Business One',
    'sap s/4hana':'SAP S/4HANA','sage 200':'Sage 200','sage x3':'Sage X3','oracle netsuite':'Oracle NetSuite',
    'netsuite':'Oracle NetSuite','microsoft power bi':'Microsoft Power BI','power bi':'Microsoft Power BI'}
ERP_USE=re.compile(r'\b(?:we (?:currently )?(?:use|implemented|rely on|operate)|our (?:erp|reporting) system is)\s+('+'|'.join(re.escape(k) for k in ERP_PRODUCTS)+r')\b',re.I)
COMPANY_NAME=re.compile(r'^[\w &.,’\'()/-]{2,160}$',re.UNICODE)

@dataclass(frozen=True)
class WebApproval:
    approval: Approval
    directories: tuple
    publishers: tuple=()
    search: bool=False

def configured():
    raw=os.getenv('KW_STUDIO_WEB_APPROVAL')
    if not raw:return None
    try:
        d=json.loads(raw)
        if set(d)-{'approved_by','permission_ref','expires_at','directories','publishers','search_provider'}:return None
        a=Approval(d['approved_by'],d['permission_ref'],d['expires_at'],MAX_COMPANIES,MAX_FETCHES,licence='owner-reviewed public company sources')
        a.validate()
        dirs=d.get('directories',[])
        if not isinstance(dirs,list) or len(dirs)>3 or any(not isinstance(x,str) or clean_url(x)!=x for x in dirs):return None
        pubs=d.get('publishers',[])
        if not isinstance(pubs,list) or len(pubs)>12 or any(not isinstance(x,str) or clean_url(x)!=x or urlsplit(x).path=='/' for x in pubs):return None
        search=d.get('search_provider')
        if search not in (None,'mwmbl'):return None
        return WebApproval(a,tuple(dict.fromkeys(dirs)),tuple(dict.fromkeys(pubs)),search=='mwmbl')
    except (ValueError,TypeError,KeyError,AttributeError,PermissionError):return None

def origin(url):
    return urlsplit(clean_url(url)).hostname.removeprefix('www.')

def website(c,ident,version):
    """Only self-attributed graph sources; conflicting domains are unresolved."""
    rows=c.execute(select(market.claims).where(market.claims.c.subject_id==ident,market.claims.c.version==version,
        market.claims.c.predicate=='website',market.claims.c.object_id.is_(None))).mappings()
    found={}
    for r in rows:
        try:
            raw=json.loads(r['payload_json']);v=json.loads(raw['value_json'])
            if r['status'] not in ('accepted','observed','pending') or v.get('basis') not in ('observed','corroborated'):continue
            if re.search(r'conflict|historical|affiliate|unrelated|restricted|personal',str(v.get('caveat','')),re.I):continue
            u=clean_url(v['reported']);domain=origin(u)
            if domain!=origin(raw['locator']):continue
            found[domain]='https://'+urlsplit(u).hostname+'/'
        except (ValueError,TypeError,KeyError,AttributeError,PermissionError):continue
    return next(iter(found.values())) if len(found)==1 else None

def name_key(v):
    return re.sub(r'\b(?:limited|ltd|plc|dac|inc|llc)\b|[^a-z0-9]','',v.casefold())

def orgs(soup):
    """Read only Organization records, not persons or arbitrary nested properties."""
    for script in soup.select('script[type="application/ld+json"]')[:20]:
        raw=script.string or ''
        if len(raw)>100_000:continue
        try:d=json.loads(raw)
        except (ValueError,RecursionError):continue
        stack=d if isinstance(d,list) else [d]
        for item in stack[:50]:
            if not isinstance(item,dict):continue
            graph=item.get('@graph',[])
            pool=[item]+(graph[:50] if isinstance(graph,list) else [])
            for obj in list(pool):
                if isinstance(obj,dict) and obj.get('@type')=='ItemList' and isinstance(obj.get('itemListElement'),list):
                    pool.extend(e.get('item') for e in obj['itemListElement'][:50] if isinstance(e,dict) and e.get('@type')=='ListItem')
            for obj in pool[:100]:
                if not isinstance(obj,dict):continue
                kind=obj.get('@type')
                if isinstance(kind,str) and kind in ORG_TYPES or isinstance(kind,list) and any(isinstance(k,str) and k in ORG_TYPES for k in kind):
                    yield obj

def listed_orgs(soup):
    yield from orgs(soup)
    for node in soup.select('[itemscope][itemtype]')[:100]:
        kind=node.get('itemtype','').rstrip('/').rsplit('/',1)[-1]
        if kind not in ORG_TYPES:continue
        name=node.select_one('[itemprop="name"]')
        link=node.select_one('[itemprop="url"]')
        if name is None or link is None:continue
        # Do not interpret contact links or other untyped directory entries.
        yield {'name':name.get('content') or name.get_text(' ',strip=True),'url':link.get('href') or link.get('content')}

def numbers(value,cap):
    if type(value) is int and 0<value<=cap:return value,value
    if isinstance(value,dict):
        v=value.get('value');lo=value.get('minValue',v);hi=value.get('maxValue',v)
        if type(lo) is int and type(hi) is int and 0<lo<=hi<=cap:return lo,hi
    return None

def extract(raw,url,company,*,include_pdf=False):
    if len(raw)>MAX_PAGE:return [],[]
    soup=BeautifulSoup(raw,'html.parser')
    digest=hashlib.sha256(raw).hexdigest()
    facts=[]
    def add(field,bounds,method):
        if bounds:
            item={'field':field,'low':bounds[0],'high':bounds[1],'method':method,'source':url,'sha256':digest}
            if item not in facts and len(facts)<MAX_FACTS:facts.append(item)
    def product(value):
        item={'field':'erp_product','value':value,'method':'first_party_technology_statement','source':url,'sha256':digest}
        if item not in facts and len(facts)<MAX_FACTS:facts.append(item)
    # Match the named organization and exact website family before using structured values.
    for obj in orgs(soup):
        try:
            if not isinstance(obj.get('name'),str) or name_key(obj['name'])!=name_key(company) or origin(obj['url'])!=origin(url):continue
        except (ValueError,TypeError,KeyError,AttributeError,PermissionError):continue
        add('employees',numbers(obj.get('numberOfEmployees'),1_000_000),'organization.numberOfEmployees')
        rev=obj.get('annualRevenue')
        if isinstance(rev,dict) and rev.get('currency')=='EUR':add('revenue_eur',numbers(rev,10**12),'organization.annualRevenue')
        from . import studio_p2
        for relation in studio_p2.relationship_proposals(obj,url,digest):
            if relation not in facts and len(facts)<MAX_FACTS:facts.append(relation)
    # Fixed first-person phrases are leads for owner review, not independently verified metrics.
    for e in soup(['script','style','nav','footer','header','aside','form','noscript']):e.decompose()
    for element in soup.select('main p, article p, body p')[:200]:
        line=element.get_text(' ',strip=True)
        if len(line)>500:continue
        for match in STAFF.finditer(line):
            n=int(match[1].replace(',',''))
            if 0<n<=1_000_000:add('employees',(n,n),'first_party_staff_statement')
        for match in ERP_USE.finditer(line):product(ERP_PRODUCTS[match[1].casefold()])
        for match in REVENUE.finditer(line):
            n=int(Decimal(match[1])*(10**6 if match[2].lower()=='million' else 10**9))
            if 0<n<=10**12:add('revenue_eur',(n,n),'first_party_revenue_statement')
    links=set()
    for a in soup.select('a[href]')[:300]:
        try:
            dest=clean_url(urljoin(url,a['href']))
            path=urlsplit(dest).path
            if origin(dest)==origin(url) and (PAGE_PATH.fullmatch(path) or include_pdf and not urlsplit(dest).query and PDF_PATH.fullmatch(path)):
                links.add(dest)
        except (ValueError,TypeError,PermissionError):continue
    return facts,([x for x in sorted(links) if PDF_PATH.fullmatch(urlsplit(x).path)][:1]+[x for x in sorted(links) if not PDF_PATH.fullmatch(urlsplit(x).path)][:4])

def extract_pdf(raw,url,company,*,parser=None):
    """Company-only statements from a reviewed source document.
    
    Use only from the isolated document service or portable runner, without provider/database credentials.
    Document identity is not inferred from a title; proposals require review.
    """
    if len(raw)>MAX_PAGE or not raw.startswith(b'%PDF-'):return []
    if parser is None:
        from .document_sandbox import parse_document
        parser=parse_document
    digest=hashlib.sha256(raw).hexdigest()
    facts=[]
    for page,body in parser(raw,'pdf'):
        # Require the supplied company name on the same page; never store the text.
        tokens=lambda value:re.findall(r'[a-z0-9]+',value.casefold())
        identity=tokens(company)
        if not identity or not re.search(r'(?<![a-z0-9])' + r'\s+'.join(map(re.escape,identity)) + r'(?![a-z0-9])',' '.join(tokens(body))):continue
        for line in body.splitlines()[:200]:
            if len(line)>500:continue
            entries=[]
            for match in STAFF.finditer(line):
                n=int(match[1].replace(',',''))
                if 0<n<=1_000_000:entries.append({'field':'employees','low':n,'high':n})
            for match in REVENUE.finditer(line):
                n=int(Decimal(match[1])*(10**6 if match[2].lower()=='million' else 10**9))
                if 0<n<=10**12:entries.append({'field':'revenue_eur','low':n,'high':n})
            for match in ERP_USE.finditer(line):
                entries.append({'field':'erp_product','value':ERP_PRODUCTS[match[1].casefold()]})
            for entry in entries:
                item=entry|{'method':'pdf_first_party_statement','source':url,'sha256':digest,'page':page,
                             'review':'pending','period':'unknown'}
                if item not in facts:facts.append(item)
                if len(facts)>=MAX_FACTS:return facts
    return facts


def directory_candidates(raw,url):
    """Publisher-listed corporate candidates only; never infer identity or fit."""
    if len(raw)>MAX_PAGE:return []
    soup=BeautifulSoup(raw,'html.parser');out=[]
    digest=hashlib.sha256(raw).hexdigest()
    for obj in listed_orgs(soup):
        name=obj.get('name')
        if not isinstance(name,str) or not COMPANY_NAME.fullmatch(name) or not name_key(name):continue
        try:site=clean_url(obj['url'])
        except (ValueError,TypeError,KeyError,AttributeError,PermissionError):continue
        if origin(site)==origin(url):continue # publisher itself is not a candidate
        item={'company':name,'website':site,'source':url,'sha256':digest,'status':'unresolved_company_candidate'}
        if item not in out:out.append(item)
        if len(out)==20:break
    return out

class WebRun:
    def __init__(self,approval,fetcher=None,*,recent_hosts=(),pdf_config=None,source_history=(),planner=None):
        self.planner=planner
        self.remaining_companies=1
        self.approval=approval
        self.pdf_config=pdf_config
        self.source_history=source_history
        self.pdf_attempts=0
        self.pdf_extracted=0
        self.fetcher=fetcher or acquisition.fetch
        self.budget=Budget(MAX_FETCHES)
        self.started=time.monotonic()
        self.pages=0
        self.robots={}
        self.guard=lambda:True
        self.recent_hosts=set(recent_hosts)
        self.attempted_hosts=set()
        self.last_request={}
        self.delays={}
    def fetch(self,p,runtime):
        # Revalidate approval and deadline before every request, including robots.
        if configured()!=self.approval or time.monotonic()-self.started>120:raise BudgetExhausted()
        if not self.guard():raise PermissionError('Company scope changed')
        domain=origin(p['url'])
        delay=max(1,self.delays.get(domain,1))-(time.monotonic()-self.last_request.get(domain,0))
        if delay>0:
            if time.monotonic()+delay-self.started>120:raise BudgetExhausted()
            time.sleep(delay)
        if configured()!=self.approval or not self.guard():raise PermissionError('Company scope changed')
        self.attempted_hosts.add(domain);self.last_request[domain]=time.monotonic()
        return self.fetcher({**p,'purpose':'public company market intelligence','allowed_fields':json.dumps(['company_name','description'])},runtime,max_bytes=MAX_PAGE,deadline=self.started+120)
    def page(self,url):
        """One pinned HTTP request, no redirect following except a separately checked www alias."""
        from .site_resolution import get_page
        host=urlsplit(url).hostname
        if host not in self.robots:
            initial=robots_rules(host,self.approval.approval,self.budget,self.fetch)
            if initial is not None:
                delay=initial.crawl_delay('KomodoWorks-Research')
                if delay is not None:
                    if delay>30:return None,url
                    self.delays[origin(url)]=max(1,delay)
            self.robots[host]=SiteRobots(origin(url),host,initial,self.approval.approval,self.budget,self.fetch)
        rules=self.robots[host]
        raw,final=get_page(url,self.approval.approval,self.budget,self.fetch,rules=rules)
        if raw is not None:self.pages+=1
        return raw,final
    def company(self,row,eligible):
        result={'company_id':row['company_id'],'company':row['company'],'state':'no_eligible_website','facts':[],'sources':[]}
        site=row.get('website')
        if not site or not eligible(row):return result
        if origin(site) in self.recent_hosts or origin(site) in self.attempted_hosts:
            result['state']='recently_checked';return result
        from . import studio_investigation as inv
        queue=[site];seen=set();document_attempted=False;self.guard=lambda:eligible(row)
        passages=[];searched=set()
        def add(f):
            if f and f not in result['facts'] and len(result['facts'])<MAX_FACTS:result['facts'].append(f)
        def decide():
            available=[u for u in queue if u not in seen and (not PDF_PATH.fullmatch(urlsplit(u).path) or not document_attempted and self.pdf_config is not None)]
            if not COMPANY_NAME.fullmatch(row['company']) or len(self.planner.attempts)>=3-max(0,self.remaining_companies-1):return available,None
            decision=self.planner.investigate(row,result,available,passages,self.approval.search and len(searched)<2,self.started+120,lambda:configured()==self.approval and self.guard())
            if decision is not None:
                for claim in decision['claims']:
                    f=inv.validate_passage(passages[claim['passage']-1],claim['field'])
                    if f:
                        add(f)
                        result['model_supported_proposals']=result.get('model_supported_proposals',0)+1
            return available,decision

        try:
            while len(seen)<3 and eligible(row):
                if seen and self.planner:
                    queue,decision=decide()
                    if decision and decision['action']=='search':
                        query=decision['query'].casefold()
                        if query in searched:continue
                        searched.add(query)
                        before=self.budget.used
                        found=inv.search(decision['query'],self,row)
                        result.setdefault('search_attempts',[]).append({'provider':'mwmbl','state':'locators_found' if found else 'unavailable_or_empty','eligible_locators':len(found),'fetches':self.budget.used-before})
                        queue=list(dict.fromkeys([u for u in found if u not in seen]+queue))
                        continue
                    if decision and decision['action']=='stop':
                        result['adaptive_deferred']=True;break
                    if not queue:break
                    url=queue.pop(decision['choice']-1 if decision and decision['action']=='open' else 0)
                else:
                    if not queue:break
                    url=queue.pop(0)
                if url in seen:continue
                if self.planner and not inv.allowed(site,url,self.approval):continue
                is_pdf=bool(PDF_PATH.fullmatch(urlsplit(url).path))
                if is_pdf:
                    if document_attempted or self.pdf_config is None:continue
                    document_attempted=True;self.pdf_attempts+=1
                seen.add(url)
                receipt={'source':url,'kind':'pdf' if is_pdf else 'html','state':'unavailable'}
                result['sources'].append(receipt)
                try:raw,final=self.page(url)
                except (OSError,ValueError,PermissionError):continue
                if raw is None:continue
                receipt['source']=final
                path=urlsplit(final).path
                if (not inv.allowed(site,final,self.approval) if self.planner else origin(final)!=origin(site) or not (path=='/' or PAGE_PATH.fullmatch(path) or is_pdf and PDF_PATH.fullmatch(path))):
                    receipt['state']='out_of_scope_redirect';continue
                if not eligible(row):break
                if raw.startswith(b'%PDF-'):
                    if not is_pdf or not PDF_PATH.fullmatch(urlsplit(final).path):
                        receipt['state']='unsupported_document';continue
                    from . import studio_pdf
                    remaining=120-(time.monotonic()-self.started)
                    if remaining<1:raise BudgetExhausted()
                    if configured()!=self.approval:raise BudgetExhausted()
                    try:facts=studio_pdf.extract(self.pdf_config,raw,final,row['company'],timeout=min(30,remaining))
                    except (ValueError,OSError,studio_pdf.httpx.HTTPError):
                        receipt['state']='document_failed';continue
                    self.pdf_extracted+=1;links=[]
                elif is_pdf:
                    receipt['state']='unsupported_document';continue
                else:
                    if not self.planner or origin(final)==origin(site):
                        facts,links=extract(raw,final,row['company'],include_pdf=self.pdf_config is not None)
                    else:facts,links=[],[]
                    if self.planner:
                        new=inv.contextual_passages(raw,final,row)
                        passages=(passages+new)[-12:]
                        # Independent deterministic fallback when the model cannot respond.
                        for p in new:
                            for field in inv.FIELDS:
                                f=inv.validate_passage(p,field)
                                if f and not any(x['field']==f['field'] and x.get('low')==f.get('low') and x.get('high')==f.get('high') and x.get('value')==f.get('value') for x in facts):facts.append(f)
                        links=list(dict.fromkeys(links+inv.links(raw,final,site,self.approval)))

                receipt['state']='evidence_found' if facts else 'no_supported_evidence'
                receipt['facts']=len(facts)
                receipt['sha256']=hashlib.sha256(raw).hexdigest()
                for f in facts:
                    if f not in result['facts'] and len(result['facts'])<MAX_FACTS:result['facts'].append(f)
                queue.extend(x for x in links if x not in seen and x not in queue)
            result['state']='review_required' if result['facts'] else 'no_supported_evidence'
        except BudgetExhausted:result['state']='review_required' if result['facts'] else 'budget_exhausted'
        self.guard=lambda:True
        # Conflicting observations remain separate; no implicit selection.
        for f in result['facts']:
            f['conflict']=False;f['differs_from_graph']=False
            if f['field'] in ('employees','revenue_eur'):
                f['conflict']=len({(x['low'],x['high']) for x in result['facts'] if x['field']==f['field']})>1
                existing=row.get('existing',{})
                bounds=existing.get(f['field'])
                f['differs_from_graph']=bool(bounds and any(v is not None for v in bounds) and bounds!=[f['low'],f['high']])
        result['next_action']='review_evidence' if result['facts'] else 'seek_alternate_approved_source'
        result['missing_evidence']=[field for field in ('employees','revenue_eur','erp_product') if not any(f['field']==field and not f['conflict'] for f in result['facts']) and not any(v is not None for v in row.get('existing',{}).get(field,[]))]
        return result
    def run(self,rows,eligible,*,run_guard=lambda:True):
        companies=[]
        for i,r in enumerate(rows):
            self.remaining_companies=len(rows)-i
            companies.append(self.company(r,eligible))
        candidates=[];directory_receipts=[]
        self.guard=run_guard
        company_hosts=set(self.attempted_hosts)
        from . import studio_p2
        for url in studio_p2.source_order(self.approval.directories,self.source_history):
            if origin(url) in self.recent_hosts or origin(url) in company_hosts:continue
            before=self.budget.used
            try:
                if not run_guard():break
                raw,final=self.page(url)
                if raw is not None:
                    found=directory_candidates(raw,final)
                    from . import studio_p2
                    dated=studio_p2.publications(raw,final)
                    # Attach dated contextual company facts only to an exact graph
                    # name AND website family already selected by the owner run.
                    for candidate in dated:
                        for row,result in zip(rows,companies):
                            if (row.get('website') and eligible(row) and name_key(row['company'])==name_key(candidate['company']) and
                                origin(row['website'])==origin(candidate['website'])):
                                for fact in candidate['context_facts']:
                                    if fact not in result['facts'] and len(result['facts'])<MAX_FACTS:result['facts'].append(fact)
                                if result['facts']:result['state']='review_required';result['next_action']='review_evidence'
                    found.extend(dated)
                    candidates.extend(found)
                    directory_receipts.append({'source':final,'requested_source':url,'state':'retrieved','candidates':len(found),'fetches':self.budget.used-before,'sha256':hashlib.sha256(raw).hexdigest()})
                else:directory_receipts.append({'source':url,'requested_source':url,'state':'unavailable','fetches':self.budget.used-before})
            except (OSError,ValueError,PermissionError,BudgetExhausted):
                directory_receipts.append({'source':url,'requested_source':url,'state':'unavailable','fetches':self.budget.used-before});continue
        distinct={}
        for candidate in candidates:
            key=(name_key(candidate['company']),origin(candidate['website']))
            if key not in distinct or candidate.get('published') and not distinct[key].get('published'):distinct[key]=candidate
        return {'companies':companies,'discovery_candidates':list(distinct.values())[:30],'fetches':self.budget.used,'pages':self.pages,'attempted_hosts':sorted(self.attempted_hosts),'directory_sources':directory_receipts,'pdf_attempts':self.pdf_attempts,'pdf_extracted':self.pdf_extracted}
