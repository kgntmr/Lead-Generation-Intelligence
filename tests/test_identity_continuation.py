"""Public evidence only. No person, answer set or live provider is required."""
import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from lead_engine.find_contacts import find, project
from lead_engine.identity_v2 import Options
from lead_engine.reconcile_v2 import compatible, decode_pages, resolve_records
from lead_engine.research_graph import ResearchGraph
from lead_engine.research_index import ResearchIndex
from lead_engine.search_manager import Batch, managed
from lead_engine.store import claims

COMPANY = 'Example Foods Ltd'
DOMAIN = 'example.org'
SITE = 'https://example.org/team'
TITLE = 'Head of Sustainability'
OPTIONS = Options([TITLE])
CARD = dict(url=SITE, html=f'<section><h3>Ann Smith</h3><p>{TITLE}</p></section>')


def profile(name='Ann Smith', title=TITLE, employer='Example Foods', excerpt=''):
    return dict(url='https://www.linkedin.com/in/ann-smith',
                title=f'{name} - {title} at {employer} | LinkedIn', excerpt=excerpt)


def score(*rows, **kwargs):
    return project(COMPANY, DOMAIN, [], list(rows), dict(status='UNKNOWN'),
                   research=True, identity=OPTIONS, **kwargs)


def test_partial_company_needs_full_evidence_and_scoped_aliases():
    row = profile(employer='Example...')
    assert score(row)['sections']['review']
    row['excerpt'] = 'Position: Example Foods Limited '+TITLE
    assert score(row)['rows'][0]['identity_label'] == 'probable'
    assert not score(profile(employer='Example Foods USA', excerpt=row['excerpt']))['rows']
    assert not score(profile(employer='Example Foods & Partners'))['rows']
    alias = profile(employer='Another Brand')
    assert not score(alias)['rows']
    assert score(alias, reviewed=['Another Brand'])['rows']


def test_shared_profile_name_variants_do_not_bridge_conflicting_middle_names():
    assert compatible('Éva Anne Smith', 'Eva A. Smith')
    assert compatible('Eva De Souza', 'Eva De-Souza')
    assert not compatible('Eva Andrea Smith', 'Eva Anne Smith')
    short, full = profile(), profile('Ann Marie Smith')
    full['url'] = full['url'].replace('ann-smith', 'Ann-Smith')
    assert score(short, full)['rows'][0]['contact_last_name'] == 'Marie Smith'
    result = score(short, full, profile('Ann Louise Smith'))
    assert not result['rows']
    assert result['diagnostics']['profiles'][0]['reason'] == 'name_conflict'


def test_conflicting_or_shared_phone_never_selected_by_input_order():
    staff = [dict(name=name, site_phone=phone, url='') for name, phone in [
        ('Ann Smith','+35312345000'), ('Ann Smith','+35312345001'), ('Sam Hart','+35312345001')]]
    assert all(not p.get('site_phone') for p in resolve_records([], staff, []))


def test_exact_mode_and_non_executive_veto():
    m = Options(['Managing Director'], mode='exact').matcher
    assert not m.classify('Group Managing Director')['match']
    assert m.classify('Managing Director')['match'] == 'exact'
    m = Options(['Chief Executive Officer','Managing Director']).matcher
    assert not m.classify('Independent Non-Executive Director')['match']


def test_dated_and_external_cards_do_not_establish_current_roles():
    old = dict(CARD, html='<meta property="article:published_time" content="2020-03-01">'+CARD['html'])
    other = dict(url=SITE,html=f'<h3>Jane Green</h3><p>{TITLE} at Other Brand</p>')
    r = find(COMPANY,DOMAIN,[old,other],identity=OPTIONS)
    assert not r['rows']
    assert r['manual_review'][0]['published'] == '2020-03-01'


