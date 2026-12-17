"""P4.1/P4.2: paired identity evaluation on synthetic frozen predictions."""
import json

import pytest

from lead_engine.identity_evaluation import evaluate, main

NAMES = [('Ann', 'Smith'), ('Pat', 'Stone'), ('Sam', 'Green'), ('Joe', 'Bloggs')]


def row(first, last, label='probable'):
    return dict(contact_first_name=first, contact_last_name=last, identity_label=label,
                contact_linkedin_profile_url='')


def labels(n=30):
    out = [dict(id=f'c{i}', family=f'family-{i}', negative=False,
                person=dict(first=f'Truth{i}', last='Person')) for i in range(n)]
    out.append(dict(id='neg', family='family-neg', negative=True, person={}))
    return out


def arm(correct, *, commit='abc', covered=None, confirm_wrong=(), sha='in'):
    preds = []
    for label in labels():
        i = label['id']
        truth = row(label['person'].get('first'), label['person'].get('last'))
        other = row(*NAMES[0], label='confirmed' if i in confirm_wrong else 'probable')
        if covered is not None and i not in covered:
            rows = []
        elif i in correct:
            rows = [truth, other]
        else:
            rows = [other, truth] if not label['negative'] else [other]
        preds.append(dict(id=i, rows=rows, methodology=dict(runs=[dict(source='parallel', attempted=True)])))
    return dict(commit=commit, input_sha256=sha, results_sha256='frozen', method='targeted', managed=True,
                predictions=preds)


def ids(k):
    return {f'c{i}' for i in range(k)}


def test_controls_reproduce_and_detect_regression_without_exposing_answers():
    report = evaluate(dict(legacy=arm(ids(10)), deployed=arm(ids(10)), merged=arm(ids(10))), labels())
    assert report['controls'] == dict(reproduced=True, regression_detected=True)
    assert report['arms']['legacy']['first_choice'] == 10 and report['arms']['legacy']['top_three'] == 30
    assert report['arms']['legacy']['calls_per_correct'] == 3.1
    assert report['promotion']['decision'] == 'retain_opt_in'
    text = json.dumps(report)
    assert 'Truth' not in text and 'Smith' not in text
    again = evaluate(dict(legacy=arm(ids(10)), deployed=arm(ids(10)), merged=arm(ids(10))), labels())
    assert again['digest'] == report['digest']


def test_promotion_needs_positive_lower_bound_guardrails_and_live_check():
    arms = dict(legacy=arm(ids(5)), deployed=arm(ids(8)), merged=arm(ids(25)))
    assert evaluate(arms, labels(), live_check='passed')['promotion']['decision'] == 'promote'
    held = evaluate(arms, labels())['promotion']
    assert held['decision'] == 'retain_opt_in' and not held['checks']['matched_live_comparison']
    lower = evaluate(dict(arms, merged=arm(ids(25), covered=ids(25) | {'neg'})), labels(), live_check='passed')
    assert not lower['promotion']['checks']['coverage_not_below_deployed']
    false = evaluate(dict(arms, merged=arm(ids(25), confirm_wrong={'neg'})), labels(), live_check='passed')
    assert false['promotion']['new_false_confirmations'] == 1
    assert false['promotion']['decision'] == 'retain_opt_in'


def test_small_or_tied_result_is_inconclusive():
    report = evaluate(dict(legacy=arm(ids(10)), deployed=arm(ids(10)), merged=arm(ids(11))), labels(),
                      live_check='passed')
    assert report['promotion']['versus_legacy']['ci95'][0] <= 0
    assert report['promotion']['decision'] == 'retain_opt_in'


def test_refuses_overlap_benchmark_records_and_unequal_inputs():
    arms = dict(legacy=arm(ids(1)), merged=arm(ids(1)))
    with pytest.raises(PermissionError):
        evaluate(arms, labels(), development=['family-3'])
    with pytest.raises(PermissionError):
        evaluate(arms, labels(), excluded=['c2'])
    with pytest.raises(ValueError):
        evaluate(dict(arms, merged=arm(ids(1), sha='other')), labels())
    short = arm(ids(1))
    short['predictions'] = short['predictions'][1:]
    with pytest.raises(ValueError):
        evaluate(dict(arms, merged=short), labels())


def test_cli_writes_private_aggregate(tmp_path, monkeypatch, capsys):
    (tmp_path / 'labels.json').write_text(json.dumps(dict(labels=labels())))
    for name, k in (('legacy', 5), ('deployed', 8), ('merged', 25)):
        (tmp_path / f'{name}.json').write_text(json.dumps(arm(ids(k))))
    monkeypatch.setattr('sys.argv', ['kw-identity-compare', str(tmp_path / 'labels.json'), str(tmp_path / 'out.json'),
                                     *[f'--arm={n}={tmp_path / (n + ".json")}' for n in ('legacy', 'deployed', 'merged')],
                                     '--live-check', 'passed'])
    main()
    assert json.loads(capsys.readouterr().out)['decision'] == 'promote'
    assert (tmp_path / 'out.json').stat().st_mode & 0o077 == 0
