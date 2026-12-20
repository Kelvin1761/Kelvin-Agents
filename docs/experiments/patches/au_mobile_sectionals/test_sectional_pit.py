from datetime import datetime, timezone
import unittest
from sectional_pit import classify

UTC = timezone.utc
class AuditTest(unittest.TestCase):
    def setUp(self):
        self.run = {'date': '2026-11-01', 'distance': 1200,
                    'split': {'1000m': 12., '400m': 12., 'Fnsh': 12.},
                    'kmh': {'1000m': 60., '400m': 60., 'Fnsh': 60.}}
        self.cutoff = datetime(2026, 11, 10, tzinfo=UTC)
    def check(self, fetch, **kw):
        return classify('2026-11-10', self.cutoff, self.run, fetch,
                        independently_matched=kw.get('matched', True), independent_roster=True)
    def test_exact_cells_and_timing(self):
        status, cells = self.check(datetime(2026, 11, 9, tzinfo=UTC))
        self.assertEqual(status, 'before_race_eligible')
        self.assertEqual(cells, {'first': ['1000m'], 'late': ['Fnsh']})
        self.assertEqual(self.check(self.cutoff)[0], 'retrospective_proxy')
    def test_identity_and_incoherent_time(self):
        self.assertEqual(self.check(datetime(2026, 11, 9, tzinfo=UTC), matched=False)[0], 'insufficient_evidence')
        self.assertEqual(self.check(datetime(2026, 10, 1, tzinfo=UTC))[0], 'insufficient_evidence')
    def test_no_guessed_first_or_overlong_cell(self):
        self.run['distance'] = 1300
        self.assertNotIn('first', self.check(datetime(2026, 11, 9, tzinfo=UTC))[1])
        self.run['distance'] = 800
        self.assertNotIn('1000m', sum(self.check(datetime(2026, 11, 9, tzinfo=UTC))[1].values(), []))
    def test_missing_speed(self):
        self.run['kmh']['Fnsh'] = None
        self.assertNotIn('late', self.check(datetime(2026, 11, 9, tzinfo=UTC))[1])

class ReplayTest(unittest.TestCase):
    def test_later_page_never_creates_roster_target(self):
        import gzip, json, tempfile, types
        from pathlib import Path
        from unittest.mock import patch
        from sectional_pit import audit
        roster = {('2026-11-18', 'track', 1): {'horse'},
                  ('2026-11-20', 'track', 1): {'horse'}}
        fake = types.SimpleNamespace(dev_roster=lambda _: roster,
                                     _norm=lambda x: x.lower(), venue_key=lambda x: x.lower())
        run = {'date': '2026-11-01', 'track': 'track', 'distance': 1000,
               'split': {'Fnsh': 12}, 'kmh': {'Fnsh': 60}}
        with tempfile.TemporaryDirectory() as root:
            for day, fetch, horse in [('2026-11-18', '2026-11-19T04:00:00', 'horse'),
                                      ('2026-11-20', '2026-11-21T04:00:00', 'horse'),
                                      ('2026-11-20', '2026-11-21T05:00:00', 'outsider')]:
                folder = Path(root) / day
                folder.mkdir(exist_ok=True)
                page = {'day': day, 'venue': 'track', 'race': 1, 'fetched_at': fetch,
                        'runners': [{'name': horse, 'runs': [run]}]}
                with gzip.open(folder / (horse + fetch[-8:-6] + '.json.gz'), 'wt') as f:
                    json.dump(page, f)
            with patch.dict('sys.modules', {'ft_rerun_b2': fake}):
                result = audit('ignored', root)
        self.assertEqual(result['page_fetch_after_target_day'], 3)
        self.assertEqual(result['earlier_source_reference_upper_bound'], 1)
        self.assertEqual(result['runners_with_earlier_source_upper_bound'], 1)
        self.assertEqual(result['references_proven_before_race'], 0)
        self.assertEqual(result['page_runners_outside_roster'], 1)
