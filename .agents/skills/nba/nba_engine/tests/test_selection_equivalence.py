import importlib.util
import json
import random
from pathlib import Path
from types import SimpleNamespace

from nba_engine import banker, featured
from nba_daily_auto import nba_bonus_sgm
from nba_engine.legs import MARKET
from nba_engine.slips.selection import return_day

ROOT = Path(__file__).resolve().parents[5]
GOLDEN = ROOT / 'docs/experiments/patches/nba_slips/golden'
spec = importlib.util.spec_from_file_location('legacy_selection', GOLDEN.parent / 'legacy_selection.py')
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)


def test_golden_old_vs_new():
    for day in json.loads((GOLDEN / 'banker_c_selection.json').read_text())['days']:
        for case in day['cases']:
            legs = [SimpleNamespace(**x) for x in case['pool']]
            assert banker.c_selection_and_pool(legs, case['phase'], policy_name='banker_c_lb' if case['book'] == 'LB' else 'banker_c_sb') == legacy.c_selection_and_pool(legs, case['phase'])
    for case in json.loads((GOLDEN / 'bet_return_selection.json').read_text()):
        legs = [SimpleNamespace(**x) for x in case['legs']]
        frozen = {(x['player'], x['market'], x['line']): x['p'] for x in case['frozen']}
        n = 3 if case['platform'] == 'Sportsbet' else 4
        assert nba_bonus_sgm.choose(legs, n, case['phase'], frozen) == legacy.choose(legs, n, case['phase'], frozen)
    for case in json.loads((GOLDEN / 'featured_ou.json').read_text())['cases']:
        picks = []
        for game in case['games']:
            legs = [SimpleNamespace(**x) for x in game['legs']]
            actual = featured.game_pick(game['odds'], legs)
            assert actual == legacy.game_pick(game['odds'], legs)
            if actual:
                picks.append({**actual, 'game_tag': game['game_tag']})
        assert featured.daily_top(picks) == legacy.daily_top(picks)


def test_seeded_pools_and_daily_rank():
    rng = random.Random(20261216)
    cases = json.loads((GOLDEN / 'banker_c_selection.json').read_text())['days']
    source = [row for day in cases for case in day['cases'] for row in case['pool']]
    for _ in range(100):
        legs = [SimpleNamespace(**rng.choice(source)) for _ in range(rng.randrange(0, 32))]
        phase = rng.choice([None, 'PLAYOFFS', 'PLAY_IN'])
        for policy_name in ("banker_c_sb", "banker_c_lb"):
            assert banker.c_selection_and_pool(legs, phase, policy_name=policy_name) == legacy.c_selection_and_pool(legs, phase)
        for n in (3, 4):
            frozen = {(l.player, MARKET[l.stat], l.line): l.p_final for l in legs}
            assert nba_bonus_sgm.choose(legs, n, phase, frozen) == legacy.choose(legs, n, phase, frozen)
    for _ in range(50):
        candidates = {n: [{'ev_bonus': rng.choice([0, .1, .2]), 'game_tag': str(i)}
                          for i in range(rng.randrange(8))] for n in (3, 4)}
        assert return_day(candidates) == [max(candidates[n], key=lambda r: r['ev_bonus']) for n in (4, 3) if candidates[n]]


def test_policy_sources_and_no_numeric_literals():
    import ast
    from nba_engine.slips.policies import policy
    source = Path(__file__).resolve().parents[1] / 'slips/policies.py'
    tree = ast.parse(source.read_text())
    assert all(node.value in (0, 1, None) for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, complex)))
    for name in ('banker_c_sb', 'banker_c_lb'):
        assert policy(name)['legs'] == (banker.MIN_LEGS, banker.MAX_LEGS)
        assert policy(name)['top'] == banker.C_TOP
    assert policy('featured_ou')['min_edge'] == featured.MIN_EDGE
    assert policy('featured_ou')['price_max'] == featured.MAX_PRICE
    assert policy('featured_ou')['daily_cap'] == featured.DAILY_LIMIT
    assert policy('return_sb3')['refund'] == policy('return_lb4')['refund'] == nba_bonus_sgm.REFUND


def test_daily_cards_against_frozen(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    testfile = Path(__file__).resolve().parents[2] / 'nba_daily_auto/tests/test_nba_bonus_sgm.py'
    fixture_spec = importlib.util.spec_from_file_location('bonus_fixture', testfile)
    fixture = importlib.util.module_from_spec(fixture_spec)
    fixture_spec.loader.exec_module(fixture)
    snap, lb = fixture.fixture_snapshot(tmp_path, monkeypatch)
    for attr in ('build_legs', 'reprice'):
        monkeypatch.setattr(legacy, attr, getattr(nba_bonus_sgm, attr))
    monkeypatch.setattr(legacy, 'pool', lambda legs, rule, phase: legs)
    captured = '2026-12-01T00:00:00+00:00'
    for module in (legacy, nba_bonus_sgm):
        monkeypatch.setattr(module, 'validate_quote', lambda price, start, clock: (captured, price < 2))
    import shutil
    for tag in ('C_D', 'E_F'):
        for template in ('Sportsbet_Odds_{}.json', 'nba_game_data_{}.json',
                         'Game_{}_Full_Analysis.md', 'Game_{}_Full_Analysis.md.market_legs.json'):
            shutil.copy(snap / template.format('A_B'), snap / template.format(tag))
        shutil.copy(lb / 'Ladbrokes_Odds_A_B.json', lb / f'Ladbrokes_Odds_{tag}.json')
        odds_file = snap / f'Sportsbet_Odds_{tag}.json'
        odds = json.loads(odds_file.read_text())
        odds['test_tag'] = tag
        odds_file.write_text(json.dumps(odds))
        lb_file = lb / f'Ladbrokes_Odds_{tag}.json'
        event = json.loads(lb_file.read_text())
        event['ladbrokes_event_id'] = tag
        lb_file.write_text(json.dumps(event))
    start = {tag: datetime(2099, 1, 1, tzinfo=timezone.utc) for tag in ('A_B', 'C_D', 'E_F')}
    for day, prices in [
        ('2026-12-01', {'A_B': (2.2, 3.0), 'C_D': (None, 3.5), 'E_F': (2.6, 1.8)}),
        ('2026-12-02', {'A_B': (1.9, 1.8), 'C_D': (1.8, 1.9), 'E_F': (1.7, 1.6)}),
        ('2026-12-03', {'A_B': (None, None), 'C_D': (None, None), 'E_F': (None, None)}),
    ]:
        def sb(odds, *args):
            price = prices[odds.get('test_tag', 'A_B')][0]
            return SimpleNamespace(quote={'status': 'ok', 'decimal_odds': price} if price else {'status': 'failed'})
        def lb_quote(event, *args):
            price = prices[event if event != 'e' else 'A_B'][1]
            if price is None:
                raise ValueError('quote failed')
            return [price]
        kwargs = dict(event_starts=start, sb_quote=sb, lb_quote=lb_quote)
        expected = legacy.select_day(day, snap, lb, **kwargs)
        actual = nba_bonus_sgm.select_day(day, snap, lb, **kwargs)
        assert actual == expected
        assert nba_bonus_sgm.card(day, **actual) == nba_bonus_sgm.card(day, **expected)
        assert len(actual['game_reasons']['3']) + sum(p['leg_count'] == 3 for p in actual['picks']) >= 1
        if day != '2026-12-01':
            assert actual['picks'] == []
        else:
            assert {p['game_tag'] for p in actual['picks']} == {'C_D', 'E_F'}
