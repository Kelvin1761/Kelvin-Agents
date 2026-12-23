"""Only review drafts: no live data, scheduler, judgement or model access."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_learning_field_catalogue as catalog
import learning_specificity as S


def test_catalogue_is_reproducible():
    assert catalog.OUTPUT.read_text(encoding='utf-8') == catalog.render()
    for domain in ('au', 'hkjc', 'nba', 'tennis'):
        for entry in S.catalogue(domain)['fields'] + S.catalogue(domain)['conditions']:
            assert (catalog.ROOT / entry['source']).is_file()
            assert entry['coverage'] is None and isinstance(entry['pit_safe'], bool)


def proposal(domain, field, condition, value):
    return {'domain': domain, 'field': field, 'condition': condition,
            'comparator': {'op': 'eq', 'value': value}, 'direction': 'model_under',
            'mechanism': '可測試機制', 'pit_safe': True}


def test_catalogue_ignores_unrelated_source_edits(monkeypatch):
    source = catalog.ROOT / (catalog.HK + '_facts.py')
    original_bytes = type(source).read_bytes
    original_text = type(source).read_text
    expected = catalog.render()

    def read_bytes(path):
        data = original_bytes(path)
        return data + b'\n# unrelated edit\n' if path == source else data

    def read_text(path, *args, **kwargs):
        data = original_text(path, *args, **kwargs)
        return data + '\n# unrelated edit\n' if path == source else data

    monkeypatch.setattr(type(source), 'read_bytes', read_bytes)
    monkeypatch.setattr(type(source), 'read_text', read_text)
    assert catalog.render() == expected


def test_requested_examples_and_unverified_inputs():
    # The repository's 30-day trainer field is a historical place rate,
    # not a confirmed pre-race 30-day win rate; do not invent the latter.
    trainer = proposal('hkjc', 'trainer_30d_rate', {'trainer_trials_21d': 1,
                       'venue': '跑馬地', 'distance': 1200, '_draw_group': 'inner'}, 0.2)
    assert S.validate(trainer, 'hkjc') == '欄位賽前可用性未核實'
    rail = proposal('hkjc', 'classify', {'venue': '跑馬地', 'rail': 'C+3',
                    'distance': 1650, '_draw_group': 'outer'}, '放頭')
    assert S.validate(rail, 'hkjc') is None
    au = proposal('au', 'trip_change_from_runs', {'stage': 'third_up'}, '縮程')
    assert S.validate(au, 'au') is None
    nba = proposal('nba', 'minutes', {'home_away': 'away', 'b2b': True, 'pace': 'fast'}, '球員賽前歷史基準')
    nba['direction'] = 'decrease'
    assert S.validate(nba, 'nba') == '條件欄位唔喺目錄或賽前可用性未核實'


def test_bad_proposals_are_rejected():
    good = proposal('nba', 'minutes', {'b2b': True}, 20)
    assert S.validate(good, 'nba') is None
    # 0 個條件（全體馬匹）係 P2.5 粒度階梯嘅合法粒度（Opus 2026-12-15），唔再當壞假設
    assert S.validate(dict(good, condition={}), 'nba') is None
    for change in ({'field': 'made_up'}, {'condition': None}, {'direction': '待驗證'},
                   {'pit_safe': False}, {'condition': {'b2b': '高'}}, {'comparator': {}}):
        assert S.validate(dict(good, **change), 'nba')


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba', 'tennis'])
def test_generated_drafts_are_specific_and_unpowered(domain):
    rows = S.generate(domain)
    assert rows and len(rows) <= 50
    assert len({json.dumps(row, sort_keys=True) for row in rows}) == len(rows)
    assert all(S.validate(row, domain) is None for row in rows)
    if domain in ('nba', 'tennis'):
        assert all(row['needed_n'] == {'3': 4356, '5': 1565} for row in rows)
    else:
        assert all(row['needed_n'] is None and '未執行' in row['power_note'] for row in rows)
    assert all(row['ruler'] for row in rows)
    assert S.generate(domain, limit=0) == []


def test_directions_are_paired_and_gap_is_prioritized():
    rows = S.generate('au', gaps=[{'field': 'days_since_last_run', 'fill_rate': .2}], limit=2)
    assert [r['direction'] for r in rows] == ['model_under', 'model_over']
    assert rows[0]['field'] == rows[1]['field'] == 'days_since_last_run'
    assert rows[0]['condition'] == rows[1]['condition']


def test_review_validation_does_not_change_legacy_review():
    import review_ai as R
    hyp = proposal('au', 'days_since_last_run', {'stage': 'first_up'}, 30)
    hyp.update(title='test', cohort=['tag:x'])
    good, bad = R.check_hypotheses([hyp, dict(hyp, field='unknown')], {'cohorts': [{'cohort': 'tag:x'}]}, 'au')
    assert len(good) == 2 and not bad
    assert S.validate(hyp, 'au') is None
    assert S.validate(dict(hyp, field='unknown'), 'au') == '欄位唔喺目錄'


def test_miss_counts_only_model_wrong_once_per_race():
    reports = [{'races': [{'bucket': 'model_wrong', 'fields': ['a', 'a', 'b']},
                          {'bucket': 'input_anomaly', 'fields': ['b']},
                          {'bucket': 'model_wrong', 'fields': ['b']}]}]
    assert S.miss_field_counts(reports) == {'a': 1, 'b': 2}


def test_power_at_dev_rejects_errors_and_other_windows():
    result = {'window': 'dev', 'gap_pp': 3, 'coverage': .2,
              'runs': [{'verdict': 'PASS'}, {'verdict': 'REJECT'}]}
    assert S.power_at_dev(result)['pass_rate'] == .5
    assert S.power_at_dev(dict(result, window='holdout')) is None
    assert S.power_at_dev(dict(result, runs=[{'verdict': 'ERROR'}])) is None


def test_generate_unbounded_and_validate_helper():
    limited = S.generate('au', limit=50)
    unbounded = S.generate('au', limit=None)
    assert len(unbounded) >= len(limited) and unbounded
    cat = S.catalogue('au')
    assert all(S._validate(row, 'au', cat) is None for row in unbounded)


def test_hypothesis_direction_must_match_its_own_numbers():
    import review_ai as R
    review = {"cohorts": [{"cohort": "tag:a", "trail_model_ci_pp": [1.0, 3.0]}, {"cohort": "tag:b", "trail_model_ci_pp": [-3.0, -1.0]},
                          {"cohort": "tag:c", "trail_model_ci_pp": [-1.0, 2.0]}, {"cohort": "tag:d", "trail_model_ci_pp": None}]}
    run = lambda c, d: bool(R.check_hypotheses([{"cohort": [c], "direction": d}], review)[0])  # noqa: E731
    assert run("tag:a", "model_under") and not run("tag:a", "model_over")
    assert run("tag:b", "model_over") and not run("tag:b", "model_under")
    assert all(run(c, d) for c in ("tag:c", "tag:d") for d in ("model_under", "model_over"))
