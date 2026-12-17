"""Wave 2 (P2.1-P2.6) acceptance on synthetic data and a controlled clock."""
from datetime import datetime, timedelta, timezone
import logging

import pytest
from sqlalchemy import select

from lead_engine.knowledge import (Ledger, Retention, StaleRevision, attributions, classify,
                                   observations)
from lead_engine.store import Store

T0 = datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)
OWNER = {'id': 'reviewer-1', 'account': 'acct-1'}
OUTSIDER = {'id': 'reviewer-2', 'account': 'acct-2'}
PAGE = dict(type='page', family='acme.ie', locator='https://acme.ie/team')
REGISTRY = dict(type='registry', family='cro.ie', locator='https://core.cro.ie/e/1')
PERIODS = {('person_role', None): timedelta(days=365), ('published_email', None): timedelta(days=180),
           ('company_fact', None): timedelta(days=730), ('employment', None): timedelta(days=365)}


def allow(actor, row):
    return actor.get('account') == 'acct-1'


@pytest.fixture
def ledger(tmp_path):
    store = Store('sqlite:///' + str(tmp_path / 'knowledge.sqlite'))
    return Ledger(store, b'k' * 32, Retention(PERIODS), authorise=allow)


def candidate(name='Aoife Byrne', section='requested_title', **extra):
    item = dict(in_scope=True, section=section, kind='person_role', name=name,
                subject='research_person:' + name.replace(' ', '').lower(), company='co:acme',
                value=dict(name=name, title='Chief Financial Officer'),
                locator='https://acme.ie/team', confidence=.8, sources=[PAGE],
                origins=[dict(engine='brave', family='acme.ie', url='https://acme.ie/team',
                              strategy='title', extraction='card', calls=1)])
    item.update(extra)
    return item


def rows(ledger):
    with ledger.store.engine.connect() as c:
        return [dict(r) for r in c.execute(select(observations)).mappings()]


def accept(ledger, item, now=T0, request='req-1'):
    _, ident = ledger.record(item, request_id=request, now=now)
    ledger.decide(ident, 1, 'confirm', OWNER, now=now)
    return ident


# -- P2.1 automatic knowledge graph updates --------------------------------

def test_every_observation_receives_an_explicit_disposition(ledger):
    items = [candidate(in_scope=False), candidate(section=None, name='Ciara Walsh'),
             candidate(section='executive_fallback', name='Sean Kelly')]
    assert [classify(i) for i in items] == ['discard', 'non_winning', 'reviewable']
    results = [ledger.record(i, request_id='req-1', now=T0)[0] for i in items]
    assert results == ['discard', 'non_winning', 'reviewable']
    stored = {r['category']: r for r in rows(ledger)}
    assert set(stored) == {'non_winning', 'reviewable'}
    winning = stored['non_winning']
    assert winning['value_json'] == '{}' and winning['locator'] is None
    assert winning['subject'].startswith('nw:') and 'Ciara' not in str(winning)
    assert stored['reviewable']['expires_at'] == (T0 + timedelta(days=7)).isoformat()


def test_unreviewed_evidence_never_becomes_trusted_automatically(ledger):
    _, ident = ledger.record(candidate(confidence=.99), request_id='req-1', now=T0)
    assert ledger.trusted(now=T0) == []
    ledger.decide(ident, 1, 'confirm', OWNER, now=T0)
    [fact] = ledger.trusted(now=T0)
    assert fact['value']['title'] == 'Chief Financial Officer' and fact['source_family'] == 'acme.ie'


def test_temporary_evidence_expires_without_another_search(ledger):
    ledger.record(candidate(section=None), request_id='req-1', now=T0)
    ledger.record(candidate(name='Sean Kelly'), request_id='req-1', now=T0)
    ledger.record(candidate(name='Mary Doyle', policy_expires_at=(T0 + timedelta(days=2)).isoformat()),
                  request_id='req-1', now=T0)
    assert ledger.purge(now=T0) == 0
    assert ledger.purge(now=T0 + timedelta(hours=24)) == 1          # non-winning
    assert ledger.purge(now=T0 + timedelta(days=2)) == 1            # earlier policy expiry
    assert ledger.purge(now=T0 + timedelta(days=7)) == 1            # reviewable
    assert rows(ledger) == []


