"""Private offline research candidates. Never grant review or send outreach.

Input is company-only plus existing first-party pages and public search evidence.
No profile fetching, training, address probing, or access to reference labels.
"""
import argparse
import hashlib
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .contact_benchmark import read_json, write_private, freeze, sha
from .contact_documents import plausible_name
from .office_lines import directory_candidates
from .research_adapters import consensus, supported_records
from .research_evidence import (employer_key, person_key, corroboration, named_patterns,
                                reconcile_patterns, directory_examples, table_examples)
from .email_patterns import business_email, token, variants
from .mail_routing import valid_domain
from .titles import CONCEPTS, linkedin_reference, normalized

PRIORITY = ('finance.cfo','finance.director','finance.controller','finance.head','finance.manager',
            'exec.md','exec.ceo','ops.director','it.director','it.manager','ops.manager')
ROLES = {label.casefold():key for key, spec in CONCEPTS.items()
         for label in [spec['label'], *spec['aliases']] if len(label)>2}
ROLES.update({'owner/managing director':'exec.md','group commercial director':'commercial.director','financial director':'finance.director','group financial director':'finance.director',
              'group head of finance':'finance.head','director of finance':'finance.director'})
ROLES.update({'director of finance services':'finance.director',
              'director of financial services':'finance.director',
              'divisional financial controller':'finance.controller',
              'group finance manager':'finance.manager','commercial finance manager':'finance.manager',
              'group head of finance':'finance.head','finance controller':'finance.controller',
              'group managing director':'exec.md','divisional managing director':'exec.md',
              'director of finance and operations':'finance.director'})
ROLES.update({'group finance controller':'finance.controller',
              'head of accounting and finance':'finance.head',
              'finance and operations director':'finance.director',
              'group director of finance':'finance.director',
              'chief finance officer':'finance.cfo',
              'head of it':'it.director', 'head of information technology':'it.director'})
ROLE_LIST = '|'.join(map(re.escape,sorted(ROLES,key=len,reverse=True)))
ROLE = re.compile(r'^('+ROLE_LIST+r')(?=$|[\s,;(./-])', re.I)
CREDENTIALS = re.compile(r'[, ]+(?:ACA|FCA|ACCA|FCCA|CIMA|CPA|MBA|CGMA|ACMA|FCMA|BSc|MSc|BA|BComm|FIPA|MIATI|PhD|FCPA|CPA Australia|CMILT|CIPD|BBS|APA|BA Hons|FMAAT|CFA|DipIFR|CAI|MAcc|AAT|ACIS|FICS)\.?$',re.I)
BAD_CONTEXT = re.compile(r'\b(?:retired|interim|former|deputy|assistant|vacancy|vacant|trainee|student|acting|previously|intern)\b',re.I)
ADDRESS = re.compile(r'(?<![\w.%+-])([a-z0-9._+-]{1,64}@[a-z0-9.-]+\.[a-z]{2,})\b',re.I)


def company_key(value):
    return employer_key(value)


def clean_name(value):
    value=' '.join(value.replace('’ ', '’').split())
    name=re.split(r'\s+(?:-|–|—|\||·)\s+',value,1)[0].strip()
    if name.endswith(')') and '(' in name:
        stem, suffix=name.rsplit('(',1)
        if all(CREDENTIALS.fullmatch(' '+part.strip()) for part in suffix[:-1].split(',')):
            name=stem.strip()
    while (shorter:=CREDENTIALS.sub('',name))!=name:
        name=shorter.rstrip(' ,')
    if re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*, [^\W\d_]+",name):
        name=' '.join(reversed(name.split(', ')))
    name=re.sub(r"\b([OD]['’])\s+",r'\1',name)
    if not plausible_name(name) or min(len(token(n)) for n in (name.split()[0], name.split()[-1]))<2:
        return None
    return name


def headline_agrees(headline,aliases,concept):
    """Check an optional headline only after matching the full Position employer."""
    parts=re.split(r'\s+[-–—|·]\s+',headline,maxsplit=1)
    if len(parts)!=2:
        return True
    pair=re.split(r'\s+(?:at|@)\s+',parts[1].split(' | ')[0],maxsplit=1,flags=re.I)
    if len(pair)!=2:
        return True
    role,employer=pair
    if BAD_CONTEXT.search(role) or ROLES.get(role.casefold(),concept)!=concept:
        return False
    def key(value):
        return company_key(re.sub(r'\s+\(irl\)$','',value,flags=re.I)).replace(" ","")
    expected={key(a) for a in aliases}
    for label in [employer,*re.split(r'\s+&\s+',employer)]:
        actual=key(label)
        if actual in expected or actual+'irl' in expected:
            return True
        if label.endswith(('...','…')) and len(actual)>=5 and any(a.startswith(actual) for a in expected):
            return True
    return False


