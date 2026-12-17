"""The P4.2 preflight checks synthetic inputs and never prints personal data."""
import json

import pytest

from lead_engine.identity_labels import CASE_TYPES, check, main


@pytest.fixture
def cohort():
    labels = [
        dict(id=f'fixture-{i}', family=f'fixture-family-{i}', negative=False,
             person=dict(first='Synthetic', last='Sentinel', profile=''),
             case_types=[CASE_TYPES[i % len(CASE_TYPES)]])
        for i in range(30)
    ]
    labels[0].update(negative=True, person=dict(first='', last='', profile=''))
    return dict(labels=labels, excluded_ids=['excluded-fixture'])


def test_cli_accepts_valid_cohort_and_prints_counts_only(cohort, tmp_path, monkeypatch, capsys):
    for filename, value in [('labels.json', cohort), ('families.json', ['development-fixture'])]:
        (tmp_path / filename).write_text(json.dumps(value), encoding='utf-8')
    monkeypatch.setattr('sys.argv', ['kw-identity-labels-check', str(tmp_path / 'labels.json'),
                                   '--development-families', str(tmp_path / 'families.json')])
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 0
    stdout = capsys.readouterr().out
    assert all(value not in stdout for value in ('fixture', 'Synthetic', 'Sentinel'))
    counts = json.loads(stdout)
    assert counts['companies'] == 30
    assert counts['negative'] == 1
    assert counts['positive'] == 29
    assert set(counts['case_counts']) == set(CASE_TYPES)


def test_rejects_bad_schema_without_values(cohort):
    cohort['labels'][0]['negative'] = 'true'
    assert check(cohort, []) == {'schema_errors': 1}
    assert check({'labels': [], 'excluded_ids': ['a', 'a']}, []) == {'schema_errors': 1}
    assert check({'labels': [], 'excluded_ids': []}, {'families': []}) == {'schema_errors': 1}


def test_reports_cohort_errors(cohort):
    for label in cohort['labels']:
        label['case_types'] = ['manufacturing']
    cohort['labels'][1]['id'] = cohort['labels'][0]['id']
    cohort['excluded_ids'].append(cohort['labels'][-1]['id'])
    counts = check(cohort, ['FIXTURE-FAMILY-2'])
    assert counts['errors'] == dict(below_minimum=1, duplicate_ids=1, excluded_overlap=1,
                                   development_overlap=1, missing_case_types=5, missing_positive_cases=0)


def test_requires_negative_ground_truth(cohort):
    cohort['labels'][0].update(negative=False, person=dict(first='Synthetic', last='Sentinel', profile=''))
    assert check(cohort, [])['errors']['missing_case_types'] == 1


def test_cli_redacts_input_failure(tmp_path, monkeypatch, capsys):
    invalid = tmp_path / 'private-sentinel.json'
    invalid.write_text('{PRIVATE_SENTINEL', encoding='utf-8')
    monkeypatch.setattr('sys.argv', ['kw-identity-labels-check', str(invalid),
                                   '--development-families', str(tmp_path / 'families.json')])
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {'input_errors': 1}
    assert not captured.err
