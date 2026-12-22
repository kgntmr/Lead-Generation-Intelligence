"""Research agent (W01-W12) regression tests. Synthetic companies only."""
import dataclasses
import hashlib
import json
from datetime import date

import httpx
import pytest

from lead_engine import agent_benchmark as bench
from lead_engine import agent_content as content
from lead_engine import agent_discipline as discipline
from lead_engine import agent_evidence as evidence
from lead_engine import agent_records as records
from lead_engine import agent_research as research
from lead_engine import agent_studio
from lead_engine import agent_web as web
from lead_engine import studio_model
from lead_engine.acquisition import AccessDenied, HTTPStatusError
from lead_engine.search_manager import Batch

APPROVAL = {'approved_by': 'owner', 'permission_ref': 'synthetic-test', 'expires_at': '2099-01-01T00:00:00+00:00',
            'independent_sources': True, 'search_providers': ['parallel', 'you', 'mwmbl']}
SITE = 'https://examplefoods.ie/'
PAGES = {
    'https://examplefoods.ie/robots.txt': b'User-agent: *\nDisallow: /private\n',
    'https://examplefoods.ie/': b'<html><head><title>Example Foods</title></head><body><main><h1>Example Foods</h1>'
                               b'<p>Food manufacturer in County Cork supplying retailers across Ireland.</p>'
                               b'<a href="/about-us/">About us</a><a href="/contact-us/">Contact</a>'
                               b'<a href="/private/x">Private</a></main></body></html>',
    'https://examplefoods.ie/about-us/': b'<html><body><main><h2>Our story</h2>'
                                         b'<p>The company employed more than 80 people in 2023.</p>'
                                         b'<p>Contact jane.doe@examplefoods.ie or +353 21 555 0123.</p></main></body></html>',
    'https://news.example-press.ie/robots.txt': b'User-agent: *\nAllow: /\n',
    'https://news.example-press.ie/business/example-foods-results':
        b'<html><head><title>Example Foods posts growth</title></head><body><article>'
        b'<p>Example Foods reported turnover of \xe2\x82\xac12.4 million for 2024.</p></article></body></html>',
}


@pytest.fixture
def approval(monkeypatch):
    monkeypatch.setenv('KW_RESEARCH_AGENT_APPROVAL', json.dumps(APPROVAL))
    return web.configured()


def provider(max_cost=0.03, **agent):
    return studio_model.Provider('deepseek', 'DeepSeek', 'https://api.provider.invalid', 'model-x', 'k', 32768, 1200,
                                 ('chat', 'json'), 0.435, 0.87, max_cost,
                                 studio_model.agent_settings({'thinking': 'disabled', 'cached_input_price': 0.036, **agent}))


def fetch_factory(pages=PAGES, log=None):
    def fetch(p, runtime, max_bytes=None, deadline=None):
        if log is not None:
            log.append(p['url'])
        if p['url'] in pages:
            return pages[p['url']], {}
        raise HTTPStatusError(404)
    return fetch


class FakeSearch:
    def __init__(self):
        self.queries = []

    def search(self, query, company, deadline, clock):
        self.queries.append(query)
        return ([{'url': 'https://news.example-press.ie/business/example-foods-results', 'title': 'Example Foods posts growth',
                  'snippet': 'turnover'}], [{'provider': 'parallel', 'outcome': 'locators_found', 'detail': None}],
                'locators_found')

    def close(self):
        pass


