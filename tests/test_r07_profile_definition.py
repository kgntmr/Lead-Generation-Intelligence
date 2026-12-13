"""Owner decision C16(b): R07 profile credit may come from a reviewed,
company-published person page. Thresholds are unchanged."""
import csv, json
from sqlalchemy import select
from lead_engine.benchmark_adjudication import adjudicate, digest, company_person_page, GATES
from lead_engine.contact_benchmark import ORIGINAL, prepare, freeze, write_private, sha, read_json
from lead_engine.contact_export import project_company
from lead_engine.contact_queue import run_request
from lead_engine.contact_review import accept
from lead_engine.production_store import utcnow
from lead_engine.store import claims
from test_contact_v05 import fixture

PAGE = {'@context': 'https://schema.org', '@type': 'Person', 'name': 'Synthetic Contact', 'givenName': 'Synthetic',
        'familyName': 'Contact', 'jobTitle': 'CFO', 'worksFor': {'@type': 'Organization', 'name': 'Synthetic Industrial Foods Ltd'}}


def test_thresholds_unchanged():
    assert GATES == {'identity': 29, 'title': 29, 'profile': 29, 'joint': 29, 'email': 27, 'mailbox': 24, 'phone': 10, 'fallback': 29}


def test_third_party_or_offsite_page_never_counts():
    refs = {'contact_job_title': {'claim_id': 'c', 'url': 'https://trade.example.net/news', 'locator': 'x'}}
    top = {'company_domain': 'example.org', 'contact_job_title': 'CFO', 'field_evidence_refs': json.dumps(refs)}
    assert company_person_page(top, dict(top)) is False


def adjudicated(store, seeded, tmp_path, decisions):
    company, ident, policy, body = fixture(store, seeded)
    raw = ('<script type="application/ld+json">' + json.dumps(PAGE) + '</script>').encode()
    run_request(store, ident, fetcher=lambda *_: (raw, {}))
    with store.engine.connect() as c:
        role = next(x for x in c.execute(select(claims).where(claims.c.object_id == company, claims.c.predicate == 'works_at')).mappings())
    accept(store, role['id'], 'synthetic-reviewer')
    with store.engine.connect() as c:
        row = project_company(store, c, company, body, ident)[0]
    assert row['contact_job_title'] == 'CFO' and not row['contact_linkedin_profile_url']
    reference = tmp_path / 'reference.csv'; inp = tmp_path / 'input.json'; labels = tmp_path / 'labels.json'
    with reference.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=ORIGINAL); w.writeheader()
        ref = {k: row[k] for k in ORIGINAL}; ref['contact_linkedin_profile_url'] = 'https://www.linkedin.com/in/historical-synthetic'
        w.writerow(ref)
    prepare(reference, inp, labels)
    target = read_json(inp)['items'][0]['id']; p = tmp_path / 'pred.json'; fr = tmp_path / 'freeze.json'
    write_private(p, {'input_sha256': sha(inp), 'reference_sha256': sha(reference), 'commit': 'synthetic', 'mode': 'contract',
                      'predictions': [{'id': target, 'request_id': ident, 'state': 'completed', 'rows': [row]}]})
    freeze(p, fr)
    review = tmp_path / 'review.json'
    write_private(review, {'predictions_sha256': sha(p), 'reference_sha256': sha(reference), 'reviewer': 'synthetic-independent-reviewer',
                           'reviewed_at': utcnow().isoformat(), 'items': [{'id': target, 'row_sha256': digest(row), 'decisions': {
                               k: {'status': v, 'evidence_refs': ['https://example.org/independent-synthetic-record']} for k, v in decisions.items()}}]})
    return adjudicate(store, p, fr, labels, review, reference)


def test_reviewed_company_person_page_earns_profile_credit(prod_store, seeded, tmp_path):
    r = adjudicated(prod_store, seeded, tmp_path, {'identity': 'correct', 'title': 'correct', 'profile': 'incorrect', 'profile_page': 'correct'})
    assert r['profile_definition'] == 'linkedin_match_or_reviewed_company_published_person_page'
    assert r['counts']['profile'] == 1 and r['counts']['joint'] == 1
    assert r['profile_basis'] == {'linkedin': 0, 'company_page': 1}
    assert r['benchmark_pass'] is False  # contract mode is never acceptance


def test_unreviewed_company_page_earns_nothing(prod_store, seeded, tmp_path):
    r = adjudicated(prod_store, seeded, tmp_path, {'identity': 'correct', 'title': 'correct', 'profile': 'incorrect'})
    assert r['counts']['profile'] == 0 and r['profile_basis'] == {'linkedin': 0, 'company_page': 0}
