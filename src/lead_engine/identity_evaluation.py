"""P4.1 and P4.2: paired identity comparisons on frozen predictions.

Reads frozen kw-contact-recovery outputs (one per arm) and a private,
independently adjudicated label file. Writes aggregates only: no names,
profiles, addresses or answers leave the private inputs.

Label file: {"labels": [{"id", "family", "negative": bool,
"person": {"first", "last", "profile"}}], "excluded_ids": [...]}.
"""
import argparse
import hashlib
import json
from math import sqrt
from pathlib import Path
import random

from .contact_benchmark import write_private
from .email_patterns import token
from .titles import linkedin_reference

CONFIRMED = {'confirmed'}
SEED = 20261217
DRAWS = 2000


def _key(first, last):
    return tuple(token(x) for x in ' '.join([first or '', last or '']).split() if token(x))


def _same(row, person):
    profile = linkedin_reference(person.get('profile') or '')
    found = linkedin_reference(row.get('contact_linkedin_profile_url') or '')
    if profile and found:
        return profile.rstrip('/').casefold() == found.rstrip('/').casefold()
    name = _key(row.get('contact_first_name'), row.get('contact_last_name'))
    return bool(name) and name == _key(person.get('first'), person.get('last'))


def _calls(prediction):
    runs = (prediction.get('methodology') or {}).get('runs') or ()
    sent = [r for r in runs if r.get('attempted')]
    providers = {}
    for r in sent:
        providers[r.get('source')] = providers.get(r.get('source'), 0) + 1
    return len(sent), providers


def score(arm, labels):
    """Per-task outcomes for one arm. Missing predictions count as misses."""
    by_id = {p['id']: p for p in arm['predictions']}
    tasks = {}
    for label in labels:
        rows = (by_id.get(label['id']) or {}).get('rows') or []
        calls, providers = _calls(by_id.get(label['id']) or {})
        truth = label.get('person') or {}
        negative = bool(label.get('negative'))
        first = bool(rows) and not negative and _same(rows[0], truth)
        top3 = not negative and any(_same(r, truth) for r in rows[:3])
        false_confirmed = any(r.get('identity_label') in CONFIRMED and (negative or not _same(r, truth))
                              for r in rows)
        tasks[label['id']] = dict(family=label['family'], negative=negative, first=first, top3=top3,
                                  covered=bool(rows), candidates=len(rows), calls=calls,
                                  providers=providers, false_confirmed=false_confirmed)
    return tasks


def wilson(k, n, z=1.959964):
    if not n:
        return None
    p = k / n
    centre, half = (p + z*z/(2*n)) / (1 + z*z/n), z*sqrt(p*(1-p)/n + z*z/(4*n*n)) / (1 + z*z/n)
    return [round(centre-half, 4), round(centre+half, 4)]


def summary(tasks):
    positives = [t for t in tasks.values() if not t['negative']]
    n = len(positives)
    first = sum(t['first'] for t in positives)
    providers = {}
    for t in tasks.values():
        for p, c in t['providers'].items():
            providers[p] = providers.get(p, 0) + c
    calls = sum(t['calls'] for t in tasks.values())
    return dict(tasks=len(tasks), positive_tasks=n, first_choice=first, first_choice_rate=round(first/n, 4) if n else None,
                first_choice_ci95=wilson(first, n), top_three=sum(t['top3'] for t in positives),
                coverage=sum(t['covered'] for t in positives), candidates=sum(t['candidates'] for t in tasks.values()),
                false_confirmations=sum(t['false_confirmed'] for t in tasks.values()), calls=calls,
                calls_per_correct=round(calls/first, 3) if first else None, providers=providers)


def paired(candidate, control, metric='first'):
    """Candidate minus control on positive tasks, 95% CI by company-family bootstrap."""
    ids = [i for i, t in control.items() if not t['negative']]
    families = {}
    for i in ids:
        families.setdefault(control[i]['family'], []).append(int(candidate[i][metric]) - int(control[i][metric]))
    groups = list(families.values())
    n = sum(len(g) for g in groups)
    if not n:
        return dict(difference=None, ci95=None, wins=0, losses=0, families=0)
    rng = random.Random(SEED)
    draws = []
    for _ in range(DRAWS):
        sample = [rng.choice(groups) for _ in groups]
        size = sum(len(g) for g in sample)
        draws.append(sum(sum(g) for g in sample) / size)
    draws.sort()
    diffs = [d for g in groups for d in g]
    return dict(difference=round(sum(diffs)/n, 4),
                ci95=[round(draws[int(0.025*DRAWS)], 4), round(draws[int(0.975*DRAWS)-1], 4)],
                wins=diffs.count(1), losses=diffs.count(-1), families=len(groups))


