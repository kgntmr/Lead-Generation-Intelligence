"""R04/A3: recognition-list adapter (award / best-managed / finalist lists).

R03 found ~60% of in-ICP accounts through these lists. Membership is a
*priority signal only*: it is stored as a ``recognition`` claim and never
satisfies turnover, headcount or sector qualification.

Entries are resolved to a CRO legal entity only on a unique exact legal-name
match (store.resolve). Anything else goes to identity review; a trading name
is never merged on similarity.
"""
from __future__ import annotations
import re
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
from .store import legal_name

MAX_ENTRIES=500
NOISE=re.compile(r'^(?:home|about|contact|news|menu|search|read more|learn more|privacy|cookies?|terms|login|sign in|share|next|previous|back)\b',re.I)

def parse_list(raw, base_url, list_host=None):
    """Return [{'name','link','locator'}] from list markup (tables, lists, cards).

    Only text that looks like an organisation name is kept; site navigation is
    excluded by restricting to main/article content where present. ``link`` is
    an off-site URL published next to the name (a candidate website), if any.
    """
    soup=BeautifulSoup(raw,'html.parser')
    for t in soup(['script','style','noscript','nav','header','footer','form']):t.decompose()
    root=soup.find('main') or soup.find('article') or soup.body or soup
    host=list_host or (urlsplit(base_url).hostname or '')
    out=[];seen=set()
    for i,el in enumerate(root.select('tr, li, h2, h3, h4')):
        cell=el.find(['td','th']) if el.name=='tr' else el
        if cell is None:continue
        name=' '.join(cell.get_text(' ').split()).strip(' -–|•')
        name=re.split(r'\s[-–|]\s',name)[0].strip()
        if not 3<=len(name)<=90 or NOISE.match(name) or len(name.split())>10 or not re.search(r'[A-Za-z]',name):continue
        if legal_name(name) in seen:continue
        link=None
        for a in el.find_all('a',href=True)[:5]:
            u=urljoin(base_url,a['href']);h=urlsplit(u).hostname or ''
            if urlsplit(u).scheme in {'http','https'} and h and not h.endswith(host):link=u;break
        seen.add(legal_name(name))
        out.append({'name':name,'link':link,'locator':f'{el.name}[{i}]'})
        if len(out)>=MAX_ENTRIES:break
    return out

def resolve_entries(store, c, entries, snapshot_id, *, list_id, year):
    """Attach recognition claims to uniquely resolved CRO entities."""
    stats={'entries':len(entries),'resolved':0,'identity_review':0,'ambiguous':0}
    review=[]
    for e in entries:
        matches=store.resolve(c,e['name'])
        if len(matches)==1:
            store.claim(c,matches[0]['id'],'recognition',{'list':list_id,'year':int(year),'listed_name':e['name'],'website_link':e['link'],'qualification_evidence':False},snapshot_id,e['locator'],status='observed')
            stats['resolved']+=1
        else:
            key='ambiguous' if matches else 'identity_review'
            stats[key]+=1;review.append({'name':e['name'],'reason':key,'candidates':len(matches)})
    return stats,review
