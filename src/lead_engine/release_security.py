"""Fail-closed exact-component dependency review; never suppress scanner records."""
import argparse
import hashlib
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

SEVERITIES={'UNKNOWN','LOW','MEDIUM','HIGH','CRITICAL'}
CLOSED={'mitigated','not_applicable','risk_accepted'}
REQUIRED=('description','runtime_necessity','affected_function','reachability',
          'untrusted_input_path','attacker_prerequisites','controls','impact',
          'residual_risk','confidence','reviewer','evidence_ref')


def valid_advisory(url):
    try:
        p=urlsplit(url)
        return p.scheme=='https' and bool(p.hostname) and not p.username and not p.password
    except (ValueError,TypeError):return False


def disposition(review,severity,today):
    if not review or review.get('severity')!=severity:return 'unresolved'
    result=review.get('disposition')
    if result in {'mandatory_remediation','unresolved'}:return result
    if result not in CLOSED:return 'unresolved'
    if not all(isinstance(review.get(k),str) and review[k].strip() for k in REQUIRED):return 'unresolved'
    sources=review.get('advisories')
    if not isinstance(sources,list) or not sources or not all(valid_advisory(x) for x in sources):return 'unresolved'
    try:
        reviewed=date.fromisoformat(review['reviewed_on'])
        expires=date.fromisoformat(review['review_expires'])
    except (ValueError,TypeError,KeyError):return 'unresolved'
    if not reviewed<=today<expires or (expires-reviewed).days>90:return 'unresolved'
    if result=='risk_accepted':
        approval=review.get('owner_approval')
        if not isinstance(approval,dict) or not all(isinstance(approval.get(k),str) and approval[k].strip() for k in ('decision_ref','approved_by','approved_on')):return 'unresolved'
        try:approved=date.fromisoformat(approval['approved_on'])
        except (ValueError,TypeError):return 'unresolved'
        if not reviewed<=approved<=today:return 'unresolved'
    return result


def assess(scan,registry,*,today=None):
    today=today or date.today()
    if not isinstance(scan.get('Results'),list) or not scan['Results']:raise ValueError('Missing scanner results')
    if registry.get('schema_version')!=1 or not isinstance(registry.get('reviews'),list):raise ValueError('Invalid registry')
    reviews={}
    for review in registry['reviews']:
        identity=tuple(review.get(k) for k in ('target','id','package','installed'))
        if not all(isinstance(x,str) and x for x in identity) or identity in reviews:raise ValueError('Ambiguous review identity')
        reviews[identity]=review
    components={}
    for result in scan['Results']:
        target=result.get('Target')
        if not isinstance(target,str) or not target:raise ValueError('Missing scan target')
        for item in result.get('Vulnerabilities') or []:
            identity=(target,item.get('VulnerabilityID'),item.get('PkgName'),item.get('InstalledVersion'))
            severity=item.get('Severity')
            if not all(isinstance(x,str) and x.strip() for x in identity) or severity not in SEVERITIES:raise ValueError('Malformed component')
            if identity in components:
                if components[identity]['severity']!=severity:raise ValueError('Conflicting scanner severity')
                continue
            components[identity]={'target':target,'id':identity[1],'package':identity[2],'installed':identity[3],
                'severity':severity,'fixed':item.get('FixedVersion') or None,
                'disposition':disposition(reviews.get(identity),severity,today)}
    rows=sorted(components.values(),key=lambda x:(x['id'],x['target'],x['package'],x['installed']))
    blockers=[r for r in rows if r['disposition'] not in CLOSED]
    return {'as_of':today.isoformat(),'unique_identifiers':len({r['id'] for r in rows}),
            'affected_components':len(rows),'unresolved_components':len(blockers),
            'severe_blockers':sum(r['severity'] in {'HIGH','CRITICAL'} for r in blockers),
            'release_allowed':not blockers,'components':rows}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('scan');p.add_argument('registry');p.add_argument('output')
    a=p.parse_args()
    scan=Path(a.scan).read_bytes();registry=Path(a.registry).read_bytes()
    result=assess(json.loads(scan),json.loads(registry))
    result['scan_sha256']=hashlib.sha256(scan).hexdigest()
    result['registry_sha256']=hashlib.sha256(registry).hexdigest()
    Path(a.output).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='components'}))
    if not result['release_allowed']:raise SystemExit('Release blocked: unresolved dependency review')


if __name__=='__main__':main()
