import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).parent


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rolling_excludes_same_day_and_old_days():
    a = module('analyze')
    rows = []
    # The middle four days use another rail; A's 1/4-day windows must expire.
    for i, rail in enumerate(['A', 'B', 'B', 'B', 'B', 'A']):
        for race in (1, 2):
            row = dict(date=f'2022-09-{i+1:02}', venue='ST', surface='turf', rail=rail, band='I',
                       win=1, place=1, p_win=.1, p_place=.25, race=race)
            for n in ('1', '4', 'season'):
                for target in ('win', 'place'):
                    row[f'rolling_{n}_{target}'] = 0.
            rows.append(row)
    out = a.rolling_asof(pd.DataFrame(rows))
    assert (out.iloc[:2].rolling_season_place == 0).all()
    assert (out.iloc[-2:].rolling_1_place == 0).all()
    assert (out.iloc[-2:].rolling_4_place == 0).all()
    assert out.iloc[-1].rolling_season_place == pytest.approx(1.5 / 42)
    assert out.iloc[-2].rolling_season_place == out.iloc[-1].rolling_season_place


def test_bh_and_cluster_correlation():
    a = module('analyze')
    assert a.bh([.04, .001, .03]) == pytest.approx([.04, .003, .04])
    a.BOOT = 50
    result = a.correlation_by_day(np.array([1., 2., 3., 4.]), np.array([1., 2., 3., 4.]),
                                  np.array(['a', 'a', 'b', 'b']), np.random.default_rng(7))
    assert result['estimate'] == pytest.approx(1)
    assert result['p_two_sided_bootstrap'] > 0


def test_draw_vs_tier_shrinks_and_ignores_unknown_draws():
    a = module('analyze')
    rows = [dict(venue='沙田', surface='turf', rail='A', prior_tier='1-4', draw=draw,
                 place=y, p_place=.25) for draw, y in [(1, 1), (1, 1), (2, 0)]]
    train = pd.DataFrame(rows)
    test = pd.DataFrame([dict(venue='沙田', surface='turf', rail='A', prior_tier='1-4', draw=d)
                         for d in (1, 2, 0, 14)])
    got = a.draw_within_tier_effects(train, test, 'place')
    assert got[0] == pytest.approx(1.5 / 202 - 1.25 / 203)
    assert got[1] == pytest.approx(-.25 / 201 - 1.25 / 203)
    assert got[2:].tolist() == [0., 0.]


def test_pack_filters_after_cutoff_without_decoding(tmp_path, capsys):
    p = module('pack')
    result = tmp_path / 'result'
    result.mkdir()
    race = {'race_no': 1, 'course': '草地 - "A" 賽道', 'results': [
        {'horse_no': '1', 'horse_name': '測試(A001)', 'draw': '3', 'pos': '1', 'running_positions': '1 1'}]}
    (result / '2020-09-06.json').write_text(json.dumps({'1': race}, ensure_ascii=False))
    (result / '2024-08-01.json').write_text('not valid JSON')
    base = {'date': '2020-09-06', 'race': 1, 'venue': '沙田', 'awt': False, 'distance': 1200,
            'field': 1, 'picks': [1], 'horses': [{'n': 1, 'pos': 1, 'raw': 60}]}
    replay = tmp_path / 'replay.jsonl'
    replay.write_text(json.dumps(base) + '\n{"date": "2024-08-01", invalid}\n')
    out = tmp_path / 'out'
    p.build(replay, result, out)
    df = pd.read_csv(out / 'dev.csv')
    assert len(df) == 1
    assert df.iloc[0].rail == 'A' and df.iloc[0].style == 'U'
    assert 'known_turf_rail' in capsys.readouterr().out
