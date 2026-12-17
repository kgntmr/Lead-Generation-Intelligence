"""Role mentions on supplied employer pages, including people without a channel."""
from datetime import datetime
import re

from bs4 import BeautifulSoup

from .contact_documents import plausible_name
from .profile_recovery import ROLES
from .research_evidence import employer_key
from .titles import linkedin_reference

_DATE = re.compile(r'\b(?:\d{4}-\d\d-\d\d|\d{1,2} [A-Za-z]{3,9},? \d{4})\b')


def published(text):
    match = _DATE.search(text)
    if match:
        for fmt in ('%Y-%m-%d', '%d %b %Y', '%d %B %Y'):
            try:
                return datetime.strptime(match[0].replace(',', ''), fmt).date().isoformat()
            except ValueError:
                continue
    return None


def mentions(page, company, *, resolve=None):
    """Match adjacent card fields, explicit appointments and attributed quotes.

    A dated article describes a past observation. Even an undated card is
    pending and cannot establish current employment or authorize outreach.
    """
    if 'html' not in page:
        return
    soup = BeautifulSoup(page['html'], 'html.parser')
    for el in soup.select('script,style,noscript,template,iframe,[hidden],[aria-hidden=true]'):
        el.decompose()
    stamp = article_date(soup)
    seen = set()
    for tag in soup.select('h1,h2,h3,h4,h5,h6,strong,b', limit=600):
        text = ' '.join(tag.stripped_strings)
        if not 3 <= len(text) <= 200:
            continue
        name, role, kind, when, profile = text, '', 'card', stamp, None
        appointment = re.fullmatch(r'(.{2,100}?) appoints (.{3,90}?) as (.{3,64})', text, re.I)
        quote = re.fullmatch(r'([^,]{3,90}), (.{3,110}), (?:said|commented|added)[:.]?', text, re.I)
        sibling = tag.find_next_sibling()
        if appointment:
            if employer_key(appointment[1]) != employer_key(company):
                continue
            name, role, kind = appointment[2], appointment[3], 'appointment'
            if sibling:
                when = published(' '.join(sibling.stripped_strings)[:40]) or stamp
        elif quote:
            name, kind = quote[1], 'quote'
            for split in re.finditer(r'\s+', quote[2]):
                if employer_key(quote[2][:split.start()]) == employer_key(company):
                    role = quote[2][split.end():]
                    break
        elif sibling and sibling.name in ('p', 'div', 'span', 'small', 'h3', 'h4', 'h5', 'h6'):
            role = ' '.join(sibling.stripped_strings)
            # Link only when it is on the name itself.
            anchor = tag.find('a', href=True)
            if anchor and ' '.join(anchor.stripped_strings) == name:
                profile = linkedin_reference(anchor['href'])
        if resolve:
            # A speaker or testimonial may name another employer on the host's site.
            pair = re.split(r'\s+(?:at|@)\s+', role, maxsplit=1, flags=re.I)
            if len(pair)==2:
                if employer_key(pair[1]) != employer_key(company):
                    continue
                role = pair[0]
        concept = resolve(role) if resolve else ROLES.get(role.casefold())
        if not concept or not plausible_name(name) or not name[0].isupper():
            continue
        record = (name, role, concept, kind, when, profile)
        if record not in seen:
            seen.add(record)
            yield dict(name=name, title=role, concept=concept, kind=kind,
                       published=when, profile=profile)
        if len(seen) >= 40:
            return


def article_date(soup):
    meta = soup.select_one('meta[property="article:published_time"]')
    stamp = published(str(meta.get('content', ''))[:40]) if meta else None
    if not stamp:
        header = ' '.join(soup.stripped_strings)[:3500]
        press = re.search(r'press release\s*[-:|]?\s*(.{1,24})', header, re.I)
        stamp = published(press[1]) if press else None
    return stamp
