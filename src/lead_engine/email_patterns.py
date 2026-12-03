"""Company-specific naming conventions, learned only from reviewed observations.

No network, no generic address guessing. Scores are ordinal, not probabilities.
The caller must establish the exact employer and current domain before use.
"""
from collections import defaultdict
import re,unicodedata
from .enrichment import named_email,GENERIC

EXCLUDED=GENERIC|{'finance','accounting','operations','management','billing','payroll','recruitment','jobs','webmaster','postmaster','abuse','security','noreply','no-reply','do-not-reply','donotreply','newsletter','notifications','automated','mail','team','press','media','customerservice','ceo','cfo','director','manager'}

def person_token(value):
    return ''.join(ch for ch in unicodedata.normalize('NFKC',value).casefold() if ch.isalnum())

def token(value,hyphen=False):
    val=unicodedata.normalize('NFKD',value.casefold().replace('ø','o').replace('ł','l').replace('æ','ae').replace('œ','oe').replace('đ','d'))
    val=''.join(c for c in val if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9-]' if hyphen else r'[^a-z0-9]','',val).strip('-')

def variants(first,last):
    if not isinstance(first,str) or not isinstance(last,str) or len(first)>100 or len(last)>100:return {}
    f,l=token(first),token(last)
    if not f or len(l)<2:return {}
    def rules(f,l):
        return {'first.last':f+'.'+l,'firstlast':f+l,'first_last':f+'_'+l,
                'first-last':f+'-'+l,'f.last':f[0]+'.'+l,'flast':f[0]+l,
                'first.l':f+'.'+l[0],'firstl':f+l[0],'last.first':l+'.'+f,
                'lastf':l+f[0],'first':f,'last':l}
    out=rules(f,l);fh,lh=token(first,True),token(last,True)
    if (fh,lh)!=(f,l) and fh and len(lh)>=2:
        out.update({k+':keep-hyphen':v for k,v in rules(fh,lh).items() if v!=out[k]})
    # Structured compound given names may publish only their first token.
    # A convention is learned only when it uniquely explains observed examples.
    parts=first.split()
    if len(parts)>1:
        short=token(parts[0])
        if short and short!=f:
            out.update({k+':first-token':v for k,v in rules(short,l).items() if v!=out[k]})
        middle=''.join(token(p)[:1] for p in parts[1:])
        if short and middle:
            out.update({k+':middle-initials':v for k,v in rules(short+middle,l).items() if v!=out[k] and v not in out.values()})
    return out

def business_email(value,domain):
    if not isinstance(value,str) or not isinstance(domain,str):return None
    address=named_email(value,domain)
    if not address:return None
    local=address.split('@')[0]
    if local in EXCLUDED or re.fullmatch(r'(?:no[._-]?reply|do[._-]?not[._-]?reply|notifications?|automated)(?:[._-]?\d+)?',local,re.I):return None
    return address

def learn(examples,domain,exclude_person=None):
    """Examples must be current, observed, reviewed and scoped to one employer.

    Each name/address identity counts once. Documents with identical content
    cannot establish independent corroboration across publishers. Ambiguous
    rule matches do not contribute to any pattern.
    """
    by_person=defaultdict(list)
    for e in examples:
        if e['person_id']==exclude_person or not business_email(e['email'],domain):continue
        by_person[e['person_id']].append(e)
    distinct={}
    # Multiple source-scoped records for an identical name or mailbox are
    # not independent employees; abstain rather than merge identities.
    names=defaultdict(set);addresses=defaultdict(set)
    for pid,rows in by_person.items():
        for r in rows:
            names[(person_token(r['first']),person_token(r['last']))].add(pid)
            addresses[r['email']].add(pid)
    for pid,rows in by_person.items():
        if len({r['email'] for r in rows})!=1 or len({(r['first'],r['last']) for r in rows})!=1:continue
        r=rows[0]
        if len(names[(person_token(r['first']),person_token(r['last']))])!=1 or len(addresses[r['email']])!=1:continue
        distinct[pid]=rows
    grouped=defaultdict(list)
    for pid,rows in distinct.items():
        r=rows[0];local=r['email'].split('@')[0]
        matching=[k for k,v in variants(r['first'],r['last']).items() if v==local]
        if len(matching)==1:grouped[matching[0]].extend(rows)
    out=[]
    for rule,rows in grouped.items():
        people={r['person_id'] for r in rows}
        if len(people)<2:continue
        # A family contributes at most once; a repeated content hash cannot
        # create another independent family. Syndication beyond exact hashes
        # remains a limitation, not an independence guarantee.
        families=set();hashes=set()
        for r in sorted(rows,key=lambda x:(x['origin_family'],x['snapshot_hash'],x['claim_id'])):
            if r['snapshot_hash'] in hashes:continue
            families.add(r['origin_family']);hashes.add(r['snapshot_hash'])
        consistency=len(people)/len(distinct)
        confidence='strong' if len(people)>=3 and len(families)>=2 and consistency>=.75 else 'weak' if consistency>=.5 else 'insufficient'
        if confidence=='insufficient':continue
        out.append({'domain':domain,'pattern':rule,'support_count':len(people),'independent_origin_families':sorted(families),
                    'distinct_documents':len(hashes),'consistency':round(consistency,4),'contradictory_examples':len(distinct)-len(people),
                    'confidence':confidence,'evidence_ids':sorted({r['claim_id'] for r in rows}|{r['role_id'] for r in rows}),
                    'latest_observed_at':max(r['observed_at'] for r in rows),'evidence_urls':sorted({r['url'] for r in rows if r.get('url')}),'distinct_employees':len(people),'independent_source_count':len(families)})
    return sorted(out,key=lambda r:(r['confidence']!='strong',-r['support_count'],-r['consistency'],r['pattern']))

def generate(first,last,domain,patterns,occupied,limit=3):
    if type(limit) is not int or not 1<=limit<=3:raise ValueError('Candidate limit must be 1–3')
    out={}
    for p in patterns:
        if p['domain']!=domain or p['confidence'] not in {'strong','weak'}:continue
        local=variants(first,last).get(p['pattern'])
        address=business_email(local+'@'+domain,domain) if local else None
        if not address or address in occupied:continue
        candidate={'email':address,'classification':'INFERRED_STRONG_PATTERN' if p['confidence']=='strong' else 'INFERRED_WEAK_PATTERN',
                   'status':'inferred','mailbox_verification':'NOT_CHECKED','pattern':p['pattern'],'pattern_confidence':p['confidence'],
                   'pattern_evidence_ids':p['evidence_ids'],'support_count':p['support_count'],'consistency':p['consistency'],
                   'origin_families':p['independent_origin_families'],'name_transformation':p['pattern'],'conflicts':[]}
        out.setdefault(address,candidate)
    return list(out.values())[:limit]
