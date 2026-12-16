"""Conservative document-level professional observations from approved publishers.

These are pending observations, not proof of identity, current employment,
phone ownership, or deliverability. No inferred email addresses are generated.
"""
import json,re,subprocess,sys,os
from bs4 import BeautifulSoup
from .store import legal_name
from .titles import match_title,linkedin_reference,normalized
from .enrichment import document_candidates,EMAIL
from .email_patterns import business_email
from .contact_export import fixed_line,company_profile
from .narrative_records import records
from .domain_context import label as scope_label

DELIMITER=re.compile(r'\s+(?:[—–|]|-)\s+|\s*\|\s*')
NAME_STOP={'team','management','leadership','executive','director','finance','contact','about','company','chief','officer','staff','board','head','department','report','welcome','former','our','meet','senior','manager','sales','operations'}
DIRECT=re.compile(r'\b(?:direct(?:\s+(?:line|phone|tel(?:ephone)?))?|office\s+(?:phone|tel(?:ephone)?|line)|extension)\s*[:\-]\s*([+\d(][\d ()\-]{7,24}(?:\s*(?:ext\.?|x)\s*\d{1,6})?)',re.I)
COMPANY_PHONE=re.compile(r'\b(?:reception|switchboard|company\s+(?:phone|tel(?:ephone)?))\s*[:\-]\s*([+\d(][\d ()\-]{7,24})',re.I)
GENERIC={'finance','accounts','operations','info','sales','reception','office','contact','enquiries'}

def clean(text):
    return ' '.join(text.split()) if isinstance(text,str) else ''

