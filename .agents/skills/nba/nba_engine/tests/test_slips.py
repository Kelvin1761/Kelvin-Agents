import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/skills/nba'))
from nba_engine.slips import joint, pricing, probability
from test_engine import leg


def test_ou_and_under():
    assert probability.milestone(19.5) == 20
    assert probability.side_probability(.73, 'over') == .73
    assert probability.side_probability(.73, 'under') == 1 - .73


def test_joint_one_miss():
    win, one, many = joint.outcomes([.8, .7, .6])
    assert win == pytest.approx(.336)
    assert one == pytest.approx(.452)
    assert many == pytest.approx(.212)


def test_reprice_preserves_model_probability():
    original = leg('A', p_ms2=.6, price=1.5)
    frozen = probability.freeze(original, source='Sportsbet', captured_at='snapshot')
    changed = pricing.reprice([original], lambda _: 1.9)[0]
    assert probability.freeze(changed, source='Sportsbet', captured_at='snapshot') == frozen
    assert changed.price == 1.9


def test_golden_leg_probabilities():
    path = ROOT / 'docs/experiments/patches/nba_slips/golden/banker_c_selection.json'
    data = json.loads(path.read_text())
    for day in data['days']:
        for case in day['cases']:
            ps = []
            for row in case['pool']:
                item = SimpleNamespace(player=row['player'], team='', opponent='', stat=row['stat'], line=row['line'],
                                       live_formula='c', p_ms4=None, p_ms3=None, p_ms2=None,
                                       p_ms=None, p_c=row['p_final'], p_final=row['p_final'],
                                       probability_model_id='golden-c')
                frozen = probability.freeze(item, source='golden', captured_at=day['day'])
                assert frozen.value == pytest.approx(row['p_final'], abs=1e-12, rel=0)
                ps.append(frozen.value)
            assert joint.all_hit(ps) == pytest.approx(math.prod(row['p_final'] for row in case['pool']), abs=1e-12, rel=0)


@pytest.mark.parametrize("mode,values,expected", [
    ('m3', dict(p_ms4=.91, p_ms3=.82, p_ms2=.73, p_ms=.64, p_c=.55), 'm3'),
    ('m3', dict(p_ms3=.82, p_ms2=.73, p_ms=.64, p_c=.55), 'm2'),
    ('m3', dict(p_ms2=.73, p_ms=.64, p_c=.55), 'v2'),
    ('m3', dict(p_ms=.64, p_c=.55), 'legacy'),
    ('m3', dict(p_c=.55), 'c'),
    ('v2', dict(p_ms4=.91, p_ms3=.82, p_ms2=.73, p_ms=.64, p_c=.55), 'v2'),
    ('m3', {}, None),
])
def test_frozen_model_tracks_final_fallback(monkeypatch, mode, values, expected):
    from nba_engine import model
    monkeypatch.setattr(model, 'minutes_mode', lambda: mode)
    item = leg('A')
    for name in ('p_ms4', 'p_ms3', 'p_ms2', 'p_ms', 'p_c'):
        setattr(item, name, values.get(name))
    frozen = probability.freeze(item, source='snapshot', captured_at='time')
    if expected is None:
        assert frozen.value is None and frozen.model_id is None
    else:
        assert item.live_formula == expected
        assert frozen.model_id == item.probability_model_id and frozen.model_id
    assert frozen.value == item.p_final
    assert (frozen.player, frozen.team, frozen.opponent, frozen.stat, frozen.line) == (
        item.player, item.team, item.opponent, item.stat, item.line)
    with pytest.raises(Exception):
        frozen.value = .1


def test_origin_main_golden_comparison(tmp_path):
    import importlib.util
    import subprocess
    from nba_engine import banker, featured, report
    from nba_daily_auto import nba_bonus_sgm

    def origin(name, path):
        source = subprocess.check_output(['git', 'show', f'origin/main:{path}'], cwd=ROOT)
        file = tmp_path / (name.rsplit('.', 1)[-1] + '.py')
        file.write_bytes(source)
        spec = importlib.util.spec_from_file_location(name, file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    base = '.agents/skills/nba/'
    old_banker = origin('nba_engine._origin_banker', base + 'nba_engine/banker.py')
    old_featured = origin('nba_engine._origin_featured', base + 'nba_engine/featured.py')
    old_report = origin('nba_engine._origin_report', base + 'nba_engine/report.py')
    old_bonus = origin('nba_daily_auto._origin_bonus', base + 'nba_daily_auto/nba_bonus_sgm.py')
    golden = ROOT / 'docs/experiments/patches/nba_slips/golden'
    for day in json.loads((golden / 'banker_c_selection.json').read_text())['days']:
        for case in day['cases']:
            pool = [SimpleNamespace(**row) for row in case['pool']]
            assert banker.c_selection_and_pool(pool, case['phase']) == old_banker.c_selection_and_pool(pool, case['phase'])
            assert report.joint(pool) == pytest.approx(old_report.joint(pool), abs=1e-12, rel=0)
    for case in json.loads((golden / 'featured_ou.json').read_text())['cases']:
        for game in case['games']:
            legs = [SimpleNamespace(**row) for row in game['legs']]
            assert featured.candidates(game['odds'], legs) == old_featured.candidates(game['odds'], legs)
    for case in json.loads((golden / 'bet_return_selection.json').read_text()):
        ps = [row['p'] for row in case['frozen'] if row['p'] is not None]
        if ps:
            assert nba_bonus_sgm.probabilities(ps, 2.0) == pytest.approx(old_bonus.probabilities(ps, 2.0), abs=1e-12, rel=0)
