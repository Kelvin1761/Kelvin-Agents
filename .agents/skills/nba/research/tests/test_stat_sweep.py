import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

PATH = Path(__file__).resolve().parents[1] / 'stat_sweep.py'
spec = importlib.util.spec_from_file_location('stat_sweep', PATH)
sweep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sweep)


def boxrow(d, event, team='BOS', opponent='DET', player='Player A', pts=10):
    return dict(game_date=d, event_id=event, season='2025-26', team=team,
                opponent=opponent, home_away='home', player_name=player,
                player_id=player, position='G', starter=True, team_score=100,
                opp_score=95, pts=pts, reb=5, ast=4, fg3m=2, stl=1, blk=1,
                tov=2, fouls=2, minutes=30, fga=12, fta=3, fg3a=5,
                plus_minus=4, fgm=6, ftm=2)


def make_leg(d, player='Player A', line=10.5, p=.5, y=1, actual=12):
    return dict(target_date=d, game_tag='BOS_DET', player=player, team='BOS',
                market='pts', line=line, side='over', p_final=p, y=y, actual=actual, tip_off=d + 'T23:00:00Z')


def test_asof_excludes_same_day_future_and_other_team_history_is_used():
    box = pd.DataFrame([boxrow('2026-10-16', '1', pts=5),
                        boxrow('2026-10-17', '2', pts=10),
                        boxrow('2026-10-18', '3', pts=20),
                        boxrow('2026-10-19', '4', pts=50)])
    leg = make_leg('2026-10-18', actual=20)
    a, audits, _ = sweep.build_dataset([leg], box)
    box.loc[3:, 'pts'] = 9000
    box.loc[2, 'fga'] = 9000
    b, _, _ = sweep.build_dataset([leg], box)
    assert a.iloc[0].pts_l3 == b.iloc[0].pts_l3 == 7.5
    pd.testing.assert_frame_equal(a, b)
    assert all(v is None or v < '2026-10-18' for k, v in audits[0].items() if k != 'game_date')
    assert a.iloc[0].rest_days == 0


def test_pack_excludes_later_files_and_mismatched_rows(tmp_path):
    dev = tmp_path / '2026-10-28.jsonl'
    hold = tmp_path / '2026-10-29.jsonl'
    base = make_leg('2026-10-28')
    model = {**base, 'row_type': 'model_obs', 'snapshot_role': 'production',
             'snapshot_id': 'one', 'snapshot_created_at': '2026-10-28T00:00:00Z',
             'odds_captured_at': '2026-10-27T23:00:00Z', 'recorded_at': '2026-10-28T01:00:00Z',
             'post_tip': False, 'late_write': False, 'tip_unknown': False}
    result = {**base, 'row_type': 'settlement', 'outcome': 'hit'}
    dev.write_text('\n'.join(json.dumps(x) for x in [model, result, {**model, 'target_date': '2026-10-29'}]))
    hold.write_text('THIS MUST NOT BE PARSED')
    (tmp_path / '2026-12-08.jsonl').write_text('MUST NOT PARSE')
    out = tmp_path / 'out.jsonl'
    stats = sweep.pack_ledger(tmp_path, out)
    assert stats['later_file_not_opened'] == 1
    assert stats['excluded_file_not_opened'] == 1
    assert stats['invalid_or_mismatched_row'] == 1
    assert [json.loads(x)['target_date'] for x in out.read_text().splitlines()] == ['2026-10-28']


def test_fdr_bh():
    q = sweep.bh([.01, .04, .03, .002, np.nan])
    assert np.allclose(q[:4], [.02, .04, .04, .008])
    assert np.isnan(q[4])


