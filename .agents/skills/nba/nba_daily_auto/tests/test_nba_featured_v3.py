import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from test_nba_featured_shadow_record import nba_published_analysis, prepare_day, shadow, write_manifest

spec = importlib.util.spec_from_file_location('featured_v3_forward', Path(__file__).resolve().parents[5]
                                              / 'docs/experiments/patches/nba_featured_v3/forward_eval.py')
forward = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forward)


DAY = '2026-12-15'
V2 = {'rule': 'nba-featured-ou-v2', 'player': 'P', 'market': 'pts', 'ou_line': 9.5, 'side': 'over', 'price': 2.0, 'edge': .1}
FILL = {**V2, 'rule': 'nba-featured-ou-backfill-v2', 'player': 'Q', 'market': 'reb', 'edge': .06}
V3_SIDE = {'featured': [], 'featured_backfill': [FILL], 'featured_v1_shadow': [V2], 'featured_v2_shadow': [V2],
           'featured_v2_backfill_shadow': [], 'featured_v3_exclusions': [], 'legs': [], 'two_way_legs': []}


def record(tmp_path, monkeypatch, sides, published):
    folder, snapshot, report, odds = prepare_day(tmp_path, monkeypatch)
    write_manifest(snapshot, list(sides))
    pubs = []
    for tag, side in sides.items():
        r = snapshot / f'Game_{tag}_Full_Analysis.md'
        r.write_text('')
        o = snapshot / f'Sportsbet_Odds_{tag}.json'
        o.write_text(odds.read_text())
        (snapshot / (r.name + '.market_legs.json')).write_text(json.dumps(side))
        pubs.append((tag, r, o, '2026-12-15T01:00:00+00:00'))
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: pubs)
    monkeypatch.setattr('services.nba_tracking.export_tracking', lambda *_, cards_only, target_date: {'status': 'valid', 'featured_records': [
        {'day': DAY, 'tracking_kind': kind, 'game_tag': tag, 'odds': p['price'], 'legs': [p]} for tag, kind, p in published]})
    assert shadow.record(DAY, folder, snapshot, tmp_path, None, now=datetime(2026, 12, 15, tzinfo=timezone.utc)) == 'recorded'
    return folder, json.loads((tmp_path / f'research/featured_shadow/{DAY}.json').read_text())


def names(rows):
    return [p['player'] for p in rows]


def test_shadow_keeps_v2_baseline_and_both_full_cards(tmp_path, monkeypatch):
    folder, frozen = record(tmp_path, monkeypatch, {'A_B': V3_SIDE}, [('A_B', 'featured_backfill', FILL)])
    assert names(frozen['baseline']) == names(frozen['arms']['v2_card']) == ['P'] and names(frozen['arms']['v3_card']) == ['Q']
    # v2 注已經唔係發佈注：收盤要認 v2_card 自己嗰份紀錄，baseline 都要跟
    (folder / shadow.availability_file('v2_card')).write_text(json.dumps({
        'A_B': {'pick': ['P', 'pts', 9.5, 'over'], 'withdrawn_at': '2026-12-15T03:00:00+00:00'}}))
    assert shadow.settle(DAY, tmp_path, tmp_path / 'ledger', [folder]) == 'settled'
    arms = json.loads((tmp_path / f'research/featured_shadow/{DAY}.results.json').read_text())['arms']
    assert [arms[a][0]['state'] for a in ('baseline', 'v2_card', 'v3_card')] == ['void', 'void', 'pending']


def test_backfill_must_match_the_published_card(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match='does not match published'):
        record(tmp_path, monkeypatch, {'A_B': V3_SIDE}, [('A_B', 'featured_backfill', {**FILL, 'player': 'Other'})])


def test_partial_v3_fields_fail_loudly(tmp_path, monkeypatch):
    side = {k: v for k, v in V3_SIDE.items() if k != 'featured_v2_backfill_shadow'}
    with pytest.raises(ValueError, match='incomplete v2 shadow'):
        record(tmp_path, monkeypatch, {'A_B': side}, [('A_B', 'featured_backfill', FILL)])