def test_expired_observations_cannot_influence_research(ledger):
    accept(ledger, candidate())
    later = T0 + timedelta(days=365)
    assert ledger.trusted(now=later) == []
    with ledger.store.engine.connect() as c:
        assert ledger.live(c, later) == []
    with pytest.raises(PermissionError):
        ledger.decide(rows(ledger)[0]['id'], 2, 'confirm', OWNER, now=later)


def test_reviewed_facts_remain_available_within_retention(ledger):
    accept(ledger, candidate())
    assert ledger.purge(now=T0 + timedelta(days=364)) == 0
    assert len(ledger.trusted(now=T0 + timedelta(days=364))) == 1
    assert ledger.purge(now=T0 + timedelta(days=365)) == 1


def test_reviewed_kind_without_approved_retention_cannot_be_accepted(ledger):
    _, ident = ledger.record(candidate(kind='unapproved_kind'), request_id='req-1', now=T0)
    with pytest.raises(PermissionError, match='retention'):
        ledger.decide(ident, 1, 'confirm', OWNER, now=T0)


# -- Mandatory retention verification ---------------------------------------

def test_retention_on_a_controlled_clock(ledger, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    _, temp = ledger.record(candidate(section=None, name='Ciara Walsh'), request_id='req-1', now=T0)
    _, review = ledger.record(candidate(name='Sean Kelly'), request_id='req-1', now=T0)
    _, other = ledger.record(candidate(name='Mary Doyle'), request_id='req-2', now=T0)
    # Replay one hour later never extends a lifetime.
    ledger.record(candidate(name='Sean Kelly'), request_id='req-1', now=T0 + timedelta(hours=1))
    assert {r['id']: r['expires_at'] for r in rows(ledger)}[review] == (T0 + timedelta(days=7)).isoformat()
    # Creation, 24 hours, withdrawal, seven days.
    assert len(rows(ledger)) == 3
    ledger.purge(now=T0 + timedelta(hours=24))
    assert temp not in {r['id'] for r in rows(ledger)}
    # After the 24-hour window, the same request cannot recreate the digest.
    assert ledger.record(candidate(section=None, name='Ciara Walsh'), request_id='req-1',
                         now=T0 + timedelta(hours=25)) == ('discard', None)
    assert ledger.withdraw('req-2') == 1
    ledger.purge(now=T0 + timedelta(days=7))
    assert rows(ledger) == []
    # Suppression refuses new records for the subject.
    ledger.suppress('research_person:seankelly', now=T0)
    assert ledger.record(candidate(name='Sean Kelly'), request_id='req-3', now=T0)[0] == 'discard'
    raw = (tmp_path / 'knowledge.sqlite').read_bytes()
    for name in (b'Ciara', b'Sean', b'Mary', b'acme.ie/team'):
        assert name not in raw
    assert not any(n in caplog.text for n in ('Ciara', 'Sean', 'Mary'))


# -- P2.2 cross-search deduplication ----------------------------------------

def person(ident, name, employer='Acme Foods Ltd', employer_id='co:acme', **extra):
    return dict(dict(id=ident, name=name, employer=employer, employer_id=employer_id), **extra)


def test_known_duplicates_resolve_consistently(ledger):
    a = person('p:1', 'Aoife Byrne', profile='linkedin.com/in/aoife')
    b = person('p:2', 'Aoife Byrne', profile='linkedin.com/in/aoife')
    c = person('p:3', 'Aoife Byrne', employer='ACME FOODS LIMITED', employer_id='co:acme-alias')
    assert ledger.resolve(a, b, now=T0) == ledger.resolve(b, a, now=T0) == 'same'
    assert ledger.resolve(a, c, now=T0) == 'same'
    assert ledger.resolve(person('p:4', 'Jon Smith'), person('p:5', 'Jonathan Smith'), now=T0) == 'review'


def test_namesakes_and_subsidiaries_stay_separate(ledger):
    a = person('p:1', 'Aoife Byrne', profile='linkedin.com/in/aoife-1')
    b = person('p:2', 'Aoife Byrne', profile='linkedin.com/in/aoife-2')
    assert ledger.resolve(a, b, now=T0) == 'distinct'
    parent = person('p:3', 'Sean Kelly', employer='Acme Holdings', employer_id='co:hold')
    subsidiary = person('p:4', 'Sean Kelly', employer='Acme Logistics', employer_id='co:log')
    assert ledger.resolve(parent, subsidiary, now=T0) == 'distinct'


def test_employment_change_preserves_history_and_merges_reverse(ledger):
    old = person('p:1', 'Sean Kelly')
    new = person('p:2', 'Sean Kelly', employer='Beta Foods', employer_id='co:beta', history=['co:acme'])
    assert ledger.resolve(old, new, now=T0) == 'review'
    link = ledger.link('p:1', 'p:2', 'same', OWNER, now=T0)
    assert ledger.resolve(old, new, now=T0) == 'same'
    assert ledger.canonical('p:2') == ledger.canonical('p:1')
    with pytest.raises(PermissionError):
        ledger.unlink(link, OUTSIDER, now=T0)
    ledger.unlink(link, OWNER, now=T0)
    assert ledger.resolve(old, new, now=T0) == 'review'
    assert ledger.canonical('p:2') == 'p:2'


def test_temporary_or_expired_identifiers_are_never_reused(ledger):
    _, temp = ledger.record(candidate(section=None), request_id='req-1', now=T0)
    subject = rows(ledger)[0]['subject']
    with pytest.raises(PermissionError):
        ledger.resolve(person(subject, 'Aoife Byrne'), person('p:2', 'Aoife Byrne'), now=T0)
    with pytest.raises(PermissionError):
        ledger.link(subject, 'p:2', 'same', OWNER, now=T0)
    stale = person('p:1', 'Aoife Byrne', expires_at=T0.isoformat())
    with pytest.raises(PermissionError):
        ledger.resolve(stale, person('p:2', 'Aoife Byrne'), now=T0)


# -- P2.3 human feedback loop -------------------------------------------------

def test_review_actions_are_authorised_idempotent_and_revisioned(ledger):
    _, ident = ledger.record(candidate(), request_id='req-1', now=T0)
    with pytest.raises(PermissionError):
        ledger.decide(ident, 1, 'confirm', OUTSIDER, now=T0)
    first = ledger.decide(ident, 1, 'confirm', OWNER, now=T0)
    assert ledger.decide(ident, 1, 'confirm', OWNER, now=T0) == first
    assert rows(ledger)[0]['revision'] == 2
    with pytest.raises(StaleRevision):
        ledger.decide(ident, 1, 'reject', OWNER, now=T0)
    assert rows(ledger)[0]['review'] == 'accepted'


def test_corrections_need_independent_evidence(ledger):
    _, ident = ledger.record(candidate(), request_id='req-1', now=T0)
    fixed = dict(name='Aoife Byrne', title='Finance Director')
    with pytest.raises(PermissionError):
        ledger.decide(ident, 1, 'correct', OWNER, now=T0, evidence=[PAGE], value=fixed)
    ledger.decide(ident, 1, 'correct', OWNER, now=T0, evidence=[REGISTRY], value=fixed)
    [fact] = ledger.trusted(now=T0)
    assert fact['value'] == fixed and fact['review'] == 'corrected'


def test_predictions_never_become_published_facts(ledger):
    item = candidate(kind='published_email', predicted=True, value=dict(channel='a.byrne@acme.ie'))
    _, ident = ledger.record(item, request_id='req-1', now=T0)
    with pytest.raises(PermissionError):
        ledger.decide(ident, 1, 'confirm', OWNER, now=T0)
    assert ledger.trusted(now=T0) == []


def test_rejection_removes_candidate_details(ledger):
    _, ident = ledger.record(candidate(), request_id='req-1', now=T0)
    ledger.decide(ident, 1, 'reject', OWNER, now=T0)
    [row] = rows(ledger)
    assert row['value_json'] == '{}' and row['locator'] is None
    assert ledger.purge(now=T0) == 1


# -- P2.4 persistent company intelligence -----------------------------------

def company_fact(field, value, company='co:acme', **extra):
    return candidate(kind='company_fact', subject=company, company=company,
                     value=dict(dict(field=field, value=value), **extra), sources=[REGISTRY],
                     name='company')


def test_reviewed_company_intelligence_is_reused(ledger):
    accept(ledger, company_fact('legal_name', 'Acme Foods Limited'))
    accept(ledger, company_fact('domain', 'acme.ie'))
    accept(ledger, company_fact('domain', 'acmefoods.com', valid_to='2026-06-30'))
    accept(ledger, company_fact('email_convention',
                                dict(domain='acme.ie', pattern='first.last', observed_examples=2)))
    profile = ledger.company('co:acme', now=T0 + timedelta(days=30))
    assert profile['facts']['legal_name'] == ['Acme Foods Limited']
    assert profile['facts']['domain'] == ['acme.ie']
    assert ledger.current_domain('co:acme', 'acme.ie', now=T0)
    assert not ledger.current_domain('co:acme', 'acmefoods.com', now=T0)
    assert 'email_convention' not in ledger.company('co:acme-logistics', now=T0)['facts']


def test_predicted_conventions_and_conflicts_never_become_facts(ledger):
    _, predicted = ledger.record(dict(company_fact('email_convention', dict(
        domain='acme.ie', pattern='flast', observed_examples=0)), predicted=True),
        request_id='req-1', now=T0)
    with pytest.raises(PermissionError):
        ledger.decide(predicted, 1, 'confirm', OWNER, now=T0)
    accept(ledger, company_fact('legal_name', 'Acme Foods Limited'))
    accept(ledger, company_fact('legal_name', 'Acme Food Products Limited'))
    accept(ledger, company_fact('email_convention',
                                dict(domain='acme.ie', pattern='first.last', observed_examples=1)))
    accept(ledger, company_fact('email_convention',
                                dict(domain='acme.ie', pattern='flast', observed_examples=1)))
    profile = ledger.company('co:acme', now=T0)
    assert profile['review'] == ['email_convention:acme.ie', 'legal_name']
    assert 'legal_name' not in profile['facts'] and profile['facts']['email_convention'] == []


# -- P2.5 source performance tracking ----------------------------------------

def test_duplicate_origins_vote_once_and_outcomes_reconcile(ledger):
    shared = [dict(engine='brave', family='acme.ie', url='https://acme.ie/team', calls=1),
              dict(engine='searxng', family='acme.ie', url='https://acme.ie/team', calls=1)]
    _, good = ledger.record(candidate(origins=shared), request_id='req-1', now=T0)
    _, bad = ledger.record(candidate(name='Sean Kelly', origins=[dict(
        engine='brave', family='directory.ie', url='https://directory.ie/x', calls=2)]),
        request_id='req-1', now=T0)
    ledger.record(candidate(name='Mary Doyle', origins=[dict(
        engine='brave', family='acme.ie', url='https://acme.ie/about', calls=1)]),
        request_id='req-1', now=T0)
    ledger.decide(good, 1, 'confirm', OWNER, now=T0)
    ledger.decide(bad, 1, 'reject', OWNER, now=T0)
    family = ledger.performance('family')
    assert family['acme.ie']['independent_votes'] == 2       # two pages, not three engine hits
    assert family['acme.ie']['correct'] == 1 and family['acme.ie']['unknown'] == 1
    assert family['acme.ie']['accuracy'] == 1.0               # unknown is not a failure
    assert family['directory.ie']['accuracy'] == 0.0
    engine = ledger.performance('engine')
    assert engine['brave']['correct'] + engine['brave']['incorrect'] == 2
    assert engine['searxng']['incremental'] == 1
    # Reviewed outcomes reconcile, and survive erasure without identifiers.
    ledger.purge(now=T0 + timedelta(days=400))
    assert ledger.performance('family') == family
    with ledger.store.engine.connect() as c:
        assert all(r['observation_id'].startswith('erased:')
                   for r in c.execute(select(attributions)).mappings())


# -- P2.6 employment freshness ----------------------------------------------

def employment(event, company='co:acme', **value):
    return candidate(kind='employment', subject='p:aoife', company=company,
                     value=dict(event=event, company=company, **value), name='Aoife Byrne')


def test_departure_retires_role_and_channels(ledger):
    accept(ledger, employment('role', title='CFO', start='2024-01-01'))
    email = accept(ledger, candidate(kind='published_email', subject='p:aoife',
                                     value=dict(channel='aoife@acme.ie')))
    accept(ledger, employment('departure', date='2026-11-30', source='https://acme.ie/news'))
    view = ledger.employment('p:aoife', now=T0)
    assert view['current'] == [] and view['historical'][0]['reason'] == 'departure'
    assert ledger.retire_channels('p:aoife', 'co:acme', now=T0) == 1
    assert ledger.trusted(now=T0, kind='published_email') == []
    assert {r['id']: r['review'] for r in rows(ledger)}[email] == 'unreviewed'


def test_missing_page_alone_never_establishes_departure(ledger):
    accept(ledger, employment('role', title='CFO', start='2024-01-01', last_confirmed='2026-12-01'))
    actions = ledger.assess('p:aoife', [dict(type='page_missing', company='co:acme')], now=T0)
    assert actions == [dict(action='recheck', reason='page_missing', company='co:acme')]
    assert ledger.employment('p:aoife', now=T0)['current'][0]['title'] == 'CFO'


def test_promotion_concurrency_and_rehire_keep_history(ledger):
    accept(ledger, employment('role', title='Finance Manager', start='2019-01-01'))
    accept(ledger, employment('role', title='CFO', start='2021-01-01'))
    accept(ledger, employment('departure', date='2022-06-30', source='https://acme.ie/news'))
    accept(ledger, employment('role', title='CFO', start='2024-02-01'))
    accept(ledger, employment('role', company='co:beta', title='Board Member', start='2023-01-01'))
    view = ledger.employment('p:aoife', now=T0)
    assert {(r['company'], r['title'], r['start']) for r in view['current']} == {
        ('co:acme', 'CFO', '2024-02-01'), ('co:beta', 'Board Member', '2023-01-01')}
    assert view['concurrent'] is True
    reasons = sorted((r['title'], r['reason']) for r in view['historical'])
    assert reasons == [('CFO', 'departure'), ('Finance Manager', 'promotion')]
    signals = [dict(type='role', company='co:acme', title='CEO'),
               dict(type='role', company='co:gamma', title='CFO')]
    actions = ledger.assess('p:aoife', signals, now=T0)
    assert [a['reason'] for a in actions if a['action'] == 'review'] == ['promotion', 'employer_change']


def test_stale_roles_are_rechecked(ledger):
    accept(ledger, employment('role', title='CFO', start='2024-01-01', last_confirmed='2026-01-01'))
    assert ledger.assess('p:aoife', [], now=T0) == [
        dict(action='recheck', reason='stale', company='co:acme')]


# -- Wave 2 closure trace -----------------------------------------------------

def test_wave2_closure_trace(ledger):
    # Discovery and classification.
    first = candidate()
    disposition, ident = ledger.record(first, request_id='req-1', now=T0)
    assert disposition == 'reviewable'
    # Review and correction.
    ledger.decide(ident, 1, 'confirm', OWNER, now=T0)
    fixed = dict(name='Aoife Byrne', title='Group CFO')
    ledger.decide(ident, 2, 'correct', OWNER, now=T0, evidence=[REGISTRY], value=fixed)
    # Repeated search: the same observation does not duplicate or reset review.
    later = T0 + timedelta(days=3)
    ledger.record(first, request_id='req-1', now=later)
    assert len(rows(ledger)) == 1
    # Reviewed evidence reuse in the later search.
    [fact] = ledger.trusted(now=later, company='co:acme')
    assert fact['value'] == fixed
    # Expiry.
    assert ledger.trusted(now=T0 + timedelta(days=365)) == []
    # Revocation.
    ledger.suppress(fact['subject'], now=later)
    assert ledger.trusted(now=later) == [] and rows(ledger) == []
    assert ledger.record(first, request_id='req-2', now=later) == ('discard', None)
