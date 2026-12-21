import sys
from pathlib import Path
from datetime import datetime, timezone
import unittest
import tempfile
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import research_loop
import lord

class ResearchLoopTest(unittest.TestCase):
    def test_deduplicate_and_no_future_snapshot(self):
        t = datetime(2026, 12, 1, tzinfo=timezone.utc)
        rows = [dict(domain='au', state='watching', born='2026-11-01', cohort=['x'], direction='model_over', id=i) for i in ('1', '2')]
        result = research_loop.build_leads(rows, [], as_of=t, observed_at=t)
        self.assertEqual(result['leads'][0]['source_ids'], ['1', '2'])
        self.assertEqual(result['leads'][0]['status'], 'unmapped')
        with self.assertRaises(ValueError):
            research_loop.build_leads(rows, [], as_of=t, observed_at=datetime(2026,12,2,tzinfo=timezone.utc))

    def test_daily_refresh_writes_and_reprioritises(self):
        t = datetime(2026, 12, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            learning = Path(folder) / 'learning'
            learning.mkdir()
            rows = [dict(id='a', domain='au', state='watching', born='2026-11-01', cohort=['x'], direction='model_over', source={'kind': 'review'}),
                    dict(id='b', domain='au', state='dev_supported', source={'kind': 'review'})]
            (learning / 'hypotheses.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
            result = research_loop.daily_refresh(folder, now=t)
            self.assertEqual(result['inputs']['dev_preflight'], 'blocked_no_verified_full_dev')
            self.assertEqual(result['source_scorecard']['review']['support_rate'], 1)
            self.assertAlmostEqual(result['leads'][0]['priority_hint'], 2 / 3)
            self.assertTrue((learning / 'research_loop.json').exists())
            self.assertEqual(result, research_loop.daily_refresh(folder, now=t))

    def test_preflight_missing_pack_does_not_advance(self):
        t = datetime(2026, 12, 1, tzinfo=timezone.utc)
        row = dict(id='h', domain='nba', field='x', condition={}, as_of=t.isoformat(), source={'kind':'test'})
        state = lord.initial_state()
        before = repr(state)
        out = research_loop.preflight([row], {}, state, as_of=t, observed_at=t)
        self.assertEqual(out['queue'][0]['power_preflight']['status'], 'needs_data')
        self.assertEqual(before, repr(state))

if __name__ == '__main__': unittest.main()


def test_unchanged_input_reuses_factory_without_recomputation(tmp_path, monkeypatch):
    import hypothesis_factory
    learning = tmp_path / 'learning'
    learning.mkdir()
    (learning / 'hypotheses.jsonl').write_text('', encoding='utf-8')
    t = datetime(2026, 12, 1, tzinfo=timezone.utc)
    first = research_loop.daily_refresh(tmp_path, now=t)
    def forbidden(*args, **kwargs):
        raise AssertionError('unchanged inputs should use cache')
    monkeypatch.setattr(hypothesis_factory, 'build_queue', forbidden)
    second = research_loop.daily_refresh(tmp_path, now=t)
    assert first['dev_screen'] == second['dev_screen']


def test_explicit_nba_coverage_config_is_reported(tmp_path, monkeypatch):
    import research_screen
    import research_nba_coverage
    monkeypatch.setattr(research_screen, 'cached', lambda *a, **k: {
        'status': 'blocked_no_verified_full_dev', 'factory': {}, 'evaluated': 0})
    calls = []
    def fake_run(root, source, output, *, as_of):
        calls.append((root, source, output, as_of))
        return {'status': 'descriptive_incomplete_dev', 'legs': 17, 'formal_screening_ready': False}
    monkeypatch.setattr(research_nba_coverage, 'run', fake_run)
    result = research_loop.daily_refresh(tmp_path, config={'nba_early_dev_pack': '/fixture/dev'})
    assert result['nba_early_dev_coverage']['legs'] == 17
    assert not result['nba_early_dev_coverage']['formal_screening_ready']
    assert calls[0][1] == '/fixture/dev'


def test_preflight_priority_ignores_finish_labels_and_injected_rank():
    """When frozen probabilities are fixed, flipping all outcomes cannot rerank."""
    import dev_judge
    from datetime import timedelta
    t = datetime(2026, 11, 1, tzinfo=timezone.utc)
    state = lord.initial_state()
    def replay(reverse):
        proposals = [
            dict(id=field, domain='au', field=field, condition={},
                 comparator={'op': 'gt', 'value': '同場賽前中位數'}, direction='model_under',
                 as_of=t.isoformat(), source={'kind': 'test'}, diversity_excess=False,
                 priority_score=999 if i == int(reverse) else -999,
                 power_preflight={'status': 'estimated', 'power_at_dev': int(reverse)},
                 p_value=int(reverse), roi=999 if reverse else -999)
            for i, field in enumerate(('ability', 'raw'))]
        records = [
            {'date': (t-timedelta(days=130-i)).date().isoformat(),
             'rows': [dict(ability=1, raw=3, win_probability=.2),
                      dict(ability=2, raw=1, win_probability=.3),
                      dict(ability=3, raw=2, win_probability=.5)]}
            for i in range(120)]
        for race in records:
            for i, row in enumerate(race['rows']):
                row['finish'] = 3-i if reverse else i+1
                row['win'] = int(row['finish'] == 1)
        result = research_loop.preflight(proposals, {'au': records}, state,
                                         as_of=t, observed_at=t, rule=dev_judge.SCORE_RULE)
        assert all(r['power_preflight']['status'] == 'estimated' for r in result['queue'])
        return [(r['id'], r['priority_score'], r['power_preflight']) for r in result['queue']]
    a, b = replay(False), replay(True)
    assert a == b and len(a) == 2
    assert a[0][1] > a[1][1]
    assert state == lord.initial_state()


def test_untagged_outcomes_do_not_set_development_priority(tmp_path):
    t = datetime(2026, 12, 1, tzinfo=timezone.utc)
    learning = tmp_path / "learning"
    learning.mkdir()
    rows = [dict(id='a', domain='au', state='watching', born='2026-11-01', cohort=['x'],
                 direction='model_over', source={'kind':'review'})]
    rows += [dict(id=str(i), domain='au', state=state, source={'kind':'review'})
             for i, state in enumerate(('supported','rejected','dev_supported'))]
    (learning / 'hypotheses.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
    first = research_loop.daily_refresh(tmp_path, now=t)
    assert first['source_scorecard']['review']['judged'] == 1
    assert first['leads'][0]['priority_hint'] == 2/3
    from datetime import timedelta
    later = research_loop.daily_refresh(tmp_path, now=t+timedelta(minutes=1))
    assert first['dev_screen']['screen_recorded_at'] == later['dev_screen']['screen_recorded_at'] == t.isoformat()
    assert first['screen_reused'] is False and later['screen_reused'] is True
