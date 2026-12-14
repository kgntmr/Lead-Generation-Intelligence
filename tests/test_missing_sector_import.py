"""R08/B1: active CRO companies with no NACE code are kept, but only become
selectable with reviewed sector evidence. Synthetic data, no network."""
from sqlalchemy import select
from lead_engine import demand
from lead_engine.demand import LeadRequest, submit, step, status
from lead_engine.ingestion import import_cro
from lead_engine.qualification import assessment_for
from lead_engine.recognition import resolve_entries
from lead_engine.store import entities

REGISTER = ('company_num,company_name,company_status,nace_v2_code\n'
            '1,Old Foundry Ltd,Normal,\n'            # uncoded, active: kept as activity unknown
            '1,Old Foundry Ltd,Normal,\n'            # duplicate row: one company
            '2,Gone Ltd,Dissolved,\n'                # uncoded, not active: excluded
            '3,Bakery Ireland Ltd,Normal,10.71\n'    # target sector
            '4,Law Office Ltd,Normal,69.10\n')       # coded outside target: excluded


def load(store, tmp_path, text=REGISTER):
    p = tmp_path / 'companies.csv'
    p.write_text(text)
    return import_cro(store, p)


def ids(store):
    with store.engine.connect() as c:
        return {r.label: r.id for r in c.execute(select(entities.c.label, entities.c.id).where(entities.c.kind == 'legal_entity'))}


def select_ids(store, key, **kw):
    r = submit(store, 'owner', LeadRequest(request_key='b1-test-'+key, only_new=False, **kw))
    step(store, 'owner', r)
    s = status(store, 'owner', r)
    return s, [x['id'] for x in s['qualified'] + s['provisional']]


def test_import_keeps_uncoded_active_companies_once(prod_store, tmp_path):
    stats = load(prod_store, tmp_path)
    assert stats['modern_sector_candidates'] == 1 and stats['activity_unknown_candidates'] == 2
    assert stats['unique_candidates'] == 2
    assert set(ids(prod_store)) == {'Old Foundry Ltd', 'Bakery Ireland Ltd'}
    assert load(prod_store, tmp_path)['replayed']


def test_uncoded_company_needs_reviewed_sector_evidence(prod_store, tmp_path):
    load(prod_store, tmp_path)
    e = ids(prod_store)
    s, picked = select_ids(prod_store, 'before')
    assert picked == [e['Bakery Ireland Ltd']] and s['scanned'] == 1
    with prod_store.engine.begin() as c:
        snap = c.execute(select(demand.claims.c.snapshot_id)).scalars().first()
        # A recognition listing is a priority signal only: still not selectable.
        prod_store.claim(c, e['Old Foundry Ltd'], 'recognition', {'list': 'awards', 'year': 2025}, snap, 'li[1]', status='observed')
    assert select_ids(prod_store, 'listed')[1] == [e['Bakery Ireland Ltd']]
    with prod_store.engine.begin() as c:
        # Unreviewed (pending) sector evidence does not count either.
        prod_store.claim(c, e['Old Foundry Ltd'], 'qualification_evidence', {'country': 'IE', 'sector': 'manufacturing'}, snap, 'p.1')
    assert select_ids(prod_store, 'pending')[1] == [e['Bakery Ireland Ltd']]
    with prod_store.engine.begin() as c:
        prod_store.claim(c, e['Old Foundry Ltd'], 'qualification_evidence', {'country': 'IE', 'sector': 'manufacturing'}, snap, 'p.2', status='accepted')
    s, picked = select_ids(prod_store, 'reviewed')
    assert set(picked) == {e['Old Foundry Ltd'], e['Bakery Ireland Ltd']}
    # Qualification rules are unchanged: status is exactly the assessment's.
    item = next(x for x in s['qualified'] + s['provisional'] if x['id'] == e['Old Foundry Ltd'])
    with prod_store.engine.connect() as c:
        assert item['qualification']['status'] == assessment_for(prod_store, c, e['Old Foundry Ltd'])['status']
    # Wrong sector or country in reviewed evidence still does not qualify the sector.
    assert e['Old Foundry Ltd'] not in select_ids(prod_store, 'wholesale', sectors=['wholesale'])[1]


def test_recognition_resolves_uncoded_company(prod_store, tmp_path):
    load(prod_store, tmp_path)
    with prod_store.engine.begin() as c:
        snap = c.execute(select(demand.claims.c.snapshot_id)).scalars().first()
        stats, review = resolve_entries(prod_store, c, [{'name': 'Old Foundry', 'link': None, 'locator': 'li[0]'},
                                                         {'name': 'Gone', 'link': None, 'locator': 'li[1]'}], snap, list_id='awards', year=2025)
    assert stats['resolved'] == 1 and stats['identity_review'] == 1


def test_uncoded_companies_do_not_use_scan_budget(prod_store, tmp_path, monkeypatch):
    rows = ''.join(f'{n},Uncoded {n} Ltd,Normal,\n' for n in range(10, 60))
    load(prod_store, tmp_path, 'company_num,company_name,company_status,nace_v2_code\n' + rows + '3,Bakery Ireland Ltd,Normal,10.71\n')
    monkeypatch.setattr(demand, 'MAX_SCANNED', 2)
    s, picked = select_ids(prod_store, 'budget')
    assert picked == [ids(prod_store)['Bakery Ireland Ltd']] and s['scanned'] == 1
