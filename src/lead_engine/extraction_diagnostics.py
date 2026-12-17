"""Offline extraction diagnostics over frozen public-search batches.

For every discovered profile reference, compare the original parser with
identity v2 and record why v2 accepted, withheld or rejected it. Report
the original method's unparsed references, those whose Position line starts
with a recognised employer prefix, and the role phrases that blocked them.
Company-only inputs and frozen batches only: no searches, no reference labels.
"""
import argparse
from collections import Counter
from pathlib import Path
import re

from .contact_benchmark import read_json, sha, write_private
from .identity_v2 import add_arguments, from_arguments, profiles as v2_profiles
from .profile_recovery import load_batches, profiles
from .titles import normalized


def company(item, results, options):
    stats = Counter()
    original = {p['url'].casefold() for p in profiles(results, item['company_name'], Counter())}
    _, records, funnel = v2_profiles(results, item['company_name'], options, stats)
    for record in records:
        record['original_accepted'] = record['url'] in original
        record.pop('claims', None)
    return records, funnel


def summarize(records):
    unparsed = [r for r in records if not r['original_accepted']]
    prefixed = [r for r in unparsed if r['employer_prefix_recognised']]
    phrases = Counter(normalized(r.get('role_text') or r.get('title') or '') for r in prefixed
                      if r['reason'] in {'role_unparsed', 'title_not_requested'})
    def reasons(rows):
        return dict(sorted(Counter(f"{r['decision']}:{r['reason']}" for r in rows).items()))
    return dict(profile_urls=len(records), original_accepted=len(records)-len(unparsed),
                original_unparsed=len(unparsed), unparsed_with_employer_prefix=len(prefixed),
                recovered_by_v2=sum(r['decision'] == 'accepted' for r in unparsed),
                recovered_with_employer_prefix=sum(r['decision'] == 'accepted' for r in prefixed),
                lost_by_v2=sum(r['original_accepted'] and r['decision'] != 'accepted' for r in records),
                unparsed_reasons=reasons(unparsed), prefixed_reasons=reasons(prefixed),
                blocking_role_phrases=[dict(phrase=k, count=n) for k, n in phrases.most_common(50) if k])


def run(inputs, discovery, out, revision, options):
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('Full source revision required')
    cohort = read_json(inputs)
    items = cohort['items']
    if (not 1 <= len(items) <= 1000 or len({r['id'] for r in items}) != len(items) or
            any(set(r) != {'id', 'company_name', 'company_domain'} or not re.fullmatch('[0-9a-f]{24}', r['id'])
                for r in items)):
        raise ValueError('Expected company-only cohort with unique opaque IDs')
    ledger, everything, companies = {}, [], []
    for item in items:
        batches = load_batches(discovery, item['id'], ledger)
        results = [row for i in sorted(batches) for row in batches[i]]
        records, funnel = company(item, results, options)
        everything.extend(records)
        companies.append(dict(id=item['id'], batches=len(batches), funnel=funnel, profiles=records))
    write_private(out, dict(mode='extraction_diagnostics', commit=revision, input_sha256=sha(inputs),
                            results_sha256=ledger, identity_v2=options.describe(),
                            summary=summarize(everything), companies=companies))
    return summarize(everything)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('discovery', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--function', choices=['finance', 'operations', 'it', 'executive'], default='finance')
    add_arguments(parser)
    args = parser.parse_args()
    options = from_arguments(parser, True, args.title, args.title_match, args.title_taxonomy, args.function)
    summary = run(args.inputs, args.discovery, args.out, args.revision, options)
    print({k: v for k, v in summary.items() if not isinstance(v, (dict, list))})


if __name__ == '__main__':
    main()