def from_result(result,company,stats=None,*,reviewed=()):
    """Only explicit current-position employer/role pairs on personal profile references."""
    url=linkedin_reference(result['url'])
    if not url:
        return None
    name=clean_name(result['title'])
    if not name or BAD_CONTEXT.search(result['title']):
        if stats is not None:
            stats['name_or_context_rejected'] += 1
        return None
    first=result['excerpt'].split('\n',1)[0].strip()
    position=first.removeprefix('Position: ').strip()
    if first==position:
        # A complete headline may be the only public position evidence.
        headline=re.split(r'\s+[-–—|·]\s+',result['title'],maxsplit=1)
        if len(headline)!=2 or not first.startswith(('# '+name, name+' - ')):
            return None
        pair=re.split(r'\s+(?:at|@)\s+',headline[1].split(' | ')[0],maxsplit=1,flags=re.I)
        if len(pair)!=2 or company_key(pair[1]) not in {company_key(x) for x in (company,*reviewed)} or pair[0].lower() not in ROLES:
            return None
        return dict(name=name,title=pair[0],concept=ROLES[pair[0].lower()],url=url,start='',evidence=result['title'][:240])
    # Match the entire employer prefix, including the legal suffix when present.
    aliases={company_key(x) for x in (company,*reviewed)}
    if ' - ' in company:
        aliases.update(company_key(p) for p in company.split(' - ') if len(p.split())>=2 and len(p.strip())>=6)
    for legal in re.split(r'\s+(?:t/a|trading as|dba)\s+',company,flags=re.I):
        if len(legal.strip())>=4:
            aliases.add(company_key(legal))
    aliases={a.replace(' ','') for a in aliases}
    for boundary in re.finditer(r'\s+',position[:160]):
        if company_key(position[:boundary.start()]).replace(' ','') not in aliases:
            continue
        rest=re.sub(r'^[-–—|:]\s+', '', position[boundary.end():])
        m=ROLE.match(rest)
        if not m:
            continue
        role=m[1]
        suffix=rest[m.end():].strip()
        if re.search(r'\b(?:resigned|left the company|ended|until|stepped down|former|retired)\b',suffix[:100],re.I) or BAD_CONTEXT.search(suffix[:40]) or re.match(r'^(?:at |@|of |to |assistant|intern|elect\b|designate\b)',suffix,re.I):
            return None
        # Reject a different employer's appointment, a future start or a closed interval.
        dates=re.findall(r'\b\d{4}-\d{2}-\d{2}\b',suffix[:100])
        if re.search(r'\b(?:19|20)\d{2}\s*[-–—]\s*(?:19|20)\d{2}\b',suffix[:100]) or len(dates)>1 or (dates and dates[0]>date.today().isoformat()):
            return None
        concept=ROLES[role.casefold()]
        if not headline_agrees(result['title'],aliases,concept):
            if stats is not None:
                stats['headline_conflicts'] += 1
            return None
        return dict(name=name,title=role,concept=concept,url=url,start=dates[0] if dates else '',
                    evidence=first[:min(260,boundary.end()+len(role)+35)])
    return None


def profiles(results,company,stats=None,*,reviewed=()):
    stats = stats if stats is not None else Counter()
    urls=defaultdict(list)
    disputed=set()
    seen=set()
    for rank,row in enumerate(results):
        url=linkedin_reference(row['url'])
        if not url:
            continue
        seen.add(url)
        previous=stats['headline_conflicts']
        p=from_result(row,company,stats,reviewed=reviewed)
        if previous!=stats['headline_conflicts'] or BAD_CONTEXT.search(row['title']):
            disputed.add(url)
        if p:
            p['headline']=bool(re.search(r'\s+[-–—|·]\s+',row['title']))
            p['rank']=rank
            urls[p['url']].append(p)
    by_name=defaultdict(list)
    stats['profile_urls']=len(seen)
    stats['profile_urls_unparsed']=len(seen-set(urls))
    for url,group in urls.items():
        if url in disputed:
            stats['profile_conflicts']+=1
            continue
        if len({(person_key(p['name']),p['concept']) for p in group})!=1:
            stats['profile_conflicts']+=1
            continue
        group[0]['headline']=any(p['headline'] for p in group)
        by_name[person_key(group[0]['name'])].append(group[0])
    # Never select an arbitrary profile when the name links to several IDs.
    people=[]
    for group in by_name.values():
        suffixes={p['url'].rsplit('-',1)[-1] for p in group}
        if len(group)>1 and not (len(suffixes)==1 and re.fullmatch('[a-f0-9]{8,12}',next(iter(suffixes)))
                                  and len({p['concept'] for p in group})==1):
            stats['ambiguous_profiles']+=1
            continue
        people.append(min(group,key=lambda p:(len(p['url']),p['rank'])))
    def priority(p):
        key=p['concept']
        return (PRIORITY.index(key) if key in PRIORITY else len(PRIORITY),p['rank'],p['url'])
    return sorted(people,key=priority)