def plausible_name(s):
    parts=s.split()
    return 2<=len(parts)<=5 and len(s)<=120 and all(re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*\.?",p,re.UNICODE) for p in parts) and not ({p.casefold().strip('.') for p in parts}&NAME_STOP)

def named_parts(name):
    parts=name.split()
    return (parts[0],parts[1]) if len(parts)==2 else (None,None)

def item(name,title,block,links,domain,locator):
    first,last=named_parts(name)
    emails=set()
    if first and last:
        emails={r['email'] for r in document_candidates([(locator,block)],first,last,domain)}
    # Explicit same-record work-email field is evidence even if it does not
    # resemble a learned name pattern. Never use a page-wide email association.
    explicit={e for u in links if isinstance(u,str) and u.startswith('mailto:') and (e:=business_email(u[7:].split('?')[0],domain))}
    explicit.update(e for match in re.finditer(r'\b(?:work\s+)?e-?mail\s*:\s*('+EMAIL.pattern+r')',block,re.I) if (e:=business_email(match.group(1),domain)))
    if len(explicit)==1:emails.update(explicit)
    elif len(explicit)>1:emails=set()
    urls={p for link in links if isinstance(link,str) and (p:=linkedin_reference(link))}
    phones={line for match in DIRECT.finditer(block) if (line:=fixed_line(match.group(1).strip()))}
    line=next(iter(phones)) if len(phones)==1 else None
    return {'name':name,'title':title,'first_name':first,'last_name':last,
        'linkedin':next(iter(urls)) if len(urls)==1 else None,
        'email':next(iter(emails)) if len(emails)==1 else None,
        'phone':line[0]+(' ext '+line[1] if line[1] else '') if line else None,
        'locator':locator}

def matched(name,title,employer,company,target_ids,mode,custom,first_party_context,aliases=()):
    return plausible_name(name) and bool(match_title(title,target_ids,mode,custom)) and ((employer and legal_name(employer) in {legal_name(x) for x in (company,*aliases)}) or (not employer and first_party_context))

def pdf_blocks(raw):
    from .document_sandbox import parse_document
    return parse_document(raw,'pdf')

def parse_text_records(blocks,domain,company,target_ids,mode,custom,aliases=()):
    """Explicit employer/name/title lines only. Do not assign page-wide channels."""
    out=[]
    for location,content in blocks:
        lines=content.splitlines()[:3000]
        for i,line in enumerate(lines):
            fields=[clean(x) for x in DELIMITER.split(line)]
            if len(fields) not in (3,4):continue
            name,title,employer=fields[:3]
            if matched(name,title,employer,company,target_ids,mode,custom,False,aliases):
                # Same record only, no unrelated nearby contact associations.
                links=[]
                if len(fields)==4:
                    address=business_email(re.sub(r'^email\s*:\s*','',fields[3],flags=re.I),domain)
                    if address:links=['mailto:'+address]
                out.append(item(name,title,line,links,domain,f'{location}, line {i+1}'))
            if len(out)>=20:return out
        for rec,start,end,method in records(lines,company,aliases):
            if not matched(rec['name'],rec['title'],rec['employer'],company,target_ids,mode,custom,False,aliases):continue
            links=['mailto:'+rec['email']] if rec.get('email') and business_email(rec['email'],domain) else []
            # Do not use free-text name-pattern matches in prose.
            obs=item(rec['name'],rec['title'],'',links,domain,f'{location}, lines {start}-{end}, {method}')
            obs.update(business_unit=scope_label(rec.get('business_unit')),region=scope_label(rec.get('region')))
            if not any((o['name'],o['title'],o['email'])==(obs['name'],obs['title'],obs['email']) for o in out):out.append(obs)
            if len(out)>=20:return out
    return out

def parse_visible(raw,domain,company,target_ids,mode='equivalent',custom=(),first_party=False,aliases=()):
    from .public_document import kind,blocks,csv_records
    if kind(raw)!='html':
        data=blocks(raw)
        out=parse_text_records(data,domain,company,target_ids,mode,custom,aliases)
        if kind(raw)=='text':
            for i,r in csv_records(data[0][1]):
                if not matched(r['name'],r['title'],r['company'],company,target_ids,mode,custom,False,aliases):continue
                links=['mailto:'+r['work_email']] if r.get('work_email') and business_email(r['work_email'],domain) else []
                obs=item(r['name'],r['title'],'',links,domain,f'CSV row {i}')
                obs.update(business_unit=scope_label(r.get('business_unit')),region=scope_label(r.get('region')))
                out.append(obs)
                if len(out)>=20:break
        return out[:20]
    soup=BeautifulSoup(raw,'html.parser')
    for t in soup(['script','style','noscript','template','iframe','svg']):t.decompose()
    for t in soup.select('[hidden],[aria-hidden="true"]'):t.decompose()
    team_context=_team_context(soup,first_party)

    out=[];seen=set()
    def add(name,title,employer,tag,loc,implicit=False):
        if len(out)>=20:return
        if not matched(name,title,employer,company,target_ids,mode,custom,implicit,aliases):return
        block=tag.get_text(' ',strip=True)
        if len(block)>1800 or re.search(r'\b(?:former|retired|ex[- ]|previously served as)\b',block,re.I):return
        links=[a.get('href','') for a in tag.select('a[href]')[:20]]
        block+=' '+' '.join(u.removeprefix('mailto:').split('?')[0] for u in links if isinstance(u,str) and u.startswith('mailto:'))
        obs=item(name,title,block,links,domain,loc)
        sig=(name.casefold(),title.casefold(),obs['email'],obs['linkedin'],obs['phone'])
        if sig not in seen:out.append(obs);seen.add(sig)
    for i,row in enumerate(soup.select('tr')[:400]):
        cells=[clean(c.get_text(' ',strip=True)) for c in row.find_all('td',recursive=False)]
        if len(cells)>=3 and legal_name(cells[2]) in {legal_name(x) for x in (company,*aliases)}:add(cells[0],cells[1],cells[2],row,f'HTML table row {i+1}')
        elif len(cells)==2 and team_context(row):add(cells[0],cells[1],None,row,f'HTML table row {i+1}',True)
    # Flat first-party headings with one role, one named person and one email link.
    for i,heading in enumerate(soup.select('h2,h3,h4,h5,dt')[:300]):
        if not team_context(heading):
            continue
        label=clean(heading.get_text(' ',strip=True))
        if not label.endswith(':') or not match_title(label[:-1],target_ids,mode,custom):
            continue
        line=heading.find_next_sibling()
        if not line or line.name not in {'dd','p'} or not team_context(line):
            continue
        links=line.select('a[href]')
        if len(links)!=1 or not links[0]['href'].lower().startswith('mailto:'):
            continue
        email=business_email(links[0]['href'][7:],domain)
        if not email or clean(links[0].get_text()).lower()!=email:
            continue
        text=clean(line.get_text(' ',strip=True))
        pair=DELIMITER.split(text,maxsplit=1)
        if len(pair)!=2 or pair[1].lower()!=email or not plausible_name(pair[0]):
            continue
        from .email_patterns import variants
        first,last=pair[0].split(' ',1)
        if email.split('@')[0] in variants(first,last).values():
            add(pair[0],label[:-1],None,line,f'HTML role heading {i+1}',True)
    # Structured cards: one name heading and one unambiguous role, with explicit
    # employer field unless this is a reviewed first-party leadership directory.
    # Grid items are often plain divs (class "member") with the name in a
    # ".name" element rather than a heading; the one-name/one-role rule below
    # still applies to every card.
    cards=soup.select('article,li,[itemtype*="Person"],.team-member,.team-card,.person-card,.profile-card,.executive-card,.bio-card,.member,.staff-member,.team-item')[:500]
    # Plain, flat staff cards with exactly one direct heading and role.
    # Never attach a parent grid's links to an individual child.
    known={id(tag) for tag in cards}
    for tag in soup.find_all('div',limit=800):
        if len(cards)>=500:break
        if id(tag) in known or not team_context(tag):continue
        children=[child.name for child in tag.find_all(recursive=False)]
        if (len(children)>=2 and children[0] in ('h2','h3','h4','h5')
                and children[1] in ('p','span') and all(t=='a' for t in children[2:])
                and not tag.find(['div','article','li','table'])):
            cards.append(tag)
    for i,card in enumerate(cards):
        heads=card.select('h2,h3,h4,h5,[itemprop="name"],.name,.member-name,.person-name')
        names={clean(h.get_text(' ',strip=True)) for h in heads if plausible_name(clean(h.get_text(' ',strip=True)))}
        if len(names)!=1:continue
        roles={clean(t.get_text(' ',strip=True)) for t in card.select('[itemprop="jobTitle"],.job-title,.role,.position,p,span')[:50] if match_title(clean(t.get_text(' ',strip=True)),target_ids,mode,custom)}
        if len(roles)!=1:continue
        employer_nodes=card.select('[itemprop="worksFor"],.employer,.company-name,.organisation,.organization')
        employers={clean(t.get_text(' ',strip=True)) for t in employer_nodes if clean(t.get_text(' ',strip=True))}
        if len(employers)>1:continue
        employer=next(iter(employers)) if employers else None
        add(next(iter(names)),next(iter(roles)),employer,card,f'HTML professional card {i+1}',team_context(card))
    # Some first-party directories publish each member as sibling elements,
    # with no container. Require an adjacent role and a dedicated link block.
    from bs4 import Tag
    from itertools import islice
    card_ids={id(card) for card in cards}
    for i,head in enumerate(soup.select('h2,h3,h4,h5')[:300]):
        if not team_context(head) or head.find_parent(['li','article','table']):continue
        if any(id(parent) in card_ids for parent in head.parents):continue
        name=clean(head.get_text(' ',strip=True))
        if not plausible_name(name) or match_title(name,target_ids,mode,custom):continue
        siblings=(s for s in head.next_siblings if isinstance(s,Tag) or str(s).strip())
        role=next(siblings,None)
        if not isinstance(role,Tag) or role.name not in {'p','h3','h4','h5','h6'}:continue
        if role.find('a') or role.select_one('.employer,[itemprop="worksFor"]'):continue
        title=clean(role.get_text(' ',strip=True))
        if not match_title(title,target_ids,mode,custom):continue
        contact=[]
        bio=False
        for node in islice(siblings,4):
            if not isinstance(node,Tag) or node.name not in {'hr','p','a'}:break
            if node.name=='hr' and not contact:continue
            links=[node] if node.name=='a' else node.find_all('a')
            if not links:
                # A biography can intervene only when both the bio and the
                # following call to action explicitly identify the same person.
                if bio or contact or not clean(node.get_text(' ',strip=True)).startswith(name.split()[0]+' '):break
                bio=True
                continue
            if node.name=='p' and node.find(string=lambda t:t.strip() and t.parent.name!='a'):break
            if not all(a.get('href','').startswith('mailto:') or linkedin_reference(a.get('href','')) for a in links):break
            if bio and not all(name.split()[0] in a.get_text(' ',strip=True).split() for a in links):break
            contact.extend(links)
        if not contact or len(contact)>2:continue
        # Never harvest the biography or neighbouring member's text.
        block=BeautifulSoup(''.join(map(str,contact)),'html.parser')
        add(name,title,None,block,f'HTML team heading {i+1}',True)
    # Explicit name | title | employer records in ordinary body text.
    for i,p in enumerate(soup.select('p,li,div,blockquote,dd')[:800]):
        if p.name in {'div','blockquote','dd'} and p.find(['p','li','div','blockquote','dd','article','table']):continue
        fields=[clean(x) for x in DELIMITER.split(p.get_text(' ',strip=True))]
        if len(fields)==3:add(*fields,p,f'HTML text record {i+1}')
        # One inline name and title followed only by optional contact links.
        # Do not strip out an employer or a second staff member.
        if p.name in ('li','p') and team_context(p) and not p.find(['li','p','div','span','article','table']):
            if any(id(parent) in card_ids for parent in p.parents):continue
            if p.select_one('.employer,.company-name,.organisation,.organization,[itemprop="worksFor"]'):continue
            text=clean(p.get_text(' ',strip=True))
            parts=DELIMITER.split(text)
            if len(parts)==2:
                for link in reversed(p.find_all('a')):
                    href=link.get('href','')
                    label=clean(link.get_text(' ',strip=True))
                    if label and (href.startswith('mailto:') or linkedin_reference(href)) and label.lower() in {'email','e-mail','linkedin','profile'}:
                        parts[1]=parts[1].removesuffix(' '+label).strip()
                add(parts[0],parts[1],None,p,f'HTML inline team record {i+1}',True)
        if len(out)>=20:break
        # Independently scoped paragraph; never borrow links from sibling records.
        block=p.get_text('\n',strip=True).splitlines()
        for rec,start,end,method in records(block,company,aliases):
            if not matched(rec['name'],rec['title'],rec['employer'],company,target_ids,mode,custom,False,aliases):continue
            links=['mailto:'+rec['email']] if rec.get('email') and business_email(rec['email'],domain) else []
            obs=item(rec['name'],rec['title'],'',links,domain,f'HTML paragraph {i+1}, lines {start}-{end}, {method}')
            obs.update(business_unit=scope_label(rec.get('business_unit')),region=scope_label(rec.get('region')))
            sig=(obs['name'].casefold(),obs['title'].casefold(),obs['email'],obs['linkedin'],obs['phone'])
            if sig not in seen:out.append(obs);seen.add(sig)
            if len(out)>=20:return out
    return out

def company_channels(raw,domain,company,first_party):
    if not first_party or raw.startswith(b'%PDF-'):return []
    soup=BeautifulSoup(raw,'html.parser')
    out=[];seen=set()
    for i,tag in enumerate(soup.select('address,.contact-details,.company-contact,footer')[:40]):
        block=tag.get_text(' ',strip=True)
        if len(block)>1800 or not re.search(r'(?<!\w)'+re.escape(legal_name(company))+r'(?!\w)',legal_name(block)):continue
        vals=[]
        for m in COMPANY_PHONE.finditer(block):
            line=fixed_line(m.group(1).strip())
            if line:vals.append(('business_channel',{'kind':'switchboard','value':line[0],'owner':'company','published':True}))
        for a in tag.select('a[href]')[:40]:
            href=a.get('href','')
            if not isinstance(href,str):continue
            if href.startswith('mailto:'):
                email=href[7:].split('?')[0].lower()
                if '@' in email and email.rsplit('@',1)[1]==domain and email.split('@')[0] in GENERIC:vals.append(('business_channel',{'kind':'general_email','value':email,'owner':'company','published':True}))
            if url:=company_profile(href):vals.append(('company_profile',url))
        for pred,val in vals:
            sig=json.dumps([pred,val],sort_keys=True)
            if sig not in seen:out.append((pred,val,f'HTML company contact block {i+1}'));seen.add(sig)
    return out[:20]


def contact_page_channels(raw, url, domain, first_party):
    """Pending channels from clear contact pages on the reviewed domain."""
    from urllib.parse import urlsplit
    from .discovery_scope import clean_url
    if not first_party:
        return []
    try:
        page = urlsplit(clean_url(url))
    except (ValueError, PermissionError):
        return []
    if page.hostname.removeprefix('www.') != domain:
        return []
    if not re.fullmatch(r'/(?:[a-z]{2}/)?(?:pages/)?(?:contact(?:-us)?|get-in-touch)/?', page.path, re.I):
        return []
    soup = BeautifulSoup(raw, 'html.parser')
    for el in soup.select('script,style,template,noscript,[hidden]'):
        el.decompose()
    if not any(re.match(r'^(?:contact\b|get in touch\b)', h.get_text(' ', strip=True), re.I)
               for h in soup.select('h1,h2,title')[:12]):
        return []
    inboxes = set()
    for link in soup.select('a[href]')[:500]:
        href = link.get('href', '').strip().lower().partition('?')[0]
        if href.startswith('mailto:'):
            address = href[7:]
            local, _, host = address.partition('@')
            if local in GENERIC and host == domain:
                inboxes.add(address)
    if not inboxes and not soup.select_one('form textarea, a[href^="tel:"]'):
        return []
    def observation(kind, value):
        return ('business_channel', {'kind': kind, 'owner': 'company', 'published': True,
                                     'value': value}, 'First-party contact page: ' + kind)
    return [observation('contact_page', url)] + [
        observation('general_email', address) for address in sorted(inboxes)]


def linked_biographies(raw,domain,target_ids,mode='equivalent',custom=(),*,employers=()):
    """First-party leadership pages only. Match a single profile to its own bio."""
    from itertools import islice
    from .email_patterns import token, variants
    if b'linkedin.com/in/' not in raw:
        return []
    soup=BeautifulSoup(raw,'html.parser')
    for el in soup.select('script,style,noscript,template,iframe,[hidden],[aria-hidden=true],nav,footer'):
        el.decompose()
    team_context=_team_context(soup,True)
    reviewed={legal_name(label) for label in employers if label and legal_name(label)}
    out=[]
    seen=set()
    for i,link in enumerate(soup.select('a[href*="linkedin.com/in/"]')[:100]):
        profile=linkedin_reference(link['href'])
        if not profile or not team_context(link):
            continue
        heading=link.find_previous(['h1','h2'])
        if heading and re.search(r'\b(former|retired|past|previous|speakers?)\b',heading.get_text(' ',strip=True),re.I):
            continue
        slug=token(profile.rsplit('/',1)[1])
        for card in islice(link.parents,10):
            if card.name in ('body','main','html'):
                break
            # A mobile panel can repeat the desktop link. Distinct, malformed
            # or excessive references make the entire block ambiguous.
            anchors=card.select('a[href*="linkedin.com/in/"]',limit=4)
            if len(anchors)>3 or {linkedin_reference(a['href']) for a in anchors}!={profile}:
                break
            lines=[clean(line) for line in islice(card.stripped_strings,42)]
            if len(lines)>40 or sum(map(len,lines))>6000:
                break
            if len(lines)<2:
                continue
            # Some cards display given and family names in separate headings.
            # Only join at the start of the card. The slug check remains mandatory.
            if len(lines)>=3 and len(lines[0].split())==len(lines[1].split())==1:
                joined=' '.join(lines[:2])
                if plausible_name(joined):
                    lines=[joined,*lines[2:]]
            pairs=[]
            for name,position in zip(lines,lines[1:]):
                if not plausible_name(name):
                    continue
                title,sep,employer=position.partition(',')
                if sep and legal_name(employer) not in reviewed:
                    continue
                if match_title(title,target_ids,mode,custom):
                    pairs.append((name,title.strip(),position))
            if not pairs:
                continue
            if len(pairs)!=1 or not (card.name=='article' or len(lines)>=3):
                break
            name,title,position=pairs[0]
            first,last=named_parts(name)
            if not first or lines[0]!=name or not re.fullmatch(
                    re.escape(token(first))+r'[a-z]?'+re.escape(token(last))+r'[a-f0-9]{0,12}',slug):
                break
            if any(re.search(r'\b(former|retired|previous|past|guest|external|speakers?)\b',s,re.I)
                   for s in lines[:lines.index(position)+1]):
                break
            block=' '.join(lines)
            # Do not attach an ambiguous mailto or a name belonging to a colleague.
            mail={m.casefold() for m in EMAIL.findall(block)}
            targets={a['href'][7:].split('?')[0].casefold() for a in card.select('a[href^="mailto:"]')}
            record=item(name,title,block,[profile],domain,f'HTML leadership biography {i+1}')
            record['email']=None
            if len(mail|targets)==1 and mail:
                addr=business_email(next(iter(mail)),domain)
                if addr and addr.split('@')[0] in variants(first,last).values():
                    record['email']=addr
            key=(profile,name,title,record['email'],record['phone'])
            if key not in seen:
                seen.add(key)
                out.append(record)
            break
    return out


def _team_context(soup,first_party):
    # Section headings count too: leadership grids are often titled at h3/h4
    # under a generic page heading such as "Our People".
    # Scope implicit employment to the preceding section. A team heading
    # elsewhere on the page is insufficient for testimonials or partners.
    team_heading=re.compile(r'\b(?:our team|our people|leadership|management team|executive team|board of directors|meet the team)\b',re.I)
    outside=re.compile(r'\b(?:testimonials?|clients?|customers?|partners?|alumni|advisors?|case studies|guest speakers?)\b',re.I)
    team_nodes=set()
    if first_party:
        active=False
        for node in soup.find_all(True,limit=12000):
            if node.name in {'h1','h2','h3','h4','h5','h6'}:
                text=clean(node.get_text(' ',strip=True))
                if outside.search(text):
                    active=False
                elif team_heading.search(text):
                    active=True
            if active:
                team_nodes.add(id(node))

    return lambda tag: id(tag) in team_nodes and not tag.find_parent(['aside','blockquote','footer','nav'])
