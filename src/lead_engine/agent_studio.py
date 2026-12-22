"""Research Studio adapter for the research agent (opt-in, owner-only path).

Used by ``sales_studio.complete`` for ``adaptive_web`` runs only when
``KW_RESEARCH_AGENT_ENABLED=1``, the agent approval
(``KW_RESEARCH_AGENT_APPROVAL``) is configured and an explicit run budget
(``KW_RESEARCH_RUN_BUDGET_USD``) is set. Otherwise the existing ``WebRun``
path runs unchanged.

Studio runs keep the existing five-minute run lease: the agent's per-company
wall time is capped so a run finishes inside it. Accepted claims are mapped
to Studio's review facts (pending review, never auto-approved). Claims that
the current review UI cannot show faithfully (open-ended bounds, non-EUR
revenue, relationships) are kept in ``agent_claims`` for review instead.
"""
from __future__ import annotations

import dataclasses
import os
import time

from . import agent_evidence as evidence
from . import agent_records
from . import agent_research as research
from . import agent_web as web

STUDIO_SECONDS = 270  # inside the 5-minute studio run lease


def enabled() -> bool:
    try:
        budget = float(os.getenv('KW_RESEARCH_RUN_BUDGET_USD', ''))
    except ValueError:
        return False
    return os.getenv('KW_RESEARCH_AGENT_ENABLED') == '1' and web.configured() is not None and 0 < budget <= 100


def _facts(inv) -> tuple[list, list]:
    facts, other = [], []
    for c in inv.ledger['claims']:
        p = c['provenance']
        base = {'method': 'agent_validated_claim', 'source': p['url'], 'sha256': p['document_sha256'],
                'review': 'pending', 'period': c['period'] or 'unknown', 'quote': p['quote'][:400],
                'historical_context': c['classification'] != 'current', 'source_type': p['source_type'],
                'estimate': c['estimate']}
        closed = c['qualifier'] in ('exact', 'approximate', 'range')
        lo = c['lower'] if c['qualifier'] == 'range' else c['value']
        hi = c['upper'] if c['qualifier'] == 'range' else c['value']
        if c['field'] == 'employees' and closed and c['basis'] != 'jobs' and lo is not None and hi is not None:
            facts.append({'field': 'employees', 'low': int(lo), 'high': int(hi), **base})
        elif c['field'] == 'revenue' and closed and c['currency'] == 'EUR' and lo is not None and hi is not None:
            facts.append({'field': 'revenue_eur', 'low': int(lo), 'high': int(hi), **base})
        elif c['field'] == 'erp_system' and c['status'] in ('live', 'implementing'):
            facts.append({'field': 'erp_product', 'value': c['product'], 'status': c['status'], **base})
        else:
            other.append({'field': c['field'], 'summary': evidence.describe(c), 'classification': c['classification'],
                          **base})
    return facts, other


def run(provider, rows, eligible, running, *, agent_factory=None) -> dict:
    approval = web.configured()
    budget = float(os.environ['KW_RESEARCH_RUN_BUDGET_USD'])
    limits = research.Limits.from_env(provider)
    started = time.monotonic()
    spend = research.SpendGuard(budget, path=os.getenv('KW_RESEARCH_SPEND_LEDGER'))
    journal = research.MethodJournal(os.getenv('KW_RESEARCH_JOURNAL_PATH'))
    records = agent_records.from_env()
    companies, pages, hosts = [], 0, set()
    receipt = None
    for i, row in enumerate(rows):
        result = {'company_id': row['company_id'], 'company': row['company'], 'state': 'no_eligible_website',
                  'facts': [], 'sources': []}
        companies.append(result)
        remaining = STUDIO_SECONDS - (time.monotonic() - started)
        if not row.get('website') or not eligible(row) or not running():
            continue
        if remaining < 45:
            result['state'] = 'time_budget_exhausted'
            continue
        share = remaining / (len(rows) - i)
        company_limits = dataclasses.replace(limits, seconds=max(30.0, min(limits.seconds, share)))
        agent = (agent_factory or research.Agent)(provider, approval, spend, limits=company_limits, journal=journal,
                                                 **({} if records is None else {'records': records}))
        receipt = agent.discipline.receipt()
        inv = agent.investigate({k: row.get(k) for k in ('company_id', 'company', 'website', 'sector')},
                                existing={}, guard=lambda: eligible(row) and running())
        facts, other = _facts(inv)
        m = research.metrics(inv)
        pages += m['pages_attempted']
        hosts |= {s['host'] for s in (inv.frontier or {}).get('items', []) if s['status'] in ('opened', 'failed')}
        result.update(facts=facts, agent_claims=other,
                      sources=sorted({f['source'] for f in facts} | {f['source'] for f in other}),
                      state='review_required' if facts or other else 'no_supported_evidence',
                      next_action='review_evidence' if facts or other else 'seek_alternate_approved_source',
                      agent={k: m[k] for k in ('termination', 'finish', 'model_calls', 'searches', 'pages_opened',
                                               'documents_read', 'claims_by_field', 'rejections', 'usage', 'elapsed_s')})
        if inv.termination and inv.termination['reason'] == 'provider_failure':
            break
    return {'companies': companies, 'discovery_candidates': [], 'fetches': pages, 'pages': pages,
            'attempted_hosts': sorted(hosts), 'directory_sources': [], 'pdf_attempts': 0, 'pdf_extracted': 0,
            'agent': {'engine': research.ENGINE_VERSION, 'discipline': receipt, 'spent_usd': round(spend.spent, 6),
                      'budget_usd': budget}}
