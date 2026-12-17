"""Synthetic regressions for opt-in identity v2: title matching, extraction and diagnostics."""
from collections import Counter
import json

import pytest

from lead_engine.contact_benchmark import read_json
from lead_engine.find_contacts import find, project
from lead_engine.identity_v2 import Options, claims, for_graph, profiles
from lead_engine.profile_recovery import ROLES, recover, run
from lead_engine.title_match import Matcher, facets

COMPANY = 'Example Foods Ltd'
DOMAIN = 'example.org'
ACCOUNT = dict(company_name=COMPANY, company_domain=DOMAIN, id='a'*24)
L = 'https://www.linkedin.com/in/'
FC = Options(['Financial Controller'])


def result(slug, title, excerpt=''):
    return dict(url=L+slug, title=title, excerpt=excerpt)


def decisions(rows, options=FC):
    _, records, _ = profiles(rows, COMPANY, options, Counter())
    return {r['url'].rsplit('/', 1)[1]: (r['decision'], r['reason']) for r in records}


# Step 2: dynamic job-title matching ------------------------------------------------

def test_requested_title_priority_follows_methodology():
    m = Matcher(['Financial Controller'], aliases=ROLES)
    ranked = ['Financial Controller', 'Group Financial Controller', 'Finance Controller',
              'Head of Finance', 'Finance Manager']
    results = [m.classify(t) for t in ranked]
    assert [r['match'] for r in results] == ['exact', 'equivalent', 'equivalent', 'related', 'related']
    scores = [r['score'] for r in results]
    assert scores == sorted(scores, reverse=True) and len(set(scores)) == len(scores)
    assert m.classify('Managing Director')['match'] == 'executive_fallback'
    assert m.classify('Operations Director')['match'] == 'operations_fallback'
    # Seniority is preserved but never outranks the requested title.
    assert m.classify('Chief Financial Officer')['score'] < m.classify('Finance Controller')['score']


@pytest.mark.parametrize('title', ['Stock Controller', 'Credit Controller', 'Fleet Controller',
                                   'Assistant Financial Controller', 'Interim Financial Controller',
                                   'Controller', 'IT Manager', 'Sales Director', ''])
def test_misleading_titles_never_match(title):
    assert Matcher(['Financial Controller'], aliases=ROLES).classify(title)['match'] is None


def test_spelling_custom_and_specialisation():
    m = Matcher(['Financial Controller'], aliases=ROLES)
    assert m.classify('Finacial Controler')['match'] == 'equivalent'
    assert 'spelling_variant' in m.classify('Finacial Controler')['reasons']
    assert m.classify('Financial Reporting Controller')['match'] == 'related'
    custom = Matcher(['Head of Sustainability'])
    assert custom.classify('Group Head of Sustainability')['match'] == 'equivalent'
    assert custom.classify('Sustainability Manager')['match'] == 'related'
    assert custom.classify('Head of Finance')['match'] is None
    exact = Matcher(['Financial Controller'], mode='exact', aliases=ROLES)
    assert exact.classify('Head of Finance')['match'] is None
    assert facets('Director of Finance and Operations')['departments'] == {'finance', 'operations'}


def test_esco_labels_need_agreeing_facets():
    taxonomy = dict(version='t1', items=[
        dict(source='ESCO', concept='esco:1', label='Sustainability Manager', kind='preferred'),
        dict(source='ESCO', concept='esco:1', label='Environmental Sustainability Manager', kind='alternative'),
        dict(source='ESCO', concept='esco:1', label='Corporate Responsibility Officer', kind='alternative')])
    m = Matcher(['Sustainability Manager'], taxonomy=taxonomy)
    # A shared ESCO occupation is not enough when the department differs.
    assert m.classify('Environmental Sustainability Manager')['match'] is None
    assert m.classify('Corporate Responsibility Officer')['match'] is None
    same = Matcher(['Sustainability Manager'], taxonomy=dict(version='t2', items=[
        dict(source='ESCO', concept='esco:1', label='Sustainability Manager'),
        dict(source='ESCO', concept='esco:1', label='Manager Sustainability')]))
    assert same.classify('Manager Sustainability')['reasons'][-1] in {'esco_shared_occupation', 'structural_equivalent'}


