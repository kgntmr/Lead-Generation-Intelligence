"""Offline screening of manually reviewed professional mailbox examples."""
import re, json, sys, unicodedata
from urllib.parse import urlsplit

def token(s):
    return re.sub('[^a-z0-9]','',unicodedata.normalize('NFKD',s.casefold()))

def forms(first,last):
    a,b=token(first),token(last)
    if not a or len(b)<2:return {}
    parts=[token(x) for x in re.split(r'[-\s]+',first.strip())]
    if not all(parts):return {}
    initials=''.join(x[0] for x in parts)
    return {'first.last':a+'.'+b,'flast':initials+b,'firstlast':a+b,'first_last':a+'_'+b,'first-last':a+'-'+b,'f.last':a[0]+'.'+b,'first':a,'last':b,'firstl':a+b[0]}

def propose(data):
    domain=data['domain'].lower()
    if not re.fullmatch('[a-z0-9.-]+[.][a-z]{2,}',domain):return []
    blocked=set('info sales hello reception enquiries office orders finance accounts contact hr jobs support admin team legal privacy ceo cfo mail marketing export'.split())
    used={x.lower() for x in data.get('occupied',[])}
    compound=set(); people={}; owners={}; evidence=set()
    for x in data['examples']:
        address=x['email'].strip().lower()
        used.add(address)
        local,_,host=address.partition('@')
        if host!=domain or local in blocked or x.get('reviewed') is not True:continue
        if x.get('era','current')!='current' or any(x.get(k) for k in ('stale','shared','suppressed','ambiguous','predicted','restricted','wrong_employer','placeholder')):continue
        url=urlsplit(x['source'])
        if url.scheme!='https' or not url.hostname:continue
        name=(token(x['first']),token(x['last']))
        rules=[k for k,v in forms(x['first'],x['last']).items() if v==local]
        if len(rules)!=1:return []
        if re.search(r'[-\s]',x['first'].strip()):compound.add(name)
        people.setdefault(name,set()).add(rules[0])
        owners.setdefault(address,set()).add(name)
        evidence.add(x['source'])
    rules=set().union(*people.values())
    if len(people)<2 or len(rules)!=1 or any(len(n)!=1 for n in owners.values()):return []
    rule=rules.pop()
    result=[]
    for p in data['targets']:
        if not p.get('role_source','').startswith('https://') or p.get('reviewed') is not True:continue
        if any(p.get(k) for k in ('stale','suppressed','ambiguous','restricted','wrong_employer','placeholder','shared','predicted')):continue
        if not urlsplit(p['role_source']).hostname:continue
        if re.search(r'[-\s]',p['first'].strip()) and len(compound)<2:continue
        if (token(p['first']),token(p['last'])) in people:continue
        local=forms(p['first'],p['last']).get(rule)
        if not local or local in blocked or local+'@'+domain in used:continue
        result.append(dict(name=p['first']+' '+p['last'],address=local+'@'+domain,role_source=p['role_source'],pattern=rule,examples=len(people),sources=sorted(evidence),status='PREDICTED - NOT VERIFIED'))
    return [r for r in result if sum(t['address']==r['address'] for t in result)==1]
if __name__=='__main__':
    print(json.dumps(propose(json.load(open(sys.argv[1]))),indent=2))

def holdout(domain,examples):
    """Hide all records for each person. Evaluate only reviewed published pairs."""
    pairs={}
    for x in examples:
        if x.get('reviewed') is not True or any(x.get(k) for k in ('stale','shared','suppressed','ambiguous','predicted','restricted','wrong_employer','placeholder')):continue
        if not x['email'].lower().endswith('@'+domain.lower()):continue
        key=(token(x['first']),token(x['last']))
        pairs.setdefault(key,[]).append(x)
    counts=dict(exact=0,wrong=0,abstained=0)
    for key,group in pairs.items():
        x=group[0]
        training=[v for k,g in pairs.items() if k!=key for v in g]
        target=dict(first=x['first'],last=x['last'],role_source=x['source'],reviewed=True)
        ans=propose(dict(domain=domain,examples=training,targets=[target]))
        outcome='abstained' if not ans else 'exact' if {v['email'].lower() for v in group}=={ans[0]['address']} else 'wrong'
        counts[outcome]+=1
    return counts
