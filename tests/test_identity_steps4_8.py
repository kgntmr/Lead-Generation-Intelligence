"""Steps 4–8 of the identity upgrade. Synthetic public-shaped evidence only."""
import json

from lead_engine.employer_identity import EmployerIdentity, Reviewed, reviewed_key
from lead_engine.find_contacts import project
from lead_engine.identity_v2 import Options
from lead_engine.reconcile_v2 import compatible
from lead_engine.title_search import choose

COMPANY = 'Example Foods Ltd'
DOMAIN = 'example.org'
SITE = 'https://example.org/team'
TITLE = 'Head of Sustainability'
OPTIONS = Options([TITLE])


def profile(name='Ann Smith', title=TITLE, employer='Example Foods', excerpt=''):
    return dict(url='https://www.linkedin.com/in/ann-smith',
                title=f'{name} - {title} at {employer} | LinkedIn', excerpt=excerpt)


def score(*rows, pages=(), **kwargs):
    return project(COMPANY, DOMAIN, list(pages), list(rows), dict(status='UNKNOWN'),
                   research=True, identity=OPTIONS, **kwargs)


def reasons(result):
    return [p['reason'] for p in result['diagnostics']['profiles']]


# Step 4: company identity.

def test_legal_irish_and_article_variants_are_the_same_employer():
    identity = EmployerIdentity(COMPANY)
    for text in ('Example Foods (Ireland) Limited', 'Example Foods Ireland', 'The Example Foods Company',
                 'EXAMPLE FOODS DAC', 'Example Foods Teoranta'):
        assert identity.match(text) == 'exact', text
        assert score(profile(employer=text))['rows'], text


def test_initialism_needs_three_letters_and_upper_case():
    identity = EmployerIdentity('Example Food Logistics Ltd')
    assert identity.match('EFL') == 'abbreviation'
    assert identity.match('efl') == 'other'
    assert EmployerIdentity(COMPANY).match('EF') == 'other'


def test_group_needs_review_and_foreign_entities_stay_other_employers():
    group = score(profile(employer='Example Foods Group'))
    assert not group['rows'] and not group['sections']['review']
    assert reasons(group) == ['related_company_unreviewed']
    assert EmployerIdentity(COMPANY).match('Example Foods UK') == 'other'
    assert reasons(score(profile(employer='Example Foods UK'))) == ['other_employer']


def test_group_headline_does_not_contradict_explicit_position_at_target():
    row = profile(employer='Example Foods Group', excerpt='Position: Example Foods Limited '+TITLE)
    found = score(row)['rows'][0]
    assert 'related_company_claim:family' in found['identity_explanation']


def test_reviewed_parent_goes_to_review_never_main():
    reviewed = Reviewed([], [('subsidiary_of', 'Parent Holdings')])
    result = score(profile(employer='Parent Holdings'), reviewed=reviewed)
    assert not result['rows']
    assert result['sections']['review'][0]['identity_explanation'] == ['reviewed_parent_company']
    assert not score(profile(employer='Parent Holdings'))['sections']['review']


def test_reviewed_relationships_change_cache_key():
    assert reviewed_key(Reviewed(['Brand'])) != reviewed_key(Reviewed(['Brand'], [('parent_of', 'Sub Co')]))
    assert reviewed_key(Reviewed(['Brand'])) != reviewed_key(Reviewed(['Brand'], (), ['brand.ie']))


def test_reviewed_alternative_site_confirms_role_but_never_supplies_email():
    card = dict(url='https://examplefoods.ie/team', html=(
        f'<section><h3>Ann Smith</h3><p>{TITLE}</p>'
        '<a href="mailto:ann.smith@examplefoods.ie">Email</a></section>'))
    reviewed = Reviewed([], [], ['examplefoods.ie'])
    confirmed = score(profile(), pages=[card], reviewed=reviewed)['rows'][0]
    assert 'employer_site_agrees' in confirmed['identity_explanation']
    assert not confirmed['contact_email_address']
    assert 'employer_site_agrees' not in score(profile(), pages=[card])['rows'][0]['identity_explanation']


# Step 5: person identity.

def test_compound_names_and_initials():
    assert compatible('Mary-Kate Smith', 'Mary Kate Smith')
    assert compatible('J. Murphy', 'John Murphy')
    assert not compatible('J. Murphy', 'Mary Murphy')


def test_honorifics_and_extra_credentials_are_removed():
    row = score(profile(name='Dr Ann Smith CTA, AITI'))['rows'][0]
    assert (row['contact_first_name'], row['contact_last_name']) == ('Ann', 'Smith')


def test_latest_dated_role_wins_over_stale_headline_at_medium():
    promoted = profile(title='Finance Manager',
                       excerpt='Position: Example Foods Limited '+TITLE+' 2024-03-01 - Present')
    row = score(promoted)['rows'][0]
    assert 'latest_dated_role' in row['identity_explanation']
    assert row['identity_confidence'] == 'medium'
    moved = profile(excerpt='Position: Example Foods Limited Finance Manager 2025-01-01 - Present')
    assert not score(moved)['rows']


# Step 6: structured employer pages.

def test_json_ld_people_respect_works_for():
    graph = {'@context': 'https://schema.org', '@graph': [
        {'@type': 'Person', 'name': 'Ann Smith', 'jobTitle': TITLE,
         'worksFor': {'@type': 'Organization', 'name': 'Example Foods Limited'},
         'sameAs': ['https://www.linkedin.com/in/ann-smith']},
        {'@type': 'Person', 'name': 'Bob Ray', 'jobTitle': TITLE, 'worksFor': 'Other Corp'}]}
    page = dict(url=SITE, html=f'<script type="application/ld+json">{json.dumps(graph)}</script>')
    rows = score(pages=[page])['rows']
    assert [(r['contact_first_name'], r['contact_linkedin_profile_url']) for r in rows] == [
        ('Ann', 'https://www.linkedin.com/in/ann-smith')]


# Step 8: adaptive follow-up by missing evidence.

def _job(batch):
    return dict(batch=batch, search_queries=[])


def test_follow_up_targets_employer_confirmation_and_current_employment():
    plan = [_job(b) for b in (0, 1, 2, 5, 8)]
    review = dict(title_match='exact', identity_explanation=['reviewed_parent_company'])
    job, gap = choose(list(plan), dict(rows=[], sections=dict(review=[review])))
    assert (job['batch'], gap) == (1, 'missing_employer_confirmation')
    stale = dict(title_match='exact', contact_linkedin_profile_url='https://www.linkedin.com/in/x',
                 identity_confidence='medium', identity_explanation=['latest_dated_role'])
    job, gap = choose(list(plan), dict(rows=[stale], sections={}))
    assert (job['batch'], gap) == (8, 'missing_current_employment')
    job, gap = choose(list(plan), dict(rows=[], sections={}))
    assert gap == 'missing_requested_title'
