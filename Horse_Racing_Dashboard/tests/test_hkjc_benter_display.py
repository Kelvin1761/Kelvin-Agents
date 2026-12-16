import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from services.hkjc_benter_display import attach_hkjc_benter


def test_entire_day_must_be_settled(tmp_path):
    horses = [{'horse_number': 1, 'horse_name': '好馬'} for _ in range(2)]
    day = '2026-12-01'
    data = {'meetings': [{'date': day, 'venue': 'ShaTin', 'region': 'hkjc'}],
            'races': {f'{day}|ShaTin': {'races_by_analyst': {'Kelvin': [
                {'race_number': i, 'horses': [horses[i - 1]]} for i in (1, 2)]}}}}
    def event(race, kind):
        row = {'date': day, 'venue': 'ShaTin', 'race': race, 'kind': kind}
        if kind == 'seal':
            row.update(alpha=0., beta=1., calibration='warmup', quote_ts='2026-12-01T12:00:00+08:00',
                       runners=[{'no': '1', 'name': '好馬', 'f': .5, 'pi': .3, 'p': .4}])
        elif kind == 'result':
            row.update(winner_no='1', winner_name='好馬')
        return row
    path = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    def write(rows):
        path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows))

    rows = [event(1, 'seal'), event(1, 'result'), event(2, 'seal')]
    write(rows)
    attach_hkjc_benter(data, tmp_path)
    assert all('hkjc_benter_stage2' not in horse for horse in horses)
    write(rows + [event(2, 'result')])
    attach_hkjc_benter(data, tmp_path)
    assert all('hkjc_benter_stage2' in horse for horse in horses)
    write(rows + [event(2, 'void')])
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_stage2' in horses[0]
    assert 'hkjc_benter_stage2' not in horses[1]
    write(rows[:2])  # Dashboard race 2 has no event at all.
    attach_hkjc_benter(data, tmp_path)
    assert all('hkjc_benter_stage2' not in horse for horse in horses)


def test_settled_only_and_identity_and_stale_values(tmp_path):
    horse = {'horse_number': 1, 'horse_name': '好馬', 'rank': 1}
    other = {'horse_number': 2, 'horse_name': '另一匹'}
    data = {'meetings': [{'date': '2026-12-01', 'venue': 'ShaTin', 'region': 'hkjc'}],
            'races': {'2026-12-01|ShaTin': {'races_by_analyst': {'Kelvin': [{'race_number': 1, 'horses': [horse, other]}]}}}}
    key = {'date': '2026-12-01', 'venue': 'ShaTin', 'race': 1}
    seal = {**key, 'kind': 'seal', 'alpha': 0., 'beta': 1., 'calibration': 'warmup',
            'quote_ts': '2026-12-01T12:00:00+08:00',
            'runners': [{'no': '1', 'name': '好馬', 'f': .5, 'pi': .3, 'p': .4}, {'no': '2', 'name': '錯名', 'f': .5, 'pi': .7, 'p': .6}]}
    result = {**key, 'kind': 'result', 'winner_no': '1', 'winner_name': '好馬'}
    path = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    def write(rows):
        path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows))
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_stage2' not in horse
    write([seal])
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_stage2' not in horse
    write([seal, result])
    attach_hkjc_benter(data, tmp_path)
    assert {k: horse['hkjc_benter_stage2'][k] for k in ('model', 'market', 'combined')} == {'model': .5, 'market': .3, 'combined': .4}
    assert horse['hkjc_benter_stage2']['calibration'] == 'warmup'
    assert 'hkjc_benter_stage2' not in other
    assert horse['rank'] == 1
    invalid = {**seal, 'runners': [{**seal['runners'][0], 'pi': None}, seal['runners'][1]]}
    write([invalid, result])
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_stage2' not in horse
    for kind in ('void', 'settle_error'):
        write([seal, result, {**key, 'kind': kind}])
        attach_hkjc_benter(data, tmp_path)
        assert 'hkjc_benter_stage2' not in horse
    write([seal, result, seal])
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_stage2' not in horse
    path.write_text('{broken')
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_stage2' not in horse