def source_host(url):
    try:
        p=urlsplit(url)
        if p.scheme=='https' and p.hostname and not p.username and not p.password and p.port in (None,443):
            return p.hostname.removeprefix('www.')
    except ValueError:
        pass
    return ''


def first_party(domain, pages, results):
    """Bounded text from public documents, deduplicated. No fetching."""
    from bs4 import BeautifulSoup
    seen=set()
    for doc in pages+results:
        url=doc['url']
        if source_host(url)!=domain or domain=='linktr.ee':
            continue
        if 'html' in doc:
            soup=BeautifulSoup(doc['html'][:2000000],'html.parser')
            for tag in soup.select('style,script,noscript,template,iframe,[hidden],[aria-hidden=true]'):
                tag.decompose()
            for a in soup.select('a[href^="mailto:"]'):
                target=a['href'][7:].split('?')[0]
                shown=ADDRESS.findall(a.get_text(' ',strip=True))
                if shown and {e.casefold() for e in shown}!={target.casefold()}:
                    a.decompose()
                else:
                    a.append(' '+target)
            for a in soup.select('a[href]'):
                profile=linkedin_reference(a['href'])
                if profile:
                    a.append(' '+profile)
            for h in soup.select('h2,h3,h4,h5,h6'):
                h.insert(0,'## ')
            text=soup.get_text('\n',strip=True).replace('##\n','## ')
        else:
            text=doc['excerpt']
        # Mismatched mailto targets are not permissible evidence for either address.
        text=re.sub(r'\[([^\]\n]+@[^\]\n]+)\]\(mailto:([^)]+)\)',
                    lambda m: m[0] if m[1].casefold()==m[2].split('?')[0].casefold() else '',
                    text,flags=re.I)
        text=text.replace('\\+','+').replace('**','').replace('´',"'")
        sig=hashlib.sha256(text.encode()).hexdigest()
        if sig not in seen:
            seen.add(sig)
            yield dict(url=url,excerpt=text)


def personal_block(text,name,title):
    """Require the name and role together. Do not assign page-wide channels."""
    pat=r'(?<!\w)'+re.escape(name)+r'(?!\w)[\s|,:–—-]{1,12}'+re.escape(title)+r'\b'
    for m in re.finditer(pat,text,re.I):
        yield re.split(r'(?:\.{3}|\b(?:reception|switchboard|head office|general enquiries)\b|#{2,})',
                       text[m.end():m.end()+140],maxsplit=1,flags=re.I)[0]


def addresses(domain,documents):
    found=defaultdict(set)
    for url,text in documents:
        for m in ADDRESS.finditer(text):
            address=business_email(m[1],domain)
            if address:
                found[address].add(url)
    return found


def observed_roles(person,domain,documents):
    emails=defaultdict(set)
    for url,text in documents:
        for block in personal_block(text,person['name'],person['title']):
            for addr in ADDRESS.findall(block):
                addr=business_email(addr,domain)
                if addr and addr.split('@')[0] in local_parts(person).values():
                    emails[addr].add(url)
    if len(emails)!=1:
        return '',[]
    address=next(iter(emails))
    return address,sorted(emails[address])


def local_parts(p):
    first,last=p['name'].split(' ',1)
    return variants(first,last)


