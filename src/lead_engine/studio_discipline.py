"""Versioned, provider-independent company research contract."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

VERSION = 'studio-2026-12-21.1'
SUITE = 'company-fit-v1'
PROMPT = (
    'Classify each provided candidate against 20–100 employees and EUR 5m+ revenue. '
    'Confirmed requires both employee bounds inside range and lower revenue >= 5000000; outside requires '
    'upper employee bound <20, lower employee bound >100, or upper revenue <5000000; otherwise provisional. '
    'Null is unknown. Return only JSON {"decisions":[{"candidate":"C1","fit":"provisional","next_action":"staff_evidence"}]}. '
    'next_action must be staff_evidence, revenue_evidence, refresh_evidence, review or defer. '
    'For confirmed use review; outside use defer; otherwise request missing or ambiguous staff evidence first, '
    'then revenue evidence. Use each supplied ID exactly once, no other fields. '
    'This is a draft company research assessment, not contact research.'
)

def next_action(row, fit):
    if fit == 'confirmed': return 'review'
    if fit == 'outside': return 'defer'
    lo, hi = row['employees_low'], row['employees_high']
    if lo is None or hi is None or not 20 <= lo <= hi <= 100:
        return 'staff_evidence'
    return 'revenue_evidence'

def fingerprint(provider):
    # No credential or private endpoint URL in the receipt.
    fields = [VERSION, SUITE, provider.id, provider.base_url, provider.model,
              provider.context_length, provider.max_output_tokens, provider.capabilities,
              provider.input_price, provider.output_price, provider.max_cost]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()

def select_provider(providers, receipts, now=None):
    """Use only fresh configuration-specific receipts, never call a model here."""
    now = now or datetime.now(timezone.utc)
    eligible = []
    for p in providers.values():
        if p.max_cost is None or p.input_price is None or p.output_price is None:
            continue
        matching = []
        for r in receipts:
            try:
                result = r['result']
                age = now - datetime.fromisoformat(r['completed'])
                if (r['mode'] == 'benchmark' and r['provider'] == p.id and timedelta(0) <= age <= timedelta(days=7)):
                    matching.append((r['completed'], r['state'], result))
            except (KeyError, ValueError, TypeError):
                continue
        if not matching: continue
        # A newer poor result must invalidate the previous passing result.
        _, state, result = max(matching, key=lambda x:x[0])
        if (state != 'completed' or result.get('fingerprint') != fingerprint(p) or result.get('suite') != SUITE or
            result.get('total') != 6 or result.get('agreement') != 6 or
            result.get('action_agreement') != 6 or result.get('estimated_cost') is None or
            result['estimated_cost'] > p.max_cost):
            continue
        eligible.append((result['estimated_cost'], result['elapsed_ms'], p.id))
    return providers[min(eligible)[2]] if eligible else None

def method_yields(facts):
    """Review evidence counts, not a purported accuracy estimate."""
    counts = {}
    seen = set()
    for fact, decision in facts:
        key = (fact.get('company_id'), fact.get('field'), fact.get('source'), fact.get('sha256'),
               fact.get('low'), fact.get('high'), fact.get('value'), fact.get('method'))
        if key in seen: continue
        seen.add(key)
        bucket = counts.setdefault(fact.get('method', 'unknown'), {'approved':0,'rejected':0})
        if decision in bucket: bucket[decision] += 1
    return counts
