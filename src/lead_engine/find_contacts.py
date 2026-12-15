"""Find pending business contacts for one company from official pages or public search."""
import argparse
import hashlib
from pathlib import Path

from .contact_benchmark import read_json, write_private, sha
from .domain_mx import lookup
from .free_site_search import KeylessSearch
from .mail_routing import valid_domain
from .profile_recovery import recover, source_host
from .research_plan import jobs
from .titles import linkedin_reference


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


def find(company, domain, pages, *, locator=None, resolver=None):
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
    plan = jobs(company, domain)
    item = dict(company_name=company, company_domain=domain,
                id=hashlib.sha256(domain.encode()).hexdigest()[:24])
    results = []
    if locator is not None:
        for index in (2, 0, 1, 3, 5):
            job = plan[index]
            results.extend(locator._search({
                'objective': f"Find {job['purpose']} for {company} ({domain}), Ireland. "
                             "Use public employer pages and professional profile references.",
                'search_queries': job['search_queries'],
            }, _excerpts))
            if locator.failure:
                break
    routing = lookup(resolver, domain) if resolver else {'status': 'UNKNOWN', 'mailbox': 'NOT_CHECKED'}
    report = recover(item, pages, results, routing['status'])
    # A name alone as the search title can hide a contradictory role or employer.
    # Keep these profile-only hits out of the shortlist until corroborated.
    with_headline = {linkedin_reference(r['url']) for r in results
                     if any(sep in r['title'] for sep in (' - ', ' – ', ' | '))}
    report['withheld_without_headline'] = sum(
        not (row['contact_email_address'] or row['contact_phone_number']
             or row['contact_linkedin_profile_url'] in with_headline) for row in report['rows'])
    for row in report['rows']:
        # No raw snippets or inferred email addresses in this review list.
        row.pop('profile_evidence')
        row.pop('email_hypotheses')
        if routing['status'] in {'DOMAIN_NOT_FOUND', 'NO_MAIL_SERVICE'}:
            row.update(contact_email_address='', email_sources=[])
    report['rows'] = [r for r in report['rows'] if r['contact_linkedin_profile_url'] in with_headline
                      or r['contact_email_address'] or r['contact_phone_number']]
    report.update(company=company, domain=domain, routing=routing,
                  search=locator.summary() if locator else None)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('company')
    parser.add_argument('domain')
    parser.add_argument('output', type=Path)
    parser.add_argument('--pages', type=Path, help='JSON array of public employer snapshots')
    parser.add_argument('--search', action='store_true', help='Send company-only queries to keyless Parallel MCP')
    parser.add_argument('--mx', action='store_true', help='Check domain mail routing with Google DNS')
    args = parser.parse_args()
    if not args.pages and not args.search:
        parser.error('Supply --pages or --search')
    if args.output.exists():
        parser.error('Refusing to overwrite an earlier run')
    pages = read_json(args.pages) if args.pages else []
    locator = None
    if args.mx or args.search:
        import httpx
        from contextlib import ExitStack
        with ExitStack() as stack:
            if args.search:
                client = stack.enter_context(httpx.Client(timeout=20, follow_redirects=False))
                locator = KeylessSearch(client=client)
            resolver = stack.enter_context(httpx.Client(timeout=6, follow_redirects=False)) if args.mx else None
            result = find(args.company, args.domain, pages, locator=locator, resolver=resolver)
    else:
        result = find(args.company, args.domain, pages, locator=locator)
    if args.pages:
        result['pages_sha256'] = sha(args.pages)
    write_private(args.output, result)
    print(f"{len(result['rows'])} pending contacts")
    if locator and locator.failure:
        raise SystemExit(f'Search incomplete ({locator.failure}). Partial results saved.')


if __name__ == '__main__':
    main()
