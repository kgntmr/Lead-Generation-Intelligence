"""Paired, company-only search trials. Reference answers stay on a separate evaluator."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
import re
import time

from .contact_benchmark import freeze, read_json, sha, write_private
from .domain_mx import lookup
from .find_contacts import _excerpts, project, validate
from .free_site_search import KeylessSearch
from .research_index import SCHEMA, fingerprint
from .research_plan import METHODS, PLAN_VERSION, search_plan


def strategies(sweep=False):
    if not sweep:
        return METHODS
    # Keep one canonical order per subset. Four named methods use that order too.
    order = (2, 0, 1, 5, 4, 8, 9)
    names = {v:k for k,v in METHODS.items()}
    return {names.get(c, '-'.join(map(str,c))):c for c in combinations(order,5)}


def compare(company, domain, fetch, routing, *, function='finance', offset=0, sweep=False):
    """Fetch each distinct query once. Rotate collection order, never ranking order."""
    domain = validate(company, domain, [])
    plans = {name: search_plan(company, domain, name, function) for name in METHODS}
    order = list(plans)
    shift = offset % len(order)
    batches, ledger = {}, []
    for method in order[shift:] + order[:shift]:
        for job in plans[method]:
            batch = job['batch']
            if batch in batches:
                continue
            start = time.monotonic()
            rows, failure = fetch(method, job)
            if not isinstance(rows, list) or len(rows) > 10:
                raise ValueError('Invalid batch')
            ledger.append(dict(**job, count=len(rows), failure=failure, sha256=fingerprint(rows),
                               elapsed_ms=round((time.monotonic()-start)*1000)))
            if failure:
                # A partial paired run is not a win for whichever method ran first.
                return dict(domain=domain, ledger=ledger, methods={}, failure=failure)
            batches[batch] = rows
    methods = {}
    for method, selected in strategies(sweep).items():
        results = [r for batch in selected for r in batches[batch]]
        methods[method] = project(company, domain, [], results, routing,
                                  research=True, function=function)
    return dict(domain=domain, ledger=ledger, methods=methods, failure=None)


def live(company, domain, offset, *, function='finance', sweep=False):
    import httpx
    domain = validate(company, domain, [])
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        locators = {name: KeylessSearch(client=client) for name in METHODS}

        def fetch(method, job):
            locator = locators[method]
            rows = locator._search({k:v for k,v in job.items() if k != 'batch'}, _excerpts)
            return rows, locator.failure

        return compare(company, domain, fetch, lookup(client,domain), function=function, offset=offset, sweep=sweep)


def replay(item, discovery, mx, *, function='finance', sweep=False):
    # Historical slots contain finance queries. Never relabel them as another function.
    if function != 'finance':
        raise ValueError('The numbered historical corpus is finance only')
    ident = item['id']
    if not re.fullmatch('[a-f0-9]{24}', ident):
        raise ValueError('Invalid opaque identifier')
    domain = item['company_domain']
    if domain == 'linktr.ee':
        return dict(domain=domain, ledger=[], methods={}, failure='shared_domain')

    def fetch(method, job):
        path = discovery / f"{ident}-{job['batch']}.json"
        if not path.exists():
            return [], 'missing_batch'
        rows = read_json(path)
        if not isinstance(rows,list) or any(
                not isinstance(r,dict) or not {'url','title','excerpt'} <= r.keys() <= {'url','title','excerpt','date'}
                or any(not isinstance(r[k],str) or len(r[k])>20000 for k in ('url','title','excerpt'))
                for r in rows):
            raise ValueError('Invalid offline search result')
        return rows, None

    status = mx.get(domain,{}).get('status','UNKNOWN')
    if status not in {'UNKNOWN','DOMAIN_NOT_FOUND','NO_MAIL_SERVICE','MX_PRESENT'}:
        raise ValueError('Invalid routing')
    return compare(item['company_name'],domain,fetch,dict(status=status,mailbox='NOT_CHECKED'),sweep=sweep)


def summarize(results, *, sweep=False):
    totals = {}
    for method in strategies(sweep):
        counts = Counter(companies=len(results), completed=0, returned=0, profiles=0,
                         published=0, direct_lines=0, suggested=0, multiple_publishers=0)
        for entry in results:
            if entry['failure']:
                continue
            rows = entry['methods'][method]['rows']
            counts.update(completed=1,returned=int(bool(rows)),
                          profiles=int(any(r['contact_linkedin_profile_url'] for r in rows)),
                          published=int(any(r['contact_email_address'] for r in rows)),
                          direct_lines=int(any(r['contact_phone_number'] for r in rows)),
                          suggested=int(any(r['email_hypotheses'] for r in rows)),
                          multiple_publishers=int(any(r['publisher_count']>=2 for r in rows)))
        totals[method] = dict(counts)
    return totals


def run(inputs, output, revision, *, discovery=None, mx=None, function='finance', sweep=False):
    if output.suffix!='.json' or not re.fullmatch('[0-9a-f]{40}',revision) or output.exists() or output.with_suffix('.freeze.json').exists():
        raise ValueError('Supply full revision and unused output path')
    input_hash=sha(inputs)
    cohort=read_json(inputs)
    if set(cohort)!={'items','reference_sha256'} or not 1<=len(cohort['items'])<=100:
        raise ValueError('Expected company-only research plan')
    items=cohort['items']
    domains=set()
    for item in items:
        if set(item)!={'company_name','company_domain','id'} or not re.fullmatch('[0-9a-f]{24}', item['id']):
            raise ValueError('Expected company-only research plan')
        domain=item['company_domain']
        if domain in domains or (domain!='linktr.ee' and validate(item['company_name'],domain,[])!=domain):
            raise ValueError('Invalid or duplicate employer')
        domains.add(domain)
        search_plan(item['company_name'],domain,'baseline',function)
    if len(set(i['id'] for i in items))!=len(items) or (discovery is None)!=(mx is None):
        raise ValueError('Expected distinct IDs and both replay sources or neither')
    if discovery is None and cohort['reference_sha256']!='company-only':
        raise ValueError('Live searches require a fresh company-only plan')
    routing_hash=sha(mx) if mx else None
    routing=read_json(mx) if mx else {}
    started=datetime.now(timezone.utc).isoformat()
    results=[]
    stopped=False
    for i, item in enumerate(items):
        domain=item['company_domain']
        if discovery is not None:
            entry=replay(item,discovery,routing,function=function,sweep=sweep)
        elif stopped or domain=='linktr.ee':
            entry=dict(domain=domain,ledger=[],methods={},failure='stopped' if stopped else 'shared_domain')
        else:
            entry=live(item['company_name'],domain,i,function=function,sweep=sweep)
            stopped=bool(entry['failure'])
        results.append(dict(id=item['id'],**entry))
    if input_hash!=sha(inputs) or (mx and routing_hash!=sha(mx)):
        raise ValueError('Trial inputs changed during collection')
    report=dict(commit=revision, input_sha256=input_hash, reference_sha256=cohort['reference_sha256'],
                mode='replay' if discovery else 'live', plan=PLAN_VERSION, parser=SCHEMA, function=function,
                started_at=started, methods=strategies(sweep), results=results, coverage=summarize(results,sweep=sweep),
                routing_sha256=routing_hash)
    write_private(output,report)
    freeze(output,output.with_suffix('.freeze.json'))
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--revision',required=True)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--live',action='store_true',help='Up to seven unique free calls per company, five per method')
    source.add_argument('--discovery',type=Path)
    parser.add_argument('--mx',type=Path,help='Frozen domain routing for replay only')
    parser.add_argument('--function',choices=['finance','operations','executive','it'],default='finance')
    parser.add_argument('--sweep',action='store_true',help='Project all 21 five-batch combinations without extra calls')
    args=parser.parse_args()
    result=run(args.inputs,args.output,args.revision,discovery=args.discovery,mx=args.mx,function=args.function,sweep=args.sweep)
    print(result['coverage'])
    if any(entry['failure'] for entry in result['results']):
        raise SystemExit('Incomplete trial. All misses retained.')


if __name__=='__main__':
    main()
