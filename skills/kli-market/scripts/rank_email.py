"""Rank private, evidence-backed work-email hypotheses without mailbox probing."""
import json,re,sys
from collections import defaultdict
from datetime import date
from urllib.parse import urlsplit
from direct import forms,token
from sources import host

BLOCKED=set('info sales hello reception enquiries office orders finance accounts contact hr jobs support admin team legal privacy ceo cfo mail marketing export'.split())
RULES=set(forms('Example','Person'))
BAD=('shared','suppressed','ambiguous','predicted','restricted','wrong_employer','placeholder')
QUALITY={'employer':4,'official_trade':3,'independent_trade':3,'directory':2,'unknown':1,'aggregate':0}
SCOPES={'current_exact':2,'trading':2,'historical_active':1}

def family(x):
    return x.get('origin_family') or urlsplit(x['source']).hostname.lower().removeprefix('www.')
def document(x):
    return x.get('document_id') or x['source']
def quality(x):
    return QUALITY.get(x.get('source_type','unknown'),1)
def dated(x):
    try:return date.fromisoformat(x.get('published_on','')).toordinal()
    except (ValueError,TypeError):return 0
def share(x):
    v=x.get('format_share')
    return float(v) if isinstance(v,(int,float)) and not isinstance(v,bool) and 0<=v<=100 else 0


def https(url):
    try:
        p=urlsplit(url)
        return p.scheme=='https' and bool(p.hostname) and not p.username and not p.password
    except (ValueError,TypeError):return False

def name(x):
    return token(x['first']),token(x['last'])

def eligible(x):
    return x.get('reviewed') is True and not any(x.get(k) for k in BAD)

def ranked(data):
    """Inputs must be reviewed by a researcher; output is not contact verification."""
    try:domain=host(data['domain'])
    except (KeyError,ValueError,TypeError):return []
    dns=data.get('mx_result','unresolved')
    scope=data.get('domain_scope','current_exact')
    if scope not in SCOPES:return []
    if scope=='historical_active' and data.get('current_mail_use_reviewed') is not True:return []
    if (data.get('domain_reviewed') is not True or not https(data.get('domain_source',''))
        or dns in ('NXDOMAIN','null MX')):return []
    if dns not in ('MX present','unresolved','no explicit MX','review alias'):return []
    occupied={x.strip().lower() for x in data.get('occupied',[])}
    samples=[];owners=defaultdict(set);known_current_people=set()
    for x in data.get('examples',[]):
        # Even rejected or shared samples can reveal an occupied alias. Never use as training.
        raw=x.get('email','').strip().lower()
        if raw.count('@')==1 and raw.rsplit('@',1)[1]==domain:occupied.add(raw)
        if not eligible(x) or not https(x.get('source','')):continue
        era=x.get('era','current')
        if era not in ('current','historical','undated') or (era=='current' and x.get('stale')):continue
        email=x['email'].strip().lower()
        if email.count('@')!=1:continue
        local,mailhost=email.split('@')
        if mailhost!=domain or local in BLOCKED:continue
        k=name(x)
        if not all(k) or len(k[1])<2:continue
        owners[email].add(k);occupied.add(email)
        if era=='current':known_current_people.add(k)
        matches={rule for rule,val in forms(x['first'],x['last']).items() if local==val}
        samples.append((x,k,email,era,matches))
    # Only public company-level format descriptions are weak signals, never
    # unnamed broker predictions, individual broker records, or training pairs.
    hints=[]
    for h in data.get('pattern_hints',[]):
        if (eligible(h) and h.get('kind')=='public_company_format'
            and h.get('domain','').lower()==domain and h.get('rule') in RULES
            and https(h.get('source',''))):
            hints.append(h)
    result=[];seen_targets=set();target_keys=defaultdict(set)
    for t in data.get('targets',[]):
        if t.get('target_id'):target_keys[name(t)].add(t['target_id'])
    for t in data.get('targets',[]):
        if (not eligible(t) or t.get('stale') or t.get('full_name_reviewed') is not True
            or t.get('identity_status') not in ('current','probable')
            or not https(t.get('role_source','')) or t.get('published_email')):continue
        k=name(t)
        if k in known_current_people or k in seen_targets or len(target_keys[k])>1 or not all(k) or len(k[1])<2:continue
        seen_targets.add(k)
        # A conflicting/unknown-format reviewed example lowers confidence,
        # not evidence quality. Never train on an ambiguous address owner.
        pool=[(x,person,email,era,match) for x,person,email,era,match in samples
              if person!=k and len(owners[email])==1]
        current=[p for p in pool if p[3]=='current']
        cur_conflict=any(len(p[4])!=1 for p in current)
        cur_rules=set().union(*(p[4] for p in current)) if current else set()
        cur_conflict=cur_conflict or len(cur_rules)>1 or any(len(v)>1 for v in owners.values())
        candidates={}
        for rule,local in forms(t['first'],t['last']).items():
            address=local+'@'+domain
            if (not local or local in BLOCKED or address in occupied
                or len(local)>64 or len(address)>254):continue
            groups={era:[p for p in pool if p[3]==era and rule in p[4]]
                    for era in ('current','historical','undated')}
            c=len({p[1] for p in groups['current']})
            h=len({p[1] for p in groups['historical']})
            u=len({p[1] for p in groups['undated']})
            rule_hints=[v for v in hints if v['rule']==rule]
            hint_sources={v['source'] for v in rule_hints}
            hint_families={family(v) for v in rule_hints}
            if not (c or h or u or hint_sources):continue
            # Compound given names need demonstrated syntax, not a blind rule.
            if re.search(r'[-\s]',t['first'].strip()) and rule=='flast':
                if not any(re.search(r'[-\s]',p[0]['first'].strip())
                           for g in groups.values() for p in g):continue
            current_sources={p[0]['source'] for p in groups['current']}
            current_docs={document(p[0]) for p in groups['current']}
            current_families={family(p[0]) for p in groups['current']}
            evidence_quality=max((quality(p[0]) for p in groups['current']),default=0)
            any_quality=max((quality(p[0]) for g in groups.values() for p in g),default=0)
            current_date=max((dated(p[0]) for p in groups['current']),default=0)
            historical_date=max((dated(p[0]) for p in groups['historical']),default=0)
            all_sources={p[0]['source'] for g in groups.values() for p in g}|hint_sources
            # Distinct people with ambiguous rule matches cannot establish a strong convention.
            exact_current={p[1] for p in groups['current'] if p[4]=={rule}}
            strong=bool(t['identity_status']=='current' and dns=='MX present' and
                        scope!='historical_active' and not cur_conflict and len(exact_current)>=2 and
                        (len(exact_current)>=3 or len(current_docs)>=2))
            caveats=['Mailbox existence and deliverability unverified']
            if cur_conflict:caveats.append('Current examples include competing or exceptional formats')
            if any(p[3]!='current' and p[4] and rule not in p[4] for p in pool):
                caveats.append('Older or undated examples also show other formats')
            if c and len(current_docs)==1:caveats.append('Current samples from one document')
            if c and len(current_families)==1:caveats.append('Current samples from one source family')
            if scope=='historical_active':caveats.append('Historical alias with documented current mail use; weaker domain scope')
            if c==2:caveats.append('Only two current people; strict person holdout has insufficient training examples')
            if h or u:caveats.append('Historical or undated pattern support; may have changed')
            if hint_sources:caveats.append('Public company-level format hint; not a reviewed named pair')
            if not c:caveats.append('No reviewed current named example for this rule')
            if t['identity_status']!='current':caveats.append('Current employer or role not fully confirmed')
            if dns!='MX present':caveats.append('Mail routing not confirmed')
            # Heuristic priority, not a calibrated probability. Deduplicate addresses.
            # Favour contemporary named observations, then corroboration,
            # source quality, dated evidence and independent weak hints.
            # Reported format prevalence is a final weak tie-break, not probability.
            priority=(int(strong),SCOPES[scope],int(dns=="MX present"),int(t["identity_status"]=="current"),c,evidence_quality,len(current_families),len(current_docs),
                      current_date,u,h,any_quality,historical_date,len(hint_families),
                      max((share(v) for v in rule_hints),default=0))
            record=dict(name=t['first']+' '+t['last'],address=address,pattern=rule,
                        tier='P0.3B' if strong else 'P0.3C',
                        status='PREDICTED - NOT VERIFIED',identity_status=t['identity_status'],
                        target_id=t.get('target_id'),domain_scope=scope,
                        role_source=t['role_source'],domain_source=data['domain_source'],mx_result=dns,
                        current_people=c,historical_people=h,undated_people=u,
                        current_sources=sorted(current_sources),sources=sorted(all_sources),
                        current_source_families=len(current_families),current_documents=len(current_docs),
                        hint_source_families=len(hint_families),ranking_evidence=list(priority),caveats=caveats)
            if address not in candidates or priority>candidates[address][0]:
                candidates[address]=(priority,record)
        ordered=sorted(candidates.values(),key=lambda x:(tuple(-v for v in x[0]),x[1]['pattern'],x[1]['address']))
        result.extend(dict(record,rank=i+1) for i,(_,record) in enumerate(ordered[:3]))
    # Do not recommend ambiguous collisions between different target names.
    keys=defaultdict(set)
    for r in result:keys[r['address']].add(token(r['name']))
    clean=[r for r in result if len(keys[r['address']])==1]
    per_person=defaultdict(int)
    for r in clean:
        per_person[r['name']]+=1;r['rank']=per_person[r['name']]
    return clean