def test_mixed_versions_keep_the_v2_monitor_clean_and_skip_v3(tmp_path, monkeypatch):
    old = {'featured': [V2], 'featured_v1_shadow': [V2], 'legs': [], 'two_way_legs': []}
    _, frozen = record(tmp_path, monkeypatch, {'A_B': V3_SIDE, 'C_D': old},
                       [('A_B', 'featured_backfill', FILL), ('C_D', 'featured', V2)])
    assert names(frozen['baseline']) == names(frozen['arms']['v2_card']) == ['P', 'P'] and 'v3_card' not in frozen['arms']


def test_low_edge_backfill_survives_an_eleventh_game(tmp_path, monkeypatch):
    sides, published = {}, []
    for i in range(11):
        edge = .2 if i == 0 else .15 if i < 10 else .1
        p = {**V2, 'edge': edge}
        kept = [] if i == 0 else [{**p, 'rule': 'nba-featured-ou-v3'}]
        sides[f'G{i}_X'] = {**V3_SIDE, 'featured_v1_shadow': [p], 'featured_v2_shadow': [p], 'featured': kept, 'featured_backfill': [] if kept else [FILL]}
        if i < 10:
            published.append((f'G{i}_X', 'featured' if kept else 'featured_backfill', (kept or [FILL])[0]))
    _, frozen = record(tmp_path, monkeypatch, sides, published)
    assert len(frozen['arms']['v2_card']) == len(frozen['arms']['v3_card']) == 10 and 'Q' in names(frozen['arms']['v3_card'])


