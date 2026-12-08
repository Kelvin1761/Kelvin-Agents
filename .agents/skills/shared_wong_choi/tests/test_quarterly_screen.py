import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quarterly_screen as q
import learning_arm_dsl as dsl


def test_holm_known_vector_and_missing():
    assert q.holm([.01, .04, .03, 1.]) == pytest.approx([.04, .09, .09, 1.])
    member = ['au', ['days:x'], 'model_under']
    assert q.evaluate(member, [], 4)['p'] == 1


def test_family_aliases_and_readable(monkeypatch, tmp_path):
    monkeypatch.setattr(dsl, 'atoms', lambda: {'au': ['days: Foo', 'days:foo', 'days:Ｂar']})
    members = q.build_members('au')
    assert len(members) == 4
    assert q.mechanism_key('au', ['B', 'a'], 'model_under') == q.mechanism_key('au', ['Ａ', 'b'], 'model_under')
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    family = q.seal('au', '2026Q4', tmp_path, now)
    monkeypatch.setattr(dsl, 'control_root', lambda: tmp_path)
    assert dsl.read_family(family['family_id'], 'au') == family
    # The actual PR2a DSL explicitly rejects all two-atom cohorts.
    assert all(len(m[1]) == 1 for m in members)


def test_disjoint():
    q.assert_disjoint(['a'], ['b'], ['c'])
    with pytest.raises(ValueError):
        q.assert_disjoint(['a'], ['b'], ['a'])


def test_nomination_threshold_and_market():
    r = {'holm_p': .01, 'info_lower_bonferroni': .02, 'market_check': {'status': 'unavailable'}}
    assert q.nominate(r, True)[0] == 'needs_market_check'
    assert q.nominate(r, False)[0] is None
    r['market_check']['status'] = 'fail'
    assert q.nominate(r, True)[0] is None
    r['market_check']['status'] = 'pass'
    assert q.nominate(r, True)[0] == 'candidate'


def test_screen_idempotent_force_and_late_seal(tmp_path):
    now = datetime(2026, 10, 2, tzinfo=timezone.utc)
    calls = []
    def rows(domain, since, until):
        calls.append((domain, since, until))
        return [{'date': '2026-07-01', 'y': 1, 'p': .4, 'cohorts': {'days:隔 ≤14 日'}}]
    assert q.screen('au', '2026Q3', tmp_path, rows, now) == 'written'
    path = tmp_path / 'learning/screens/2026Q3/au.json'
    original = path.read_bytes()
    result = json.loads(original)
    assert result['presealed'] is False and not result['nominations']
    assert result['sample']['ids_unavailable'] is True
    assert result['pairs'] == 'not_supported_by_dsl'
    assert json.loads((path.parent / result['sample']['ids_file']).read_text()) == []
    assert calls == [('au', '2026-06-30', '2026-09-30')]
    assert q.screen('au', '2026Q3', tmp_path, rows, now) == 'skipped'
    assert path.read_bytes() == original and len(calls) == 1
    assert q.screen('au', '2026Q3', tmp_path, rows, now, force=True) == 'written'
    assert path.read_bytes() == original
    exploratory = list(path.parent.glob('au.explore-*.json'))
    assert len(exploratory) == 1 and json.loads(exploratory[0].read_text())['exploratory']


def test_market_same_sample_and_cluster(monkeypatch):
    monkeypatch.setitem(q.judge.MIN_N, 'au', 30)
    monkeypatch.setitem(q.SCREEN_MIN_DAYS, 'au', 30)
    rows = [{'date': f'2026-01-{i:02d}', 'p': .1 + .002 * (i % 3), 'y': 1,
             'cohorts': {'days:x'}} for i in range(1, 31)]
    r = q.evaluate(['au', ['days:x'], 'model_under'], rows, 2)
    assert r['p'] < .05 and r['info_lower_bonferroni'] > .03
    assert r['market_check']['status'] == 'unavailable'
    for row in rows:
        row['p_mkt'] = .9
    assert q.market_check(rows)['status'] == 'pass'
    for row in rows:
        row['p_mkt'] = row['p']
    assert q.market_check(rows)['status'] == 'fail'  # equality is not lower
    rows[-1].pop('p_mkt')
    assert q.market_check(rows)['status'] == 'unavailable'


def test_screen_records_sorted_ids_and_missing_rows(tmp_path):
    now = datetime(2026, 10, 2, tzinfo=timezone.utc)
    rows = [{'date': '2026-07-01', 'y': 1, 'p': .4, 'cohorts': set(), **extra}
            for extra in ({'event_id': 'z'}, {}, {'event_id': 'a'})]
    q.screen('au', '2026Q3', tmp_path, lambda *args: rows, now)
    folder = tmp_path / 'learning/screens/2026Q3'
    sample = json.loads((folder / 'au.json').read_text())['sample']
    ids = json.loads((folder / sample['ids_file']).read_text())
    assert ids == ['a', 'z']
    assert sample['ids_sha256'] == q.digest(ids)
    assert (sample['row_count'], sample['id_count'], sample['ids_unavailable']) == (3, 2, True)


