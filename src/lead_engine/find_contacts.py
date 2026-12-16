"""Find pending business contacts for one company from official pages or public search."""
import argparse
import hashlib
from pathlib import Path

from .contact_benchmark import read_json, write_private, sha
from .domain_mx import lookup
from .free_site_search import KeylessSearch
from .mail_routing import valid_domain
from .profile_recovery import recover, source_host
from .research_plan import METHODS, PLAN_VERSION, search_plan
from .research_index import ResearchIndex, SCHEMA, fingerprint
from .reacher_evidence import attach



def _excerpts(rows):
    results = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        url, title, parts = row.get('url'), row.get('title') or '', row.get('excerpts')
        if not isinstance(url, str) or not source_host(url) or len(url) > 2048:
            continue
        if not isinstance(title, str) or not isinstance(parts, list):
            continue
        text = '\n'.join(part for part in parts[:20] if isinstance(part, str))
        if text:
            results.append(dict(url=url, title=title[:500], excerpt=text[:20000]))
    return results


def validate(company, domain, pages):
    domain = valid_domain(domain)
    if not domain or domain == 'linktr.ee' or not isinstance(company, str) or not 1 <= len(company.strip()) <= 200:
        raise ValueError('Supply a company and its own business domain')
    if not isinstance(pages, list) or len(pages) > 8:
        raise ValueError('Expected up to eight public employer pages')
    for page in pages:
        if (not isinstance(page, dict) or set(page) not in ({'url', 'html'}, {'url', 'excerpt'})
                or not all(isinstance(v, str) for v in page.values())
                or source_host(page['url']) != domain
                or max(map(len, page.values())) > 2_000_000):
            raise ValueError('Only same-domain HTTPS employer pages are accepted')
    return domain


def project(company, domain, pages, results, routing, *, research, function='finance', enhanced=False,reviewed=()):
    item = dict(company_name=company, company_domain=domain,
                id=hashlib.sha256(domain.encode()).hexdigest()[:24])
    report = recover(item, pages, results, routing['status'], shortlist=True, function=function,enhanced=enhanced,reviewed=reviewed)
    for row in report['rows']:
        row.pop('profile_evidence')
        if not research:
            row.pop('email_hypotheses')
        else:
            for candidate in row['email_hypotheses']:
                candidate.update(origin='predicted', mailbox='NOT_CHECKED')
    report.update(company=company, domain=domain, routing=routing)
    return report


def find(company, domain, pages, *, locator=None, resolver=None, index=None, research=False,
         method='baseline', function='finance',enhanced=False,reviewed=()):
    domain = validate(company, domain, pages)
    plan = search_plan(company, domain, method, function, reviewed=reviewed)
    key = fingerprint([SCHEMA, PLAN_VERSION, company, domain, pages, method, function, plan,
                       locator is not None, resolver is not None, research])
    if enhanced or reviewed:
        key = fingerprint([key,'review-v1',reviewed])
    if index is not None:
        cached = index.get(key)
        if cached is not None:
            cached['index_hit'] = True
            return cached
    results = []
    runs = []
    if locator is not None:
        for job in plan:
            found = locator._search({k:v for k,v in job.items() if k != 'batch'}, _excerpts)
            results.extend(found)
            runs.append(dict(batch=job['batch'], count=len(found), failure=locator.failure))
            if locator.failure:
                break
    routing = lookup(resolver, domain) if resolver else {'status': 'UNKNOWN', 'mailbox': 'NOT_CHECKED'}
    report = project(company,domain,pages,results,routing,research=research,function=function,enhanced=enhanced,reviewed=reviewed)
    report.update(search=locator.summary() if locator else None, method=method, function=function,
                  methodology=dict(version=PLAN_VERSION, parser=SCHEMA, plan=plan, runs=runs))
    if enhanced or reviewed:
        report['methodology'].update(review_version='review-v1',reviewed_aliases=list(reviewed))
    if index is not None:
        report['index_hit'] = False
        index.put(key, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('company')
    parser.add_argument('domain')
    parser.add_argument('output', type=Path)
    parser.add_argument('--pages', type=Path, help='JSON array of public employer snapshots')
    parser.add_argument('--method', choices=METHODS, default='baseline')
    parser.add_argument('--function', choices=['finance','operations','it','executive'], default='finance')
    parser.add_argument('--enhanced',action='store_true',help='Include employer cards and employment conflict review')
    parser.add_argument('--company-id',help='Read current reviewed aliases for this exact employer from the local database')
    parser.add_argument('--search', action='store_true', help='Send company-only queries to keyless Parallel MCP')
    parser.add_argument('--mx', action='store_true', help='Check domain mail routing with Google DNS')
    parser.add_argument('--index', type=Path, help='Private SQLite index of completed reports')
    parser.add_argument('--research', action='store_true', help='Include separate, unverified hypotheses')
    parser.add_argument('--reacher-receipts', type=Path, help='Existing self-hosted results for published mail only')
    args = parser.parse_args()
    if not args.pages and not args.search:
        parser.error('Supply --pages or --search')
    if args.output.exists():
        parser.error('Refusing to overwrite an earlier run')
    pages = read_json(args.pages) if args.pages else []
    reviewed=()
    if args.company_id:
        from .research_review import current_aliases
        from .store import Store
        reviewed=current_aliases(Store(create_schema=False),args.company_id,args.company,args.domain)
    options = dict(enhanced=args.enhanced,reviewed=reviewed,index=ResearchIndex(args.index) if args.index else None, research=args.research,
                   method=args.method, function=args.function)
    locator = None
    if args.mx or args.search:
        import httpx
        from contextlib import ExitStack
        with ExitStack() as stack:
            if args.search:
                client = stack.enter_context(httpx.Client(timeout=20, follow_redirects=False))
                locator = KeylessSearch(client=client)
            resolver = stack.enter_context(httpx.Client(timeout=6, follow_redirects=False)) if args.mx else None
            result = find(args.company, args.domain, pages, locator=locator, resolver=resolver, **options)
    else:
        result = find(args.company, args.domain, pages, **options)
    if args.reacher_receipts:
        attach(result,read_json(args.reacher_receipts))
        result['receipt_sha256'] = sha(args.reacher_receipts)
    if args.pages:
        result['pages_sha256'] = sha(args.pages)
    write_private(args.output, result)
    print(f"{len(result['rows'])} pending contacts")
    if locator and locator.failure:
        raise SystemExit(f'Search incomplete ({locator.failure}). Partial results saved.')


if __name__ == '__main__':
    main()