# Step 3: flexible extraction -------------------------------------------------------

def test_formats_extract_independently():
    rows = [
        result('a', 'Ann Smith - Financial Controller at Example Foods | LinkedIn'),
        result('b', 'Tom Ryan – Group Financial Controller – Example Foods Ltd | LinkedIn'),
        result('c', 'Mary Jones - Example Foods', 'Position: Example Foods Limited Senior Financial Controller  2023-01-01 Ireland'),
        result('d', 'Zoe Ash | LinkedIn', 'Zoe is currently Head of Finance at Example Foods in Dublin.'),
        result('e', 'Kay Moss | LinkedIn', 'Finance Manager · Example Foods · Jan 2021 - Present'),
    ]
    got = decisions(rows)
    assert all(v == ('accepted', 'matched') for v in got.values()), got
    found, prefix = claims(rows[2], COMPANY, FC.matcher)
    assert prefix and found[0]['role'] == 'Senior Financial Controller' and found[0]['start'] == '2023-01-01'


def test_original_unparsed_position_is_recovered_with_reason():
    from lead_engine.profile_recovery import profiles as original
    row = result('mary-j', 'Mary Jones - Example Foods', 'Position: Example Foods Limited Senior Financial Controller')
    assert not original([row], COMPANY)
    assert decisions([row])['mary-j'] == ('accepted', 'matched')


def test_historical_contradictory_and_wrong_employers_are_rejected():
    got = decisions([
        result('h1', 'Joe Bloggs - Former Financial Controller at Example Foods | LinkedIn'),
        result('h2', 'Sue Key | LinkedIn', 'Financial Controller · Example Foods · 2015 - 2019'),
        result('h3', 'Ted Cole | LinkedIn', 'Ted was previously Financial Controller at Example Foods.'),
        result('c1', 'Pat Lee - Financial Controller at OtherCo | LinkedIn', 'Position: Example Foods Limited Financial Controller'),
        result('w1', 'Rob Hale - Financial Controller at Example Foods USA | LinkedIn'),
        result('n1', 'Financial Controller - Example Foods | LinkedIn'),
    ])
    assert got['h1'] == got['h2'] == got['h3'] == ('rejected', 'historical_employment')
    assert got['c1'] == ('rejected', 'contradictory_employer')
    assert got['w1'] == ('rejected', 'other_employer')
    assert got['n1'][0] == 'rejected'


def test_namesakes_stay_separate_in_review():
    rows = [result('mary-jones-1', 'Mary Jones - Financial Controller at Example Foods | LinkedIn'),
            result('mary-jones-2', 'Mary Jones - Finance Manager at Example Foods | LinkedIn'),
            dict(url='https://example.org/team', title='Team',
                 excerpt='## Mary Jones\nFinancial Controller\nmary.jones@example.org')]
    people, _, _ = profiles(rows, COMPANY, FC, Counter())
    assert len(people) == 2 and all(p['identity']['confidence'] == 'low' for p in people)
    report = recover(ACCOUNT, [], rows, 'MX_PRESENT', shortlist=True, identity=FC)
    review = report['sections']['review']
    assert len(review) == 2 and all(not r['contact_email_address'] and not r['email_hypotheses'] for r in review)
    # The employer's own record stays a separate, single-source identity.
    assert [r['contact_linkedin_profile_url'] for r in report['rows']] == ['']


# Integration: sections, confidence and diagnostics ---------------------------------

