"""W04/W09/W10: the iterative company research agent.

One investigation = a bounded loop of model turns. Each turn the model sees
the trusted discipline (constant system prompt, cacheable prefix) and a compact
state message (limits, gaps, claims, frontier, recent journal, observations),
and replies with 1-3 actions. Tools execute deterministically; claims are
validated by ``agent_evidence``; nothing is promoted automatically.

Memory layers (W09):
  1. working memory   - ``Investigation`` (serialisable, checkpointed per turn)
  2. research journal - per-investigation action log + cross-company
                        ``MethodJournal`` (method yields only, no company facts)
  3. knowledge graph  - existing graph bounds in, ``graph_batch`` candidates out

Resources (W10): model timeout, calls, pages, searches, output tokens, context
and wall time per company are configured ceilings. Spend is reserved before
every call against both the provider's per-call ``max_cost`` and the run
budget; actual usage is recorded after. A call whose worst-case cost does not
fit is not made.

Private chain-of-thought is never requested or stored: thinking is disabled
when the provider supports it, and any ``reasoning_content`` is discarded
unread. Only the short, model-stated action rationale is journaled.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import httpx

from . import agent_content as content
from . import agent_discipline as discipline
from . import agent_evidence as evidence
from . import agent_web as web

ENGINE_VERSION = 'kli-research-agent-1.0'


# --------------------------------------------------------------------------- limits

@dataclass(frozen=True)
class Limits:
    model_timeout_s: float = 90.0
    model_calls: int = 15
    pages: int = 30
    searches: int = 10
    output_tokens: int = 4096
    context_tokens: int = 32768
    seconds: float = 600.0
    http_requests: int = 90
    actions_per_turn: int = 3
    malformed_in_a_row: int = 2
    repeats: int = 3
    stagnant_turns: int = 6

    @classmethod
    def from_env(cls, provider=None):
        d = {}
        raw = os.getenv('KW_RESEARCH_AGENT_LIMITS')
        if raw:
            data = json.loads(raw)
            allowed = set(cls.__dataclass_fields__)
            if not isinstance(data, dict) or set(data) - allowed:
                raise ValueError('Invalid agent limits')
            d.update(data)
        agent = getattr(provider, 'agent', None) or {}
        if agent:
            d.setdefault('output_tokens', agent['max_output_tokens'])
            d.setdefault('context_tokens', agent['context_length'])
            d.setdefault('model_timeout_s', agent['timeout_s'])
        limits = cls(**d)
        bounds = {'model_timeout_s': (5, 120), 'model_calls': (1, 40), 'pages': (0, 60), 'searches': (0, 20),
                  'output_tokens': (256, 8192), 'context_tokens': (4096, 131072), 'seconds': (30, 1800),
                  'http_requests': (1, 200), 'actions_per_turn': (1, 3), 'malformed_in_a_row': (1, 4),
                  'repeats': (2, 6), 'stagnant_turns': (2, 15)}
        for k, (lo, hi) in bounds.items():
            v = getattr(limits, k)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                raise ValueError(f'Invalid agent limit {k}')
        return limits


# --------------------------------------------------------------------------- spend

class SpendExceeded(Exception):
    pass


class SpendGuard:
    """Reserve-before-call, record-after ledger. Thread-safe; optional JSONL persistence."""

    def __init__(self, budget_usd: float, *, path: str | None = None, parent: 'SpendGuard | None' = None):
        if not isinstance(budget_usd, (int, float)) or isinstance(budget_usd, bool) or not 0 < budget_usd <= 100:
            raise ValueError('Invalid run budget')
        self.budget = float(budget_usd)
        self.path = path
        self.parent = parent
        self.parent_ids = {}
        self.spent = 0.0
        self.outstanding = {}
        self.calls = 0
        self.lock = threading.Lock()
        if path and os.path.exists(path):
            with open(path, encoding='utf-8') as fh:
                for line in fh:
                    row = json.loads(line)
                    self.spent += float(row.get('charged', 0))
                    self.calls += 1

    def reserve(self, amount: float) -> str:
        with self.lock:
            if amount <= 0 or not math.isfinite(amount):
                raise SpendExceeded('invalid_reservation')
            if self.spent + sum(self.outstanding.values()) + amount > self.budget + 1e-12:
                raise SpendExceeded('company_budget_exhausted' if self.parent is not None else 'run_budget_exhausted')
            rid = uuid.uuid4().hex[:12]
            if self.parent is not None:
                self.parent_ids[rid] = self.parent.reserve(amount)  # raises if the run budget cannot cover it
            self.outstanding[rid] = amount
            return rid

    def settle(self, rid: str, actual: float | None, meta: dict) -> float:
        """Charge the measured cost, or the full reservation when usage is unknown."""
        with self.lock:
            reserved = self.outstanding.pop(rid)
            charged = reserved if actual is None else min(max(actual, 0.0), reserved * 4)
            self.spent += charged
            if self.parent is not None:
                self.parent.settle(self.parent_ids.pop(rid), actual, meta)
            self.calls += 1
            if self.path:
                with open(self.path, 'a', encoding='utf-8') as fh:
                    fh.write(json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'reserved': reserved,
                                         'charged': charged, 'measured': actual is not None, **meta}) + '\n')
            return charged

    def remaining(self) -> float:
        with self.lock:
            return self.budget - self.spent - sum(self.outstanding.values())


def estimate_tokens(text: str) -> int:
    """Deliberately pessimistic (about 3 characters per token) for reservations."""
    return len(text) // 3 + 16


# --------------------------------------------------------------------------- model client

@dataclass
class Reply:
    text: str | None
    failure: str | None = None
    usage: dict = field(default_factory=dict)
    cost: float | None = None
    reserved: float = 0.0
    latency: float = 0.0
    finish_reason: str | None = None
    detail: str | None = None


FATAL = {'auth_failure', 'insufficient_balance', 'model_not_found', 'pricing_unverified'}
RETRYABLE = {'timeout', 'rate_limited', 'provider_error', 'transport_error'}
MAX_RESPONSE = 1_000_000


class ModelClient:
    def __init__(self, provider, limits: Limits, spend: SpendGuard, *, transport=None, clock=time.monotonic,
                 sleep=time.sleep):
        self.provider, self.limits, self.spend = provider, limits, spend
        self.settings = provider.agent or {}
        self.transport, self.clock, self.sleep = transport, clock, sleep
        self.thinking_supported = True

    def worst_case(self, input_tokens: int, output_tokens: int) -> float | None:
        p = self.provider
        if p.input_price is None or p.output_price is None:
            return None
        return (input_tokens * p.input_price + output_tokens * p.output_price) / 1_000_000

    def actual(self, usage: dict) -> float | None:
        p = self.provider
        if not usage or p.input_price is None:
            return None
        prompt = usage.get('prompt_tokens')
        completion = usage.get('completion_tokens')
        if not isinstance(prompt, int) or not isinstance(completion, int):
            return None
        hit = usage.get('prompt_cache_hit_tokens')
        miss = usage.get('prompt_cache_miss_tokens')
        cached_price = self.settings.get('cached_input_price')
        if isinstance(hit, int) and isinstance(miss, int) and cached_price is not None and hit + miss == prompt:
            cost_in = hit * cached_price + miss * p.input_price
        else:
            cost_in = prompt * p.input_price
        return (cost_in + completion * p.output_price) / 1_000_000

    def body(self, system: str, user: str, max_tokens: int) -> dict:
        body = {'model': self.provider.model, 'stream': False, 'max_tokens': max_tokens,
                'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]}
        if self.settings.get('json_mode', True):
            body['response_format'] = {'type': 'json_object'}
        if self.settings.get('temperature') is not None:
            body['temperature'] = self.settings['temperature']
        thinking = self.settings.get('thinking', 'omit')
        if thinking != 'omit' and self.thinking_supported:
            body['thinking'] = {'type': thinking}
        if self.settings.get('reasoning_effort') and thinking == 'enabled':
            body['reasoning_effort'] = self.settings['reasoning_effort']
        return body

    def complete(self, system: str, user: str, *, deadline: float, call_id: str = '') -> Reply:
        input_bound = min(self.limits.context_tokens, estimate_tokens(system) + estimate_tokens(user))
        if estimate_tokens(system) + estimate_tokens(user) > self.limits.context_tokens:
            return Reply(None, 'context_exceeded')
        max_out = self.limits.output_tokens
        worst = self.worst_case(input_bound, max_out)
        if worst is None:
            return Reply(None, 'pricing_unverified', detail='provider has no declared prices')
        if self.provider.max_cost is not None and worst > self.provider.max_cost:
            # Fit the call under the per-call ceiling by shrinking output, never by raising the ceiling.
            spare = self.provider.max_cost * 1_000_000 - input_bound * self.provider.input_price
            max_out = int(spare // self.provider.output_price) if self.provider.output_price else max_out
            if max_out < 512:
                return Reply(None, 'per_call_ceiling', detail=f'worst case {worst:.4f} > {self.provider.max_cost}')
            max_out = min(max_out, self.limits.output_tokens)
            worst = self.worst_case(input_bound, max_out)
        try:
            rid = self.spend.reserve(worst)
        except SpendExceeded as exc:
            return Reply(None, 'budget_exhausted', detail=str(exc))
        started = self.clock()
        timeout = min(self.limits.model_timeout_s, deadline - started)
        if timeout < 5:
            self.spend.settle(rid, 0.0, {'call': call_id, 'failure': 'deadline', 'sent': False})
            return Reply(None, 'deadline', reserved=worst)
        failure, text, usage, finish, detail = None, None, {}, None, None
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=min(10, timeout)), follow_redirects=False,
                              trust_env=False, transport=self.transport) as client:
                body = self.body(system, user, max_out)
                response = client.post(self.provider.base_url + '/chat/completions', json=body,
                                       headers={'Authorization': f'Bearer {self.provider.api_key}',
                                                'Content-Type': 'application/json'})
                if response.status_code == 400 and 'thinking' in body and self.thinking_supported and \
                        'thinking' in response.text[:2000].casefold():
                    # Provider rejected the thinking switch: remember and resend once without it.
                    self.thinking_supported = False
                    body.pop('thinking', None)
                    response = client.post(self.provider.base_url + '/chat/completions', json=body,
                                           headers={'Authorization': f'Bearer {self.provider.api_key}'})
                status = response.status_code
                if status != 200:
                    failure = {401: 'auth_failure', 403: 'auth_failure', 402: 'insufficient_balance',
                               404: 'model_not_found', 429: 'rate_limited'}.get(
                        status, 'provider_error' if status >= 500 else 'request_rejected')
                    detail = f'http_{status}'
                elif len(response.content) > MAX_RESPONSE:
                    failure = 'response_too_large'
                else:
                    data = response.json()
                    usage = data.get('usage') or {}
                    choice = (data.get('choices') or [{}])[0]
                    message = choice.get('message') or {}
                    message.pop('reasoning_content', None)  # never read, never stored
                    finish = choice.get('finish_reason')
                    text = message.get('content')
                    if finish == 'length':
                        failure = 'truncated'
                    elif finish == 'content_filter':
                        failure = 'content_filter'
                    elif not isinstance(text, str) or not text.strip():
                        failure = 'empty_response'
        except httpx.TimeoutException:
            failure = 'timeout'
        except httpx.HTTPError as exc:
            failure, detail = 'transport_error', type(exc).__name__
        except (ValueError, TypeError, AttributeError, IndexError):
            failure = 'invalid_response'
        latency = self.clock() - started
        measured = self.actual(usage)
        charged = self.spend.settle(rid, measured, {'call': call_id, 'failure': failure, 'usage': {
            k: usage.get(k) for k in ('prompt_tokens', 'completion_tokens', 'prompt_cache_hit_tokens',
                                      'prompt_cache_miss_tokens') if k in usage},
            'reasoning_tokens': ((usage.get('completion_tokens_details') or {}).get('reasoning_tokens'))})
        return Reply(text if failure in (None, 'truncated') else None, failure,
                     {k: v for k, v in usage.items() if k != 'completion_tokens_details'},
                     charged, worst, latency, finish, detail)


def parse_turn(text: str | None):
    """Extract and validate one JSON action object. Returns (actions, error)."""
    if not text:
        return None, 'empty reply'
    raw = text.strip()
    fence = re.search(r'```(?:json)?\s*(\{.*\})\s*```', raw, re.S)
    if fence:
        raw = fence.group(1)
    start, end = raw.find('{'), raw.rfind('}')
    if start < 0 or end <= start:
        return None, 'no JSON object found'
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError as exc:
        return None, f'invalid JSON: {str(exc)[:120]}'
    try:
        return discipline.validate_turn(data), None
    except (ValueError, KeyError, TypeError) as exc:
        return None, f'schema: {str(exc)[:200]}'


# --------------------------------------------------------------------------- journal

LESSON_DAYS = 30
MAX_LESSONS = 200


class MethodJournal:
    """Cross-company memory of methods, never of companies.

    ``stats``: yield per method. ``access``: how a known publisher or search provider last failed
    (outcome code, count, last seen). Hosts outside the publisher lists, URLs, queries, names and
    figures are refused, so nothing about a researched company can be carried to another one.
    """

    def __init__(self, path: str | None = None, *, today=None):
        self.path = path
        self.today = today or date.today
        self.stats: dict[str, dict] = {}
        self.access: dict[str, dict] = {}
        if path and os.path.exists(path):
            with open(path, encoding='utf-8') as fh:
                data = json.load(fh)
            self.stats = data.get('methods', {}) if 'methods' in data else data  # older files held methods only
            self.access = data.get('access', {})
        self.lock = threading.Lock()
        self._expire()

    def _expire(self):
        cutoff = (self.today() - timedelta(days=LESSON_DAYS)).isoformat()
        kept = sorted(((k, v) for k, v in self.access.items() if v['last'] >= cutoff), key=lambda kv: kv[1]['last'])
        self.access = dict(kept[-MAX_LESSONS:])

    def record(self, method: str, *, attempts=0, successes=0, evidence_count=0):
        with self.lock:
            s = self.stats.setdefault(method, {'attempts': 0, 'successes': 0, 'evidence': 0})
            s['attempts'] += attempts
            s['successes'] += successes
            s['evidence'] += evidence_count

    def learn(self, key: str, outcome: str | None, *, company_host: str = '') -> bool:
        """Remember that a publisher or provider failed; ``outcome=None`` (it worked) clears the entry."""
        provider = key in web.PROVIDERS
        if not provider and (not web.known_publisher(key) or (company_host and web.family(key).endswith(company_host))):
            return False
        if outcome is not None and not re.fullmatch(r'[a-z][a-z0-9_]{2,40}', outcome):
            return False
        with self.lock:
            if outcome is None:
                self.access.pop(key, None)
                return True
            prior = self.access.get(key)
            count = prior['count'] + 1 if prior and prior['outcome'] == outcome else 1
            self.access[key] = {'outcome': outcome, 'count': count, 'last': self.today().isoformat()}
        return True

    def save(self):
        if self.path:
            with self.lock:
                self._expire()
                tmp = self.path + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as fh:
                    json.dump({'methods': self.stats, 'access': self.access}, fh, sort_keys=True)
                os.replace(tmp, self.path)

    def lessons(self, limit: int = 5, hosts=()) -> list[str]:
        """At most ``limit`` lines: failing publishers among ``hosts`` first, then method yields, then the rest."""
        with self.lock:
            access = sorted(self.access.items(), key=lambda kv: (-kv[1]['count'], kv[0]))
            rows = sorted(self.stats.items(), key=lambda kv: (-kv[1]['attempts'], kv[0]))
        line = lambda k, v: f"{k}: {v['outcome']}, {v['count']} times, last {v['last']}"
        relevant = [line(k, v) for k, v in access if k in hosts][:max(1, limit - 2)]
        methods = [f"{m}: {s['attempts']} tried, {s['successes']} produced candidates, {s['evidence']} accepted claims"
                   for m, s in rows if s['attempts']]
        return (relevant + methods + [line(k, v) for k, v in access if k not in hosts])[:limit]


# --------------------------------------------------------------------------- working memory

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


@dataclass
class Investigation:
    company: dict
    objective: str = 'company_qualification'
    investigation_id: str = field(default_factory=lambda: 'inv_' + uuid.uuid4().hex[:16])
    status: str = 'running'                  # running | interrupted | finished
    started_at: str = field(default_factory=now_iso)
    elapsed: float = 0.0
    turn: int = 0
    model_calls: int = 0
    repair_calls: int = 0
    malformed: int = 0
    malformed_in_a_row: int = 0
    pages: int = 0
    searches: list = field(default_factory=list)
    journal: list = field(default_factory=list)
    strategy: list = field(default_factory=list)
    observations: list = field(default_factory=list)
    frontier: dict | None = None
    documents: dict = field(default_factory=dict)
    ledger: dict = field(default_factory=lambda: {'claims': [], 'rejected': []})
    existing: dict = field(default_factory=dict)
    usage: dict = field(default_factory=lambda: {'prompt_tokens': 0, 'completion_tokens': 0, 'cache_hit': 0,
                                                 'cache_miss': 0, 'cost': 0.0, 'reserved': 0.0})
    model_failures: list = field(default_factory=list)
    fetch_failures: dict = field(default_factory=dict)
    action_hashes: dict = field(default_factory=dict)
    stagnant: int = 0
    first_claim_turn: int | None = None
    termination: dict | None = None
    finish: dict | None = None

    def to_json(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_json(cls, data: dict) -> 'Investigation':
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# --------------------------------------------------------------------------- agent

def _redacted(value):
    """Copy of a JSON value with emails and phone numbers removed from every string."""
    if isinstance(value, str):
        return content.redact(value)
    if isinstance(value, list):
        return [_redacted(v) for v in value]
    if isinstance(value, dict):
        return {k: _redacted(v) for k, v in value.items()}
    return value


def _untrusted(passages) -> list:
    return [{'id': p['id'], 'page': p.get('page'), 'heading': p.get('heading') or None, 'text': p['text']}
            for p in passages]


class Agent:
    """Runs investigations. One ``Agent`` per run; companies may run concurrently."""

    def __init__(self, provider, approval: web.AgentApproval, spend: SpendGuard, *, limits: Limits | None = None,
                 journal: MethodJournal | None = None, model_transport=None, fetch_transport=None, search=None,
                 checkpoint=None, clock=time.monotonic, sleep=time.sleep, today: date | None = None, log=None,
                 records=None):
        self.provider, self.approval, self.spend = provider, approval, spend
        self.limits = limits or Limits.from_env(provider)
        self.discipline = discipline.build('company_qualification')
        self.journal = journal or MethodJournal()
        self.model_transport = model_transport
        self.fetch_transport = fetch_transport
        self.search_factory = search or (lambda: web.SearchTool(approval))
        self.checkpoint = checkpoint or (lambda inv: None)
        self.clock, self.sleep = clock, sleep
        self.today = today or date.today()
        self.log = log or (lambda event, data: None)
        self.records = records                # free public sources looked up before the model starts
        self.halt: str | None = None          # run-wide stop (fatal provider failure)

    # ----------------------------------------------------------------- state helpers
    def _restore(self, inv: Investigation):
        frontier = web.Frontier.from_json(inv.frontier, self.approval) if inv.frontier else \
            web.Frontier('', self.approval)
        documents = {sid: content.Document.from_json(d) for sid, d in inv.documents.items()}
        ledger = evidence.Ledger.from_json(inv.ledger)
        return frontier, documents, ledger

    def _store(self, inv, frontier, documents, ledger):
        inv.frontier = frontier.to_json()
        inv.documents = {sid: d.to_json() for sid, d in documents.items()}
        inv.ledger = ledger.to_json()

    def _limits_left(self, inv, deadline):
        return {'model_calls_left': self.limits.model_calls - inv.model_calls,
                'pages_left': self.limits.pages - inv.pages,
                'searches_left': self.limits.searches - len(inv.searches),
                'seconds_left': max(0, int(deadline - self.clock()))}

    def _state_message(self, inv, frontier, ledger, deadline, ctx=None) -> str:
        left = self._limits_left(inv, deadline)
        gap_state = evidence.gaps(ledger, inv.existing)
        frontier.rescore(evidence.open_gaps(gap_state))
        notes = []
        if left['model_calls_left'] <= 1:
            notes.append('This is your LAST model call: propose any supported claims and include finish_company.')
        elif left['model_calls_left'] <= 3:
            notes.append('Few model calls remain: prioritise the highest-value remaining gap, then finish.')
        if inv.stagnant >= self.limits.stagnant_turns - 2:
            notes.append('Recent turns produced no new sources or claims: change strategy or finish.')
        state = {
            'turn': inv.turn + 1,
            'limits': left,
            'notes': notes,
            'company': {k: inv.company.get(k) for k in ('company', 'website', 'sector', 'aliases') if inv.company.get(k)},
            'gaps': gap_state,
            'claims': [{'claim': c['cid'], 'field': c['field'], 'summary': evidence.describe(c),
                        'source': c['provenance']['source'], 'conflicts': c['conflicts'],
                        'corroborations': len(c['corroborations'])} for c in ledger.claims][-20:],
            'frontier': [{'source': s.sid, 'type': s.source_type, 'origin': s.origin, 'document': s.document,
                          'url': s.url, 'untrusted_title': s.label or None, 'untrusted_snippet': s.context or None}
                         for s in frontier.pending(12)],
            'opened_sources': [{'source': s.sid, 'url': s.url, 'type': s.source_type, 'yielded': s.yielded}
                               for s in frontier.items.values() if s.status == 'opened'][-12:],
            'recent_actions': [{k: e[k] for k in ('turn', 'action', 'outcome')} for e in inv.journal[-10:]],
            'lessons_from_previous_companies': self.journal.lessons(5, {s.host for s in frontier.items.values() if s.status == 'pending'}),
            'searches_done': [{'query': r['query'], 'outcome': r['outcome']} for r in inv.searches],
            'unclaimed_evidence': evidence.unclaimed(ledger, ctx) if ctx else [],
            'observations': inv.observations,
        }
        text = json.dumps(state, ensure_ascii=False, separators=(',', ':'))
        budget_chars = self._input_budget() * 3 - len(self.discipline.system_prompt) - 64
        while len(text) > budget_chars and state['observations']:
            # Trim the largest observation's passages first, never the trusted prompt.
            biggest = max(state['observations'], key=lambda o: len(json.dumps(o)))
            passages = biggest.get('untrusted_passages')
            if passages and len(passages) > 1:
                passages.pop()
                biggest['passages_not_shown'] = biggest.get('passages_not_shown', 0) + 1
            else:
                state['observations'].remove(biggest)
            text = json.dumps(state, ensure_ascii=False, separators=(',', ':'))
        return text

    def _input_budget(self) -> int:
        """Input tokens that fit the context limit AND keep the worst case under the per-call cost ceiling."""
        tokens = self.limits.context_tokens - self.limits.output_tokens - 512
        p = self.provider
        if p.max_cost is not None and p.input_price:
            reserve_out = min(self.limits.output_tokens, 2048) * (p.output_price or 0)
            tokens = min(tokens, int((p.max_cost * 1_000_000 - reserve_out) / p.input_price))
        return max(tokens, 0)

    def _terminate(self, inv, reason, detail=None):
        if inv.termination is None:
            inv.termination = {'reason': reason, 'detail': detail, 'turn': inv.turn, 'at': now_iso()}
        inv.status = 'interrupted' if reason == 'interrupted' else 'finished'

    def _public_records(self, inv, frontier, documents):
        """Official records as already opened sources, and reseller customer pages as candidates to open."""
        names = [n for n in (inv.company['company'], *(inv.company.get('aliases') or ())) if n]
        try:
            found = self.records.documents(names)
            pages = self.records.cases(evidence.name_variants(inv.company['company'], inv.company.get('aliases') or ()))
        except (sqlite3.Error, OSError, ValueError) as exc:
            self.log('public_records', {'investigation': inv.investigation_id, 'failure': type(exc).__name__})
            return
        for url, label, doc in found:
            source, status = frontier.add(url, 'record', label)
            if status != 'new':
                continue
            source.status = 'opened'
            documents[source.sid] = doc
            inv.observations.append({'action': 'public_records', 'outcome': 'retrieved', 'source': source.sid, 'url': url,
                                     'untrusted_title': label, 'untrusted_passages': _untrusted(doc.passages)})
        for page in pages:
            frontier.add(page['url'], 'directory', page['title'], page['reseller'] + ' customer page')
        self.log('public_records', {'investigation': inv.investigation_id, 'records': [u for u, _, _ in found],
                                    'case_pages': [p['url'] for p in pages]})

    # ----------------------------------------------------------------- main loop
    def investigate(self, company: dict, *, existing: dict | None = None, resume: dict | None = None,
                    stop=lambda: False, guard=lambda: True, spend: SpendGuard | None = None) -> Investigation:
        model = ModelClient(self.provider, self.limits, spend or self.spend, transport=self.model_transport,
                            clock=self.clock, sleep=self.sleep)
        inv = Investigation.from_json(resume) if resume else Investigation(dict(company))
        if resume:
            inv.status, inv.termination = 'running', None
        if existing is not None:
            inv.existing = existing
        site = inv.company.get('website') or ''
        company_host = web.family(httpx.URL(site).host) if site.startswith('http') else ''
        frontier, documents, ledger = self._restore(inv)
        frontier.company_host = company_host
        if not frontier.items and site:
            frontier.add(site, 'seed', 'company website')
        if self.records is not None and not resume:
            self._public_records(inv, frontier, documents)
        begin = self.clock()
        deadline = begin + max(0.0, self.limits.seconds - inv.elapsed)
        fetcher = web.Fetcher(self.approval, deadline=deadline, max_requests=self.limits.http_requests,
                              transport=self.fetch_transport, guard=guard, clock=self.clock, sleep=self.sleep,
                              company_host=company_host)
        search = None
        ctx = evidence.Context(inv.company['company'], tuple(inv.company.get('aliases') or ()), company_host,
                               documents, frontier.items, self.today)
        try:
            while inv.termination is None:
                if self.halt:
                    self._terminate(inv, 'provider_failure', self.halt)
                    break
                if stop() or not guard():
                    self._terminate(inv, 'interrupted', 'stop requested' if stop() else 'scope changed')
                    break
                if self.clock() >= deadline:
                    self._terminate(inv, 'time_limit')
                    break
                if inv.model_calls >= self.limits.model_calls:
                    self._terminate(inv, 'model_call_limit')
                    break
                user = self._state_message(inv, frontier, ledger, deadline, ctx)
                repair = inv.malformed_in_a_row > 0
                reply = model.complete(self.discipline.system_prompt, user, deadline=deadline,
                                            call_id=f'{inv.investigation_id}:{inv.model_calls + 1}')
                self._account(inv, reply, repair)
                if reply.failure and reply.failure != 'truncated':
                    inv.model_failures.append({'turn': inv.turn + 1, 'failure': reply.failure, 'detail': reply.detail,
                                               'latency': round(reply.latency, 2)})
                    self.log('model_failure', {'investigation': inv.investigation_id, 'failure': reply.failure,
                                               'detail': reply.detail})
                    if reply.failure in FATAL:
                        self.halt = reply.failure
                        self._terminate(inv, 'provider_failure', reply.failure)
                        break
                    if reply.failure in ('budget_exhausted', 'per_call_ceiling', 'pricing_unverified'):
                        self._terminate(inv, 'budget_exhausted', reply.failure)
                        break
                    if reply.failure in ('deadline', 'context_exceeded'):
                        self._terminate(inv, 'time_limit' if reply.failure == 'deadline' else 'context_limit')
                        break
                    recent = [f['failure'] for f in inv.model_failures[-2:]]
                    if len(recent) == 2 and all(f in RETRYABLE | {'empty_response', 'invalid_response',
                                                                 'response_too_large', 'content_filter',
                                                                 'request_rejected'} for f in recent) and \
                            inv.model_failures[-2]['turn'] == inv.turn + 1:
                        self._terminate(inv, 'provider_failure', 'repeated: ' + ','.join(recent))
                        break
                    if reply.failure == 'rate_limited':
                        self.sleep(min(10.0, max(0.0, deadline - self.clock() - 5)))
                    continue
                actions, error = parse_turn(reply.text)
                if error:
                    inv.malformed += 1
                    inv.malformed_in_a_row += 1
                    inv.observations = [{'error': 'Your previous reply was rejected: ' + error +
                                         '. Reply with exactly one JSON object that follows the output contract.'}]
                    if inv.malformed_in_a_row > self.limits.malformed_in_a_row:
                        self._terminate(inv, 'malformed_responses', error)
                    continue
                inv.malformed_in_a_row = 0
                inv.turn += 1
                if search is None and any(a['action'] == 'search_web' for a in actions):
                    search = self.search_factory()
                inv.observations = self._execute(inv, actions[:self.limits.actions_per_turn], frontier, documents,
                                                 ledger, ctx, fetcher, search, deadline, stop, guard)
                # Complete receipt: the exact state the model saw, what it proposed and what the tools answered.
                self.log('turn', {'investigation': inv.investigation_id, 'turn': inv.turn, 'state': json.loads(user),
                                  'actions': _redacted(actions), 'observations': inv.observations})
                self._store(inv, frontier, documents, ledger)
                inv.elapsed += self.clock() - begin
                begin = self.clock()
                self.checkpoint(inv)
        except Exception as exc:  # never lose the working memory on an unexpected failure
            self._terminate(inv, 'error', type(exc).__name__ + ': ' + str(exc)[:200])
        finally:
            if search is not None:
                search.close()
            self._store(inv, frontier, documents, ledger)
            inv.elapsed += self.clock() - begin
            if inv.status == 'finished':
                self._journal(inv, frontier, ledger)
            self.checkpoint(inv)
        return inv

    def _account(self, inv, reply: Reply, repair: bool):
        if reply.failure in ('budget_exhausted', 'per_call_ceiling', 'pricing_unverified', 'context_exceeded'):
            return
        inv.model_calls += 1
        if repair:
            inv.repair_calls += 1
        u = reply.usage or {}
        inv.usage['prompt_tokens'] += u.get('prompt_tokens') or 0
        inv.usage['completion_tokens'] += u.get('completion_tokens') or 0
        inv.usage['cache_hit'] += u.get('prompt_cache_hit_tokens') or 0
        inv.usage['cache_miss'] += u.get('prompt_cache_miss_tokens') or 0
        inv.usage['cost'] = round(inv.usage['cost'] + (reply.cost or 0.0), 6)
        inv.usage['reserved'] = round(inv.usage['reserved'] + reply.reserved, 6)

    def _journal(self, inv, frontier, ledger):
        for record in inv.searches:
            if record.get('_journaled'):
                continue
            self.journal.record(f"search:{record['purpose'] or 'unspecified'}", attempts=1,
                                successes=1 if record['locators'] else 0, evidence_count=record['evidence'])
            record['_journaled'] = True
            for a in record['attempts']:
                if a['provider'] and a['outcome'] in ('locators_found', 'empty'):
                    self.journal.learn(a['provider'], None)
                elif a['provider'] and (a['detail'] or '').startswith('http_'):
                    self.journal.learn(a['provider'], a['detail'])
        opened = {s.host for s in frontier.items.values() if s.status == 'opened' and s.origin != 'record'}
        failed = {s.host: s.detail for s in frontier.items.values() if s.status == 'failed' and s.host not in opened
                  and re.match(r'access_denied|robots_|http_202|host_closed|network_error|timeout', s.detail or '')}
        for host in opened:
            self.journal.learn(host, None)
        for host, detail in failed.items():
            self.journal.learn(host, detail, company_host=frontier.company_host)
        for s in frontier.items.values():
            if s.status in ('opened', 'failed') and s.origin != 'record':
                self.journal.record(f'open:{s.origin}:{s.source_type}', attempts=1,
                                    successes=1 if s.status == 'opened' else 0, evidence_count=s.yielded)
        self.journal.save()

    # ----------------------------------------------------------------- tools
    def _execute(self, inv, actions, frontier, documents, ledger, ctx, fetcher, search, deadline, stop, guard):
        observations = []
        progress = False
        reads = sum(a['action'] in ('open_page', 'read_document', 'inspect_evidence') for a in actions)
        fetcher.page_text = min(content.PAGE_TEXT, content.TURN_TEXT // max(reads, 1))
        for item in actions:
            if stop() or not guard():
                observations.append({'action': item['action'], 'outcome': 'skipped', 'detail': 'interrupted'})
                self._terminate(inv, 'interrupted')
                break
            name, args = item['action'], item['args']
            key = hashlib.sha256(json.dumps([name, args], sort_keys=True).encode()).hexdigest()[:16]
            repeats = inv.action_hashes.get(key, 0)
            inv.action_hashes[key] = repeats + 1
            if repeats and name not in ('identify_gaps', 'inspect_existing_evidence', 'inspect_company', 'cross_check'):
                obs = {'action': name, 'outcome': 'repeated', 'detail': 'identical action already executed; no new information'}
                if repeats + 1 >= self.limits.repeats:
                    self._terminate(inv, 'repetition', name)
            else:
                try:
                    obs = getattr(self, '_do_' + name)(inv, args, frontier, documents, ledger, ctx, fetcher, search, deadline)
                except web.BudgetExhausted:
                    obs = {'action': name, 'outcome': 'request_budget_exhausted'}
            if name == 'search_web' and obs.get('outcome') in ('quota_exhausted', 'provider_unavailable') and \
                    key + ':retry' not in inv.action_hashes:
                # It never ran, so asking once more later is not a repetition.
                inv.action_hashes[key + ':retry'] = 1
                inv.action_hashes.pop(key)
            obs.setdefault('action', name)
            progress = progress or bool(obs.pop('_progress', False))
            inv.journal.append({'turn': inv.turn, 'action': name, 'rationale': item['rationale'][:300],
                                'args': {k: (v if k != 'claims' else len(v)) for k, v in args.items()},
                                'outcome': obs.get('outcome'), 'at': now_iso()})
            observations.append(obs)
            if name == 'finish_company' or inv.termination:
                break
        inv.stagnant = 0 if progress else inv.stagnant + 1
        if inv.termination is None and inv.stagnant >= self.limits.stagnant_turns:
            self._terminate(inv, 'no_progress')
        return observations

    def _do_inspect_company(self, inv, args, *rest):
        return {'outcome': 'ok', 'company': {k: inv.company.get(k) for k in ('company', 'website', 'sector', 'aliases')}}

    def _do_inspect_existing_evidence(self, inv, args, frontier, documents, ledger, *rest):
        return {'outcome': 'ok', 'existing_graph': inv.existing or 'none recorded',
                'claims_this_investigation': [evidence.describe(c) for c in ledger.claims]}

    def _do_identify_gaps(self, inv, args, frontier, documents, ledger, *rest):
        return {'outcome': 'ok', 'gaps': evidence.gaps(ledger, inv.existing)}

    def _do_change_strategy(self, inv, args, *rest):
        inv.strategy.append({'turn': inv.turn, 'strategy': args['strategy'][:200]})
        return {'outcome': 'recorded'}

    def _do_cross_check(self, inv, args, frontier, documents, ledger, *rest):
        return {'outcome': 'ok', **evidence.cross_check(ledger, args['field'])}

    def _do_finish_company(self, inv, args, *rest):
        inv.finish = {k: args.get(k) for k in ('reason', 'qualification', 'basis', 'next_steps')}
        self._terminate(inv, 'finished', args['reason'])
        return {'outcome': 'finished'}

    def _do_search_web(self, inv, args, frontier, documents, ledger, ctx, fetcher, search, deadline):
        query = ' '.join(args['query'].split())
        qid = f'Q{len(inv.searches) + 1}'
        if len(inv.searches) >= self.limits.searches:
            return {'outcome': 'search_limit_reached'}
        reason = web.query_scope(query, inv.company['company'], frontier.company_host)
        if reason:
            return {'outcome': 'policy_excluded', 'detail': reason}
        earlier = next((r for r in inv.searches if web.same_search(query, r['query'], inv.company['company']) and
                        any(a['outcome'] in ('locators_found', 'empty') for a in r['attempts'])), None)
        if earlier:
            return {'outcome': 'near_duplicate', 'detail': f"same search as {earlier['qid']} ({earlier['outcome']}); "
                    'change the source type, name variant or publisher'}
        rows, attempts, outcome = search.search(query, inv.company['company'], deadline, self.clock)
        record = {'qid': qid, 'query': query, 'purpose': args.get('purpose'), 'outcome': outcome,
                  'attempts': attempts, 'locators': [], 'excluded': 0, 'duplicates': 0, 'evidence': 0}
        found = []
        for r in rows:
            item, status = frontier.add(r['url'], 'search', r['title'], r['snippet'], query=qid)
            if status == 'new':
                record['locators'].append(item.sid)
                found.append(item)
            elif status == 'duplicate':
                record['duplicates'] += 1
            else:
                record['excluded'] += 1
        if rows:
            record['outcome'] = 'locators_found' if found else 'duplicate' if record['duplicates'] else 'policy_excluded'
        inv.searches.append(record)
        frontier.rescore(evidence.open_gaps(evidence.gaps(ledger, inv.existing)))
        return {'outcome': record['outcome'], 'search': qid,
                'providers': [{'provider': a['provider'], 'outcome': a['outcome']} for a in attempts],
                'excluded_by_policy': record['excluded'], 'already_known': record['duplicates'],
                'candidates': [{'source': s.sid, 'type': s.source_type, 'url': s.url, 'document': s.document,
                                'untrusted_title': s.label, 'untrusted_snippet': s.context} for s in found[:10]],
                'note': 'Snippets are locators only; open a source to obtain citable passages.',
                '_progress': bool(found)}

    @staticmethod
    def _close_host(frontier, host, reason):
        for s in frontier.items.values():
            if s.host == host and s.status == 'pending':
                s.status, s.detail = 'failed', reason

    def _open(self, inv, source, frontier, documents, fetcher, deadline, gaps_open):
        if inv.pages >= self.limits.pages:
            return {'outcome': 'page_limit_reached', 'source': source.sid}
        if source.status == 'opened':
            doc = documents[source.sid]
            return {'outcome': 'already_opened', 'source': source.sid, 'passage_count': len(doc.passages),
                    'note': 'Use inspect_evidence to read more of this source.'}
        if source.status == 'failed':
            return {'outcome': 'retrieval_failed', 'source': source.sid, 'detail': source.detail}
        refusal = fetcher.closed(source.url)
        if refusal:
            # The host already refused this investigation: no request, no page spent, nothing left to offer.
            self._close_host(frontier, source.host, refusal)
            return {'outcome': 'retrieval_failed', 'source': source.sid, 'detail': refusal,
                    'note': 'this site cannot be read for this company; use another publisher'}
        inv.pages += 1
        result = fetcher.get(source.url)
        doc, failure = (None, result.failure) if result.raw is None else web.prepare(result.raw, source.url)
        self.log('fetch', {'investigation': inv.investigation_id, 'source': source.sid, 'url': source.url,
                           'outcome': failure or 'retrieved', 'status': result.status, 'robots': result.robots,
                           'bytes': len(result.raw or b''), 'kind': doc.kind if doc else None})
        if result.raw is None:
            source.status, source.detail = 'failed', result.failure
            inv.fetch_failures[result.failure] = inv.fetch_failures.get(result.failure, 0) + 1
            obs = {'outcome': 'retrieval_failed', 'source': source.sid, 'detail': result.failure}
            if refusal := fetcher.closed(source.url):
                self._close_host(frontier, source.host, refusal)
            if result.redirect:
                item, status = frontier.add(result.redirect, 'redirect', 'redirect target of ' + source.sid,
                                            parent=source.sid, depth=source.depth)
                if item is not None and status == 'new':
                    obs['redirect_candidate'] = {'source': item.sid, 'url': item.url, 'type': item.source_type}
            return obs
        if doc is None:
            source.status, source.detail = 'failed', failure
            inv.fetch_failures[failure] = inv.fetch_failures.get(failure, 0) + 1
            return {'outcome': 'retrieval_failed', 'source': source.sid, 'detail': failure}
        source.status = 'opened'
        if frontier.key(result.url) == frontier.key(source.url):
            source.url = result.url  # cite the www/apex address that actually answered
        source.document = source.document or doc.kind in ('pdf', 'office_xml')
        documents[source.sid] = doc
        added = []
        for link in doc.links[:120]:
            item, status = frontier.add(link['url'], web.link_kind(link), link['anchor'], link['context'],
                                        parent=source.sid, depth=source.depth + 1)
            if status == 'new':
                added.append(item)
        frontier.rescore(gaps_open)
        added.sort(key=lambda s: -s.score)
        tokens = [t for t in evidence.name_variants(inv.company['company'], inv.company.get('aliases') or ())]
        shown = content.ranked(doc, gaps_open, tokens, max_chars=fetcher.page_text)
        return {'outcome': 'retrieved', 'source': source.sid, 'url': source.url, 'kind': doc.kind,
                'untrusted_title': doc.title or None, 'published': doc.published,
                **({'partial': f'only the first pages of a {doc.pages_total}-page document could be read'}
                   if doc.pages_total else {}),
                'passage_count': len(doc.passages), 'passages_not_shown': len(doc.passages) - len(shown),
                'untrusted_passages': _untrusted(shown),
                'more': 'inspect_evidence(source, keyword|offset) shows passages not listed here.',
                'new_link_candidates': len(added),
                'top_links': [{'source': s.sid, 'type': s.source_type, 'url': s.url,
                               'untrusted_anchor': s.label or None} for s in added[:8]],
                '_progress': True}

    def _do_open_page(self, inv, args, frontier, documents, ledger, ctx, fetcher, search, deadline):
        gaps_open = evidence.open_gaps(evidence.gaps(ledger, inv.existing))
        if args.get('source'):
            source = frontier.get(args['source'])
            if source is None:
                return {'outcome': 'unknown_source', 'detail': 'use a source id from the frontier'}
        elif args.get('url'):
            try:
                url = web.normalize_url(args['url'])
            except (PermissionError, ValueError):
                return {'outcome': 'policy_excluded', 'detail': 'invalid_url'}
            if web.family(httpx.URL(url).host) != frontier.company_host and \
                    not httpx.URL(url).host.endswith('.' + frontier.company_host):
                return {'outcome': 'policy_excluded',
                        'detail': 'url only for the company website; locate other sources with search_web'}
            source, status = frontier.add(url, 'model', 'requested by agent')
            if source is None:
                return {'outcome': 'policy_excluded', 'detail': status}
        else:
            return {'outcome': 'invalid_arguments', 'detail': 'give source or url'}
        return self._open(inv, source, frontier, documents, fetcher, deadline, gaps_open)

    def _do_read_document(self, inv, args, frontier, documents, ledger, ctx, fetcher, search, deadline):
        source = frontier.get(args['source'])
        if source is None:
            return {'outcome': 'unknown_source'}
        source.document = True
        return self._open(inv, source, frontier, documents, fetcher, deadline,
                          evidence.open_gaps(evidence.gaps(ledger, inv.existing)))

    def _do_inspect_links(self, inv, args, frontier, documents, ledger, ctx, fetcher, search, deadline):
        source = frontier.get(args['source'])
        if source is None or source.status != 'opened':
            return {'outcome': 'source_not_retrieved'}
        keyword = (args.get('keyword') or '').casefold().strip()
        if keyword == 'sitemap':
            host = httpx.URL(source.url).host
            urls, failure = fetcher.sitemap(host)
            added = []
            for u in urls:
                item, status = frontier.add(u, 'sitemap', parent=source.sid, depth=source.depth + 1)
                if status == 'new':
                    added.append(item)
            frontier.rescore(evidence.open_gaps(evidence.gaps(ledger, inv.existing)))
            added.sort(key=lambda s: -s.score)
            return {'outcome': 'sitemap_read' if urls else 'sitemap_unavailable', 'detail': failure,
                    'urls_found': len(urls), 'new_candidates': len(added),
                    'top': [{'source': s.sid, 'url': s.url, 'type': s.source_type} for s in added[:15]],
                    '_progress': bool(added)}
        doc = documents[source.sid]
        links = [l for l in doc.links if not keyword or keyword in (l['url'] + ' ' + l['anchor'] + ' ' +
                                                                    (l.get('context') or '')).casefold()]
        rows = []
        for link in links[:40]:
            item, status = frontier.add(link['url'], web.link_kind(link), link['anchor'], link['context'],
                                        parent=source.sid, depth=source.depth + 1)
            if item is not None:
                rows.append({'source': item.sid, 'url': item.url, 'type': item.source_type, 'status': item.status,
                             'untrusted_anchor': item.label or None})
            elif status.startswith('excluded'):
                rows.append({'url': link['url'][:200], 'excluded': status.split(':', 1)[1]})
        return {'outcome': 'ok', 'links_matching': len(links), 'links': rows[:20]}

    def _do_inspect_evidence(self, inv, args, frontier, documents, ledger, ctx, fetcher, *rest):
        source = frontier.get(args['source'])
        if source is None or source.status != 'opened':
            return {'outcome': 'source_not_retrieved'}
        window, total = content.search_passages(documents[source.sid], args.get('keyword'), args.get('offset', 0),
                                                max_chars=fetcher.page_text)
        return {'outcome': 'ok' if window else 'no_matching_passages', 'source': source.sid, 'matching': total,
                'offset': args.get('offset', 0), 'passages_not_shown': max(0, total - args.get('offset', 0) - len(window)),
                'untrusted_passages': _untrusted(window), '_progress': bool(window)}

    def _do_propose_claim(self, inv, args, frontier, documents, ledger, ctx, *rest):
        results = []
        accepted = 0
        for claim in args['claims']:
            record, rejection = evidence.validate(claim, ctx)
            if rejection:
                ledger.rejected.append({**rejection, 'turn': inv.turn})
                results.append({'outcome': 'rejected', 'reason': rejection['reason'], 'detail': rejection['detail'],
                                'field': claim.get('field'), 'source': claim.get('source')})
                continue
            outcome = evidence.add(ledger, record)
            if outcome['outcome'] == 'accepted':
                accepted += 1
                src = frontier.get(record['provenance']['source'])
                src.yielded += 1
                for r in inv.searches:
                    if r['qid'] == src.query or (src.parent and frontier.get(src.parent) and
                                                 frontier.get(src.parent).query == r['qid']):
                        r['evidence'] += 1
                        r['outcome'] = 'evidence_recovered'
                if inv.first_claim_turn is None:
                    inv.first_claim_turn = inv.turn
            results.append({**outcome, 'field': record['field'], 'summary': evidence.describe(record),
                            'classification': record['classification'], 'corrections': record['corrections']})
        return {'outcome': f'{accepted} accepted', 'results': results, '_progress': accepted > 0}


# --------------------------------------------------------------------------- metrics

def metrics(inv: Investigation) -> dict:
    claims = inv.ledger['claims']
    sources = (inv.frontier or {}).get('items', [])
    by = lambda: {k: sum(1 for c in claims if c['field'] == k) for k in evidence.FIELDS}
    opened = [s for s in sources if s['status'] == 'opened']
    search_outcomes = {}
    provider_outcomes = {}
    for r in inv.searches:
        search_outcomes[r['outcome']] = search_outcomes.get(r['outcome'], 0) + 1
        for a in r['attempts']:
            k = f"{a['provider']}:{a['outcome']}"
            provider_outcomes[k] = provider_outcomes.get(k, 0) + 1
    rejected = {}
    for r in inv.ledger['rejected']:
        rejected[r['reason']] = rejected.get(r['reason'], 0) + 1
    return {
        'investigation': inv.investigation_id, 'termination': inv.termination, 'finish': inv.finish,
        'turns': inv.turn, 'model_calls': inv.model_calls, 'repair_calls': inv.repair_calls,
        'malformed': inv.malformed, 'model_failures': [f['failure'] for f in inv.model_failures],
        'usage': inv.usage, 'elapsed_s': round(inv.elapsed, 1), 'first_claim_turn': inv.first_claim_turn,
        'searches': len(inv.searches), 'search_outcomes': search_outcomes, 'provider_outcomes': provider_outcomes,
        'pages_attempted': inv.pages, 'pages_opened': len(opened),
        'documents_read': sum(1 for s in opened if s['document']), 'fetch_failures': inv.fetch_failures,
        'sources_opened_by_type': {t: sum(1 for s in opened if s['source_type'] == t)
                                   for t in {s['source_type'] for s in opened}},
        'sources_opened_by_origin': {o: sum(1 for s in opened if s['origin'] == o)
                                     for o in {s['origin'] for s in opened}},
        'frontier_size': len(sources), 'policy_excluded_locators': (inv.frontier or {}).get('excluded', 0),
        'claims_by_field': by(), 'claims_total': len(claims),
        'claims_independent': sum(1 for c in claims if c['provenance']['source_type'] != 'first_party'),
        'claims_estimates': sum(1 for c in claims if c['estimate']),
        'claims_with_conflicts': sum(1 for c in claims if c['conflicts']),
        'corroborations': sum(len(c['corroborations']) for c in claims),
        'corrections': sum(len(c['corrections']) for c in claims),
        'rejections': rejected, 'provenance_complete': all(
            c['provenance'].get(k) for c in claims for k in ('url', 'passage', 'quote', 'document_sha256')),
        # Passing the validator is not proof of support: unsupported claims are counted by manual review.
        'validator_accepted': len(claims),
        'strategy_changes': len(inv.strategy), 'gaps_final': evidence.gaps(evidence.Ledger.from_json(inv.ledger), inv.existing),
    }
