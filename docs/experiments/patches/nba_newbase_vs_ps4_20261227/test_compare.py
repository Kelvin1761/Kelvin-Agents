import csv
from datetime import date, timedelta
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('compare', Path(__file__).with_name('compare.py'))
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)


def row(day='2026-11-12', **changes):
    previous = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    r = dict(date=day, game='A_B', player='Player', stat='PTS', line='10', team='A', price='2',
             p_s='0.4', p_s4='0.4', p_ms4='0.5', p_new='0.6',
             decision_at=f'{previous}T21:00:00+11:00', inputs_asof=f'{previous}T20:00:00+11:00',
             tip_at=f'{day}T12:00:00+11:00', settled_at=f'{day}T15:00:00+11:00',
             outcome='hit', exclude_reason='')
    r['p_ms4'] = str(compare.mix.model.ms2_prob('PTS', 2, .4))
    r.update(changes)
    return r


def write(path, rows):
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader(); w.writerows(rows)


def test_normal_and_repeat(tmp_path):
    p = tmp_path / 'dev.csv'; write(p, [row(), row(player='Other', outcome='miss')])
    a = compare.compare(p); assert a == compare.compare(p)
    assert a['vs_s4']['n'] == a['vs_s']['n'] == 2


@pytest.mark.parametrize('change', [dict(p_s='nan'), dict(p_s='1'),
    dict(inputs_asof='2026-11-11T22:00:00+11:00'), dict(p_ms4='0.01'),
    dict(tip_at='2026-12-01T00:00:00+11:00')])
def test_invalid(tmp_path, change):
    p = tmp_path / 'dev.csv'; write(p, [row(**change)])
    with pytest.raises(ValueError): compare.compare(p)


@pytest.mark.parametrize('day', ['2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03', '2026-12-01'])
def test_forbidden_days(tmp_path, day):
    p = tmp_path / 'dev.csv'; write(p, [row(day)])
    with pytest.raises(ValueError): compare.compare(p)


def test_duplicate_and_void(tmp_path):
    p = tmp_path / 'dev.csv'; r = row(); write(p, [r, r])
    with pytest.raises(ValueError): compare.compare(p)
    write(p, [r, row(player='Out', outcome='void')]); assert compare.compare(p)['vs_s4']['n'] == 1


def test_missing_s_retains_s4_pair(tmp_path):
    p = tmp_path / 'dev.csv'; write(p, [row(), row(player='Other', p_s='')])
    result = compare.compare(p)
    assert result['vs_s4']['n'] == 2
    assert result['vs_s']['n'] == 1


@pytest.mark.parametrize('reason', ['dnp_no_new', 'no_verified_settlement', 'no_m3'])
def test_exclusion_time_is_unverified(tmp_path, reason):
    p = tmp_path / 'dev.csv'
    write(p, [row(), row(player='Excluded', exclude_reason=reason)])
    with pytest.raises(ValueError, match='剔除時點未核實'):
        compare.compare(p)