def ranked_many(datasets):
    """Use explicit stable target IDs for global three-candidate caps. Never pool domains."""
    owners=defaultdict(set);published=set();blocked=set();results=[]
    for d in datasets:
        for t in d.get('targets',[]):
            i=t.get('target_id')
            if not isinstance(i,str) or not i.strip():raise ValueError('target_id required for cross-domain ranking')
            if not isinstance(t.get('employer_id'),str) or not t['employer_id'].strip():raise ValueError('employer_id required')
            owners[i].add(t['employer_id'])
            if (t.get('published_email') and d.get('domain_reviewed') is True
                and d.get('domain_scope','current_exact') in ('current_exact','trading')):published.add(i)
            if any(t.get(flag) for flag in BAD) or t.get('stale') or t.get('identity_status')=='former':blocked.add(i)
        results.extend(ranked(d))
    if any(len(v)!=1 for v in owners.values()):raise ValueError('target paired with conflicting employers')
    by_address=defaultdict(set)
    for r in results:by_address[r['address']].add(r['target_id'])
    by_target=defaultdict(dict)
    for r in results:
        i=r['target_id']
        if i in published or i in blocked or len(by_address[r['address']])>1:continue
        old=by_target[i].get(r['address'])
        if old is None or r['ranking_evidence']>old['ranking_evidence']:by_target[i][r['address']]=r
    out=[]
    for i,rs in sorted(by_target.items()):
        best=sorted(rs.values(),key=lambda r:(tuple(-v for v in r['ranking_evidence']),r['address']))[:3]
        out.extend(dict(r,rank=j+1) for j,r in enumerate(best))
    return out

if __name__=='__main__':
    with open(sys.argv[1],encoding='utf-8') as f:d=json.load(f)
    print(json.dumps(ranked_many(d['domains']) if 'domains' in d else ranked(d),indent=2))
