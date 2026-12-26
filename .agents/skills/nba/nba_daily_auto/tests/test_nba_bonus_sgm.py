import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

NBA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA))
from nba_daily_auto import nba_bonus_sgm as bonus


def leg(i, probability=.8):
    return SimpleNamespace(player=f'Player {i}', team='A' if i < 2 else 'B', stat='REB', line=5,
                           price=1.4, p_final=probability)


def test_probabilities_exact_one_and_ev():
    r = bonus.probabilities([.8, .8, .8], 2.5)
    assert r['p_win'] == pytest.approx(.512)
    assert r['p_one_miss'] == pytest.approx(.384)
    assert r['ev_bonus'] == pytest.approx(.512 * 2.5 - 1 + .384 * .7)
    assert r['ev_cash'] == pytest.approx(.512 * 2.5 - 1 + .384)


def test_choose_applies_pool_and_compatibility(monkeypatch):
    monkeypatch.setattr(bonus, 'pool', lambda legs, rule, phase: legs)
    legs = [leg(i, .9 - i * .1) for i in range(4)]
    legs[1].player = legs[0].player
    assert [x.player for x in bonus.choose(legs, 3)] == ['Player 0', 'Player 2', 'Player 3']
    assert not bonus.choose(legs, 4)


def fixture_snapshot(tmp_path, monkeypatch, count=4):
    snap = tmp_path / 'snap'; snap.mkdir()
    lbdir = tmp_path / 'lb'; lbdir.mkdir()
    (snap / 'manifest.json').write_text('{"snapshot_role":"production"}')
    (snap / 'Sportsbet_Odds_A_B.json').write_text(json.dumps({'event_start_time': '2099-01-01T00:00:00Z', 'away_team': 'Boston Celtics', 'home_team': 'Miami Heat'}))
    (snap / 'nba_game_data_A_B.json').write_text('{}')
    report = snap / 'Game_A_B_Full_Analysis.md'; report.write_text('report')
    legs = [leg(i) for i in range(count)]
    side = {'report_sha256': hashlib.sha256(report.read_bytes()).hexdigest(),
            'legs': [{'player': l.player, 'market': 'reb', 'line': l.line, 'p_final': l.p_final} for l in legs]}
    Path(str(report) + '.market_legs.json').write_text(json.dumps(side))
    milestones = {l.player: {'5': {'price': 1.5, 'market_id': str(i), 'entrant_id': str(i)}} for i, l in enumerate(legs)}
    (lbdir / 'Ladbrokes_Odds_A_B.json').write_text(json.dumps({'ladbrokes_event_id': 'e', 'away_team': 'BOS', 'home_team': 'MIA', 'advertised_start': '2099-01-01T00:00:00Z', 'milestones': {'rebounds': milestones}}))
    monkeypatch.setattr(bonus, 'build_legs', lambda o, p: (legs, None))
    monkeypatch.setattr(bonus, 'pool', lambda legs, rule, phase: legs)
    monkeypatch.setattr(bonus, 'reprice', lambda legs, prices: [l for l in legs if prices(l)])
    return snap, lbdir


