from datetime import date, timedelta
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_registered_arm as arm


def races():
    rng = random.Random(71)
    result = []
    for i in range(180):
        horses = []
        for n in range(1, 11):
            raw = rng.gauss(0, 1)
            group = n <= 3
            horses.append({'n': n, 'raw': raw, 'group': group,
                           'latent': raw - 1.2 * group + rng.gauss(0, 1)})
        for pos, horse in enumerate(sorted(horses, key=lambda h: -h['latent']), 1):
            horse['pos'] = pos
        result.append({'date': (date(2021, 1, 1) + timedelta(days=i)).isoformat(),
                       'meeting': str(i), 'race': 1, 'horses': horses})
    return result


def test_fit_shrinks_and_applies_offset():
    doc = arm.fit_offset('hkjc-example', 'hkjc_draw_one', races(), source_sha256='a' * 64, fit_before='2025-01-01')
    assert doc['delta_logit'] == pytest.approx(doc['fit']['beta'] * .5)
    assert doc['delta_raw'] == pytest.approx(doc['delta_logit'] / doc['fit']['alpha'])
    assert arm.apply_offset(10, True, doc) == pytest.approx(10 + doc['delta_raw'])
    assert arm.apply_offset(10, False, doc) == 10
    with pytest.raises(ValueError): arm.apply_offset(10, None, doc)


def test_reject_holdout_and_unknown_atom():
    data = races()
    data[0]['date'] = '2024-09-01'
    with pytest.raises(ValueError):
        arm.fit_offset('hkjc-example', 'hkjc_draw_one', data, source_sha256='a' * 64, fit_before='2026-01-01')
    data[0]['date'] = '2021-01-01'
    data[0]['horses'][0]['group'] = None
    with pytest.raises(ValueError):
        arm.fit_offset('hkjc-example', 'hkjc_draw_one', data, source_sha256='a' * 64, fit_before='2025-01-01')


def test_freeze_once_and_detect_tampering(tmp_path):
    doc = {'arm_id': 'hkjc-example', 'delta_raw': -.1}
    sha, _ = arm.freeze_once(tmp_path, doc['arm_id'], lambda: doc)
    again, _ = arm.freeze_once(tmp_path, doc['arm_id'], lambda: pytest.fail('refitted'))
    assert sha == again
    (tmp_path / 'learning' / 'frozen' / doc['arm_id'] / (sha + '.json')).write_text('{}')
    with pytest.raises(ValueError): arm.freeze_once(tmp_path, doc['arm_id'], lambda: doc)


def test_pair_replay_groups_and_fail_closed():
    replay = {'date': '2021-01-01', 'meeting': '2021-01-01_ShaTin', 'race': 1,
              'field': 2, 'horses': [{'n': 1}, {'n': 2}]}
    logic = {'horses': {'1': {'barrier': 1, 'days_since_last': 45},
                        '2': {'barrier': 2, 'days_since_last': 90}}}
    for template in ('hkjc_draw_one', 'hkjc_days_ind'):
        paired = arm.attach_dev_groups(replay, logic, template, allowed_dates={'2021-01-01'})
        assert [h['group'] for h in paired['horses']] == [True, False]
        assert 'group' not in replay['horses'][0]
    with pytest.raises(ValueError):
        arm.attach_dev_groups(replay, logic, 'hkjc_draw_one', allowed_dates=set())
    logic['horses']['2']['barrier'] = None
    with pytest.raises(ValueError):
        arm.attach_dev_groups(replay, logic, 'hkjc_draw_one', allowed_dates={'2021-01-01'})
    replay['field'] = 3
    with pytest.raises(ValueError):
        arm.attach_dev_groups(replay, logic, 'hkjc_days_ind', allowed_dates={'2021-01-01'})
