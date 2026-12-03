"""EXP-20261202-03 tagging: arm definitions and no-future-leakage (synthetic ledger only)."""
import importlib.util
import json
from pathlib import Path

path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_featured_disagree/evaluate.py'
spec = importlib.util.spec_from_file_location('featured_disagree_eval', path)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

SHA = 'a' * 64


def _settle(day, player, tag, minutes, market='pts', actual=10, line=5.0):
    return {'row_type': 'settlement', 'target_date': day, 'game_tag': tag, 'player': player, 'market': market,
            'line': line, 'side': 'over', 'outcome': 'hit', 'actual': actual, 'y': 1, 'minutes': minutes,
            'results_sha256': SHA, 'settled_at': '2026-01-01T00:00:00+00:00'}


def _write(root, rows_by_day):
    for day, rows in rows_by_day.items():
        (root / f'{day}.jsonl').write_text('\n'.join(json.dumps({'target_date': day, **r}) for r in rows))


def _ledger(tmp_path, with_future=False):
    days = {}
    for i in range(1, 11):                       # ten history days, AAA_BBB plays every day
        d = f'2026-11-{i:02d}'
        days[d] = [_settle(d, 'Star', 'AAA_BBB', '30:00', 'reb', 9), _settle(d, 'Mate', 'AAA_BBB', '20:00')]
    day = '2026-12-03'
    days[day] = [
        {'row_type': 'model_obs', 'game_tag': 'AAA_BBB', 'player': 'Mate', 'team': 'AAA', 'market': 'pts', 'line': 6.0,
         'snapshot_role': 'production', 'p_s2': 0.30, 'price_at_model': 1.80, 'recorded_at': '2026-12-02T10:00:00+00:00'},
        {'row_type': 'model_obs', 'game_tag': 'AAA_BBB', 'player': 'Star', 'team': 'AAA', 'market': 'reb', 'line': 8.0,
         'snapshot_role': 'production', 'p_s2': 0.55, 'price_at_model': 1.80, 'recorded_at': '2026-12-02T10:00:00+00:00'},
        {'row_type': 'availability_obs', 'game_tag': 'AAA_BBB', 'player': 'Other', 'team': 'AAA', 'espn_status': 'Day-To-Day',
         'snapshot_role': 'production', 'snapshot_id': 's1', 'recorded_at': '2026-12-02T10:00:00+00:00'}]
    if with_future:
        for i in range(4, 8):
            d = f'2026-12-{i:02d}'
            days[d] = [_settle(d, 'Mate', 'AAA_BBB', '48:00'), _settle(d, 'Star', 'AAA_BBB', '0:00', 'reb', 0)]
            days[d].append({'row_type': 'availability_obs', 'game_tag': 'AAA_BBB', 'player': 'Star', 'team': 'AAA',
                            'espn_status': 'Out', 'snapshot_role': 'production', 'snapshot_id': 'f', 'recorded_at': '2026-12-04T00:00:00+00:00'})
    root = tmp_path / ('with' if with_future else 'without')
    root.mkdir()
    _write(root, days)
    return root


def _tags(root, player, team, market, line):
    data = ev.load_ledger(root)
    return ev.tag_leg(data, '2026-12-03', 'AAA_BBB', player, team, market, line)


def test_ds_threshold_and_unknown(tmp_path):
    root = _ledger(tmp_path)
    assert _tags(root, 'Mate', 'AAA', 'pts', 6)['DS'] is True       # |0.30 − 0.556| = 0.256
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['DS'] is False      # |0.55 − 0.556| < 0.15
    assert _tags(root, 'Star', 'AAA', 'reb', 9)['DS'] is None       # no production observation → unknown, never guessed


def test_h4_returning_core_is_self_and_teammate_flag(tmp_path):
    root = _ledger(tmp_path)
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4'] is False   # last team game (11-10) he played, so not returning
    # make him sit out the previous team game: add a later game day where Star has 0 minutes
    _write(root, {'2026-12-01': [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00', 'reb', 0), _settle('2026-12-01', 'Mate', 'AAA_BBB', '20:00')]})
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4'] is True    # returning star himself
    assert _tags(root, 'Mate', 'AAA', 'pts', 6)['AV_H4'] is True    # …and his teammate


def test_future_data_never_changes_earlier_tags(tmp_path):
    base, future = _ledger(tmp_path), _ledger(tmp_path, with_future=True)
    _write(base, {'2026-12-01': [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00', 'reb', 0)]})
    _write(future, {'2026-12-01': [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00', 'reb', 0)]})
    for who, market, line in (('Star', 'reb', 8), ('Mate', 'pts', 6)):
        assert _tags(base, who, 'AAA', market, line) == _tags(future, who, 'AAA', market, line)


def test_evaluate_freezes_and_holm_uses_only_frozen_arms(tmp_path):
    rows = [{'id': f'r{i}', 'day': f'2026-12-{i % 20 + 1:02d}', 'state': 'lost', 'pnl': -1.0,
             'tags': {'DS': True, 'AV_H1': False, 'AV_H3': None, 'AV_H4': False}} for i in range(150)]
    out = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, only='DS')
    assert out['DS']['n_bets'] == 150 and out['DS']['verdict'] == 'recommend'
    assert ev.evaluate(out_dir=tmp_path, rows=[], data={}, only='DS')['DS']['n_bets'] == 150   # frozen, not recomputed
    assert ev.evaluate(out_dir=tmp_path, rows=rows, data={}, only='AV_H1')['AV_H1']['status'] == 'not_ready'
    st = ev.status(rows=rows, sgm_days=[])
    assert st['DS']['ready'] and st['AV_H3']['unknown'] == 150 and st['AV_H1']['removed'] == 0