def test_platforms_and_prices(tmp_path, monkeypatch):
    snap, lb = fixture_snapshot(tmp_path, monkeypatch)
    sb = lambda odds, legs: SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 2.2, 'captured_at': 'now'})
    result = bonus.select_day('2026-12-07', snap, lb, event_starts={'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)}, sb_quote=sb, lb_quote=lambda e, c: [3.])
    assert [(p['leg_count'], p['platform']) for p in result['picks']] == [(4, 'Ladbrokes'), (3, 'Sportsbet')]
    lb_pick, sb_pick = result['picks']
    assert lb_pick['legs'][0]['leg_price'] == 1.5
    assert lb_pick['legs'][0]['price_book'] == 'Ladbrokes'
    assert lb_pick['legs'][0]['leg_edge'] == pytest.approx(.8 - 1 / 1.5)
    assert sb_pick['legs'][0]['leg_price'] == 1.4
    assert sb_pick['legs'][0]['price_book'] == 'Sportsbet'
    assert lb_pick['model_probability'] == pytest.approx(.8 ** 4)
    assert lb_pick['bet_edge'] == pytest.approx(.8 ** 4 - 1 / 3.)
    text = bonus.card('2026-12-07', result['picks'])
    assert '籃板 大 5+' in text and 'reb' not in text
    assert '模型估全中' in text and '失一腳（有退注）' in text
    assert '單計全中，模型比賠率估高' in text and '長遠每 $10 預期：用退注碼計' in text
    saved = bonus.freeze('2026-12-07', result, tmp_path / 'records')
    assert saved['picks'][0]['bet_edge'] == lb_pick['bet_edge']
    bad_sb = lambda odds, legs: SimpleNamespace(quote={'status': 'failed'})
    result = bonus.select_day('2026-12-07', snap, lb, event_starts={'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)}, sb_quote=bad_sb, lb_quote=lambda e, c: [3.])
    assert [p['platform'] for p in result['picks']] == ['Ladbrokes']
    assert 'quote_failed' in result['reasons']['3']
    result = bonus.select_day('2026-12-07', snap, lb, event_starts={'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)}, sb_quote=sb, lb_quote=lambda e, c: [1.9])
    assert [(p['leg_count'], p['platform']) for p in result['picks']] == [(3, 'Sportsbet')]
    assert 'quote_failed' in result['reasons']['4']


def test_unmatched_leg_never_uses_sportsbet_price():
    l = leg(0)
    row = bonus._payload([l], {(l.player, 'reb', l.line): .8}, 'Ladbrokes', lambda _: None)[0]
    assert row['price'] is None and row['leg_price'] is None and row['leg_edge'] is None
    assert row['price_book'] == 'Ladbrokes'


def test_alias_payload_carries_identity_and_return_slip_settles():
    """覆核情境：Ron Holland II 入 return 單，要帶身份，否則條腿永遠 pending。"""
    from nba_engine.slips.settlement import settle
    l = SimpleNamespace(player='Ron Holland II', team='DET', stat='PTS', line=10, price=1.5,
                        p_final=.8, roster_name='Ronald Holland II', player_id='4683771')
    row = bonus._payload([l], {(l.player, 'pts', l.line): .8}, 'Sportsbet', lambda x: x.price)[0]
    assert (row['roster_name'], row['player_id']) == ('Ronald Holland II', '4683771')
    raw = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-06', 'games': [{
        'away': {'team': 'DET'}, 'home': {'team': 'NYK'}, 'status': 'Final',
        'players': [{'name': 'Ronald Holland II', 'team': 'DET', 'minutes': '22', 'pts': 12}]}]}).encode()
    evidence = {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(),
                'observed_at': '2026-12-07T12:00:00Z'}
    decision = {'day': '2026-12-07', 'slip_id': 'r', 'kind': 'return',
                'source': {'game_tag': 'DET_NYK', 'odds': 3.0, 'legs': [row]}}
    assert settle(decision, evidence, datetime(2026, 12, 8, tzinfo=timezone.utc))['source']['state'] == 'won'


def test_three_when_four_impossible_and_missing_prices(tmp_path, monkeypatch):
    snap, lb = fixture_snapshot(tmp_path, monkeypatch, 3)
    result = bonus.select_day('2026-12-07', snap, lb, event_starts={'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)}, sb_quote=lambda o, l: SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 2.5, 'captured_at': 'now'}), lb_quote=lambda e, c: [None])
    assert len(result['picks']) == 1 and result['picks'][0]['leg_count'] == 3
    assert 'no_eligible_game' in result['reasons']['4']


@pytest.mark.parametrize('outcomes,state', [(['hit'] * 3, 'won'), (['hit', 'miss', 'hit'], 'one_miss'), (['miss', 'miss', 'hit'], 'lost'), (['miss', 'void', 'hit'], 'void_refund'), (['miss', 'unresolved', 'hit'], 'pending')])
def test_settlement(outcomes, state):
    pick = {'target_date': '2026-12-07', 'game_tag': 'A_B', 'legs': [{'player': str(i), 'market': 'reb', 'line': 5, 'side': 'over'} for i in range(3)]}
    rows = [{**l, 'row_type': 'settlement', 'target_date': pick['target_date'], 'game_tag': 'A_B', 'outcome': outcome} for l, outcome in zip(pick['legs'], outcomes)]
    assert bonus.settle_pick(pick, rows) == state


def test_freeze_and_card(tmp_path):
    path = tmp_path / 'records'
    first = bonus.freeze('2026-12-07', {'picks': [], 'reasons': {'3': ['quote_failed']}}, path)
    assert bonus.freeze('2026-12-07', {'picks': [{'changed': True}]}, path) == first
    assert bonus.records(path) == [first]
    text = bonus.card('2026-12-07', [])
    assert '只係失一腳先退注碼（bonus bet）' in text and 'quote_failed' not in text and '錯誤' not in text


def test_forward_cohorts_and_day_bootstrap(tmp_path):
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_bet_return_sgm/evaluate.py'
    spec = importlib.util.spec_from_file_location('bonus_eval', path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    rows = [{'rule': mod.EXPERIMENT, 'target_date': f'2026-01-{i + 1:02d}', 'leg_count': 4, 'platform': 'Ladbrokes', 'state': 'won', 'odds': 2} for i in range(20) for _ in range(10)]
    rows += [{'target_date': '2026-02-01', 'leg_count': 3, 'platform': 'Ladbrokes', 'state': 'won', 'odds': 2} for _ in range(200)]
    assert mod.status(rows=rows)['BR4']['ready'] and not mod.status(rows=rows)['BR3']['ready']
    result = mod.evaluate(out_dir=tmp_path, rows=rows, only='BR4')['BR4']
    assert result['pass'] and result['ci95'] == [1., 1.]


def test_card_explains_missing_arms_per_game(tmp_path, monkeypatch):
    snap, lb = fixture_snapshot(tmp_path, monkeypatch)
    result = bonus.select_day('2026-12-07', snap, lb, event_starts={'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)},
        sb_quote=lambda *args: SimpleNamespace(quote={'status': 'failed'}), lb_quote=lambda *args: [1.9])
    text = bonus.card('2026-12-07', **{k: result[k] for k in ('picks', 'reasons', 'game_reasons')})
    assert text.count('今日冇合資格組合') == 2
    assert '未能取得報價' not in text
    assert '紙上盤' in text and '只係失一腳先退注碼（bonus bet）' in text


def test_postgame_ignores_unverified_ledger_rows(tmp_path):
    pick = {'target_date': '2026-12-07', 'game_tag': 'A_B', 'platform': 'Sportsbet', 'leg_count': 3,
            'legs': [{'player': 'P', 'market': 'reb', 'line': 5}]}
    path = tmp_path / 'records'
    bonus.freeze('2026-12-07', {'picks': [pick]}, path)
    ledger = tmp_path / 'ledger'; ledger.mkdir()
    row = {'row_type': 'settlement', 'target_date': '2026-12-07', 'game_tag': 'A_B',
           'player': 'P', 'market': 'reb', 'line': 5, 'outcome': 'miss', 'actual': 4}
    file = ledger / '2026-12-07.jsonl'
    file.write_text(json.dumps(row) + '\n')
    assert bonus.settled_records(path, tmp_path)[0]['state'] == 'pending'
    row.update(settled_at='2026-12-07T00:00:00+00:00', results_sha256='a' * 64)
    file.write_text(json.dumps(row) + '\n')
    assert bonus.settled_records(path, tmp_path)[0]['state'] == 'one_miss'


def test_forward_reads_200_real_settlements(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_bet_return_sgm/evaluate.py'
    spec = importlib.util.spec_from_file_location('bonus_eval_ledger', path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    records = tmp_path / 'records.jsonl'
    ledger = tmp_path / 'ledger'; ledger.mkdir()
    picks, settlements = [], []
    for i in range(200):
        legrow = {'player': f'P{i}', 'market': 'reb', 'line': 5, 'side': 'over'}
        picks.append({'rule': mod.EXPERIMENT, 'target_date': '2026-12-07', 'game_tag': 'A_B', 'platform': 'Ladbrokes',
                      'leg_count': 4, 'odds': 2.5, 'legs': [legrow]})
        settlements.append({**legrow, 'target_date': '2026-12-07', 'game_tag': 'A_B',
                            'row_type': 'settlement', 'outcome': 'hit', 'actual': 6,
                            'settled_at': '2020-01-01T00:00:00+00:00', 'results_sha256': 'a' * 64})
    bonus.freeze('2026-12-07', {'picks': picks}, records)
    (ledger / '2026-12-07.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in settlements))
    actual = bonus.settled_records
    monkeypatch.setattr(mod.bonus, 'settled_records', lambda ledger_root: actual(records, ledger_root))
    assert mod.status(ledger=ledger)['BR4']['bets'] == 200
    assert mod.status(ledger=ledger)['BR4']['ready']


def test_official_start_excludes_quotes_received_at_tipoff(tmp_path, monkeypatch):
    snap, lb = fixture_snapshot(tmp_path, monkeypatch)
    start = datetime.now(timezone.utc)
    result = bonus.select_day('2026-12-07', snap, lb, event_starts={'A_B': start},
                              sb_quote=lambda *a: SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 2.5}),
                              lb_quote=lambda *a: [3.0])
    assert result['picks'] == []
    assert bonus.select_day('2026-12-07', snap, lb, event_starts={}, sb_quote=lambda *a: None)['picks'] == []


def test_postgame_waits_for_all_settlements(monkeypatch):
    rows = [{'target_date': '2026-12-07', 'state': 'pending', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': 'A_B'}]
    def daily(*args, target_date):
        assert target_date == '2026-12-07'
        return rows
    monkeypatch.setattr(bonus, 'settled_records', daily)
    assert bonus.postgame_text('2026-12-07') is None
    rows[0]['state'] = 'won'
    assert '全中' in bonus.postgame_text('2026-12-07')


def test_failed_game_is_excluded_from_both_arms(tmp_path, monkeypatch):
    snap, lb = fixture_snapshot(tmp_path, monkeypatch)
    starts = {'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)}
    result = bonus.select_day('2026-12-07', snap, lb, event_starts=starts,
                              sb_quote=lambda *a: SimpleNamespace(quote={'status': 'failed'}),
                              lb_quote=lambda *a: [3.0], exclude_failed_games=True)
    assert result['picks'] == []
    assert result['game_reasons']['3']['A_B'] == 'quote_unavailable'
    result = bonus.select_day('2026-12-07', snap, lb, event_starts=starts,
                              excluded_tags={'A_B'}, exclude_failed_games=True)
    assert result['picks'] == []
    assert result['game_reasons']['3']['A_B'] == 'ladbrokes_unavailable'


def test_card_plain_language_and_chinese_stat_labels():
    picks = [
        {
            'platform': 'Ladbrokes', 'leg_count': 4, 'game_tag': 'TOR_OKC', 'odds': 2.52,
            'p_win': 0.387, 'p_one_miss': 0.412, 'bet_edge': -0.01, 'ev_bonus': 0.264, 'ev_cash': 0.389,
            'legs': [
                {'player': 'Stephen Curry', 'market': 'fg3m', 'line': 2, 'price': 1.35},
                {'player': 'Scottie Barnes', 'market': 'pts', 'line': 20, 'price': 1.25},
                {'player': 'Chet Holmgren', 'market': 'reb', 'line': 6, 'price': 1.3},
                {'player': 'Shai Gilgeous-Alexander', 'market': 'ast', 'line': 4, 'price': None},
            ],
        },
        {
            'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': 'A_B', 'odds': 2.0,
            'p_win': 0.5, 'p_one_miss': 0.3, 'bet_edge': 0.0, 'ev_bonus': -0.12, 'ev_cash': -0.05,
            'legs': [{'player': 'P1', 'market': '3pm', 'line': 1, 'price': 1.2}],
        },
    ]
    text = bonus.card('2026-12-14', picks)
    assert 'Stephen Curry 三分 大 2+ @1.35' in text
    assert 'Scottie Barnes 得分 大 20+ @1.25' in text
    assert 'Chet Holmgren 籃板 大 6+ @1.3' in text
    assert 'Shai Gilgeous-Alexander 助攻 大 4+ 未有腿價' in text
    assert 'P1 三分 大 1+ @1.2' in text
    assert 'fg3m' not in text and '3pm' not in text
    assert '賠率 2.52 倍' in text
    assert '模型估全中 38.7%、失一腳（有退注）41.2%｜單計全中，模型比賠率估低 1%' in text
    assert '長遠每 $10 預期：用退注碼計 +$2.6（當 7 成現金）、當現金計 +$3.9' in text
    assert '單計全中，模型同賠率持平' in text
    assert '用退注碼計 -$1.2（當 7 成現金）、當現金計 -$0.5' in text


def test_forward_excludes_other_or_missing_rule():
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_bet_return_sgm/evaluate.py'
    spec = importlib.util.spec_from_file_location('bonus_eval_rules', path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    row = {'target_date': '2026-12-10', 'leg_count': 3, 'platform': 'Sportsbet', 'state': 'won', 'odds': 2}
    rows = [{**row, 'rule': mod.EXPERIMENT}, {**row, 'rule': 'bet_return_sgm_v2'}, row]
    assert mod.status(rows=rows)['BR3']['bets'] == 1


def test_historical_bonus_settlement_replay():
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_slips/golden/replay_check.py'
    spec = importlib.util.spec_from_file_location('bonus_replay', path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    assert mod.check() == 6


def test_stream_verified_rows_preserves_duplicates_and_filters_unverified(tmp_path, monkeypatch):
    import json
    day = '2026-10-31'
    source = tmp_path / 'ledger'
    source.mkdir()
    common = dict(target_date=day, row_type='settlement', actual=7, player='A', market='pts',
                  line=5, game_tag='TEST', outcome='hit', results_sha256='a'*64,
                  settled_at='2026-11-02T00:00:00+00:00')
    rows = [dict(common, row_type='model_obs'), dict(common, settled_at='2099-01-01T00:00:00Z'),
            dict(common, results_sha256='bad'), common, dict(common, actual=4, outcome='miss')]
    (source / (day + '.jsonl')).write_text('bad\n[]\n\n' + '\n'.join(map(json.dumps, rows)))
    def forbidden(*args):
        raise AssertionError('must stream before filtering')
    monkeypatch.setattr(bonus.nba_market_ledger, 'read_rows', forbidden)
    valid = bonus.verified_rows(tmp_path, day)
    assert valid == rows[-2:]
    assert bonus.settle_pick(dict(game_tag='TEST', target_date=day, legs=[common]), valid) == 'won'


def test_daily_message_does_not_reparse_the_season(tmp_path, monkeypatch):
    days = ['2026-12-06', '2026-12-07']
    path = tmp_path / 'records.jsonl'
    path.write_text(''.join(json.dumps(dict(target_date=d, picks=[])) + '\n' for d in days))
    seen = []
    monkeypatch.setattr(bonus, 'verified_rows', lambda root, d: seen.append(d) or [])
    assert bonus.postgame_text(days[-1], path, tmp_path) is None
    assert seen == [days[-1]]
    seen.clear()
    assert bonus.settled_records(path, tmp_path) == []
    assert seen == days