ROWS = [
    result('ann-smith', 'Ann Smith - Financial Controller at Example Foods | LinkedIn',
           'Position: Example Foods Limited Financial Controller'),
    result('mary-jones', 'Mary Jones - Example Foods', 'Position: Example Foods Limited Senior Financial Controller'),
    result('liam-byrne', 'Liam Byrne - Managing Director at Example Foods | LinkedIn'),
    result('orla-fay', 'Orla Fay - Operations Director at Example Foods | LinkedIn'),
    result('eve-quinn', 'Eve Quinn - Financial Controller | LinkedIn', 'Experience: Example Foods · Education: UCD'),
    result('kim-wu', 'Kim Wu - Stock Controller at Example Foods | LinkedIn'),
    result('ned-roe', 'Ned Roe - Example Foods', 'Position: Example Foods Limited Quality Assurance Lead'),
    dict(url='https://example.org/team', title='Team', excerpt='## Ann Smith\nFinancial Controller\nann.smith@example.org'),
]


def test_sections_confidence_and_published_email():
    report = recover(ACCOUNT, [], ROWS, 'MX_PRESENT', shortlist=True, identity=FC)
    main = report['rows']
    assert [r['contact_first_name'] for r in main] == ['Ann', 'Mary']
    ann, mary = main
    assert (ann['title_match'], ann['identity_confidence'], ann['contact_email_address']) == ('exact', 'high', 'ann.smith@example.org')
    assert ann['email_origin'] == 'published' and ann['requested_title'] == 'Financial Controller'
    assert (mary['title_match'], mary['identity_label']) == ('equivalent', 'probable')
    sections = report['sections']
    assert [r['contact_first_name'] for r in sections['executive_fallback']] == ['Liam']
    assert [r['contact_first_name'] for r in sections['operations_fallback']] == ['Orla']
    assert [r['contact_first_name'] for r in sections['review']] == ['Eve']
    diagnostics = report['diagnostics']
    by_url = {r['url'].rsplit('/', 1)[1]: r for r in diagnostics['profiles']}
    assert len(by_url) == 7 and all(r['decision'] in {'accepted', 'review', 'withheld', 'rejected'} for r in by_url.values())
    assert by_url['kim-wu']['reason'] == 'title_not_requested'
    assert by_url['ned-roe']['employer_prefix_recognised'] and by_url['ned-roe']['decision'] == 'withheld'
    assert by_url['ann-smith']['returned'] == 'main' and by_url['eve-quinn']['decision'] == 'review'
    funnel = diagnostics['funnel']
    assert funnel['profile_urls'] == 7 and funnel['returned_main'] == 2
    assert funnel['profile_urls'] >= funnel['employer_recognised'] >= funnel['title_matched']


def test_original_method_unchanged_without_option():
    report = recover(ACCOUNT, [], ROWS, 'MX_PRESENT', shortlist=True)
    assert 'sections' not in report and 'diagnostics' not in report
    assert all('title_match' not in r for r in report['rows'])


def test_finder_cache_key_and_graph_projection(tmp_path):
    from lead_engine.research_index import ResearchIndex
    index = ResearchIndex(tmp_path/'index.sqlite')
    page = dict(url='https://example.org/team', excerpt='## Ann Smith\nFinancial Controller\nann.smith@example.org')
    original = find(COMPANY, DOMAIN, [page], index=index)
    v2 = find(COMPANY, DOMAIN, [page], index=index, identity=FC)
    assert not v2['index_hit'] and v2['identity_v2']['requested_titles'] == ['Financial Controller']
    assert 'identity_v2' not in original
    custom = Options(['Head of Sustainability'])
    report = project(COMPANY, DOMAIN, [], [result('sam-hart', 'Sam Hart - Head of Sustainability at Example Foods | LinkedIn')],
                     dict(status='UNKNOWN'), research=False, identity=custom)
    assert report['rows'][0]['role_concept'].startswith('custom:')
    assert for_graph(report)['rows'] == report['rows']