def test_end_to_end_small_fixture(tmp_path):
    rows, legs = [], []
    for d in range(16, 24):
        for player in range(6):
            name = f'P {player}'
            value = (d * (player + 1) + player) % 20 + 2
            rows.append(boxrow(f'2026-10-{d:02}', f'{d}', player=name, pts=value))
            if d >= 18:
                legs.append(make_leg(f'2026-10-{d:02}', name, 10.5, .5, int(value > 10.5), value))
    inp, out = tmp_path / 'input', tmp_path / 'out'
    inp.mkdir()
    pd.DataFrame(rows).to_csv(inp / 'dev_box.csv', index=False)
    (inp / 'dev_legs.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in legs))
    manifest = {'dev_end': sweep.DEV_END, 'excluded_days': sorted(sweep.EXCLUDED_DAYS), 'files': {name: {'sha256': sweep.sha(inp / name)} for name in ['dev_legs.jsonl', 'dev_box.csv']}}
    (inp / 'pack_manifest.json').write_text(json.dumps(manifest))
    sweep.analyze(SimpleNamespace(input_dir=inp, output_dir=out, bootstrap=20, seed=42))
    assert (out / 'ranking.csv').is_file()
    assert pd.read_csv(out / 'ranking.csv').query("stat == 'pts_l3'").iloc[0]['n'] == 36
    assert all(x['violations'] == 0 for x in json.loads((out / 'asof_audit.json').read_text()))
    summary = json.loads((out / 'summary.json').read_text())
    assert summary['counts']['matched'] == 36
    assert summary['tested'] > 0
    # A modified pack is rejected before analysis.
    (inp / 'dev_legs.jsonl').write_text('{}\n')
    with pytest.raises(ValueError, match='SHA mismatch'):
        sweep.analyze(SimpleNamespace(input_dir=inp, output_dir=out, bootstrap=20, seed=42))


def test_calibration_baseline_is_separate_from_feature():
    rng = np.random.default_rng(12)
    records = []
    for d in range(20):
        for i in range(50):
            records.append({'game_date': f'd{d:02}', 'event_id': f'{d}-{i // 10}',
                            'p_final': .2, 'y': int(rng.random() < .6),
                            'actual': 5, 'line': 4, 'feature': float(i % 2)})
    result = sweep.evaluate(pd.DataFrame(records), 'feature', 100, 10)
    assert result['calibration_baseline_improvement'] > .2
    assert abs(result['logloss_improvement']) < .02
    assert result['oos_games'] > 0


def test_public_features_are_asof_and_walkforward():
    import sys
    sys.path.insert(0, str(PATH.parent))
    import stat_sweep_public as public
    rows = []
    for season, year in [('2023-24', 2023), ('2024-25', 2024), ('2025-26', 2025)]:
        for d in range(1, 13):
            for player in range(12):
                row = boxrow(f'{year}-10-{d:02}', f'{year}-{d}-{player // 4}', player=f'P {player}', pts=d + player)
                row['season'] = season
                rows.append(row)
    source = pd.DataFrame(rows)
    prepared, features = public.prepare(source)
    target = prepared.query("player_name == 'P 0' and game_date == '2025-10-10'").iloc[0]
    source.loc[source.game_date >= '2025-10-10', 'pts'] = 9000
    changed, _ = public.prepare(source)
    later = changed.query("player_name == 'P 0' and game_date == '2025-10-10'").iloc[0]
    assert target.pts_l5 == later.pts_l5
    assert target.opponent_position_pts_per100_allowed_l10 == later.opponent_position_pts_per100_allowed_l10
    ranking = public.score(prepared, ['pts_vs_opponent_shrunk'], bootstrap=20)
    assert set(ranking.oos_seasons) == {'2024-25,2025-26'}
    assert set(ranking.oos_days) == {18}


def test_incremental_gain_requires_information_beyond_baseline(monkeypatch):
    import sys
    sys.path.insert(0, str(PATH.parent))
    import stat_sweep_public as public
    monkeypatch.setattr(public, 'TARGETS', ['pts'])
    rng = np.random.default_rng(44)
    rows = []
    for season, year in [('2023-24', 2023), ('2024-25', 2024)]:
        for d in range(1, 21):
            for player in range(25):
                z = rng.normal()
                y = rng.poisson(np.exp(2 + .35 * z))
                rows.append({'season': season, 'game_date': f'{year}-10-{d:02}',
                             'event_id': f'{year}-{d}-{player // 5}', 'pts': y,
                             'pts_season': 8., 'pts_l5': 8.,
                             'minutes_season': 30., 'minutes_l5': 30.,
                             'prior_starter': 1., 'home_game': player % 2,
                             'rest_days': 1., 'back_to_back': 0.,
                             **{f'pts_expected_{w}': 8. for w in ('season', 'l5', 'l10', 'ewma5')},
                             'useful': z})
    frame = pd.DataFrame(rows)
    result = public.score(frame, ['pts_l5', 'useful'], bootstrap=300, s_predictions={'pts': pd.Series(1., index=frame.index)})
    assert result.stat.tolist() == ['useful']
    assert result.iloc[0].incremental_over_strong > 0
    assert result.iloc[0].signal
    assert result.attrs['baselines'][0]['oos_n'] == 500
    assert result.attrs['baselines'][0]['strong_at_least_s'] is True
    no_s = public.score(frame, ['useful'], bootstrap=30)
    assert not no_s.iloc[0].signal
    assert no_s.attrs['baselines'][0]['s_comparison'].startswith('unavailable')


def test_s_reconstruction_and_matchup_use_only_prior_days():
    import sys
    sys.path[:0] = [str(PATH.parent), str(PATH.parents[2])]
    import stat_sweep_public as public
    rows = []
    for season, year in [('2023-24', 2023), ('2024-25', 2024)]:
        for d in range(1, 13):
            for player in range(6):
                row = boxrow(f'{year}-10-{d:02}', f'{year}-{d}', player=f'P {player}', pts=d + player)
                row['season'] = season
                rows.append(row)
    source = pd.DataFrame(rows)
    prepared, _ = public.prepare(source)
    s = public.reconstruct_s(prepared)
    index = prepared.index[(prepared.player_name == 'P 0') & (prepared.game_date == '2024-10-10')][0]
    assert np.isfinite(s['pts'].loc[index])
    assert np.isfinite(s['pra'].loc[index])
    matchup = prepared.loc[index, 'pts_vs_opponent_shrunk']
    assert prepared.loc[index, 'opponent_position_pts_per100_allowed_l10'] > 0
    source.loc[source.game_date >= '2024-10-10', ['pts', 'fga']] = 9000
    changed, _ = public.prepare(source)
    changed_s = public.reconstruct_s(changed)
    idx2 = changed.index[(changed.player_name == 'P 0') & (changed.game_date == '2024-10-10')][0]
    assert changed.loc[idx2, 'pts_vs_opponent_shrunk'] == matchup
    assert changed_s['pts'].loc[idx2] == s['pts'].loc[index]
