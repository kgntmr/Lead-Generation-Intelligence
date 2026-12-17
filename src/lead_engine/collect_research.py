"""One repeatable, finite pass over an explicit company-only manifest."""
import argparse
from pathlib import Path

from .contact_benchmark import read_json, write_private
from .find_contacts import find, validate
from .research_graph import ResearchGraph
from .research_index import ResearchIndex
from .research_plan import METHODS
from .search_manager import LIMITS, managed


def companies(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError('Expected 1–100 companies')
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'company_name', 'company_domain'}:
            raise ValueError('Only company name and domain are accepted')
        name = row['company_name']
        domain = validate(name, row['company_domain'], [])
        if domain in seen:
            raise ValueError('Repeated domain')
        seen.add(domain)
        yield name, domain


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path, help='Fresh private directory for this pass')
    parser.add_argument('--knowledge', type=Path, required=True)
    parser.add_argument('--pages-dir', type=Path, help='Employer snapshots named DOMAIN.json')
    parser.add_argument('--provider', choices=tuple(LIMITS), action='append')
    parser.add_argument('--budget', type=int, choices=range(1,14), default=3,
                        help='Maximum lookups per company')
    parser.add_argument('--index', type=Path, default=Path.home()/'.local/state/kli/search.sqlite')
    parser.add_argument('--method', choices=METHODS, default='targeted')
    parser.add_argument('--function', choices=['finance','operations','executive','it'], default='finance')
    parser.add_argument('--research', action='store_true')
    parser.add_argument('--enhanced', action='store_true')
    from .identity_v2 import add_arguments, from_arguments
    add_arguments(parser)
    args = parser.parse_args()
    identity = from_arguments(parser, args.identity_v2, args.title, args.title_match, args.title_taxonomy, args.function)
    if not (args.provider or args.pages_dir):
        parser.error('Supply --pages-dir or --provider')
    if args.knowledge.resolve() == args.index.resolve():
        parser.error('Keep graph and cache separate')
    targets = list(companies(read_json(args.manifest)))
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    summary = []
    options = dict(method=args.method, function=args.function, research=args.research,
                   enhanced=args.enhanced, identity=identity)
    if args.provider:
        from .search_sources import Sources
        index = ResearchIndex(args.index)
    for name, domain in targets:
        pages = read_json(args.pages_dir/(domain+'.json')) if args.pages_dir else []
        if identity is not None:
            from .reconcile_v2 import decode_pages
            pages=decode_pages(pages,name,domain)
        validate(name,domain,pages)
        graph = ResearchGraph(args.knowledge, name, domain)
        try:
            if args.provider:
                # An MCP session's five-call cap is per company.
                with Sources(index=index) as source:
                    result = managed(name, domain, pages, providers=args.provider, index=index,
                                     fetch=source, knowledge=graph, budget=args.budget, **options)
            else:
                result = find(name, domain, pages, observations=graph.observations() if identity else (), **options)
            graph.collect(pages, [result], identity=identity)
            result['research_company_id'] = graph.root
            write_private(args.output/(domain+'.json'), result)
            search = result['search'] or {}
            summary.append(dict(domain=domain, company_id=graph.root, pages=len(pages),
                                returned=len(result['rows']), dispatched=search.get('dispatched',0),
                                failure=search.get('failure'), index_hit=result.get('index_hit', False)))
        finally:
            graph.store.engine.dispose()
    write_private(args.output/'summary.json', summary)
    if any(row['failure'] for row in summary):
        raise SystemExit('Partial batch saved. Inspect summary.json.')