def test_supplied_pdf_only_same_company_and_record(monkeypatch):
    def blocks(data):
        assert data == b'%PDF-test'
        return [('page 1', f'Ann Smith | {TITLE} | {COMPANY} | ann.smith@example.org\n'
                           f'Jack Jones | {TITLE} | OtherCo | jack.jones@example.org')]
    monkeypatch.setattr('lead_engine.contact_documents.pdf_blocks',blocks)
    p = dict(url='https://example.org/team.pdf',pdf_base64=base64.b64encode(b'%PDF-test').decode())
    docs = decode_pages([p],COMPANY,DOMAIN)
    r = find(COMPANY,DOMAIN,docs,identity=OPTIONS)
    assert [row['contact_email_address'] for row in r['rows']] == ['ann.smith@example.org']
    with pytest.raises(ValueError):
        decode_pages([dict(p,url='https://elsewhere.org/test.pdf')],COMPANY,DOMAIN)
    with pytest.raises(ValueError):
        decode_pages([dict(p,pdf_base64='YQ==')],COMPANY,DOMAIN)


def test_graph_reuses_only_recent_independent_employer_evidence(tmp_path):
    graph = ResearchGraph(tmp_path/'g', COMPANY, DOMAIN)
    result = score(profile(), dict(profile('Pat Stone','Managing Director'),
                                  url='https://www.linkedin.com/in/pat-stone'))
    graph.collect(reports=[result])
    assert not graph.observations()
    assert {p['name'] for p in graph.view()['people']} == {'Ann Smith','Pat Stone'}
    graph.collect([CARD,dict(CARD,url=SITE+'/also')],identity=OPTIONS)
    obs = graph.observations()
    assert len(obs) == 2
    confirmed = score(profile(), observations=obs)['rows'][0]
    assert confirmed['publisher_count'] == 2 and confirmed['identity_label'] == 'confirmed'
    assert not confirmed['contact_email_address']
    graph.collect([dict(url=SITE,html='<h3>Ann Smith</h3><p>Finance Director</p>')])
    conflict = score(profile(), observations=graph.observations())
    assert not conflict['rows'] and not conflict['sections']['review'][0]['email_hypotheses']
    with graph.store.engine.begin() as c:
        c.execute(claims.update().where(claims.c.predicate=='employer_mention')
                  .values(observed_at=(datetime.now(timezone.utc)-timedelta(days=31)).isoformat()))
    assert not graph.observations()


def test_departure_excludes_until_dated_reappointment(tmp_path):
    g = ResearchGraph(tmp_path/'g', COMPANY, DOMAIN)
    notice = dict(url='https://news.example.org/report', title='News',
                  excerpt=f'Ann Smith left {COMPANY} on 2022-01-01')
    old = score(profile(), notice)
    assert not old['rows']
    g.collect(reports=[old])
    assert not score(profile(),observations=g.observations())['rows']
    newer = profile(excerpt=f'Position: {COMPANY} {TITLE}  2023-01-01')
    assert score(newer,observations=g.observations())['rows']


def test_adaptive_queries_and_cache_privacy(tmp_path):
    def fetch(provider, company, domain, job):
        return Batch([profile(excerpt='PRIVATE_SENTINEL')])
    args = dict(providers=['parallel'],index=ResearchIndex(tmp_path/'i'),fetch=fetch,
                identity=OPTIONS,method='targeted',budget=2)
    result = managed(COMPANY,DOMAIN,[],**args)
    assert result['search']['dispatched'] == 2
    runs = result['methodology']['runs']
    assert [r['reason'] for r in runs] == ['missing_requested_title','missing_corroboration']
    assert TITLE in runs[0]['queries'][0] and runs[1]['batch'] == 2
    assert 'PRIVATE_SENTINEL' not in json.dumps(result)
    assert managed(COMPANY,DOMAIN,[],**args)['index_hit']
    assert b'PRIVATE_SENTINEL' not in (tmp_path/'i').read_bytes()
    result['sections']['review'].append({'evidence':'PRIVATE_SENTINEL'})
    with pytest.raises(ValueError):
        args['index'].put('bad',result)


