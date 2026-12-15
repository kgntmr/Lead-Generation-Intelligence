"""Optional domain-only MX diagnostics over HTTPS. No mailbox or SMTP calls."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from .mail_routing import valid_domain
from .contact_benchmark import write_private


def interpret(domain, data):
    if not valid_domain(domain) or not isinstance(data, dict):
        return 'UNKNOWN'
    q = data.get('Question')
    if not isinstance(q, list) or len(q)!=1 or not isinstance(q[0],dict):
        return 'UNKNOWN'
    if (str(q[0].get('name')).lower().rstrip('.')!=domain or q[0].get('type')!=15
            or data.get('TC') is not False):
        return 'UNKNOWN'
    if data.get('Status')==3:
        return 'DOMAIN_NOT_FOUND'
    if data.get('Status')!=0 or not isinstance(data.get('Answer'),list):
        return 'UNKNOWN'
    targets=set()
    for rr in data['Answer']:
        if not isinstance(rr,dict) or rr.get('type')!=15:
            continue
        if str(rr.get('name')).lower().rstrip('.')!=domain:
            continue
        fields=str(rr.get('data')).split()
        if len(fields)!=2 or not fields[0].isdigit() or len(fields[0])>5 or int(fields[0])>65535:
            return 'UNKNOWN'
        if fields==['0','.']:
            targets.add('.')
        elif valid_domain(fields[1].rstrip('.')):
            targets.add(fields[1])
        else:
            return 'UNKNOWN'
    if targets=={'.'}:
        return 'NO_MAIL_SERVICE'
    # Absent MX can still have an implicit A/AAAA route.
    return 'MX_PRESENT' if targets and '.' not in targets else 'UNKNOWN'


def lookup(client,domain):
    import httpx
    if not valid_domain(domain):
        raise ValueError('Invalid domain')
    try:
        r=client.get('https://dns.google/resolve',params={'name':domain,'type':'MX'})
        r.raise_for_status()
        status=interpret(domain,r.json())
    except (ValueError,httpx.HTTPError):
        status='UNKNOWN'
    return {'status':status,'mailbox':'NOT_CHECKED','checked_at':datetime.now(timezone.utc).isoformat()}


def main():
    import httpx
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('domains',type=Path)
    ap.add_argument('output',type=Path)
    args=ap.parse_args()
    hosts=json.loads(args.domains.read_text())
    if not isinstance(hosts,list) or not 1<=len(hosts)<=100 or not all(valid_domain(d) for d in hosts):
        ap.error('Supply 1–100 domain names')
    with httpx.Client(timeout=6,follow_redirects=False) as client:
        write_private(args.output,{d:lookup(client,d) for d in sorted(set(hosts))})


if __name__=='__main__':
    main()