def format_signals(domain,found,results):
    """Research-only hypotheses, deliberately disjoint from reviewed pattern learning.

    Require visible same-domain addresses or a named format report. Count a
    publisher at most once per convention. An example in a template is never an
    observed person. No global permutations when evidence is absent.
    """
    sources=defaultdict(dict)
    for address,urls in found.items():
        local=address.split('@')[0]
        if re.fullmatch('[a-z]{2,}[._-][a-z]{2,}',local):
            sep=next(c for c in local if c in '._-')
            if not set(local.split(sep)) & {'accounts','press','customer','sales','contact','orders','data','company','general','privacy','services','admin'}:
                sources['first'+sep+'last'][address]=sorted(urls)[0]
    reports=defaultdict(dict)
    example_names=[('john','doe'),('jane','doe'),('john','smith'),('jane','smith')]
    templates={local:key for first,last in example_names for key,local in variants(first,last).items()}
    allowed={'prospeo.io','rocketreach.co','contactout.com','leadiq.com','datanyze.com'}
    for r in results:
        host=source_host(r['url'])
        if host not in allowed:
            continue
        text=r['excerpt'].lower()
        if 'format' not in text and 'pattern' not in text:
            continue
        matches=[]
        for m in ADDRESS.finditer(text):
            local,dom=m[1].split('@')
            rule=templates.get(local)
            if dom!=domain or not rule or rule in matches:
                continue
            if len(matches)==3:
                break
            matches.append(rule)
            reports[rule].setdefault(host,(len(matches),r['url']))
    out=[]
    for rule in sorted(set(sources)|set(reports)):
        staff=len(sources[rule])
        report=reports[rule]
        if staff<2 and not report:
            continue
        score=min(staff,4)*2+sum(4-n for n,_ in report.values())
        out.append(dict(rule=rule,score=score,site_examples=staff,report_count=len(report),
                        sources=sorted(set(sources[rule].values())|{u for _,u in report.values()})))
    return sorted(out,key=lambda a:(-a['score'],a['rule']))


def mail_hypotheses(person,domain,found,signals,people,mx):
    if domain=='linktr.ee' or mx in {'NO_MAIL_SERVICE','DOMAIN_NOT_FOUND'}:
        return []
    parts=local_parts(person)
    out={}
    for rule,local in parts.items():
        address=local+'@'+domain
        if address in found and rule in {'first.last','firstlast','first_last','first-last','flast','f.last','last.first'}:
            out[address]=dict(email=address,basis='site_address_name_match',sources=sorted(found[address]),rule=rule)
    for s in signals:
        local=parts.get(s['rule'])
        if not local or len(local)<3:
            continue
        address=business_email(local+'@'+domain,domain)
        if not address or address in found:
            continue
        out.setdefault(address,dict(email=address,basis='format_hypothesis',**s))
    others={v for p in people if p['name']!=person['name'] for v in local_parts(p).values()}
    return [v for k,v in out.items() if k.split('@')[0] not in others][:3]


def flat_records(excerpt):
    """Bound a plain directory entry by adjacent name/role lines, never the whole page."""
    lines=[line.strip(' *') for line in excerpt.splitlines() if line.strip(' *')]
    for index,line in enumerate(lines[:400]):
        if not index:
            continue
        role=line
        who=lines[index-1]
        inline=re.fullmatch(r'(.{3,68}?)\s+('+ROLE_LIST+')',line,re.I)
        if inline:
            who,role=inline.groups()
        if role.lower() not in ROLES or not plausible_name(who):
            continue
        parts=[]
        for part in lines[index+1:index+5]:
            if part.startswith('#') or plausible_name(part) or part.lower() in ROLES:
                break
            if re.search(r'\b(?:reception|switchboard|head office|general enquiries|customer service)\b',part,re.I):
                break
            if not (re.search(r'@|tel:|linkedin\.com/in/|^\+?\d',part,re.I)):
                break
            parts.append(part)
        if parts:
            yield '\n'.join([who,role]+parts)


def role_first_records(text, domain, url):
    """Require one name and identical email label and mailto target on the next line."""
    lines=[line.strip() for line in text.splitlines() if line.strip()][:400]
    for heading, line in zip(lines,lines[1:]):
        if not heading.endswith(':'):
            continue
        role=heading[:-1].strip()
        if role.casefold() not in ROLES:
            continue
        match=re.fullmatch(r'(.{3,68}?)\s+[-–—]\s+\[([^\]]+)\]\(mailto:([^)]+)\)',line,re.I)
        if not match or match[2].casefold()!=match[3].casefold():
            continue
        name=clean_name(match[1])
        email=business_email(match[2],domain)
        if not name or not email:
            continue
        first,last=name.split(' ',1)
        local=email.split('@')[0]
        # A shortened given name is admissible only on an explicit same-line link.
        if local not in variants(first,last).values() and not (
                len(local)>=3 and token(first).startswith(local)):
            continue
        yield dict(name=name,title=role,concept=ROLES[role.casefold()],url='',
                   site_email=email,site_source=url,rank=100,
                   evidence=name+' — '+role,start='')


