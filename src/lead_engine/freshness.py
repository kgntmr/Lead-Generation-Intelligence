"""R04/A6: decision-maker evidence freshness and source precedence.

Freshness of a role observation comes from the page it was read on: an explicit
publication date first, otherwise the newest dated news item, otherwise the
copyright year (weakest). R03 found the company's own site beat aggregators
every time they disagreed (two aggregator "MDs" were former holders), so a
first-party observation on a verified company domain takes precedence.
"""
from __future__ import annotations
import re
from datetime import date
from bs4 import BeautifulSoup
from .contact_pages import publication_date

COPYRIGHT=re.compile(r'(?:©|&copy;|\(c\)|copyright)\s*(?:[^0-9]{0,40})?((?:19|20)\d{2})(?:\s*[-–]\s*((?:19|20)\d{2}))?',re.I)
MONTHS='january|february|march|april|may|june|july|august|september|october|november|december'
NEWS=re.compile(r'\b(\d{1,2})\s+('+MONTHS+r')\s+((?:19|20)\d{2})\b|\b('+MONTHS+r')\s+(\d{1,2}),\s*((?:19|20)\d{2})\b',re.I)
MONTH_NO={m:i+1 for i,m in enumerate(MONTHS.split('|'))}

def page_freshness(raw, today=None):
    today=today or date.today()
    if (d:=publication_date(raw)):return {'date':d,'basis':'published'}
    text=' '.join(BeautifulSoup(raw,'html.parser').get_text(' ').split())
    dated=[]
    for m in NEWS.finditer(text):
        try:
            if m.group(1):dated.append(date(int(m.group(3)),MONTH_NO[m.group(2).lower()],int(m.group(1))))
            else:dated.append(date(int(m.group(6)),MONTH_NO[m.group(4).lower()],int(m.group(5))))
        except ValueError:continue
    dated=[d for d in dated if d<=today]
    if dated:return {'date':max(dated).isoformat(),'basis':'dated_news'}
    years=[int(y) for m in COPYRIGHT.finditer(text) for y in m.groups() if y]
    years=[y for y in years if y<=today.year]
    if years:return {'date':f'{max(years)}-01-01','basis':'copyright_year'}
    return {'date':None,'basis':'undated'}

def precedence(observations, verified_domains):
    """Order competing role observations: first-party verified domain, then
    dated, then newer. Each observation: {'url','date'}. Conflicts are kept
    (returned in order), never discarded."""
    def rank(o):
        host=re.sub(r'^https?://(?:www\.)?','',o.get('url',''),flags=re.I).split('/')[0].lower()
        first=any(host==d or host.endswith('.'+d) for d in verified_domains)
        d=o.get('date')
        return (0 if first else 1, 0 if d else 1, -date.fromisoformat(d[:10]).toordinal() if d else 0)
    return sorted(observations,key=rank)
