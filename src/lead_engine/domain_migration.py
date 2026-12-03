"""Explicit company email-domain migration statements in approved publications.

Only exact, named employer statements with an effective ISO date are
recognized. A website redirect or parent-company domain never suffices.
Results are pending domain claims, not automatic ownership approval.
"""
import re
from datetime import date,timedelta
from .domain_context import parse

def migration_observations(blocks,company,aliases=()):
    names='(?:'+'|'.join(re.escape(n) for n in sorted({company,*aliases},key=len,reverse=True))+')'
    domain=r'([A-Za-z0-9.-]{3,253})'
    rx=re.compile(r'^'+names+r'\s+(?:(?:will change|has changed|changed|will migrate|has migrated|migrated)\s+(?:its\s+)?(?:corporate\s+)?(?:e-?mail|mail)\s+domain\s+from)\s+'+domain+r'\s+to\s+'+domain+r'\s+effective\s+(\d{4}-\d{2}-\d{2})\.?$',re.I)
    out=[]
    for loc,content in blocks:
        for i,line in enumerate(content.splitlines()[:3000],1):
            line=' '.join(line.split())
            if len(line)>600:continue
            m=rx.fullmatch(line)
            if not m:continue
            old,new,when=m.groups()
            try:
                start=date.fromisoformat(when)
                old_value={'domain':old.lower(),'valid_to':(start-timedelta(days=1)).isoformat()}
                new_value={'domain':new.lower(),'valid_from':start.isoformat()}
                if parse(old_value)['domain']==parse(new_value)['domain']:continue
                parse(new_value)
            except (ValueError,TypeError,OverflowError):continue
            out.extend([('mail_domain',old_value,f'{loc}, line {i}, explicit migration predecessor'),('mail_domain',new_value,f'{loc}, line {i}, explicit migration successor')])
            if len(out)>=10:return out
    return out