def staff_directory(results, domain):
    """Match one heading, role and contact block on the employer's own site.

    A profile supplied by the company is a separate route. Do not construct
    profile URLs from names or attach an arbitrary mailbox from an adjacent bio.
    """
    for r in results:
        if source_host(r['url'])!=domain or domain=='linktr.ee':
            continue
        text=r['excerpt'].replace('**','')
        yield from role_first_records(text,domain,r['url'])
        parts=re.split(r'(?m)^\s*#{2,6}\s+',text)
        for block in [*parts[1:81],*flat_records(text)]:
            lines=[re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',line.strip()) for line in block.splitlines() if line.strip()]
            if len(lines)<2:
                continue
            name=clean_name(lines[0])
            role=lines[1].strip()
            if not name or role.lower() not in ROLES or BAD_CONTEXT.search(block[:200]):
                continue
            first,last=name.split(' ',1)
            identifiers=set(variants(first,last).values())|{token(first)[:1]+token(last)[:1]}
            if len(identifiers)<2:
                continue
            emails=set()
            for value in ADDRESS.findall(block[:550]):
                email=business_email(value,domain)
                if email and email.split('@')[0] in identifiers:
                    emails.add(email)
            links={p for h in re.findall(r'https://[^\s)]+',block[:550]) if (p:=linkedin_reference(h))}
            # A flattened excerpt may run into another person's card. Require
            # the supplied slug to also agree with both name tokens.
            links={p for p in links if token(first) in token(p.rsplit('/',1)[1])
                   and token(last) in token(p.rsplit('/',1)[1])}
            if len(links)>1 or len(emails)>1 or not (links or emails):
                continue
            yield dict(name=name,title=role,concept=ROLES[role.lower()],url=next(iter(links),''),
                       site_email=next(iter(emails),''),site_source=r['url'],rank=100,
                       evidence=name+' — '+role,start='')


def combine(people, staff):
    # Combine only exact name and role pairs. Conflicts abstain.
    rows={person_key(p['name']):p.copy() for p in people}
    conflict=set()
    for entry in staff:
        key=person_key(entry['name'])
        if key not in rows:
            rows[key]=entry.copy()
            continue
        existing=rows[key]
        for field in ('url','concept','site_email'):
            if existing.get(field) and entry.get(field) and existing[field]!=entry[field]:
                conflict.add(key)
        if key not in conflict:
            for field in ('url','site_email','site_source','site_phone','phone_source','adapters'):
                if (field=='site_source' and entry.get('title_match') and existing.get('site_email')
                        and existing.get('site_source') and not entry.get('site_email')):
                    continue
                if entry.get(field):
                    existing[field]=entry[field]
    return sorted((p for key,p in rows.items() if key not in conflict),key=lambda p:(
        PRIORITY.index(p['concept']) if p['concept'] in PRIORITY else len(PRIORITY),
        not p.get('site_source'),p['rank'],p['url']))


def recover(item,pages,results,mx,*,adapter_records=(),shortlist=False,function='finance',infer=True,enhanced=False,reviewed=(),identity=None,observations=()):
    """Rank pending candidates. identity (identity_v2.Options) opts into v2 matching."""
    stats=Counter()
    target={'finance':'finance.', 'operations':'ops.', 'it':'it.', 'executive':'exec.'}[function]
    domain=item['company_domain']
    if not valid_domain(domain) or len(results)>130 or len(pages)>8:
        raise ValueError('Invalid domain or evidence budget')
    current=pages
    if identity is not None:
        from .reconcile_v2 import current_pages
        current=list(current_pages(pages))
    directories=list(first_party(domain,current,results))
    staff=list(staff_directory(directories,domain))
    staff.extend(supported_records(adapter_records,directories,ROLES,clean_name))
    # Resolve duplicate lines across the whole directory before ranking by title.
    for entry in directory_candidates(directories):
        concept=ROLES.get(entry['title'].casefold())
        name=clean_name(entry['name'])
        if concept and name:
            staff.append(dict(name=name,title=entry['title'],concept=concept,url='',
                              site_phone=entry['phone'],phone_source=entry['source'],rank=100,
                              evidence=name+' — '+entry['title'],start=''))
    manual=[]
    if enhanced or identity is not None:
        from .research_review import employer_cards,variants,conflicts
        staff.extend(employer_cards(current,domain,item['company_name'],reviewed,identity=identity))
    if identity is not None:
        from . import identity_v2
        from .reconcile_v2 import employer_records, resolve_records, apply_graph
        staff.extend(employer_records(pages,domain,item['company_name'],reviewed,identity,manual))
        # Reviewed alternative websites publish names and roles, never channels.
        for alternate in getattr(reviewed,'domains',()):
            alt_pages=[p for p in pages if source_host(p['url'])==alternate]
            alt_pages+=[dict(url=r['url'],excerpt=r['excerpt']) for r in results if source_host(r['url'])==alternate]
            for entry in employer_records(alt_pages,alternate,item['company_name'],reviewed,identity,manual):
                entry.pop('site_email',None)
                entry['alternate_site']=alternate
                staff.append(entry)
        before=len(staff)
        staff=identity_v2.classify_staff(staff,identity)
        stats['v2_staff_not_requested']=before-len(staff)
    mail_owners=defaultdict(set)
    for entry in staff:
        if entry.get('site_email'):
            mail_owners[entry['site_email']].add(person_key(entry['name']))
    diagnostics=None
    if identity is None:
        candidates=profiles(results,item['company_name'],stats,reviewed=reviewed)
    else:
        candidates,records,funnel=identity_v2.profiles(results,item['company_name'],identity,stats,reviewed=reviewed)
        diagnostics=dict(funnel=funnel,profiles=records)
        staff=resolve_records(candidates,staff,manual)
    # Namesakes stay separate and never combine with an employer record.
    ambiguous=[p for p in candidates if p.get('ambiguous')]
    people=combine([p for p in candidates if not p.get('ambiguous')],staff)
    stats['identity_conflicts']=len({person_key(p['name']) for p in candidates+staff if not p.get('ambiguous')})-len(people)
    people+=ambiguous
    review={}
    if enhanced or identity is not None:
        departures=[hit for person in people if (hit:=conflicts(person,results,(item['company_name'],*reviewed)))]
        disputed={person_key(d['name']) for d in departures}
        people=[p for p in people if person_key(p['name']) not in disputed]
        discovered={p['url'] for p in candidates}
        for person in people:
            if person['url'] and person['url'] not in discovered:
                person['reference_only']=True
        review['manual_review']=manual+departures+variants(people)
    stats['ranked']=len(people)
    roles=ROLES
    if identity is not None:
        roles=dict(ROLES)
        for person in people:
            roles.setdefault(person['title'].casefold(),person['concept'])
    corroboration(people,item['company_name'],domain,results,roles,source_host)
    def rank(person):
        concept=person['concept']
        index=PRIORITY.index(concept) if concept in PRIORITY else len(PRIORITY)
        return (function!='finance' and not concept.startswith(target),index//5, -person['evidence_score'], index, person['rank'], person['url'])
    if identity is None:
        people.sort(key=rank)
    else:
        people=apply_graph(people,observations,review['manual_review'],domain)
        people=identity_v2.order([identity_v2.finalize(person) for person in people])
    caps=identity_v2.CAPS if identity is not None else {'main':3}
    placed=Counter()
    dropped={}
    documents=[(r['url'],re.sub(r'\s+',' ',r['excerpt'])) for r in directories]
    found=addresses(domain,documents) if infer else {}
    signals=[]
    if infer:
        examples=staff+list(directory_examples(directories,domain,clean_name))
        examples.extend(table_examples(directories,domain,clean_name))
        signals=reconcile_patterns(format_signals(domain,found,results),named_patterns(examples,domain))
    external=defaultdict(set)
    for result in results if infer else ():
        host=source_host(result['url'])
        if not host or host==domain or domain=='linktr.ee' or domain+'.' in host or host.endswith('.'+domain):
            continue
        for match in ADDRESS.finditer(result['excerpt']):
            address=business_email(match[1],domain)
            if address:
                external[address].add(result['url'])
    rows=[]
    for person in people:
        section=person.get('section','main')
        if placed[section]>=caps[section]:
            stats['past_limit']+=1
            dropped[person['url']]='past_limit'
            continue
        email,refs=observed_roles(person,domain,documents)
        if person.get('ambiguous'):
            # No channel transfer between unresolved namesakes.
            email,refs='',[]
        phone=person.get('site_phone','')
        phone_refs=[person['phone_source']] if phone else []
        if person.get('site_email'):
            if email and email!=person['site_email']:
                dropped[person['url']]='email_conflict'
                continue
            email=person['site_email']
            refs=sorted(set(refs)|{person['site_source']})
        if email and mail_owners.get(email,set())-{person_key(person['name'])}:
            email,refs='',[]
        if mx in {'NO_MAIL_SERVICE','DOMAIN_NOT_FOUND'}:
            email,refs='',[]
        if identity is not None and section=='review':
            email,refs,phone,phone_refs='',[],'',[]
        if not (email or phone or person['url'] or identity is not None and person.get('site_source')):
            stats['no_channel']+=1
            dropped[person['url']]='no_channel'
            continue
        basis='direct' if email or phone else 'employer_profile' if person.get('site_source') else 'headline'
        if identity is not None and not (email or phone or person['url']):
            basis='employer_mention'
        if shortlist and identity is None and basis=='headline' and not person.get('headline'):
            # No promotion from mere repetitions of a profile or copied directory.
            if person['publisher_count']<2 or not (person.get('start') or 'employer' in person['source_kinds']):
                stats['withheld_without_headline']+=1
                continue
            basis='corroborated_position'
            stats[basis]+=1
        hypotheses=[] if email or not infer or person.get('ambiguous') else mail_hypotheses(person,domain,found,signals,people,mx)
        hypotheses=[h for h in hypotheses if not mail_owners.get(h['email'],set())-{person_key(person['name'])}]
        first,last=person['name'].split(' ',1)
        if infer and not email and not person.get('ambiguous') and mx not in {'DOMAIN_NOT_FOUND','NO_MAIL_SERVICE'}:
            occupied={local for other in people if other is not person for local in local_parts(other).values()}
            direct={}
            for rule,local in local_parts(person).items():
                address=local+'@'+domain
                if address not in external or local in occupied or address in mail_owners:
                    continue
                if rule not in {'first.last','firstlast','first_last','first-last','flast','f.last','last.first'}:
                    continue
                matching=[]
                for r in results:
                    if r['url'] not in external[address]:
                        continue
                    text=r.get('title','')+' '+r['excerpt']
                    for hit in ADDRESS.finditer(text):
                        if hit[1].casefold()!=address:
                            continue
                        nearby=text[max(0,hit.start()-120):hit.end()+120]
                        if (re.search(r'(?<!\w)'+re.escape(person['name'])+r'(?!\w)',nearby,re.I)
                                and not BAD_CONTEXT.search(nearby)):
                            matching.append(r['url'])
                            break
                if matching:
                    direct[address]=dict(email=address,basis='public_address_name_match',
                                         rule=rule,sources=sorted(set(matching)))
            if len(direct)==1:
                hypotheses=(list(direct.values())+[h for h in hypotheses if h['email'] not in direct])[:3]
        if identity is not None and section=='review':
            hypotheses=[]
        rows.append(dict(company_domain=domain,contact_first_name=first,contact_last_name=last,
            contact_job_title=person['title'],contact_linkedin_profile_url=person['url'],
            profile_evidence=person['evidence'],selection_basis=basis,contact_email_address=email,email_sources=refs,
            contact_phone_number=phone,phone_sources=phone_refs,email_hypotheses=hypotheses,
            identity_sources=person['identity_sources'],source_kinds=person['source_kinds'],
            evidence_score=person['evidence_score'],publisher_count=person['publisher_count'],
            adapters=person.get('adapters',[]),role_concept=person['concept'],
            email_origin='published' if email else 'none',
            mailbox='NOT_CHECKED',routing=mx,review='pending'))
        placed[section]+=1
        if identity is not None:
            rows[-1].update(identity_v2.row_fields(person,identity),section=section)
    if len({r['contact_phone_number'] for r in rows if r['contact_phone_number']})<sum(bool(r['contact_phone_number']) for r in rows):
        for row in rows:
            row.update(contact_phone_number='',phone_sources=[])
    extra={}
    if identity is not None:
        sections={key:[r for r in rows if r['section']==key] for key in caps if key!='main'}
        rows=[r for r in rows if r['section']=='main']
        extra=dict(sections=sections,identity_v2=identity.describe(),
                   diagnostics=identity_v2.outcomes(diagnostics,candidates,people,dict(main=rows,**sections),dropped))
    stats.update(returned=len(rows), published=sum(bool(r['contact_email_address']) for r in rows),
                 direct_lines=sum(bool(r['contact_phone_number']) for r in rows))
    return dict(id=item['id'],rows=rows,pages=len(pages),public_results=len(results),
                stages=dict(stats),withheld_without_headline=stats['withheld_without_headline'],**review,**extra)


def load_batches(discovery,ident,ledger):
    """Frozen result batches for one opaque company ID, validated and hashed."""
    batches={}
    for i in range(13):
        f=discovery/f'{ident}-{i}.json'
        if not f.exists():
            continue
        batch=read_json(f)
        if (not isinstance(batch,list) or len(batch)>10 or
            any(not isinstance(row,dict) or not {'url','title','excerpt'}<=row.keys()
                or not row.keys()<={'url','title','excerpt','date'}
                or any(not isinstance(row[key],str) or len(row[key])>20000
                       for key in ('url','title','excerpt')) for row in batch)):
            raise ValueError('Invalid result batch')
        batches[i]=batch
        ledger[f.name]=sha(f)
    return batches


def run(inputs,pages,discovery,mx_file,out,revision,adapters=None,*,enhanced=False,managed_method=None,control_method=None,identity=None):
    from .research_plan import METHODS
    method = managed_method or control_method
    if method and (method not in METHODS or (managed_method and control_method) or adapters):
        raise ValueError('Select one five-search replay without adapter inputs')
    cohort=read_json(inputs)
    items=cohort['items']
    if (not 1<=len(items)<=100 or len({r['id'] for r in items})!=len(items) or
        any(set(r)!={'id','company_name','company_domain'} or not re.fullmatch('[0-9a-f]{24}',r['id']) for r in items)):
        raise ValueError('Expected company-only cohort with unique opaque IDs')
    if not re.fullmatch('[0-9a-f]{40}',revision):
        raise ValueError('Full source revision required')
    corpus=read_json(pages)
    routing=read_json(mx_file)
    agreed=consensus(adapters,inputs,pages) if adapters else {}
    adapter_hashes={engine:sha(adapters/engine/(engine+'.json')) for engine in ('openleads','dataforge')} if adapters else {}
    predictions=[]
    ledger={}
    for item in items:
        ident=item['id']
        batches=load_batches(discovery,ident,ledger)
        results=[row for i in sorted(batches) for row in batches[i]]
        status=routing.get(item['company_domain'],{}).get('status','UNKNOWN')
        if status not in {'UNKNOWN','DOMAIN_NOT_FOUND','NO_MAIL_SERVICE','MX_PRESENT'}:
            raise ValueError('Unrecognized DNS state')
        pages_for_company=corpus.get(ident,[])
        if identity and any('pdf_base64' in page for page in pages_for_company):
            from .reconcile_v2 import decode_pages
            pages_for_company=decode_pages(pages_for_company,item['company_name'],item['company_domain'])
        if not method:
            prediction=recover(item,pages_for_company,results,status,adapter_records=agreed.get(ident,()),enhanced=enhanced,identity=identity)
        elif item['company_domain']=='linktr.ee':
            prediction=dict(id=ident,rows=[],pages=len(pages_for_company),search={'failure':'shared_domain'})
        else:
            from .find_contacts import project,validate
            from .search_manager import managed
            company,domain=item['company_name'],item['company_domain']
            routing=dict(status=status,mailbox='NOT_CHECKED')
            if managed_method:
                prediction=managed(company,domain,pages_for_company,providers=['parallel'],
                    fetch=None,index=None,method=method,enhanced=enhanced,research=True,
                    routing=routing,budget=5,frozen=batches,identity=identity)
            else:
                validate(company,domain,pages_for_company)
                selected=[r for i in METHODS[method] for r in batches.get(i,())]
                prediction=project(company,domain,pages_for_company,selected,routing,research=True,enhanced=enhanced,identity=identity)
                prediction['search']=dict(failure=None if set(METHODS[method])<=batches.keys() else 'missing_batch')
            prediction['id']=ident
        predictions.append(prediction)
    write_private(out,dict(mode='public_search_replay',commit=revision,input_sha256=sha(inputs),
        reference_sha256=cohort['reference_sha256'],corpus_sha256=sha(pages),routing_sha256=sha(mx_file),
        results_sha256=ledger,adapter_sha256=adapter_hashes,predictions=predictions,
        **({'review_version':'review-v2'} if enhanced else {}),
        **({'method':method,'managed':bool(managed_method)} if method else {}),
        **({'identity_v2':identity.describe()} if identity is not None else {})))
    freeze(out,out.with_suffix('.freeze.json'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('inputs','pages','discovery','mx_file','out'):
        parser.add_argument(key,type=Path)
    parser.add_argument('--enhanced',action='store_true')
    from .research_plan import METHODS
    comparison=parser.add_mutually_exclusive_group()
    comparison.add_argument('--managed-method',choices=METHODS,help='Replay the manager on the five frozen Parallel batches')
    comparison.add_argument('--control-method',choices=METHODS,help='Replay the original finder with the same five batches')
    parser.add_argument('--adapters',type=Path)
    parser.add_argument('--revision',required=True)
    from .identity_v2 import add_arguments, from_arguments
    add_arguments(parser)
    args=vars(parser.parse_args())
    args['identity']=from_arguments(parser,args.pop('identity_v2'),args.pop('title'),args.pop('title_match'),
                                    args.pop('title_taxonomy'),'finance')
    run(**args)


if __name__=='__main__':
    main()