def write_day(root, day, n, new=1, old=-1, v3=True):
    base = root / 'research/featured_shadow'
    base.mkdir(parents=True, exist_ok=True)
    def picks(who):
        return [{'game_tag': f'G{i}', 'player': who if i % 2 else 'same', 'market': 'pts', 'ou_line': 9.5, 'side': 'over', 'price': 2.0} for i in range(n)]
    arms = {'v2_card': picks('old'), 'v3_card': picks('new')} if v3 else {}
    path = base / f'{day}.json'
    path.write_text(json.dumps({'baseline': [], 'arms': arms, 'missing': []}))
    settle = lambda rows, profit: [{'game_tag': p['game_tag'], 'odds': p['price'], 'legs': [p], 'profit': profit if p['player'] != 'same' else 1,
                                    'state': 'won' if p['player'] == 'same' or profit > 0 else 'lost'} for p in rows]
    (base / f'{day}.results.json').write_text(json.dumps({'decision_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'arms': {a: settle(p, new if a == 'v3_card' else old) for a, p in arms.items()}}))


@pytest.mark.parametrize('new, old, verdict', [(1, -1, 'continue'), (-1, 1, 'recommend_rollback')])
def test_checkpoint_judges_once_and_freezes(tmp_path, new, old, verdict):
    write_day(tmp_path, '2026-12-24', 5, v3=False)      # 未生效嗰晚唔計
    write_day(tmp_path, '2026-12-25', 80, new, old)
    assert forward.status(analysis=tmp_path)[forward.TEST]['bets'] == 80
    assert forward.evaluate(analysis=tmp_path, out_dir=tmp_path)[forward.TEST]['status'] == 'not_ready'
    write_day(tmp_path, '2026-12-26', 70, new, old)
    assert forward.status(analysis=tmp_path)[forward.TEST]['ready']
    result = forward.evaluate(analysis=tmp_path, out_dir=tmp_path)[forward.TEST]
    assert result['verdict'] == verdict and result['n_bets'] == 150 and result['dropped']['bets'] == result['added']['bets'] == 75
    write_day(tmp_path, '2026-12-27', 50, old, new)
    assert forward.evaluate(analysis=tmp_path, out_dir=tmp_path)[forward.TEST] == result


def test_day_without_both_cards_is_skipped_but_unsettled_day_blocks(tmp_path):
    write_day(tmp_path, '2026-12-24', 10, v3=False)
    (tmp_path / 'research/featured_shadow/2026-12-24.results.json').unlink()   # 舊版當晚缺結算都唔可以卡住新監察
    for day in ('2026-12-25', '2026-12-26', '2026-12-27'):
        write_day(tmp_path, day, 10)
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 30 and state['skipped_days'] == ['2026-12-24'] and state['missing'] is None
    (tmp_path / 'research/featured_shadow/2026-12-26.results.json').unlink()
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 10 and state['missing'] == {'date': '2026-12-26', 'reason': 'missing_result'}


def test_partial_and_missing_decision_days_are_listed_not_counted(tmp_path):
    for day in ('2026-12-24', '2026-12-25', '2026-12-27'):
        write_day(tmp_path, day, 10)
    path = tmp_path / 'research/featured_shadow/2026-12-25.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), 'missing': [{'game_tag': 'G99', 'reason': 'missing_partial_snapshot'}]}))
    (tmp_path / '2026-12-26 NBA Analysis').mkdir()
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 20 and state['missing'] is None and state['skipped_days'] == ['2026-12-25', '2026-12-26']


def test_equal_profit_is_not_a_rollback(tmp_path):
    for day in ('2026-12-24', '2026-12-25'):
        write_day(tmp_path, day, 80, .1, .1)
    assert forward.evaluate(analysis=tmp_path, out_dir=tmp_path)[forward.TEST]['verdict'] == 'continue'


def test_shadow_retry_preserves_settled_and_rejects_unreadable_availability(tmp_path, monkeypatch):
    folder, _ = record(tmp_path, monkeypatch, {'A_B': V3_SIDE}, [('A_B', 'featured_backfill', FILL)])
    availability = folder / shadow.availability_file('v2_card')
    availability.write_text(json.dumps({'A_B': {'pick': ['P', 'pts', 9.5, 'over'], 'withdrawn_at': '2026-12-15T03:00:00+00:00'}}))
    shadow.settle(DAY, tmp_path, tmp_path / 'ledger', [folder])
    result = tmp_path / f'research/featured_shadow/{DAY}.results.json'
    before = result.read_bytes()
    original = Path.read_text
    def fail_read(path, *args, **kwargs):
        if path == availability:
            raise OSError('simulated read failure')
        return original(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_text', fail_read)
        with pytest.raises(OSError, match='simulated read failure'):
            shadow.settle(DAY, tmp_path, tmp_path / 'ledger', [folder])
    assert result.read_bytes() == before
    availability.write_text('{invalid')
    with pytest.raises(ValueError):
        shadow.settle(DAY, tmp_path, tmp_path / 'ledger', [folder])
    assert result.read_bytes() == before
    availability.write_text(json.dumps({'A_B': {'pick': ['P', 'pts', 9.5, 'over'], 'withdrawn_at': '2026-12-15T03:00:00+00:00'}}))
    shadow.settle(DAY, tmp_path, tmp_path / 'ledger', [folder])
    assert result.read_bytes() == before
    availability.write_text('{}')
    shadow.settle(DAY, tmp_path, tmp_path / 'ledger', [folder])
    assert json.loads(result.read_text())['arms']['v2_card'][0]['state'] == 'void'
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    (ledger / f'{DAY}.jsonl').write_text(json.dumps({'target_date': DAY, 'row_type': 'settlement',
        'game_tag': 'A_B', 'player': 'Q', 'market': 'reb', 'outcome': 'hit', 'actual': 12}) + '\n')
    monkeypatch.setattr('services.nba_tracking._verified_settlement', lambda row: True)
    settled = json.loads(result.read_text())['arms']['v2_card'][0]
    shadow.settle(DAY, tmp_path, ledger, [folder])
    updated = json.loads(result.read_text())['arms']
    assert updated['v2_card'][0] == settled
    assert updated['v3_card'][0]['state'] == 'won'


def test_new_official_card_does_not_replace_frozen_v3_shadow(tmp_path, monkeypatch):
    different = {**FILL, "player": "Official Only", "official_source": "new_base"}
    side = {**V3_SIDE, "featured_official": {"featured": [], "featured_backfill": [different]}}
    _, frozen = record(tmp_path, monkeypatch, {"A_B": side}, [("A_B", "featured_backfill", FILL)])
    assert names(frozen["arms"]["v3_card"]) == ["Q"]
    assert names(frozen["arms"]["v2_card"]) == ["P"]
    assert "Official Only" not in json.dumps(frozen)