def test_graph_guides_search_without_disclosing_people_or_changing_controls(tmp_path):
    g = ResearchGraph(tmp_path/'g', COMPANY, DOMAIN)
    g.collect([CARD],identity=OPTIONS)
    args = dict(providers=['parallel'],index=ResearchIndex(tmp_path/'i'),
                fetch=lambda *a:Batch([]),identity=OPTIONS,method='targeted',budget=1,knowledge=g)
    result = managed(COMPANY,DOMAIN,[],**args)
    query = result['methodology']['runs'][0]
    assert query['batch']==5 and 'Ann' not in str(query) and TITLE in str(query)
    comparison = managed(COMPANY,DOMAIN,[],compare=True,**args)
    assert comparison['methodology']['runs'][0]['batch']==0
    assert comparison['methodology']['knowledge_role'] is None
    original = managed(COMPANY,DOMAIN,[],providers=['parallel'],index=None,fetch=None,method='targeted',
                       identity=OPTIONS,frozen={2:[]},budget=1)
    assert original['methodology']['runs'][0]['batch']==2
    assert TITLE not in str(original['methodology']['plan'])


def test_channel_less_card_survives_managed_search(tmp_path):
    r = managed(COMPANY,DOMAIN,[CARD], providers=['parallel'],index=ResearchIndex(tmp_path/'i'),
                fetch=lambda *a:Batch([profile('Pat Stone','Managing Director')]),
                identity=OPTIONS,method='targeted',budget=1)
    assert r['methodology']['runs'][0]['reason']=='missing_profile'
    assert r['rows'][0]['selection_basis']=='employer_mention'


def test_repeated_truncated_headline_keeps_ellipsis_and_never_votes_twice():
    hit = profile(employer='Example...', excerpt=(
        f'Position: {COMPANY} {TITLE}\nAnn Smith - {TITLE} at Example...'))
    result = score(*([hit]*10))
    assert result['rows'][0]['identity_label'] == 'probable'
    assert len(result['diagnostics']['profiles'][0]['claims']) == 3


def test_joint_headline_requires_matching_separate_role_at_target():
    hit = profile(employer='Example Foods & Another Company')
    assert not score(hit)['rows']
    assert not score(dict(hit,excerpt=f'Position: {COMPANY} Finance Manager'))['rows']
    r = score(dict(hit,excerpt=f'Position: {COMPANY} {TITLE}'))
    assert 'joint_headline_with_separate_position' in r['rows'][0]['identity_explanation']


@pytest.mark.parametrize('title',['Credit Controller & Accounts','Accounts Payable Administrator',
                                  'Financial Administrator'])
def test_decision_maker_search_excludes_unrelated_support_roles(title):
    assert not Options(['Financial Controller']).matcher.classify(title)['match']
    assert Options([title]).matcher.classify(title)['match'] == 'exact'


def test_rejected_graph_observation_cannot_influence_ranking_or_cross_companies(tmp_path):
    g = ResearchGraph(tmp_path/'g', COMPANY, DOMAIN)
    g.collect([CARD],identity=OPTIONS)
    obs = g.observations()
    with pytest.raises(ValueError,match='scope mismatch'):
        score(profile(),observations=[dict(obs[0],domain='other.org')])
    with g.store.engine.begin() as c:
        c.execute(claims.update().where(claims.c.predicate=='employer_mention')
                  .values(status='rejected'))
    assert not g.observations()
    assert score(profile(),observations=g.observations())['rows'][0]['identity_label']=='probable'


def test_plain_title_only_in_live_queries(tmp_path):
    with pytest.raises(ValueError,match='plain job titles'):
        managed(COMPANY,DOMAIN,[], providers=['parallel'],index=ResearchIndex(tmp_path/'i'),
                fetch=lambda *a:pytest.fail('must not dispatch'), identity=Options(['Finance @foo.com']))