def test_cli_options_and_collector(tmp_path, monkeypatch):
    from lead_engine.collect_research import main as collect
    from lead_engine.find_contacts import main as finder
    page = dict(url='https://example.org/team', excerpt='## Ann Smith\nFinancial Controller\nann.smith@example.org')
    pages = tmp_path/'pages.json'
    pages.write_text(json.dumps([page]))
    out = tmp_path/'one.json'
    monkeypatch.setattr('sys.argv', ['kw-find-contacts', COMPANY, DOMAIN, str(out), '--pages', str(pages), '--title', 'Finance Manager'])
    with pytest.raises(SystemExit):
        finder()
    monkeypatch.setattr('sys.argv', ['kw-find-contacts', COMPANY, DOMAIN, str(out), '--pages', str(pages),
                                     '--no-knowledge', '--identity-v2', '--title', 'Financial Controller'])
    finder()
    assert read_json(out)['rows'][0]['title_match'] == 'exact'
    (tmp_path/(DOMAIN+'.json')).write_text(json.dumps([page]))
    manifest = tmp_path/'list.json'
    manifest.write_text(json.dumps([{'company_name': COMPANY, 'company_domain': DOMAIN}]))
    monkeypatch.setattr('sys.argv', ['kw-collect', str(manifest), str(tmp_path/'batch'), '--knowledge',
                                     str(tmp_path/'graph.sqlite'), '--pages-dir', str(tmp_path), '--identity-v2'])
    collect()
    assert read_json(tmp_path/'batch'/(DOMAIN+'.json'))['rows'][0]['identity_confidence'] == 'medium'


def test_replay_and_diagnostics_runner(tmp_path):
    from lead_engine.extraction_diagnostics import run as diagnose
    inputs = tmp_path/'inputs.json'
    inputs.write_text(json.dumps({'items': [ACCOUNT], 'reference_sha256': 'test'}))
    pages = tmp_path/'pages.json'
    pages.write_text('{}')
    discovery = tmp_path/'discovery'
    discovery.mkdir()
    (discovery/(ACCOUNT['id']+'-0.json')).write_text(json.dumps([r for r in ROWS if 'linkedin' in r['url']]))
    out = tmp_path/'replay.json'
    run(inputs, pages, discovery, pages, out, 'a'*40, identity=FC)
    replay = read_json(out)
    assert replay['identity_v2']['version'] and replay['predictions'][0]['diagnostics']['funnel']['profile_urls'] == 7
    summary = diagnose(inputs, discovery, tmp_path/'diag.json', 'a'*40, FC)
    assert summary['profile_urls'] == 7 and summary['unparsed_with_employer_prefix'] == 2
    assert summary['recovered_with_employer_prefix'] == 1 and summary['lost_by_v2'] == 0
    assert {'phrase': 'quality assurance lead', 'count': 1} in summary['blocking_role_phrases']
    with pytest.raises(FileExistsError):
        diagnose(inputs, discovery, tmp_path/'diag.json', 'a'*40, FC)


def test_managed_replay_keeps_sections_and_local_channel_rule(tmp_path):
    inputs = tmp_path/'inputs.json'
    inputs.write_text(json.dumps({'items': [ACCOUNT], 'reference_sha256': 'test'}))
    pages = tmp_path/'pages.json'
    pages.write_text('{}')
    discovery = tmp_path/'discovery'
    discovery.mkdir()
    # A third-party page claims a mailbox; only first-party pages may substantiate it.
    third = dict(url='https://directory.example.com/a', title='Liam Byrne',
                 excerpt='Liam Byrne — Managing Director: liam.byrne@example.org')
    (discovery/(ACCOUNT['id']+'-0.json')).write_text(json.dumps([ROWS[0], ROWS[2], third]))
    for batch in (1, 2, 4, 5):
        (discovery/f"{ACCOUNT['id']}-{batch}.json").write_text('[]')
    out = tmp_path/'managed.json'
    run(inputs, pages, discovery, pages, out, 'a'*40, managed_method='targeted', identity=FC)
    prediction = read_json(out)['predictions'][0]
    assert prediction['rows'][0]['contact_first_name'] == 'Ann'
    liam = prediction['sections']['executive_fallback'][0]
    assert liam['contact_first_name'] == 'Liam' and not liam['contact_email_address']
