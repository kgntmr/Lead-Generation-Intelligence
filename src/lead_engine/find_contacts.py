"""Find pending business contacts for one company from official pages or public search."""
import argparse
import hashlib
import os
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


def project(company, domain, pages, results, routing, *, research, function='finance', enhanced=False,reviewed=(),identity=None,observations=()):
    item = dict(company_name=company, company_domain=domain,
                id=hashlib.sha256(domain.encode()).hexdigest()[:24])
    report = recover(item, pages, results, routing['status'], shortlist=True, function=function,enhanced=enhanced,reviewed=reviewed,identity=identity,observations=observations)
    for row in [r for rows in [report['rows'], *report.get('sections', {}).values()] for r in rows]:
        row.pop('profile_evidence')
        if not research:
            row.pop('email_hypotheses')
        else:
            for candidate in row['email_hypotheses']:
                candidate.update(origin='predicted', mailbox='NOT_CHECKED')
    if identity is not None:
        for record in report['diagnostics']['profiles']:
            for entry in [record, *record['claims']]:
                entry.pop('evidence', None)
                entry.pop('role_text', None)
        for group in [report['rows'], *report['sections'].values()]:
            for row in group:
                for entry in row['employer_evidence']:
                    entry.pop('evidence', None)
    report.update(company=company, domain=domain, routing=routing)
    return report


def find(company, domain, pages, *, locator=None, resolver=None, index=None, research=False,
         method='baseline', function='finance',enhanced=False,reviewed=(),identity=None,observations=()):
    domain = validate(company, domain, pages)
    plan = search_plan(company, domain, method, function, reviewed=reviewed)
    if identity is not None and locator is not None:
        from .title_search import title_plan
        plan = title_plan(plan, company, domain, identity, reviewed)
    key = fingerprint([SCHEMA, PLAN_VERSION, company, domain, pages, method, function, plan,
                       locator is not None, resolver is not None, research])
    if enhanced or reviewed:
        key = fingerprint([key,'review-v2',reviewed])
    if identity is not None:
        from .employer_identity import reviewed_key
        key = fingerprint([key,*identity.key(),observations,reviewed_key(reviewed)])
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
    report = project(company,domain,pages,results,routing,research=research,function=function,enhanced=enhanced,reviewed=reviewed,identity=identity,observations=observations)
    report.update(search=locator.summary() if locator else None, method=method, function=function,
                  methodology=dict(version=PLAN_VERSION, parser=SCHEMA, plan=plan, runs=runs))
    if enhanced or reviewed:
        report['methodology'].update(review_version='review-v2',reviewed_aliases=list(reviewed))
    if index is not None:
        report['index_hit'] = False
        index.put(key, report)
    return report


def main():
    from .search_manager import LIMITS, managed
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
    parser.add_argument('--provider', choices=tuple(LIMITS),action='append',
                        help='Opt into one managed source. Repeat to combine sources.')
    parser.add_argument('--budget',type=int,choices=range(1,14),help='Managed lookup limit (default 8)')
    parser.add_argument('--compare-sources',action='store_true',
                        help='Run matching single-query batches and report standalone results')
    parser.add_argument('--mx', action='store_true', help='Check domain mail routing with Google DNS')
    parser.add_argument('--index', type=Path, help='Private SQLite index of completed reports')
    parser.add_argument('--knowledge', type=Path, default=os.getenv('KLI_KNOWLEDGE_PATH') or None,
                        help='Private research graph for collecting evidence and planning managed searches')
    parser.add_argument('--no-knowledge', action='store_true', help='Ignore configured graph for this run')
    parser.add_argument('--research', action='store_true', help='Include separate, unverified hypotheses')
    parser.add_argument('--reacher-receipts', type=Path, help='Existing self-hosted results for published mail only')
    from .identity_v2 import add_arguments, from_arguments
    add_arguments(parser)
    args = parser.parse_args()
    identity = from_arguments(parser, args.identity_v2, args.title, args.title_match, args.title_taxonomy, args.function)
    if not args.pages and not args.search and not args.provider:
        parser.error('Supply --pages, --search or --provider')
    if args.provider and args.search:
        parser.error('Use --provider parallel for managed search, --search for the original control')
    if (args.compare_sources or args.budget) and not args.provider:
        parser.error('Managed search options require --provider')
    if args.provider and not args.index:
        args.index=Path.home()/'.local/state/kli/search.sqlite'
    if args.index and args.index.resolve()==args.output.resolve():
        parser.error('Keep search state and output separate')
    if args.output.exists():
        parser.error('Refusing to overwrite an earlier run')
    pages = read_json(args.pages) if args.pages else []
    if identity is not None:
        from .reconcile_v2 import decode_pages
        pages=decode_pages(pages,args.company,args.domain)
    reviewed=()
    if args.company_id:
        from .research_review import current_aliases
        from .store import Store
        if identity is not None:
            from .employer_identity import from_store
            reviewed=from_store(Store(create_schema=False),args.company_id,args.company,args.domain)
        else:
            reviewed=current_aliases(Store(create_schema=False),args.company_id,args.company,args.domain)
    options = dict(enhanced=args.enhanced,reviewed=reviewed,index=ResearchIndex(args.index) if args.index else None, research=args.research,
                   method=args.method, function=args.function, identity=identity)
    knowledge = None
    if args.knowledge and not args.no_knowledge:
        from .research_graph import ResearchGraph
        if any(f and f.resolve()==args.knowledge.resolve()
               for f in (args.output, args.index, args.pages, args.reacher_receipts)):
            parser.error('Keep graph, cache, inputs and output separate')
        validate(args.company, args.domain, pages)
        knowledge = ResearchGraph(args.knowledge, args.company, args.domain)
    if knowledge and identity and not args.provider:
        options['observations'] = knowledge.observations()
    locator = None
    if args.provider:
        from .search_sources import Sources
        domain=validate(args.company,args.domain,pages)
        with Sources(index=options['index']) as sources:
            result=managed(args.company,domain,pages,providers=args.provider,
                           fetch=sources,budget=args.budget or 8,compare=args.compare_sources,
                           resolver=sources.web if args.mx else None,knowledge=knowledge,**options)
    elif args.mx or args.search:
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
    if knowledge is not None:
        knowledge.collect(pages, [result], identity=identity)
        result['research_company_id'] = knowledge.root
    write_private(args.output, result)
    print(f"{len(result['rows'])} pending contacts")
    if args.provider and result['search']['failure']:
        raise SystemExit('Managed search incomplete. Inspect methodology.runs in the saved report.')
    if locator and locator.failure:
        raise SystemExit(f'Search incomplete ({locator.failure}). Partial results saved.')


if __name__ == '__main__':
    main()