def test_due_selects_previous_quarter_and_skips(monkeypatch, tmp_path):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 8, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(q, 'datetime', Clock)
    monkeypatch.setattr(q.judge, 'control_root', lambda: tmp_path)
    calls = []
    monkeypatch.setattr(q.judge, 'rows_for', lambda *args: calls.append(args) or [])
    assert q.main(['run', '--due', '--domain', 'au']) == 0
    assert q.main(['run', '--due', '--domain', 'au']) == 0
    assert calls == [('au', '2026-06-30', '2026-09-30')]
    manifest = json.loads((tmp_path / 'learning/screens/2026Q3/manifest.json').read_text())
    assert manifest['domains']['au']['status'] == 'insufficient'
    assert not (tmp_path / 'learning/families/au-L4-2027Q1.json').exists()


def test_overlapping_cohorts_are_evaluated_separately(monkeypatch):
    monkeypatch.setitem(q.judge.MIN_N, 'au', 1)
    monkeypatch.setitem(q.SCREEN_MIN_DAYS, 'au', 2)
    rows = [{'date': '2026-01-01', 'p': .4, 'y': 1, 'cohorts': {'a:x', 'b:y'}},
            {'date': '2026-01-02', 'p': .5, 'y': 1, 'cohorts': {'a:x'}}]
    single = q.evaluate(['au', ['a:x'], 'model_under'], rows, 2)
    pair = q.evaluate(['au', ['a:x', 'b:y'], 'model_under'], rows, 2)
    assert (single['n'], pair['n'], pair['p']) == (2, 1, 1.)


def test_holm_both_candidates_and_market_pending():
    results = [{'holm_p': p, 'market_check': {'status': 'pass'}} for p in q.holm([.02, .04])]
    assert [q.nominate(r, True)[0] for r in results] == ['candidate', 'candidate']
    results[0]['market_check']['status'] = 'unavailable'
    assert q.nominate(results[0], True)[0] == 'needs_market_check'


def test_nan_and_pending_screen(monkeypatch, tmp_path):
    monkeypatch.setattr(q, 'build_members', lambda domain: [[domain, ['x'], 'model_under']])
    monkeypatch.setitem(q.judge.MIN_N, 'au', 2)
    monkeypatch.setitem(q.SCREEN_MIN_DAYS, 'au', 2)
    q.seal('au', '2026Q3', tmp_path, datetime(2026, 6, 1, tzinfo=timezone.utc))
    rows = [{'date': '2026-07-01', 'p': .1, 'y': 1, 'p_mkt': float('nan'), 'cohorts': ['x']},
            {'date': '2026-07-02', 'p': .2, 'y': 1, 'p_mkt': None, 'cohorts': ['x']},
            {'date': '2026-07-03', 'p': float('nan'), 'y': 1, 'cohorts': ['x']}]
    q.screen('au', '2026Q3', tmp_path, lambda *args: rows, datetime(2026, 10, 8, tzinfo=timezone.utc))
    data = json.loads((tmp_path / 'learning/screens/2026Q3/au.json').read_text())
    assert data['sample']['invalid_rows_removed'] == 1 and data['sample']['invalid_market_rows'] == 2
    assert not data['nominations'] and len(data['pending_market_check']) == 1


def test_hkjc_20_days(monkeypatch):
    monkeypatch.setitem(q.judge.MIN_N, 'hkjc', 20)
    rows = [{'date': str(i), 'p': .1 + (i % 2) * .01, 'y': 1, 'cohorts': ['x']} for i in range(20)]
    assert q.evaluate(['hkjc', ['x'], 'model_under'], rows, 1)['reason'] == 'tested'
    assert q.evaluate(['hkjc', ['x'], 'model_under'], rows[:-1], 1)['p'] == 1


def test_seal_failure_isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(q.judge, 'control_root', lambda: tmp_path)
    original = q.seal
    def broken(domain, *args):
        if domain == 'au':
            raise ValueError('synthetic')
        return original(domain, *args)
    monkeypatch.setattr(q, 'seal', broken)
    assert q.main(['seal', '--quarter', '2099Q1']) == 1
    data = json.loads((tmp_path / 'learning/seal_runs/2099Q1/manifest.json').read_text())
    assert data['domains']['au']['status'] == 'failed'
    assert all(data['domains'][d]['status'] == 'ok' for d in ('hkjc', 'nba', 'tennis'))


def test_atomic_failure_keeps_old(monkeypatch, tmp_path):
    path = tmp_path / 'result.json'
    q.atomic_write(path, {'old': True})
    def fail(*args):
        raise OSError('synthetic')
    monkeypatch.setattr(q.os, 'replace', fail)
    with pytest.raises(OSError):
        q.atomic_write(path, {'new': True}, force=True)
    assert json.loads(path.read_text()) == {'old': True}


def test_late_seal_marked(tmp_path):
    family = q.seal('au', '2026Q3', tmp_path, datetime(2026, 7, 2, tzinfo=timezone.utc))
    assert family['sealed_late'] is True
