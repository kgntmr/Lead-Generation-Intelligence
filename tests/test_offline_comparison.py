"""Contract checks use synthetic stand-ins for the two optional checkouts."""
import json
import pytest
from scripts import compare_contacts as comparison
from scripts.contact_examples import prepare


def test_replay_preserves_denominator_and_rejects_mutation(tmp_path, monkeypatch):
    cohort = tmp_path / 'examples'
    prepare(cohort)
    out = cohort / 'out'
    original = comparison.extract
    monkeypatch.setattr(comparison, 'extract',
                        lambda arm, *args: original('kli', *args) if arm == 'kli' else [])
    for engine in comparison.ENGINES:
        comparison.replay(engine, cohort/'inputs.json', cohort/'pages.json', out, 'a'*40)
    results = comparison.score(out, cohort/'labels.json')
    assert all(r['companies'] == 12 and r['missing_pages'] == 1 for r in results.values())
    assert results['kli']['name_role_channel_exact_top3'] == 7
    assert results['kli']['predictions_on_unnamed_references'] == 0
    assert results['dataforge']['name_role_channel_exact_top3'] == 0
    (out/'openleads.json').write_text('{}')
    with pytest.raises(ValueError,match='changed after freeze'):
        comparison.score(out,cohort/'labels.json')


def test_replay_refuses_answers_and_foreign_pages(tmp_path):
    cohort = tmp_path / 'examples'
    prepare(cohort)
    data = json.loads((cohort/'pages.json').read_text())
    next(iter(data.values()))[0]['url'] = 'https://other.example.org/team'
    (cohort/'pages.json').write_text(json.dumps(data))
    with pytest.raises(ValueError,match='first-party'):
        comparison.replay('kli',cohort/'inputs.json',cohort/'pages.json',cohort/'out','a'*40)
    with pytest.raises(ValueError,match='company-only'):
        comparison.replay('kli',cohort/'labels.json',cohort/'pages.json',cohort/'out','a'*40)
