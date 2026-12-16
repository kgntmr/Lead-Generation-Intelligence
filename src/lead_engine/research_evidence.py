"""Support for pending research. Nothing here issues accepted graph claims."""
from collections import defaultdict
import hashlib
import re
from urllib.parse import urlsplit

from .email_patterns import business_email, token, variants
from .titles import normalized


def employer_key(value):
    text = normalized(value.replace('&', ' and ').replace("'", '').replace('’', ''))
    text = re.sub(r'\s+(?:(?:ltd|limited|plc|dac|teoranta)\s*)+$', '', text)
    return ' '.join(token(part) for part in text.split())


def person_key(value):
    return tuple(token(p) for p in value.split())


def family(host):
    parts = host.split('.')
    size = 3 if '.'.join(parts[-2:]) in {'co.uk','org.uk','com.au','gov.ie'} else 2
    return '.'.join(parts[-size:])


def source_kind(url, domain):
    p = urlsplit(url)
    host = (p.hostname or '').removeprefix('www.')
    if host == 'linkedin.com' or host.endswith('.linkedin.com'):
        return 'profile'
    if p.path.lower().endswith('.pdf'):
        return 'pdf'
    if host == domain:
        return 'employer'
    if re.search(r'/(?:news|press|article|business)/', p.path, re.I):
        return 'news'
    return 'directory'


def corroboration(people, company, domain, results, roles, source_host):
    """Count evidence once per publisher and excerpt, at the same employer and role."""
    documents = []
    for r in results:
        host = source_host(r['url'])
        if not host or family(host) == 'linkedin.com':
            continue
        text = ' '.join((r.get('title','')+' '+r['excerpt']).replace('**','').split())
        documents.append((r['url'], host, text))
    company_label = employer_key(company)
    for person in people:
        evidence = set()
        if person.get('url') and not person.get('reference_only'):
            evidence.add(person['url'])
        for key in ('site_source', 'phone_source'):
            if person.get(key):
                evidence.add(person[key])
        seen = {family(source_host(u)) for u in evidence}
        excerpts = set()
        labels = [re.escape(label) for label, concept in roles.items() if concept == person['concept']]
        role = re.compile(r'(?<!\w)(?:'+'|'.join(labels)+r')(?!\w)',re.I)
        name = re.compile(r'(?<!\w)'+re.escape(person['name'])+r'(?!\w)',re.I)
        for url,host,text in documents:
            publisher = family(host)
            if publisher in seen:
                continue
            for match in name.finditer(text):
                local = text[max(0,match.start()-120):match.end()+120]
                if host != domain and (' '+company_label+' ') not in (' '+employer_key(local)+' '):
                    continue
                near = text[max(0, match.start()-48):match.end()+48]
                if re.search(r'\b(former|left|previously|retired|resigned|ex|deputy|assistant)\b',near,re.I):
                    continue
                if not role.search(near):
                    continue
                digest = hashlib.sha256(normalized(near).encode()).hexdigest()
                if digest not in excerpts:
                    excerpts.add(digest)
                    seen.add(publisher)
                    evidence.add(url)
                break
        score = 30 + 15*bool(person['url']) + 20*bool(person.get('site_source') or person.get('phone_source'))
        score += 5*bool(person.get('start')) + min(25, 12*max(0,len(seen)-1))
        person.update(evidence_score=score, identity_sources=sorted(evidence),
                      source_kinds=sorted({source_kind(u,domain) for u in evidence}),
                      publisher_count=len(seen))


def named_patterns(staff, domain):
    """One vote per unambiguous directory person, including compact conventions."""
    observed = defaultdict(set)
    owners = defaultdict(set)
    refs = defaultdict(set)
    for p in staff:
        address = business_email(p.get('site_email'), domain)
        if not address:
            continue
        name = person_key(p['name'])
        owners[address].add(name)
        observed[name].add(address)
        refs[address].add(p['site_source'])
    support = defaultdict(set)
    for name, emails in observed.items():
        if len(emails) != 1:
            continue
        email = next(iter(emails))
        if len(owners[email]) != 1:
            continue
        options = [k for k,v in variants(name[0], ''.join(name[1:])).items() if v == email.split('@')[0]]
        if len(options) == 1:
            support[options[0]].add(email)
    total = sum(map(len,support.values()))
    for rule, emails in support.items():
        if len(emails) >= 2 and len(emails)*2 > total:
            yield dict(rule=rule, score=min(16, 5*len(emails)), site_examples=len(emails),
                       report_count=0, sources=sorted({url for e in emails for url in refs[e]}),
                       consistency=round(len(emails)/total,3), named_employees=len(emails))


def reconcile_patterns(signals, learned):
    best = {s['rule']:s.copy() for s in signals}
    for pattern in learned:
        rule = pattern['rule']
        previous = best.get(rule, {})
        best[rule] = {**pattern, 'score':max(pattern['score'],previous.get('score',0)),
                      'sources':sorted(set(pattern['sources']+previous.get('sources',[]))),
                      'report_count':previous.get('report_count',0)}
    # A majority among identified employees outranks third-party templates.
    return sorted(best.values(), key=lambda s:(-s.get('named_employees',0),-s['score'],s['rule']))


def directory_examples(directories, domain, clean_name):
    """Learn from non-target staff cards too. Bound the evidence to a single entry."""
    pattern = re.compile(r'(?<![\w.%+-])([a-z0-9._+-]{1,64}@'+re.escape(domain)+r')(?![\w.-])',re.I)
    for doc in directories:
        lines = [s.strip(' *#\t') for s in doc['excerpt'].splitlines() if s.strip()][:600]
        for i, line in enumerate(lines):
            if len(line)>90:
                continue
            name = clean_name(line)
            if not name or len(name.split()) != 2 or name != line:
                continue
            first, last = name.split()
            if not first[0].isupper() or not last[0].isupper():
                continue
            # A single adjacent email or one intervening job-title line.
            for field in lines[i+1:i+3]:
                if len(field)>280:
                    break
                values = {a.lower() for a in pattern.findall(field)}
                if values:
                    if len(values)==1:
                        email=next(iter(values))
                        if email.split('@')[0] in variants(first,last).values():
                            yield dict(name=name,site_email=email,site_source=doc['url'])
                    break
                if not re.search(r'\b(?:manager|director|sales|officer|engineer|executive|specialist|advisor|assistant|controller)\b',field,re.I):
                    break


def table_examples(directories, domain, clean_name):
    """Read adjacent name and email cells. Ignore disagreeing display and mailto values."""
    for doc in directories:
        for line in doc['excerpt'].splitlines()[:600]:
            if '|' not in line or len(line)>1200:
                continue
            cells=[s.strip(' *') for s in line.strip().strip('|').split('|')]
            if len(cells)<2:
                continue
            name=clean_name(cells[0])
            if not name or len(name.split())!=2 or name!=cells[0]:
                continue
            for field in cells[1:3]:
                if '@' not in field:
                    continue
                link=re.fullmatch(r'\[([^\]]+)\]\(mailto:([^)]+)\)',field,re.I)
                if link and link[1].casefold()!=link[2].casefold():
                    break
                email=business_email(link[1] if link else field,domain)
                if email and email.split('@')[0] in variants(*name.split()).values():
                    yield dict(name=name,site_email=email,site_source=doc['url'])
                break
