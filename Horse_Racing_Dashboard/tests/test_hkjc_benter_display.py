import json
import sys
from datetime import date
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


def test_preview_identity_and_sealed_place(tmp_path, monkeypatch):
    import services.hkjc_benter_display as display
    monkeypatch.setattr(display, 'hk_today', lambda: date(2026, 12, 16))
    monkeypatch.setattr(display.time, 'time', lambda: 1000)
    day = '2026-12-16'
    horse = {'horse_number': 1, 'horse_name': '好馬'}
    other = {'horse_number': 2, 'horse_name': '錯名'}
    data = {'meetings': [{'date': day, 'venue': 'ShaTin', 'region': 'hkjc'}],
            'races': {f'{day}|ShaTin': {'races_by_analyst': {'a': [{'race_number': 1, 'start_time': 2000, 'horses': [horse, other]}]}}}}
    folder = tmp_path / f'{day}_ShaTin'
    folder.mkdir()
    runners = [{'no': '1', 'name': '好馬', 'f': .5, 'pi': .3, 'p': .4},
               {'no': '2', 'name': '另一匹', 'f': .5, 'pi': .7, 'p': .6}]
    preview = {'day': day, 'races': [{'meeting': folder.name, 'race': 1, 'arm': arm, 'runners': runners}
                                    for arm in ('hkjc_win_t10', 'hkjc_pla_t10')]}
    (folder / 'HKJC_Benter_Preview.json').write_text(json.dumps(preview, ensure_ascii=False))
    attach_hkjc_benter(data, tmp_path)
    assert horse['benter_win_preview']['market'] == .3
    assert horse['benter_place_preview']['combined'] == .4
    assert 'benter_win_preview' not in other
    key = {'date': day, 'venue': 'ShaTin', 'race': 1}
    rows = [{**key, 'kind': 'seal', 'alpha': 0., 'beta': 1., 'calibration': 'warmup', 'quote_ts': 'time', 'runners': runners},
            {**key, 'kind': 'result', 'winner_no': '1', 'winner_name': '好馬'},
            {**key, 'kind': 'place_seal', 'arm': 'hkjc_pla_t10', 'k': 2, 'runners': runners},
            {**key, 'kind': 'place_result', 'arm': 'hkjc_pla_t10', 'placed': [{'no': '1', 'name': '好馬'}, {'no': '2', 'name': '另一匹'}]}]
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    attach_hkjc_benter(data, tmp_path)
    assert 'benter_win_preview' not in horse
    assert horse['hkjc_benter_place_stage2']['market'] == .3
    assert 'hkjc_benter_place_stage2' not in other
    # 平頭冠軍：獨贏正式剔出，入位照樣顯示（I171）
    dead_heat = [rows[0], {**key, 'kind': 'void', 'reason': '平頭冠軍'}, *rows[2:]]
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in dead_heat))
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_stage2' not in horse
    assert horse['hkjc_benter_place_stage2']['market'] == .3
    # 正常次序：先報錯、後確認平頭 → 照顯示；剔出之後官方再改賽果 → 未結算，全日唔顯示
    error = {**key, 'kind': 'settle_error', 'reason': 'official_result_changed_after_dead_heat'}
    for events, shown in (([rows[0], error, *dead_heat[1:]], True), ([*dead_heat, error], False),
                          ([rows[0], error, *rows[1:]], True), ([*rows, error], False)):
        (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in events))
        attach_hkjc_benter(data, tmp_path)
        assert ('hkjc_benter_place_stage2' in horse) is shown
    # 入位自己被剔出就唔顯示
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in [*dead_heat, {**key, 'kind': 'place_void'}]))
    attach_hkjc_benter(data, tmp_path)
    assert 'hkjc_benter_place_stage2' not in horse


def test_preview_only_today_before_start_and_preserves_au(tmp_path, monkeypatch):
    import services.hkjc_benter_display as display
    monkeypatch.setattr(display, 'hk_today', lambda: date(2026, 12, 16))
    monkeypatch.setattr(display.time, 'time', lambda: 1000)
    day = '2026-12-16'
    au = {'benter_win_preview': {'market': .2}, 'benter_place_preview': {'market': .4}}
    horse = {'horse_number': 1, 'horse_name': '好馬'}
    race = {'race_number': 1, 'start_time': 1001, 'horses': [horse]}
    data = {'meetings': [{'date': day, 'venue': 'ShaTin', 'region': 'hkjc'},
                         {'date': day, 'venue': 'Sydney', 'region': 'au'}],
            'races': {f'{day}|ShaTin': {'races_by_analyst': {'a': [race]}},
                      f'{day}|Sydney': {'races_by_analyst': {'a': [{'horses': [au]}]}}}}
    folder = tmp_path / f'{day}_ShaTin'
    folder.mkdir()
    (folder / 'HKJC_Benter_Preview.json').write_text(json.dumps({'day': day, 'races': [
        {'meeting': folder.name, 'race': 1, 'arm': 'hkjc_win_t10',
         'runners': [{'no': 1, 'name': '好馬', 'f': .5, 'pi': .3, 'p': .4}]}]}))
    attach_hkjc_benter(data, tmp_path)
    assert horse['benter_win_preview']['market'] == .3
    assert au == {'benter_win_preview': {'market': .2}, 'benter_place_preview': {'market': .4}}
    for start in (1000, 999, None, float('nan')):
        race['start_time'] = start
        attach_hkjc_benter(data, tmp_path)
        assert 'benter_win_preview' not in horse
    race['start_time'] = 1001
    monkeypatch.setattr(display, 'hk_today', lambda: date(2026, 12, 17))
    attach_hkjc_benter(data, tmp_path)
    assert 'benter_win_preview' not in horse
    assert au == {'benter_win_preview': {'market': .2}, 'benter_place_preview': {'market': .4}}