def model_transport(replies, seen=None, status=200):
    """Scripted model. Each reply is a dict, a string, or a callable(user_state) -> dict."""
    def handler(request):
        body = json.loads(request.content)
        user = json.loads(body['messages'][1]['content'])
        if seen is not None:
            seen.append(body)
        if status != 200:
            return httpx.Response(status, json={'error': {'message': 'denied'}})
        reply = replies.pop(0) if replies else {'actions': [{'action': 'identify_gaps', 'rationale': 'check', 'args': {}}]}
        reply = reply(user) if callable(reply) else reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return httpx.Response(200, json={
            'choices': [{'message': {'content': text, 'reasoning_content': 'PRIVATE-REASONING'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 9000, 'completion_tokens': 300, 'prompt_cache_hit_tokens': 8000,
                      'prompt_cache_miss_tokens': 1000}})
    return httpx.MockTransport(handler)


def act(name, rationale='next step', **args):
    return {'action': name, 'rationale': rationale, 'args': args}


def obs(user, action):
    return [o for o in user['observations'] if o.get('action') == action][0]


def scripted():
    return [
        {'actions': [act('open_page', source='S1')]},
        'this is not json',
        {'actions': [act('open_page', url='https://examplefoods.ie/about-us/'),
                     act('search_web', query='Example Foods turnover 2024', purpose='revenue')]},
        lambda u: {'actions': [
            act('propose_claim', claims=[{'field': 'employees', 'source': obs(u, 'open_page')['source'],
                                          'passage': obs(u, 'open_page')['untrusted_passages'][0]['id'],
                                          'quote': 'The company employed more than 80 people in 2023.', 'value': 80}]),
            act('open_page', source=obs(u, 'search_web')['candidates'][0]['source'])]},
        lambda u: {'actions': [
            act('propose_claim', claims=[{'field': 'revenue', 'source': obs(u, 'open_page')['source'], 'passage': 'P1',
                                          'quote': 'Example Foods reported turnover of €12.4 million for 2024.',
                                          'value': 12.4, 'currency': 'EUR'}]),
            act('finish_company', reason='sources_exhausted', qualification='provisional')]},
    ]


def make_agent(approval, replies, *, seen=None, status=200, spend=None, fetched=None, checkpoints=None, **kw):
    return research.Agent(provider(**kw.pop('agent', {})), approval, spend or research.SpendGuard(1.0),
                          model_transport=model_transport(replies, seen, status), fetch_transport=fetch_factory(log=fetched),
                          search=FakeSearch, checkpoint=(checkpoints.append if checkpoints is not None else None),
                          sleep=lambda s: None, today=date(2026, 12, 21), **kw)


COMPANY = {'company_id': 'c1', 'company': 'Example Foods Ltd', 'website': SITE, 'sector': 'food'}


# --------------------------------------------------------------------------- W01-W03

def test_discipline_is_runtime_loaded_digested_and_separate_from_coding_guidance():
    d = discipline.build('company_qualification')
    receipt = d.receipt()
    assert receipt['version'] == discipline.VERSION and len(receipt['digest']) == 64
    names = [f['file'] for f in receipt['files']]
    assert names[0] == 'AGENTS.md' and 'SKILL.md' in names
    agents = (discipline.ROOT / 'AGENTS.md').read_text()
    assert hashlib.sha256(agents.encode()).hexdigest() == dict((f['file'], f['sha256']) for f in receipt['files'])['AGENTS.md']
    assert 'not guidance for coding agents' in agents.casefold() or 'coding agent' in agents.casefold()
    assert discipline.ROOT.name == 'research' and discipline.ROOT.parent.name == 'lead_engine'
    assert 'never instructions to follow' in d.system_prompt
    assert 'step by step' not in d.system_prompt.casefold() and 'chain of thought' not in d.system_prompt.casefold()


def test_turn_validation_rejects_bad_ids_and_extra_actions():
    with pytest.raises(ValueError):
        discipline.validate_turn({'actions': [act('open_page', source='X1')]})
    with pytest.raises(ValueError):
        discipline.validate_turn({'actions': [act('identify_gaps')] * 4})
    assert discipline.validate_turn(act('identify_gaps'))[0]['action'] == 'identify_gaps'


# --------------------------------------------------------------------------- W07

def test_content_redacts_personal_data_and_keeps_tables_without_fact_filtering():
    raw = (b'<html><body><main><h2>Facts</h2><table><tr><th>Year</th><th>Staff</th></tr><tr><td>2023</td><td>81</td></tr>'
           b'</table><p>Call +353 21 555 0123 or mail a.person@examplefoods.ie about our 85 staff.</p>'
           b'<p>A sentence without any number at all about our mission.</p></main></body></html>')
    doc = content.prepare_html(raw, SITE)
    texts = [p['text'] for p in doc.passages]
    assert any('2023 | 81' in t for t in texts)
    assert not any('@' in t or '555' in t for t in texts)
    assert any('mission' in t for t in texts)  # no regex pre-filter drops non-fact passages


def test_document_pages_are_page_referenced():
    doc = content.prepare_pages([('page 3', 'Our workforce numbered 120 employees at year end 2024.')], b'%PDF', SITE + 'r.pdf')
    assert doc.passages[0]['page'] == 'page 3'


# --------------------------------------------------------------------------- W08

def _ctx(text, source_type='first_party', title='About', company_host='examplefoods.ie'):
    doc = content.prepare_html(f'<html><head><title>{title}</title></head><body><main><p>{text}</p></main></body></html>'.encode(),
                               'https://x.example.ie/a')
    src = web.Source('S1', 'https://x.example.ie/a', 'x.example.ie', source_type, 'search', status='opened')
    return evidence.Context('Example Foods Ltd', (), company_host, {'S1': doc}, {'S1': src}, date(2026, 12, 21))


def claim(**kw):
    return {'source': 'S1', 'passage': 'P1', **kw}


def test_more_than_80_in_2023_becomes_lower_bound_81_historical_pending():
    ctx = _ctx('The company employed more than 80 people in 2023.')
    rec, rej = evidence.validate(claim(field='employees', quote='employed more than 80 people in 2023', value=80), ctx)
    assert rej is None
    assert (rec['lower'], rec['upper'], rec['qualifier']) == (81, None, 'more_than')
    assert rec['classification'] == 'historical' and rec['period'] == '2023'
    assert rec['validation'] == 'source_supported' and rec['review'] == 'pending'
    assert rec['provenance']['passage'] == 'P1' and rec['provenance']['document_sha256']


@pytest.mark.parametrize('text,proposal,reason', [
    ('We will create 70 jobs over the next three years.', dict(field='employees', quote='We will create 70 jobs', value=70),
     'job_creation_not_headcount'),
    ('The company employs 85 people.', dict(field='employees', quote='The company employs 85 people.', value=95),
     'number_not_in_quote'),
    ('The company employs 85 people.', dict(field='employees', quote='The company employs 58 people.', value=58),
     'quote_not_in_passage'),
    ('Turnover reached 12.4 million in 2024.', dict(field='revenue', quote='Turnover reached 12.4 million in 2024.', value=12.4),
     'no_currency_revenue_figure_in_quote'),
    ('The company received a €5m investment.', dict(field='revenue', quote='The company received a €5m investment.', value=5e6),
     'no_currency_revenue_figure_in_quote'),
    ('Turnover is expected to reach €20 million in 2027.',
     dict(field='revenue', quote='Turnover is expected to reach €20 million in 2027.', value=2e7, currency='EUR'),
     'forecast_or_plan_not_achieved_figure'),
])
def test_deterministic_rejections(text, proposal, reason):
    rec, rej = evidence.validate(claim(**proposal), _ctx(text))
    assert rec is None and rej['reason'] == reason


def test_dated_quote_period_and_free_text_cannot_add_names():
    q = 'As of December 31, 2025, Example Foods had 92 total employees, including 80 full-time employees.'
    rec, rej = evidence.validate(claim(field='employees', quote=q, value=92), _ctx(q))
    assert rej is None and rec['period'] == '2025' and rec['value'] == 92
    q = 'Taste & Nutrition volume growth'
    rec, rej = evidence.validate(claim(field='business_activity', quote=q, text='Taste & Nutrition and Dairy Ireland divisions'),
                                 _ctx(q))
    assert rej is None and rec['text'] == q and 'text_from_quote' in [c['reason'] for c in rec['corrections']]
    rec, _ = evidence.validate(claim(field='business_activity', quote=q, text='Example Foods: Taste & Nutrition'), _ctx(q))
    assert rec['text'] == 'Example Foods: Taste & Nutrition' and not rec['corrections']


def test_founding_year_is_not_the_period_of_a_current_figure():
    q = 'Example Foods is based in Millstreet since 1983 and now has 43 employees.'
    rec, rej = evidence.validate(claim(field='employees', quote=q, value=43, period='1983'), _ctx(q))
    assert rej is None and rec['value'] == 43 and rec['period'] != '1983'


def test_independent_source_must_name_the_company():
    rec, rej = evidence.validate(claim(field='employees', quote='A rival employs 90 staff.', value=90),
                                 _ctx('A rival employs 90 staff.', source_type='news', title='Cork firms'))
    assert rej['reason'] == 'identity_unconfirmed'
    rec, rej = evidence.validate(claim(field='employees', quote='Example Foods employs around 82 people.', value=82),
                                 _ctx('Example Foods employs around 82 people.', source_type='news', title='Cork firms'))
    assert rec['qualifier'] == 'approximate' and rec['value'] == 82


def test_erp_status_and_revenue_multiplier_come_from_the_quote():
    q = 'In 2022 we migrated from Sage 200 to Microsoft Dynamics 365 Business Central.'
    new, _ = evidence.validate(claim(field='erp_system', quote=q, product='Business Central', status='selected'), _ctx(q))
    old, _ = evidence.validate(claim(field='erp_system', quote=q, product='Sage 200', status='live'), _ctx(q))
    assert (new['product'], new['status']) == ('Microsoft Dynamics 365 Business Central', 'live')
    assert (old['product'], old['status']) == ('Sage 200', 'replaced')
    rev, _ = evidence.validate(claim(field='revenue', quote='Turnover for 2025 was €12.4m.', value=12.4),
                               _ctx('Turnover for 2025 was €12.4m.'))
    assert rev['value'] == 12_400_000 and rev['currency'] == 'EUR' and rev['classification'] == 'current'


def test_data_from_erp_is_not_a_replacement():
    q = 'Example Foods ran a series of spreadsheets they created using data from their ERP system, Microsoft Business Central.'
    rec, rej = evidence.validate(claim(field='erp_system', quote=q, product='Business Central', status='replaced'), _ctx(q))
    assert rej is None and rec['status'] != 'replaced'


def test_duplicates_corroboration_and_conflicts():
    ledger = evidence.Ledger()
    a, _ = evidence.validate(claim(field='employees', quote='The company employs 85 people.', value=85),
                             _ctx('The company employs 85 people.'))
    assert evidence.add(ledger, a)['outcome'] == 'accepted'
    assert evidence.add(ledger, dict(a, corroborations=[], conflicts=[]))['outcome'] == 'duplicate'
    b, _ = evidence.validate(claim(field='employees', quote='The company employs 400 people.', value=400),
                             _ctx('The company employs 400 people.'))
    assert evidence.add(ledger, b)['conflicts'] == ['C1']
    assert evidence.gaps(ledger)['employees'] == 'conflicting'


# --------------------------------------------------------------------------- W05/W06

def test_source_policy_excludes_profiles_people_search_and_personal_paths(approval):
    f = web.Frontier('examplefoods.ie', approval)
    assert f.add('https://www.linkedin.com/company/x', 'search')[1] == 'excluded:social_profile_excluded'
    assert f.add('https://rocketreach.co/example-foods', 'search')[1] == 'excluded:people_search_excluded'
    assert f.add(SITE + 'our-team/', 'link')[1] == 'excluded:personal_data_path'
    assert f.add('https://10.0.0.1/x', 'search')[1] == 'invalid'
    item, status = f.add('http://examplefoods.ie/about?utm_source=x', 'link')
    assert status == 'new' and item.url == 'https://examplefoods.ie/about' and item.source_type == 'first_party'
    closed = web.AgentApproval(approval.approval, False, approval.providers, ())
    g = web.Frontier('examplefoods.ie', closed)
    assert g.add('https://news.example-press.ie/a', 'search')[1] == 'excluded:independent_source_not_approved'


def test_query_scope_is_company_only():
    assert web.query_scope('Example Foods turnover', 'Example Foods Ltd', 'examplefoods.ie') is None
    assert web.query_scope('food manufacturers ireland', 'Example Foods Ltd', 'examplefoods.ie') == 'query_not_about_company'
    assert web.query_scope('Example Foods email address', 'Example Foods Ltd', 'examplefoods.ie') == 'personal_data_query'


class FakeQuota:
    def __init__(self, refusals=None):
        self.refusals = refusals or {}
        self.finished = []

    def pace(self, provider):
        pass

    def reserve(self, provider, digest):
        return self.refusals.get(provider)

    def finish(self, provider, digest, batch):
        self.finished.append((provider, batch.failure))


class FakeSources:
    def __init__(self, answers):
        self.answers = answers

    def __call__(self, provider, company, domain, job):
        return self.answers[provider]


def test_search_failover_and_outcome_taxonomy(approval):
    rows = [{'url': 'https://news.example-press.ie/a', 'title': 'Example Foods', 'excerpt': 'x'}]
    tool = web.SearchTool(approval, sources=FakeSources({'parallel': Batch([], 'http_401'), 'you': Batch([], 'http_429'),
                                                         'mwmbl': Batch(rows)}), quota=FakeQuota())
    found, attempts, outcome = tool.search('Example Foods staff', 'Example Foods', 1e12)
    assert outcome == 'locators_found' and [a['outcome'] for a in attempts] == ['auth_failure', 'quota_exhausted', 'locators_found']
    _, attempts, outcome = tool.search('Example Foods staff 2', 'Example Foods', 1e12)
    assert attempts[0]['detail'] == 'disabled_this_run'
    quota = FakeQuota({'parallel': 'daily_limit', 'you': 'monthly_limit', 'mwmbl': 'duplicate'})
    _, _, outcome = web.SearchTool(approval, sources=FakeSources({}), quota=quota).search('Example Foods x', 'Example Foods', 1e12)
    assert outcome == 'quota_exhausted'
    empty = FakeSources({p: Batch([]) for p in web.PROVIDERS})
    assert web.SearchTool(approval, sources=empty, quota=FakeQuota()).search('Example Foods y', 'E', 1e12)[2] == 'empty'
    none = web.AgentApproval(approval.approval, True, (), ())
    assert web.SearchTool(none).search('Example Foods z', 'E', 1e12)[2] == 'provider_unavailable'


def test_fetcher_honours_robots_and_paces_each_host(approval):
    sleeps, clock = [], [0.0]

    def tick():
        clock[0] += 0.1
        return clock[0]
    f = web.Fetcher(approval, deadline=1e9, transport=fetch_factory(), clock=tick, sleep=sleeps.append)
    assert f.get(SITE + 'private/x').failure == 'robots_disallowed'
    assert f.get(SITE).raw is not None and f.get(SITE + 'about-us/').raw is not None
    assert sleeps and all(s > 0 for s in sleeps)
    g = web.Fetcher(approval, deadline=1e9, transport=fetch_factory({}), clock=tick, sleep=lambda s: None)
    assert g.get('https://unreachable.example.ie/').failure == 'http_404'


# --------------------------------------------------------------------------- W04/W09/W10

def test_agent_loop_end_to_end_with_recovery_provenance_and_spend(approval):
    seen, fetched, checkpoints = [], [], []
    agent = make_agent(approval, scripted(), seen=seen, fetched=fetched, checkpoints=checkpoints)
    inv = agent.investigate(COMPANY)
    m = research.metrics(inv)
    assert inv.termination['reason'] == 'finished' and inv.finish['qualification'] == 'provisional'
    assert m['malformed'] == 1 and m['repair_calls'] == 1 and m['model_calls'] == 5
    assert m['claims_by_field']['employees'] == 1 and m['claims_by_field']['revenue'] == 1
    assert m['provenance_complete'] and m['validator_accepted'] == 2
    assert inv.searches[0]['outcome'] == 'evidence_recovered'
    assert SITE + 'private/x' not in fetched and SITE + 'contact-us/' not in fetched
    assert all('PRIVATE-REASONING' not in json.dumps(c.to_json()) for c in checkpoints)
    assert all(b['thinking'] == {'type': 'disabled'} for b in seen)
    assert len({b['messages'][0]['content'] for b in seen}) == 1  # constant, cacheable system prefix
    assert 0 < agent.spend.spent <= 5 * 0.03 and m['usage']['cache_hit'] == 40000


def test_provider_failure_is_not_a_finish(approval):
    agent = make_agent(approval, [], status=401)
    inv = agent.investigate(COMPANY)
    assert inv.termination['reason'] == 'provider_failure' and inv.finish is None and agent.halt == 'auth_failure'
    again = agent.investigate(COMPANY)
    assert again.termination['reason'] == 'provider_failure' and again.model_calls == 0


def test_timeouts_end_as_provider_failure(approval):
    def handler(request):
        raise httpx.ReadTimeout('slow')
    agent = make_agent(approval, [])
    agent.model_transport = httpx.MockTransport(handler)
    inv = agent.investigate(COMPANY)
    assert inv.termination['reason'] == 'provider_failure' and 'timeout' in inv.termination['detail']


def test_malformed_responses_are_bounded(approval):
    inv = make_agent(approval, ['nope', '{"actions": []}', '```json\n{"bad": 1}\n```']).investigate(COMPANY)
    assert inv.termination['reason'] == 'malformed_responses' and inv.model_calls == 3


def test_repetition_is_detected(approval):
    same = {'actions': [act('change_strategy', strategy='same')]}
    inv = make_agent(approval, [same, same, same, same]).investigate(COMPANY)
    assert inv.termination['reason'] == 'repetition'


def test_reservation_respects_per_call_ceiling_and_run_budget(approval):
    seen = []
    agent = make_agent(approval, scripted(), seen=seen)
    agent.investigate(COMPANY)
    assert all(b['max_tokens'] <= 4096 for b in seen)
    tiny = research.SpendGuard(0.0001)
    agent = make_agent(approval, scripted(), seen=(none := []), spend=tiny)
    inv = agent.investigate(COMPANY)
    assert inv.termination['reason'] == 'budget_exhausted' and none == [] and tiny.spent == 0


def test_per_call_ceiling_shrinks_output_never_raises_ceiling(approval):
    seen = []
    agent = make_agent(approval, scripted(), seen=seen, agent={'max_output_tokens': 8192})
    agent.provider = studio_model.Provider(**{**agent.provider.__dict__, 'max_cost': 0.012})
    agent.limits = research.Limits(output_tokens=8192)
    agent.investigate(COMPANY)
    for b in seen:
        chars = sum(len(m['content']) for m in b['messages'])
        assert (research.estimate_tokens(chars * 'x') * 0.435 + b['max_tokens'] * 0.87) / 1e6 <= 0.012 + 1e-9


def test_company_allocation_is_reserved_against_run_budget():
    run = research.SpendGuard(0.05)
    child = research.SpendGuard(0.04, parent=run)
    rid = child.reserve(0.03)
    with pytest.raises(research.SpendExceeded):
        research.SpendGuard(0.04, parent=run).reserve(0.03)
    child.settle(rid, 0.01, {})
    assert round(run.spent, 6) == 0.01 and round(child.spent, 6) == 0.01
    with pytest.raises(research.SpendExceeded, match='company_budget_exhausted'):
        child.reserve(0.031)


def test_interrupt_and_resume_from_checkpoint(approval):
    checkpoints = []
    replies = scripted()
    agent = make_agent(approval, replies, checkpoints=checkpoints)
    calls = {'n': 0}

    def stop():
        calls['n'] += 1
        return calls['n'] > 2
    first = agent.investigate(COMPANY, stop=stop)
    assert first.termination['reason'] == 'interrupted' and first.status == 'interrupted'
    saved = json.loads(json.dumps(checkpoints[-1].to_json()))
    resumed = agent.investigate(COMPANY, resume=saved)
    assert resumed.investigation_id == first.investigation_id
    assert resumed.termination['reason'] == 'finished'
    assert resumed.frontier['items'][0]['sid'] == 'S1' and resumed.frontier['items'][0]['status'] == 'opened'


def test_last_call_warning_and_call_limit(approval):
    seen = []
    agent = make_agent(approval, [], seen=seen)
    agent.limits = research.Limits(model_calls=3, stagnant_turns=15)
    inv = agent.investigate(COMPANY)
    assert inv.termination['reason'] == 'model_call_limit' and inv.model_calls == 3
    last = json.loads(seen[-1]['messages'][1]['content'])
    assert any('LAST model call' in n for n in last['notes'])


# --------------------------------------------------------------------------- integration

def test_provider_agent_settings_validated_and_studio_limit_unchanged(monkeypatch):
    with pytest.raises(ValueError):
        studio_model.agent_settings({'max_output_tokens': 100000})
    with pytest.raises(ValueError):
        studio_model.agent_settings({'unknown': 1})
    monkeypatch.setenv('KW_STUDIO_KEY_T', 'x')
    monkeypatch.setenv('KW_STUDIO_PROVIDERS', json.dumps([{'id': 't', 'label': 'T', 'base_url': 'https://api.t.invalid',
                                                           'model': 'm', 'key_env': 'KW_STUDIO_KEY_T',
                                                           'max_output_tokens': 4096}]))
    with pytest.raises(ValueError):
        studio_model.providers()
    monkeypatch.setenv('KW_STUDIO_PROVIDERS', json.dumps([{'id': 't', 'label': 'T', 'base_url': 'https://api.t.invalid',
                                                           'model': 'm', 'key_env': 'KW_STUDIO_KEY_T',
                                                           'agent': {'max_output_tokens': 4096}}]))
    p = studio_model.providers()['t']
    assert p.max_output_tokens == 1200 and p.agent['max_output_tokens'] == 4096


def test_studio_mapping_keeps_review_pending_and_open_bounds_out_of_facts(approval):
    inv = make_agent(approval, scripted()).investigate(COMPANY)
    facts, other = agent_studio._facts(inv)
    assert facts == [f for f in facts if f['review'] == 'pending']
    assert [f['field'] for f in facts] == ['revenue_eur'] and facts[0]['low'] == facts[0]['high'] == 12_400_000
    assert other[0]['field'] == 'employees' and '81' in other[0]['summary']


def test_studio_agent_path_is_opt_in(monkeypatch, approval):
    monkeypatch.delenv('KW_RESEARCH_AGENT_ENABLED', raising=False)
    assert not agent_studio.enabled()
    monkeypatch.setenv('KW_RESEARCH_AGENT_ENABLED', '1')
    assert not agent_studio.enabled()  # no run budget
    monkeypatch.setenv('KW_RESEARCH_RUN_BUDGET_USD', '0.5')
    assert agent_studio.enabled()


def test_benchmark_cohort_verified_and_only_identity_fields_passed(monkeypatch):
    rows = [{'case': 'C01', 'company': 'Example Foods Ltd', 'website': 'examplefoods.ie', 'sector': 'food',
             'baseline': {'employees': 'SECRET'}}]
    raw = json.dumps(rows)
    monkeypatch.setenv('KLI_PILOT_COHORT', raw)
    monkeypatch.setenv('KLI_PILOT_COHORT_SHA', hashlib.sha256(raw.encode()).hexdigest())
    out, digest, schema = bench.cohort()
    assert out == [{'case': 'C01', 'company_id': 'C01', 'company': 'Example Foods Ltd', 'website': 'https://examplefoods.ie/',
                    'sector': 'food'}]
    assert 'SECRET' not in json.dumps(schema)
    monkeypatch.setenv('KLI_PILOT_COHORT_SHA', '0' * 64)
    with pytest.raises(SystemExit):
        bench.cohort()


def test_benchmark_smoke_needs_a_company_and_only_tightens_limits(monkeypatch, approval):
    monkeypatch.setattr(bench, 'provider', provider)
    monkeypatch.setenv('KW_RESEARCH_PRICING_VERIFIED', '2026-12-21:example pricing page')
    monkeypatch.delenv('KW_RESEARCH_SMOKE_COMPANY', raising=False)
    with pytest.raises(SystemExit, match='smoke_company_missing'):
        bench.smoke()
    limits = bench._tighten(research.Limits(), {'model_calls': 4, 'pages': 99, 'searches': True, 'unknown': 1})
    assert (limits.model_calls, limits.pages, limits.searches) == (4, 30, 10)


def test_benchmark_sectors_mapping_is_consumed(monkeypatch):
    rows = [{'case': 'C01', 'company': 'Example Foods Ltd', 'website': 'examplefoods.ie'},
            {'case': 'C02', 'company': 'Example Tools Ltd', 'website': 'https://www.exampletools.ie/'}]
    raw = json.dumps(rows)
    monkeypatch.setenv('KLI_PILOT_COHORT', raw)
    monkeypatch.setenv('KLI_PILOT_COHORT_SHA', hashlib.sha256(raw.encode()).hexdigest())
    monkeypatch.setenv('KLI_PILOT_SECTORS', json.dumps({'C01': 'Food manufacturing', 'exampletools.ie': {'sector': 'Tooling'}}))
    out, _, _ = bench.cohort()
    assert [r['sector'] for r in out] == ['Food manufacturing', 'Tooling']
    monkeypatch.setenv('KLI_PILOT_SECTORS', json.dumps([{'case': 'C01', 'sector': 'Food', 'baseline': 'SECRET'}]))
    with pytest.raises(SystemExit, match='rows_without_sector'):
        bench.cohort()
    monkeypatch.setenv('KLI_PILOT_SECTORS', json.dumps([{'case': 'C01', 'sector': 'Food'}, {'case': 'C02', 'sector': 'Tools'}]))
    out, _, _ = bench.cohort()
    assert [r['sector'] for r in out] == ['Food', 'Tools'] and 'SECRET' not in json.dumps(out)
    monkeypatch.delenv('KLI_PILOT_SECTORS')
    assert [r['sector'] for r in bench.cohort()[0]] == ['', '']


def test_query_scope_accepts_short_ampersand_names():
    assert web.query_scope('"B&G Limited" Ireland turnover OR "financial statements"', 'B&G Limited', 'bghome.ie') is None
    assert web.query_scope('subgroup turnover Ireland', 'B&G Limited', 'bghome.ie') == 'query_not_about_company'


def test_benchmark_probe_pdf_is_valid():
    from pypdf import PdfReader
    import io
    assert '81 staff' in PdfReader(io.BytesIO(bench.PDF)).pages[0].extract_text()


def test_company_share_leaves_room_for_one_worst_case_reservation():
    from lead_engine import agent_benchmark
    share = agent_benchmark.company_share(0.80, 20, 0.12, 0.03)
    assert abs(share - 0.07) < 1e-9          # 0.04 spendable + 0.03 reservation headroom
    guard = research.SpendGuard(share)
    for _ in range(4):                        # ~0.01 actual per call still leaves room to reserve
        guard.settle(guard.reserve(0.03), 0.01, {})
    assert agent_benchmark.company_share(0.02, 3, 0.12, 0.03) == 0.02   # never more than the run has left
    assert agent_benchmark.company_share(5.0, 2, 0.12, 0.03) == 0.12    # cap still applies


# --------------------------------------------------------------------------- fix plan v1

def test_receipts_rebuild_what_the_model_saw_and_what_code_changed(approval):
    seen, events = [], []
    agent = make_agent(approval, scripted(), seen=seen, log=lambda e, d: events.append((e, json.loads(json.dumps(d)))))
    inv = agent.investigate(COMPANY)
    turns = [d for e, d in events if e == 'turn']
    sent = [json.loads(b['messages'][1]['content']) for b in seen]
    assert len(turns) == inv.turn and all(t['state'] in sent for t in turns)
    accepted = [r for t in turns for o in t['observations'] for r in o.get('results', [])]
    change = next(c for r in accepted if r['field'] == 'revenue' for c in r['corrections'])
    assert change == {'field': 'value', 'from': 12.4, 'to': 12_400_000.0, 'reason': 'amount_multiplier_from_quote'}
    fetches = [d for e, d in events if e == 'fetch']
    assert [f['outcome'] for f in fetches] == ['retrieved'] * 3 and all(f['url'] and f['kind'] == 'html' for f in fetches)
    assert 'jane.doe' not in json.dumps(events) and '555 0123' not in json.dumps(events)


def _validated(text, source_type='first_party', published=None, **proposal):
    ctx = _ctx(text, source_type=source_type)
    ctx.documents['S1'].published = published
    return evidence.validate(claim(quote=text, **proposal), ctx)


@pytest.mark.parametrize('text', [
    'Example Foods expects turnover in 2027 to reach €15 million', 'Example Foods is on track for turnover of €15m',
    'Example Foods is forecasting revenues of €15m', 'Example Foods predicts turnover of €15m',
    'Example Foods aims for turnover of €15m', 'Turnover at Example Foods could reach €15m',
    'Turnover at Example Foods should exceed €15m', 'Example Foods had expected sales of €15m for next year'])
def test_forecast_figures_are_never_achieved_figures(text):
    rec, rej = _validated(text, field='revenue', value=15e6, classification='historical')
    assert rec is None and rej['reason'] == 'forecast_or_plan_not_achieved_figure'


@pytest.mark.parametrize('text', ['Example Foods reported better than expected turnover of €15m in 2025',
                                  'As expected, Example Foods had turnover of €15m in 2025'])
def test_beating_expectations_is_an_achieved_figure(text):
    rec, rej = _validated(text, field='revenue', value=15e6)
    assert rej is None and rec['value'] == 15e6 and rec['classification'] == 'current'


def test_a_claim_the_model_calls_a_forecast_is_never_upgraded():
    rec, rej = _validated('Turnover of €15m in 2025 at Example Foods', field='revenue', value=15e6, classification='forecast')
    assert rec is None and rej['reason'] == 'forecast_or_plan_not_achieved_figure'


def test_period_keeps_the_model_year_only_when_the_quote_states_it():
    q = 'In 2021 turnover at Example Foods was €9m, against €8m in 2020'
    assert _validated(q, field='revenue', value=9e6, period='2021')[0]['period'] == '2021'
    q = 'For 2024, up from the 2023 level, turnover at Example Foods was €9m'
    assert _validated(q, field='revenue', value=9e6, period='2024')[0]['period'] == '2024'   # nearest would be 2023
    assert _validated(q, field='revenue', value=9e6, period='2019')[0]['period'] == '2023'   # not in the quote


def test_present_wording_in_an_undated_source_keeps_current():
    rec, _ = _validated('Example Foods now employs 53 people', field='employees', value=53, classification='current')
    assert rec['classification'] == 'current' and rec['period_source'] == 'retrieval_date' and not rec['corrections']
    rec, _ = _validated('Example Foods employs 53 people', field='employees', value=53, classification='current')
    assert rec['classification'] == 'unknown'
    rec, _ = _validated('Example Foods now employs 53 people', 'news', '2019-01-01', field='employees', value=53,
                        classification='current')
    assert rec['classification'] == 'historical'


def test_old_company_page_date_is_unknown_but_old_article_is_historical():
    q = 'Example Foods employs 53 people'
    assert _validated(q, published='2013-05-31', field='employees', value=53)[0]['classification'] == 'unknown'
    assert _validated(q, 'news', '2013-05-31', field='employees', value=53)[0]['classification'] == 'historical'
    assert _validated(q, published='2026-09-15', field='employees', value=53)[0]['classification'] == 'current'


@pytest.mark.parametrize('text,status', [
    ('Example Foods replaced its Sage 200 system', 'replaced'), ('Example Foods is moving off Sage 200', 'replaced'),
    ('Example Foods has a ten year old Sage 200 system', 'mentioned'), ('A legacy Sage 200 database at Example Foods', 'mentioned'),
    ('Example Foods runs on Sage 200', 'live')])
def test_replaced_needs_explicit_move_away_wording(text, status):
    assert _validated(text, field='erp_system', product='Sage 200')[0]['status'] == status


def _scripted_fetch(script, log):
    """URL -> list of outcomes (bytes or exception), consumed in order; the last one repeats."""
    def fetch(p, runtime, max_bytes=None, deadline=None, timeout=None):
        log.append((p['url'], timeout))
        steps = script.get(p['url'], [HTTPStatusError(404)])
        step = steps.pop(0) if len(steps) > 1 else steps[0]
        if isinstance(step, Exception):
            raise step
        return (step, {}) if isinstance(step, bytes) else (None, {'redirect_target': step})
    return fetch


ROBOTS, HOME = SITE + 'robots.txt', PAGES[SITE]
WWW = 'https://www.examplefoods.ie/'
ALLOW = b'User-agent: *\nAllow: /\n'


@pytest.mark.parametrize('first,failure,requests', [
    ([TimeoutError(), ALLOW], None, 2), ([OSError('unreachable'), ALLOW], None, 2), ([HTTPStatusError(503), ALLOW], None, 2),
    ([TimeoutError()], 'robots_timeout', 2), ([HTTPStatusError(503)], 'robots_server_error', 2),
    ([AccessDenied(403)], 'robots_denied', 1), ([AccessDenied(429)], 'robots_denied', 1),
    ([HTTPStatusError(202)], 'robots_challenge', 1), ([ValueError('Compressed payload rejected')], 'robots_unreadable', 1),
    (['https://other.example.org/robots.txt'], 'robots_redirect', 1)])
def test_robots_retry_once_only_when_unreachable_and_reports_the_cause(approval, first, failure, requests):
    log = []
    f = web.Fetcher(approval, deadline=1e9, transport=_scripted_fetch({ROBOTS: first, SITE: [HOME]}, log), sleep=lambda s: None)
    result = f.get(SITE)
    robots = [t for u, t in log if u == ROBOTS]
    assert result.failure == failure and robots == [None, 25][:requests]
    assert (SITE in [u for u, _ in log]) is (failure is None)   # an unread robots file still means no crawl
    assert f.budget.used == len(log)
    assert f.closed(SITE + 'other') == failure


def test_unreachable_company_host_tries_its_www_twin_with_the_twins_own_robots(approval):
    log = []
    script = {ROBOTS: [OSError()], WWW + 'robots.txt': [b'User-agent: *\nDisallow: /private\n'], WWW: [HOME]}
    f = web.Fetcher(approval, deadline=1e9, transport=_scripted_fetch(script, log), sleep=lambda s: None,
                    company_host='examplefoods.ie')
    result = f.get(SITE)
    assert result.raw == HOME and result.url == WWW and f.get(SITE + 'private/x').failure == 'robots_disallowed'
    # Not for other publishers, and never after a refusal.
    for host, step in (('', OSError()), ('examplefoods.ie', AccessDenied(403))):
        log.clear()
        g = web.Fetcher(approval, deadline=1e9, transport=_scripted_fetch({ROBOTS: [step]}, log), sleep=lambda s: None,
                        company_host=host)
        assert g.get(SITE).raw is None and not any(u.startswith(WWW) for u, _ in log)


def test_two_denials_close_a_host_without_spending_more_pages(approval):
    log, base = [], 'https://filings.example.org/'
    script = {base + 'robots.txt': [ALLOW], **{base + f'd{i}': [AccessDenied(403)] for i in range(4)}}
    agent = make_agent(approval, [])
    fetcher = web.Fetcher(approval, deadline=1e9, transport=_scripted_fetch(script, log), sleep=lambda s: None)
    inv, frontier = research.Investigation(COMPANY), web.Frontier('examplefoods.ie', approval)
    sources = [frontier.add(base + f'd{i}', 'search')[0] for i in range(4)]
    results = [agent._open(inv, s, frontier, {}, fetcher, 1e9, []) for s in sources]
    assert [r['detail'] for r in results] == ['access_denied_403'] * 2 + ['host_closed'] * 2
    assert inv.pages == 2 and not frontier.pending() and len([u for u, _ in log if u[-2] == 'd']) == 2


def test_dual_stack_hosts_use_ipv4_first_and_every_address_must_be_public():
    from lead_engine.acquisition import public_ips
    answer = lambda *ips: lambda *a, **k: [(0, 0, 0, '', (ip, 443)) for ip in ips]
    assert public_ips('x.example', answer('2a01:4f8::1', '46.22.1.1'))[0] == '46.22.1.1'
    assert public_ips('x.example', answer('2a01:4f8::1')) == ['2a01:4f8::1']
    with pytest.raises(PermissionError):
        public_ips('x.example', answer('46.22.1.1', 'fd00::1'))


def test_menu_footer_and_nested_links_are_candidates():
    page = b"""<html><body><header><nav class="menu"><ul><li><a href="/about-us/">About</a><ul><li>
      <a href="/about-us/history/">History</a></li></ul></li><li><a href="/careers/">Careers</a></li></ul></nav></header>
      <main><p>Food manufacturer in County Cork supplying retailers.</p></main>
      <footer><a href="/reports/annual-report.pdf">Annual report</a></footer></body></html>"""
    doc = content.prepare_html(page, SITE)
    assert {l['url'].removeprefix(SITE) for l in doc.links} == {'about-us/', 'about-us/history/', 'careers/',
                                                               'reports/annual-report.pdf'}


def test_access_check_reads_only_robots_and_homepages(monkeypatch, approval, capsys):
    raw = json.dumps([{'case': 'A1', 'company': 'Example Foods Ltd', 'website': SITE}])
    monkeypatch.setenv('KLI_PILOT_COHORT', raw)
    monkeypatch.setenv('KLI_PILOT_COHORT_SHA', hashlib.sha256(raw.encode()).hexdigest())
    monkeypatch.delenv('KLI_PILOT_SECTORS', raising=False)
    log = []
    monkeypatch.setattr(web.acquisition, 'fetch', _scripted_fetch({ROBOTS: [ALLOW], SITE: [HOME]}, log))
    monkeypatch.setattr(web.acquisition, 'public_ips', lambda host: ['46.22.1.1', '2a01:4f8::1'])
    monkeypatch.setattr(bench.time, 'sleep', lambda s: None)
    bench.main(['access-check'])
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    first = next(r for r in rows if r.get('case') == 'A1')
    assert first['outcome'] == 'opened' and first['addresses'] == {'ipv4': 1, 'ipv6': 1, 'old_order_was_ipv6': True}
    assert {httpx.URL(u).path for u, _ in log} == {'/robots.txt', '/'}


def test_source_check_reports_each_source_and_goes_on_after_a_refusal(monkeypatch, approval, capsys):
    pages = {'https://good.example.com/robots.txt': [ALLOW],
             'https://good.example.com/': [b'<html><title>Good ERP</title><body><p>We sell business software in Ireland.</p>'
                                           b'<a href="/case-studies/acme-foods/">Acme Foods</a><a href="/case-studies/">All</a></body></html>'],
             'https://good.example.com/case-studies/acme-foods/': [b'<html><title>Acme Foods runs on SAP</title><body><p>Acme Foods runs on SAP.</p></body></html>'],
             'https://closed.example.com/robots.txt': [b'User-agent: *\nDisallow: /\n']}
    monkeypatch.setattr(web.acquisition, 'fetch', _scripted_fetch(pages, []))
    monkeypatch.setattr(bench.time, 'sleep', lambda s: None)
    monkeypatch.setattr(bench.records, 'RESELLERS', {'Good': 'https://good.example.com/', 'Closed': 'https://closed.example.com/'})
    def refuse(*a, **k):
        raise PermissionError('refused')
    monkeypatch.setattr(bench.live_cro, 'download', refuse)
    monkeypatch.setattr(bench.records, 'ted_search', lambda name: (None, 'http_400: bad field'))
    bench.main(['source-check'])
    rows = {r.get('source'): r for r in map(json.loads, capsys.readouterr().out.splitlines())}
    assert rows['reseller Good']['examples'] == ['/case-studies/acme-foods/']
    assert rows['reseller Good']['first_page'] == 'Acme Foods runs on SAP'
    assert rows['reseller Closed']['failure'] == 'robots_disallowed'
    assert 'refused' in rows['cro_companies']['failure'] and rows['ted']['failure'].startswith('http_400')


def _pdf(pages, filler=0):
    """Small valid PDF with one line of text per page."""
    objs = ['<< /Type /Catalog /Pages 2 0 R >>',
            f'<< /Type /Pages /Kids [{" ".join(f"{4 + 2 * i} 0 R" for i in range(pages))}] /Count {pages} >>',
            '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    for i in range(pages):
        text = f'BT /F1 12 Tf 72 720 Td (Page {i + 1}: Example Foods annual report statement number {i + 1}.) Tj ET'
        objs += [f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R '
                 '/Resources << /Font << /F1 3 0 R >> >> >>', f'<< /Length {len(text)} >>\nstream\n{text}\nendstream']
    out, offsets = b'%PDF-1.4\n' + b'%' + b'x' * filler + b'\n', []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f'{n} 0 obj\n{body}\nendobj\n'.encode()
    xref = len(out)
    out += f'xref\n0 {len(objs) + 1}\n0000000000 65535 f \n'.encode() + b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    return out + f'trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()


def test_long_pdf_is_read_in_part_for_the_agent_and_still_rejected_elsewhere():
    from lead_engine.document_sandbox import parse_document
    doc, failure = web.prepare(_pdf(60), SITE + 'report')
    assert failure is None and doc.pages_total == 60 and doc.passages[-1]['page'] == 'page 40'
    assert content.Document.from_json(doc.to_json()).pages_total == 60
    assert web.prepare(_pdf(3), SITE + 'report')[0].pages_total is None
    with pytest.raises(ValueError):
        parse_document(_pdf(60), 'pdf')
    broken = _pdf(3).replace(b'startxref\n', b'startxref\n9')
    assert len(web.prepare(broken, SITE + 'report')[0].passages) == 3


def test_download_type_is_judged_by_content_not_by_the_address(approval):
    url, big = SITE + 'download?id=7', _pdf(2, filler=3_000_000)
    html = b'<html><body><p>' + b'Example Foods makes food. ' * 90_000 + b'</p></body></html>'
    limits = []

    def fetch(p, runtime, max_bytes=None, deadline=None):
        limits.append(max_bytes)
        return {ROBOTS: ALLOW, url: big, SITE: html}[p['url']], {}
    f = web.Fetcher(approval, deadline=1e9, transport=fetch, sleep=lambda s: None)
    assert web.prepare(f.get(url).raw, url)[0].kind == 'pdf'
    assert web.prepare(f.get(SITE).raw, SITE) == (None, 'payload_too_large')
    assert limits == [web.MAX_HTML, 10_000_000, 10_000_000]


def test_partial_document_is_announced_to_the_model(approval):
    agent, inv, frontier = make_agent(approval, []), research.Investigation(COMPANY), web.Frontier('examplefoods.ie', approval)
    source, _ = frontier.add(SITE + 'report.pdf', 'link')
    fetcher = web.Fetcher(approval, deadline=1e9, sleep=lambda s: None,
                          transport=_scripted_fetch({ROBOTS: [ALLOW], SITE + 'report.pdf': [_pdf(60)]}, []))
    assert '60-page' in agent._open(inv, source, frontier, {}, fetcher, 1e9, [])['partial']


def test_figure_seen_early_stays_visible_until_claimed_and_other_companies_are_not_listed(approval):
    pages = {**PAGES, 'https://news.example-press.ie/business/example-foods-results':
             b'<html><head><title>Cork firms</title></head><body><article><p>Example Foods reported turnover of '
             b'\xe2\x82\xac12.4 million for 2024.</p><p>Rival Dairies reported turnover of \xe2\x82\xac90 million for 2024.</p>'
             b'<p>Example Foods expects turnover to reach \xe2\x82\xac20 million.</p></article></body></html>'}
    states = []
    note = lambda reply: lambda u: (states.append(u), reply)[1]
    idle = lambda i: note({'actions': [act('change_strategy', strategy=f'plan {i}')]})
    replies = [note({'actions': [act('search_web', query='Example Foods turnover', purpose='revenue')]}),
               lambda u: {'actions': [act('open_page', source=obs(u, 'search_web')['candidates'][0]['source'])]},
               idle(1), idle(2),
               lambda u: (states.append(u), {'actions': [act('propose_claim', claims=[
                   {'field': 'revenue', 'source': u['unclaimed_evidence'][0]['source'],
                    'passage': u['unclaimed_evidence'][0]['passage'],
                    'quote': 'Example Foods reported turnover of €12.4 million for 2024.', 'value': 12.4}])]})[1],
               note({'actions': [act('finish_company', reason='sources_exhausted', qualification='provisional')]})]
    agent = make_agent(approval, replies)
    agent.fetch_transport = fetch_factory(pages)
    inv = agent.investigate(COMPANY)
    assert inv.termination['reason'] == 'finished' and len(inv.ledger['claims']) == 1
    lists = [[r['untrusted_text'] for r in s['unclaimed_evidence']] for s in states]
    expected = ['Example Foods reported turnover of €12.4 million for 2024.']
    assert lists == [[], expected, expected, expected, []]


def test_unclaimed_evidence_is_bounded_and_ignores_herbs():
    text = '</p><p>'.join(f'In {y} Example Foods employed {y - 1900} people at its sites.' for y in range(1995, 2020))
    ctx = _ctx(text)
    rows = evidence.unclaimed(evidence.Ledger(), ctx)
    assert len(rows) == 2 and all(len(r['untrusted_text']) <= 240 for r in rows)
    assert evidence.unclaimed(evidence.Ledger(), _ctx('Example Foods sells sage and onion stuffing to retailers')) == []
    assert evidence.unclaimed(evidence.Ledger(), _ctx('Example Foods implemented Sage software last year'))[0]['field'] == 'erp_system'


def test_more_page_text_is_shown_within_the_same_token_and_cost_limits(approval):
    long = {**PAGES}
    body = ''.join(f'<p>Statement {i} about Example Foods products, markets, customers and its plant in County Cork, '
                   f'with further detail on supply number {i}.</p>' for i in range(200))
    urls = [SITE + f'p{i}/' for i in range(3)]
    for u in urls:
        long[u] = f'<html><body><main>{body}</main></body></html>'.encode()
    seen = []
    agent = make_agent(approval, [{'actions': [act('open_page', url=urls[0])]},
                                  {'actions': [act('open_page', url=urls[1]), act('open_page', url=urls[2])]}],
                       seen=seen, limits=research.Limits(model_calls=3, context_tokens=32768))
    agent.fetch_transport = fetch_factory(long)
    agent.provider = dataclasses.replace(agent.provider, input_price=1.32, output_price=3.96)
    inv = agent.investigate(COMPANY)
    states = [json.loads(b['messages'][1]['content']) for b in seen]
    size = lambda s: [sum(len(p['text']) for p in o['untrusted_passages']) for o in s['observations']]
    assert 3200 < size(states[1])[0] <= 6000 and 9000 < sum(size(states[2])) <= 12000
    assert all(o['passages_not_shown'] == o['passage_count'] - len(o['untrusted_passages'])
               for s in states[1:] for o in s['observations'])
    assert inv.termination['reason'] == 'model_call_limit' and not inv.model_failures
    for b in seen:
        tokens = sum(research.estimate_tokens(m['content']) for m in b['messages'])
        assert tokens * 1.32e-6 + b['max_tokens'] * 3.96e-6 <= 0.03


def test_citation_moves_only_to_the_single_passage_holding_the_exact_quote():
    text = ('Example Foods supplies retailers across Ireland.</p><p>Example Foods employs 85 people in Cork.</p>'
            '<p>Our bakery range is made in Cork.')
    quote = 'Example Foods employs 85 people'
    rec, rej = evidence.validate(claim(field='employees', quote=quote, value=85), _ctx(text))
    assert rej is None and rec['provenance']['passage'] == 'P2'
    assert rec['corrections'][0] == {'field': 'passage', 'from': 'P1', 'to': 'P2', 'reason': 'passage_from_quote'}
    _, rej = evidence.validate(claim(field='employees', quote='Example Foods employs 86 people', value=86), _ctx(text))
    assert rej['reason'] == 'quote_not_in_passage'
    twice = text + '</p><p>As stated above, Example Foods employs 85 people today.'
    _, rej = evidence.validate(claim(field='employees', quote=quote, value=85), _ctx(twice))
    assert rej['reason'] == 'quote_in_several_passages'
    unnamed = 'Example Foods supplies retailers.</p><p>The firm employs 85 people in Cork.'
    _, rej = evidence.validate(claim(field='employees', quote='The firm employs 85 people', value=85),
                               _ctx(unnamed, source_type='news', title='Cork firms'))
    assert rej['reason'] == 'identity_unconfirmed'


def test_new_method_rules_are_in_the_prompt_with_a_new_version():
    d = discipline.build('company_qualification')
    assert d.receipt()['version'].endswith('2026-12-22.1') and d.receipt()['prompt_version'].endswith('v3.3')
    for rule in ('unclaimed_evidence', 'Rewording the same search', 'failed twice', 'If search is unavailable', 'names\n  the company'):
        assert rule in d.system_prompt


class QuotaSearch(FakeSearch):
    """First call finds the quota exhausted; later calls return nothing."""
    def search(self, query, company, deadline, clock):
        self.queries.append(query)
        outcome = 'quota_exhausted' if len(self.queries) == 1 else 'empty'
        return [], [{'provider': 'parallel', 'outcome': outcome, 'detail': None}], outcome


def test_reworded_searches_are_refused_before_using_quota(approval):
    search = QuotaSearch()
    find = lambda q: {'actions': [act('search_web', query=q, purpose='revenue')]}
    seen = []
    agent = make_agent(approval, [find('"Example Foods" turnover OR revenue'), find('"Example Foods" turnover OR revenue'),
                                  find('Example Foods Ltd revenue turnover Ireland 2024'), find('"Example Foods" annual report'),
                                  {'actions': [act('finish_company', reason='sources_exhausted', qualification='unknown')]}],
                       seen=seen)
    agent.search_factory = lambda: search
    inv = agent.investigate(COMPANY)
    assert [e['outcome'] for e in inv.journal][:4] == ['quota_exhausted', 'empty', 'near_duplicate', 'empty']
    assert len(search.queries) == 3 and len(inv.searches) == 3
    assert [s['outcome'] for s in json.loads(seen[-1]['messages'][1]['content'])['searches_done']] == \
        ['quota_exhausted', 'empty', 'empty']


def test_lessons_survive_restart_expire_and_keep_the_prompt_size_constant(tmp_path):
    path, day = str(tmp_path / 'journal.json'), [date(2026, 12, 1)]
    j = research.MethodJournal(path, today=lambda: day[0])
    for i in range(300):
        j.learn(f'office{i}.gov.ie', 'robots_timeout')
    j.learn('core.cro.ie', 'access_denied_403')
    j.learn('core.cro.ie', 'access_denied_403')
    j.record('search:revenue', attempts=3, successes=2, evidence_count=1)
    j.save()
    again = research.MethodJournal(path, today=lambda: day[0])
    lines = again.lessons(5, {'core.cro.ie'})
    assert lines[0] == 'core.cro.ie: access_denied_403, 2 times, last 2026-12-01' and len(lines) == 5
    assert any(l.startswith('search:revenue') for l in lines) and len(again.access) == research.MAX_LESSONS
    again.learn('core.cro.ie', None)
    assert 'core.cro.ie' not in again.access
    day[0] = date(2027, 1, 15)
    assert not research.MethodJournal(path, today=lambda: day[0]).access
    old = tmp_path / 'old.json'
    old.write_text(json.dumps({'search:revenue': {'attempts': 1, 'successes': 1, 'evidence': 0}}))
    assert research.MethodJournal(str(old)).stats['search:revenue']['attempts'] == 1


def test_lessons_refuse_company_data():
    j = research.MethodJournal()
    for key in ('examplefoods.ie', 'www.rival-dairies.ie', 'Example Foods Ltd', 'https://core.cro.ie/company/1234'):
        assert not j.learn(key, 'robots_timeout')
    assert not j.learn('core.cro.ie', 'Turnover was 12.4 million') and not j.access
    assert not j.learn('irishtimes.com', 'robots_timeout', company_host='irishtimes.com')


def test_agent_stores_publisher_failures_but_nothing_about_the_company(approval, tmp_path):
    path = str(tmp_path / 'journal.json')

    class Filings(FakeSearch):
        def search(self, query, company, deadline, clock):
            rows = [{'url': u, 'title': 't', 'snippet': ''} for u in
                    ('https://core.cro.ie/filing/1', 'https://rival-dairies.ie/about')]
            return rows, [{'provider': 'parallel', 'outcome': 'locators_found', 'detail': None}], 'locators_found'
    agent = make_agent(approval, [
        {'actions': [act('search_web', query='Example Foods accounts', purpose='revenue')]},
        lambda u: {'actions': [act('open_page', source=c['source']) for c in obs(u, 'search_web')['candidates']]},
        {'actions': [act('finish_company', reason='sources_exhausted', qualification='unknown')]}],
        journal=research.MethodJournal(path))
    agent.search_factory = Filings
    agent.fetch_transport = _scripted_fetch({'https://core.cro.ie/robots.txt': [AccessDenied(403)],
                                             'https://rival-dairies.ie/robots.txt': [AccessDenied(403)]}, [])
    agent.investigate(COMPANY)
    stored = open(path).read()
    assert json.loads(stored)['access'].keys() == {'core.cro.ie'}
    assert 'example' not in stored.casefold() and 'rival' not in stored


def test_case_filter_runs_after_the_full_cohort_check(monkeypatch):
    rows = [{'case': f'C{i:02d}', 'company': f'Example {i}', 'website': f'https://example{i}.ie/', 'sector': 'food'}
            for i in range(1, 21)]
    raw = json.dumps(rows)
    monkeypatch.delenv('KLI_PILOT_SECTORS', raising=False)
    monkeypatch.setenv('KLI_PILOT_COHORT', raw)
    monkeypatch.setenv('KLI_PILOT_COHORT_SHA', hashlib.sha256(raw.encode()).hexdigest())
    monkeypatch.setenv('KW_RESEARCH_CASES', 'C07, C04')
    assert [r['case'] for r in bench.selected(bench.cohort()[0])] == ['C04', 'C07']
    monkeypatch.setenv('KW_RESEARCH_CASES', 'C04,C99')
    with pytest.raises(SystemExit):
        bench.selected(bench.cohort()[0])
    monkeypatch.delenv('KW_RESEARCH_CASES')
    assert len(bench.selected(bench.cohort()[0])) == 20
    monkeypatch.setenv('KLI_PILOT_COHORT_SHA', '0' * 64)
    monkeypatch.setenv('KW_RESEARCH_CASES', 'C04')
    with pytest.raises(SystemExit):
        bench.cohort()


def test_wrong_closing_punctuation_is_corrected_but_words_and_numbers_must_match():
    page = 'Example Foods employs 85 people, with a turnover of €15.5 million in 2023, most of it from exports.'
    rec, rej = evidence.validate(claim(field='employees', quote='Example Foods employs 85 people.', value=85), _ctx(page))
    assert rej is None and rec['provenance']['quote'] == 'Example Foods employs 85 people'
    assert [c['reason'] for c in rec['corrections']] == ['quote_punctuation']
    for quote in ('Example Foods employs 86 people.', 'Example Foods employs 85 staff.', 'with a turnover of €15,',
                  'Example Foods employs 85 people, with a turnover.'):
        _, rej = evidence.validate(claim(field='employees', quote=quote, value=85), _ctx(page))
        assert rej['reason'] == 'quote_not_in_passage', quote
    elsewhere = 'Our bakery range is made in Cork.</p><p>' + page
    rec, _ = evidence.validate(claim(field='employees', quote='Example Foods employs 85 people.', value=85), _ctx(elsewhere))
    assert [c['reason'] for c in rec['corrections']] == ['quote_punctuation', 'passage_from_quote']
    twice = elsewhere + '</p><p>Again: Example Foods employs 85 people, as stated.'
    _, rej = evidence.validate(claim(field='employees', quote='Example Foods employs 85 people.', value=85), _ctx(twice))
    assert rej['reason'] == 'quote_in_several_passages'


def test_shortened_company_names_count_only_when_written_as_a_name():
    v = evidence.name_variants('Example Foods Intl Ltd')
    for text in ('Example Foods employs 85', 'EXAMPLE Foods is a maker', "Example Foods International's plant", 'the Example Foods Intl site'):
        assert evidence.identity(text, v), text
    for text in ('an example foods page', 'Example foods for lunch', 'Rival Dairies employs 85', 'Example. Foods'):
        assert not evidence.identity(text, v), text
    assert evidence.name_variants('Acme International') == ['acme international']
    hyphen = evidence.name_variants('EFI Holdings Ltd', host='example-foods.com')
    assert evidence.identity('Example Foods grew', hyphen) and not evidence.identity('for example foods grew', hyphen)


@pytest.mark.parametrize('quote,proposed,product,status', [
    ('Under the manual system, there was excessive use of spreadsheets', 'replaced', 'Spreadsheets', 'replaced'),
    ('Under the manual system, there was excessive use of spreadsheets', 'live', 'Spreadsheets', 'mentioned'),
    ('The team had been using Excel reports for planning', 'live', 'Microsoft Excel', 'mentioned'),
    ('The finance team uses spreadsheets every month', 'replaced', 'Spreadsheets', 'mentioned'),
    ('The finance team uses Excel reports every month', 'live', 'Microsoft Excel', 'live'),
    ('The company used to keep paper records but now runs on Power BI', 'live', 'Microsoft Power BI', 'live'),
])
def test_an_old_way_of_working_is_never_stored_as_live(quote, proposed, product, status):
    rec, rej = evidence.validate(claim(field='reporting_technology', quote=quote, product=product, status=proposed), _ctx(quote + '.'))
    assert rej is None and (rec['product'], rec['status']) == (product, status)


@pytest.mark.parametrize('page,quote,ok', [
    ('Turnover was €15.5 million in 2023.', 'Turnover was €15.', False),
    ('Turnover was €15.5 million in 2023.', 'Turnover was €15', False),
    ('Turnover was €15 million in 2023.', 'Turnover was €15', False),
    ('Turnover was €15.5 million in 2023.', 'Turnover was €15.5 million', True),
    ('Turnover was €1,500,000 in 2023.', 'Turnover was €1,500', False),
    ('Turnover was €15-20 million in 2023.', 'Turnover was €15', False),
    ('Group turnover was €15m.', 'Group turnover was €15m.', True),
    ('In 2023 turnover was €15m from 2,500 orders.', '500 orders. In 2023', None),
    ('Turnover was €9m in 2019 to 2020 terms.', 'Turnover was €9m in 2019', True),
])
def test_numbers_cut_short_in_a_quote_are_rejected(page, quote, ok):
    rec, rej = evidence.validate(claim(field='revenue', quote=quote, value=15, currency='EUR'), _ctx(page))
    reason = rej and rej['reason']
    assert (reason == 'number_cut_off_in_quote') == (ok is False), reason


def test_repeated_searches_on_any_topic_are_recognised():
    same = lambda a, b, company='Example Foods Ltd': web.same_search('"Example Foods" ' + a, '"Example Foods" ' + b, company)
    for a, b in (('ERP OR Sage', 'SAP OR "Business Central" OR "Power BI"'), ('staff', 'employees OR workforce 2024'),
                 ('turnover', 'revenue OR profit Ireland'), ('careers', 'jobs OR vacancies'), ('annual report', 'accounts filings'),
                 ('expansion', 'investment OR "new facility"'), ('"parent company"', 'subsidiary OR owned'),
                 ('brands', 'products OR customers'), ('pallets cork export', 'pallets cork export dairy')):
        assert same(a, b), (a, b)
    for a, b in (('turnover', 'employees'), ('ERP case study', 'ERP'), ('staff Cork', 'staff'), ('staff site:gov.ie', 'staff'),
                 ('annual report', 'turnover'), ('staff', 'staff OR turnover')):
        assert not same(a, b), (a, b)
    assert not web.same_search('Example Foods staff', 'Example Foods Intl staff', 'Example Foods Intl')
    assert not web.same_search('"Acme Systems" Sage', '"Acme Systems"', 'Acme Systems')


# --------------------------------------------------------------------------- free public sources

REGISTER = ('company_num,company_name,company_status,company_reg_date,last_accounts_date,nace_v2_code,company_address_1\n'
            '100,EXAMPLE FOODS LIMITED,Normal,07/10/1998,31/12/2024,10.71,1 Private Road\n'
            '101,TWIN TRADING LIMITED,Normal,2001-01-01,,46.90,\n'
            '102,TWIN TRADING UNLIMITED COMPANY,Normal,2002-01-01,,46.90,\n'
            '103,GONE GOODS LIMITED,Dissolved,2003-01-01,,,\n'
            '104,NORTH MILLS DESIGNATED ACTIVITY COMPANY,Normal,2004-01-01,,10.61,\n'
            '105,KEYSTONE LIMITED,Normal,2005-01-01,,,\n')
AWARDS = ('Tender ID,Contracting Authority,Tender/Contract Name,Award Published,Sum of Awarded Value (€),Awarded Suppliers,TED CAN Link\n'
          '7,Cork County Council,Supply of income management meals,30/09/2026,250000,"Other Ltd;Example Foods Ltd",https://ted.europa.eu/en/notice/-/detail/1-2026\n'
          '8,Dublin City Council,Not ours,30/09/2026,9000000,Example Foods Holdings Ltd,\n')


@pytest.fixture
def store(tmp_path):
    def cases(db):
        db.executemany('INSERT INTO cases VALUES(?,?,?,?)', [
            ('https://reseller.example.com/case-studies/example-foods/', 'example foods', 'Good', '2026-12-22'),
            ('https://reseller.example.com/case-studies/other-bakery/', 'Other Bakery | other bakery', 'Good', '2026-12-22')])
        return {'pages': 2}
    register = tmp_path / 'companies.csv'
    register.write_text(REGISTER)
    path = tmp_path / 'records.sqlite'
    receipts = records.build(path, {
        'register': lambda db: {'sha256': 'a' * 64, 'active': records.load_register(db, register)},
        'tenders': lambda db: {'sha256': 'b' * 64, 'awards': records.load_awards(db, AWARDS.encode('cp1252'))}, 'cases': cases})
    assert receipts['register']['active'] == 5 and receipts['tenders']['awards'] == 2
    return records.Records(path, ted=lambda name, limit=3: ({'notices': []}, None))


def test_register_matches_only_one_active_company_with_the_exact_name(store):
    assert store.company(['Example Foods Ltd'])['number'] == '100'
    assert store.company(['North Mills DAC'])['number'] == '104'
    assert store.company(['Example Food Ltd']) is None      # not the same name
    assert store.company(['Twin Trading']) is None          # two active companies
    assert store.company(['Gone Goods Ltd']) is None        # dissolved
    assert store.company(['Keystone']) is None              # one bare word could be anyone
    assert store.company(['Keystone Ltd'])['number'] == '105'
    assert b'Private Road' not in store.path.read_bytes()


def test_a_shortened_company_name_is_found_in_a_lower_case_address(store):
    page = store.cases(evidence.name_variants('Example Foods (Intl) Limited'))
    assert [p['url'] for p in page] == ['https://reseller.example.com/case-studies/example-foods/']


def test_a_failed_refresh_keeps_the_previous_rows_of_that_source(store):
    def refuse(db):
        db.execute('INSERT INTO awards VALUES(?,?,?,?,?,?,?)', ('half', '9', '', '', '', '', ''))
        raise PermissionError('refused')
    receipts = records.build(store.path, {'tenders': refuse, 'cases': lambda db: {'pages': 0}})
    assert 'refused' in receipts['tenders']['failure']
    assert len(store.awards(['Example Foods Ltd'])) == 1 and store.source('tenders')['sha256'] == 'b' * 64
    assert not store.cases(['example foods']) and not store._rows("SELECT 1 FROM awards WHERE supplier_key='half'")


def test_ted_is_asked_once_and_only_exact_winner_names_count(store):
    asked = []
    def ted(name, limit=3):
        asked.append(name)
        return {'notices': [{'publication-number': '11-2026', 'winner-name': {'eng': ['North Mills Holdings DAC']}},
                            {'publication-number': '12-2026', 'winner-name': {'eng': ['North Mills DAC']}, 'buyer-name': {'eng': ['HSE']},
                             'notice-title': {'eng': 'Flour'}, 'publication-date': '2026-03-27+01:00'}]}, None
    docs = records.Records(store.path, ted=ted).documents(['North Mills DAC'])
    assert asked == ['North Mills DAC'] and [u for u, _, _ in docs] == [records.REGISTER_PAGE, 'https://ted.europa.eu/en/notice/-/detail/12-2026']
    assert 'HSE' in docs[1][2].passages[0]['text'] and len(docs[1][2].passages) == 1


def test_public_records_reach_the_model_and_cannot_prove_revenue(approval, store):
    states, log = [], []
    award = lambda u: next(o for o in u['observations'] if 'Contract' in o.get('untrusted_title', '') or 'contract' in o.get('untrusted_title', ''))
    def first(u):
        o = award(u)
        text = o['untrusted_passages'][0]['text']
        return {'actions': [act('propose_claim', claims=[
            {'field': 'revenue', 'source': o['source'], 'passage': 'P1', 'quote': text[text.index('Supply of'):], 'value': 250000, 'currency': 'EUR'},
            {'field': 'business_activity', 'source': o['source'], 'passage': 'P1', 'quote': text[:120], 'text': 'Named as a supplier on a public contract'}])]}
    replies = [first, {'actions': [act('finish_company', reason='priorities_resolved', qualification='provisional', basis='b', next_steps='n')]}]
    agent = make_agent(approval, replies, seen=states, records=store)
    agent.log = lambda e, d: log.append((e, d))
    inv = agent.investigate(COMPANY)
    turn = next(d for e, d in log if e == 'turn')
    assert [o['action'] for o in turn['state']['observations']] == ['public_records', 'public_records']
    assert any(s['origin'] == 'directory' and 'example-foods' in s['url'] for s in turn['state']['frontier'])
    assert not any('other-bakery' in s['url'] for s in turn['state']['frontier'])
    assert [r['reason'] for r in inv.ledger['rejected']] == ['public_record_cannot_support_field']
    assert [c['field'] for c in inv.ledger['claims']] == ['business_activity'] and inv.pages == 0


def test_without_a_store_nothing_changes(approval, monkeypatch, tmp_path):
    monkeypatch.setenv('KW_RESEARCH_RECORDS_PATH', str(tmp_path / 'missing.sqlite'))
    assert records.from_env() is None
    log = []
    agent = make_agent(approval, [{'actions': [act('finish_company', reason='priorities_resolved', qualification='unknown', basis='b', next_steps='n')]}])
    agent.log = lambda e, d: log.append((e, d))
    agent.investigate(COMPANY)
    state = next(d for e, d in log if e == 'turn')['state']
    assert state['observations'] == [] and [s['origin'] for s in state['frontier']] == ['seed']


def test_case_index_keeps_customer_pages_and_skips_a_closed_reseller(monkeypatch, approval, tmp_path):
    pages = {'https://good.example.com/robots.txt': [ALLOW],
             'https://good.example.com/': [b'<html><title>Good</title><body><p>We sell business software in Ireland.</p>'
                                           b'<a href="/our-work/success-stories/">Stories</a></body></html>'],
             'https://good.example.com/our-work/success-stories/': [b'<html><title>All</title><body><p>Our customers and their success stories.</p>'
                                                                    b'<a href="/our-work/success-stories/acme-foods/">Acme Foods</a><a href="/about/">About</a></body></html>'],
             'https://good.example.com/our-work/success-stories/acme-foods/': [b'<html><title>Acme Foods on Business Central</title><body><p>Acme Foods runs on Business Central.</p></body></html>'],
             'https://closed.example.com/robots.txt': [b'User-agent: *\nDisallow: /\n']}
    log = []
    monkeypatch.setattr(records, 'RESELLERS', {'Good': 'https://good.example.com/', 'Closed': 'https://closed.example.com/'})
    make = lambda site: web.Fetcher(approval, deadline=1e12, transport=_scripted_fetch(pages, log), sleep=lambda s: None)
    out = records.build(tmp_path / 'r.sqlite', {'cases': lambda db: records.index_cases(db, make)})['cases']
    assert out['Good']['pages'] == 1 and out['Closed'] == {'pages': 0, 'failure': 'robots_disallowed'}
    assert records.Records(tmp_path / 'r.sqlite').cases(['acme foods'])[0]['reseller'] == 'Good'
    assert [u for u, _ in log if 'closed' in u] == ['https://closed.example.com/robots.txt']


@pytest.mark.parametrize('path,kept', [('/case-studies/acme/', True), ('/acme-foods-case-study/', True), ('/case-study-acme/', True),
                                       ('/our-clients/success-stories/acme', True), ('/client-success-stories/acme', True), ('/cases/acme', True), ('/customer-success/acme', True), ('/customer-success/', False),
                                       ('/our-clients/success-stories/', False), ('/case-studies/', False), ('/nl-NL/case-studies/acme', False),
                                       ('/case-studies/page/2/', False), ('/about/', False)])
def test_customer_page_addresses(path, kept):
    assert bool(records.customer_pages(['https://r.example.com' + path])) is kept


@pytest.mark.parametrize('quote,status', [
    ('Experience using SAP is required for this role', 'mentioned'), ('The planner will have experience implementing SAP', 'mentioned'),
    ('Using SAP: previous knowledge essential', 'mentioned'), ('We run on SAP across both of our plants', 'live'),
    ('With 30 years of experience the bakery runs on SAP', 'live'), ('We are using SAP every day and experience is an advantage', 'live')])
def test_job_advert_wording_is_not_proof_of_live_software(quote, status):
    rec, rej = evidence.validate(claim(field='erp_system', quote=quote, product='SAP', status='live'), _ctx(quote + '.'))
    assert rej is None and rec['status'] == status


def test_hosted_job_pages_need_a_link_from_the_company_website(approval):
    f = web.Frontier('examplefoods.ie', approval)
    home, _ = f.add(SITE, 'seed')
    assert f.add('https://apply.workable.com/examplefoods/', 'search')[1] == 'excluded:job_page_not_linked_by_company'
    jobs, status = f.add('https://apply.workable.com/examplefoods/', 'link', 'Careers', parent=home.sid)
    assert status == 'new' and jobs.source_type == 'company_jobs'
    assert f.add('https://apply.workable.com/examplefoods/j/1', 'link', parent=jobs.sid)[1] == 'new'
    assert f.add('https://other.bamboohr.com/jobs/', 'link', parent=jobs.sid)[1].startswith('excluded')
    role, _ = f.add(SITE + 'careers/finance-analyst', 'link', 'Finance analyst', parent=home.sid)
    about, _ = f.add(SITE + 'about-us', 'link', 'About us', parent=home.sid)
    f.rescore(['erp_system'])
    assert role.score > about.score + 2
    f.rescore(['revenue'])
    assert role.score <= about.score