def decide(arms, live_check=None):
    """Promotion rule for merged v2 (frozen plan, Wave 1). Inconclusive retains opt-in."""
    legacy, deployed, merged = arms['legacy'], arms['deployed'], arms['merged']
    s = {k: summary(v) for k, v in arms.items()}
    versus_legacy = paired(merged, legacy)
    new_false = [i for i, t in merged.items() if t['false_confirmed'] and not
                 (legacy[i]['false_confirmed'] or deployed[i]['false_confirmed'])]
    checks = dict(
        lower_bound_positive_vs_legacy=bool(versus_legacy['ci95']) and versus_legacy['ci95'][0] > 0,
        coverage_not_below_deployed=s['merged']['coverage'] >= s['deployed']['coverage'],
        first_choice_not_below_deployed=s['merged']['first_choice'] >= s['deployed']['first_choice'],
        top_three_not_below_legacy=s['merged']['top_three'] >= s['legacy']['top_three'],
        top_three_not_below_deployed=s['merged']['top_three'] >= s['deployed']['top_three'],
        no_new_false_confirmations=not new_false,
        matched_live_comparison=live_check == 'passed')
    return dict(decision='promote' if all(checks.values()) else 'retain_opt_in', checks=checks,
                versus_legacy=versus_legacy, versus_deployed=paired(merged, deployed),
                new_false_confirmations=len(new_false))


def degrade(arm):
    """Negative control: a non-matching placeholder displaces every first choice."""
    out = json.loads(json.dumps(arm))
    for p in out['predictions']:
        p['rows'] = [dict(contact_first_name='', contact_last_name='', identity_label='probable')] + list(p.get('rows') or ())
    return out


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def validate(arms, labels, excluded=(), development=()):
    """Refuse unequal inputs, benchmark records and development-family overlap."""
    ids = [label['id'] for label in labels]
    if len(set(ids)) != len(ids) or not ids:
        raise ValueError('Labels need unique task ids')
    if set(ids) & set(excluded):
        raise PermissionError('Benchmark reference records cannot be evaluated here')
    overlap = {label['family'] for label in labels} & set(development)
    if overlap:
        raise PermissionError(f'{len(overlap)} company families overlap development data')
    shapes = {(a.get('input_sha256'), a.get('results_sha256') if isinstance(a.get('results_sha256'), str)
               else digest(a.get('results_sha256')), a.get('method'), a.get('managed')) for a in arms.values()}
    if len(shapes) != 1:
        raise ValueError('Arms must share inputs, frozen evidence, method and budget')
    for name, arm in arms.items():
        missing = set(ids) - {p['id'] for p in arm['predictions']}
        if missing:
            raise ValueError(f'{name} lacks {len(missing)} labelled tasks')


def evaluate(arms, labels, *, excluded=(), development=(), live_check=None):
    validate(arms, labels, excluded, development)
    scored = {name: score(arm, labels) for name, arm in arms.items()}
    report = dict(arms={name: summary(t) for name, t in scored.items()},
                  revisions={name: arm.get('commit') for name, arm in arms.items()})
    if {'legacy', 'deployed', 'merged'} <= arms.keys():
        report['promotion'] = decide(scored, live_check)
    # Controls: the same inputs reproduce exactly; a deliberate regression is detected.
    reference = next(iter(arms))
    again = summary(score(json.loads(json.dumps(arms[reference])), labels))
    worse = paired(score(degrade(arms[reference]), labels), scored[reference])
    report['controls'] = dict(reproduced=digest(again) == digest(report['arms'][reference]),
                              regression_detected=bool(worse['losses']) and worse['difference'] < 0)
    if not all(report['controls'].values()):
        raise RuntimeError('Evaluation controls failed')
    report['digest'] = digest(report)
    return report


def main():
    a = argparse.ArgumentParser(description='Paired identity comparison on frozen predictions')
    a.add_argument('labels', type=Path)
    a.add_argument('out', type=Path)
    a.add_argument('--arm', action='append', required=True, metavar='NAME=FROZEN_OUTPUT')
    a.add_argument('--development-families', type=Path)
    a.add_argument('--live-check', choices=('passed', 'failed'))
    args = a.parse_args()
    data = json.loads(args.labels.read_text())
    arms = {}
    for spec in args.arm:
        name, path = spec.split('=', 1)
        arms[name] = json.loads(Path(path).read_text())
    development = json.loads(args.development_families.read_text()) if args.development_families else ()
    report = evaluate(arms, data['labels'], excluded=data.get('excluded_ids', ()),
                      development=development, live_check=args.live_check)
    write_private(args.out, report)
    print(json.dumps(dict(digest=report['digest'],
                          decision=report.get('promotion', {}).get('decision'))))


if __name__ == '__main__':
    main()
