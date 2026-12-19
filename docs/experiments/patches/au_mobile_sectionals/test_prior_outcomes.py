from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from prior_outcomes import build_pairs, captured_at, event_observations, write_isolated
from test_rq_split_quality import horse


def event(day, track='track', distance=900):
    return {'key': (track, day, 1, distance), 'date': day,
            'track': track, 'distance': distance, 'going': 'good'}


def tree(ranks=(1, 2, 3), codes=('1', '2', '3')):
    root = ET.Element('RaceSummary')
    hs = ET.SubElement(root, 'Horses')
    for i, (rank, code) in enumerate(zip(ranks, codes)):
        h = horse([100, 300, 500, 700, 900], [6, 12, 12, 12, 12], 54)
        h.attrib.update(Name='synthetic-'+str(i), HorseCode=code,
                        FinalRank=str(rank), IsFinishTimeOfficial='true')
        hs.append(h)
    return root


def obs(day, capture, counters, *, track='track', ranks=(1,2,3), codes=('1','2','3')):
    return event_observations(event(day, track), tree(ranks, codes), captured_at(capture), counters)


class PriorOutcomesTests(unittest.TestCase):
    def test_pair_stages_labels_and_cross_track(self):
        c = Counter()
        rows = obs('2026-11-01', '2026-11-02T00:00:00+00:00', c)
        rows += obs('2026-11-05', '2026-11-05T14:00:00+00:00', c, track='other')
        paired = build_pairs(rows, c)
        self.assertEqual(len(paired), 3)
        self.assertEqual((c['paired_unique_horses'], c['paired_target_days']), (3, 1))
        self.assertEqual(sum(r['target_top2'] for r in paired), 2)
        self.assertEqual(sum(r['target_top3'] for r in paired), 3)
        self.assertTrue(all(not r['same_track'] and r['prior_first_length_m'] == 100 for r in paired))
        self.assertTrue(all(abs(r['prior_middle_relative']) < 1e-9 for r in paired))
        self.assertNotIn('synthetic-', json.dumps(paired))
        self.assertNotIn('HorseCode', json.dumps(paired))

    def test_unknown_duplicate_rank_and_unofficial_never_imputed(self):
        c = Counter()
        t = tree((1, 1, '', 4, 5), ('1','2','3','4','5'))
        t.findall('./Horses/HorseSummary')[3].set('IsFinishTimeOfficial', 'false')
        found = event_observations(event('2026-11-05'), t, captured_at('2026-11-06T00:00:00Z'), c)
        self.assertTrue(all(r['outcome'] is None for r in found))
        self.assertEqual(c['rank_tied_or_duplicate_rows'], 2)
        self.assertEqual(c['rank_missing_or_invalid_rows'], 1)
        self.assertEqual(c['finish_unofficial_or_unknown_rows'], 1)
        self.assertEqual(c['event_insufficient_official_finishers'], 1)

    def test_ineligible_intermediate_is_barrier(self):
        c = Counter()
        rows = obs('2026-11-01','2026-11-02T00:00:00Z',c)
        middle = obs('2026-11-04','2026-11-05T00:00:00Z',c)
        for item in middle:
            item['stage'] = None
            item['outcome'] = None
        rows += middle + obs('2026-11-08','2026-11-09T00:00:00Z',c)
        self.assertEqual(build_pairs(rows,c), [])
        self.assertEqual(c['adjacent_observed_candidates'], 6)
        self.assertEqual(c['excluded_target_outcome_unverified'], 3)
        self.assertEqual(c['excluded_missing_prior_stage'], 3)

    def test_same_day_collision_and_capture_cutoff(self):
        c = Counter()
        old = obs('2026-11-01','2026-11-05T00:00:00Z',c)
        new = obs('2026-11-05','2026-11-06T00:00:00Z',c)
        self.assertEqual(build_pairs(old+new,c), [])
        self.assertEqual(c['excluded_capture_chronology'], 3)
        c = Counter()
        old = obs('2026-11-01','2026-11-02T00:00:00Z',c)
        dup = [dict(old[0], event=('other','2026-11-01',2,900))]
        self.assertEqual(len(build_pairs(old+dup+new,c)), 2)
        self.assertGreater(c['excluded_ambiguous_same_day_or_code'], 0)
        self.assertIsNone(captured_at('2026-11-02T12:00:00'))
        self.assertIsNone(captured_at('bad'))

    def test_target_changes_cannot_change_previous_features(self):
        c = Counter()
        old = obs('2026-11-01','2026-11-02T00:00:00Z',c)
        new = obs('2026-11-05','2026-11-06T00:00:00Z',c)
        changed = obs('2026-11-05','2026-11-06T00:00:00Z',Counter(),ranks=(3,2,1))
        a = build_pairs(old+new,Counter())
        b = build_pairs(old+changed,Counter())
        def stages(rows):
            return sorted((r['prior_first_relative'],r['prior_middle_relative'],r['prior_late_relative']) for r in rows)
        self.assertEqual(stages(a),stages(b))

    def test_duplicate_code_and_missing_target_capture_are_barriers(self):
        c = Counter()
        old = obs('2026-11-01','2026-11-02T00:00:00Z',c)
        duplicate = obs('2026-11-05','2026-11-06T00:00:00Z',c, codes=('1','1','3'))
        self.assertEqual(len(build_pairs(old+duplicate,c)), 0)
        self.assertEqual(c['duplicate_code_rows'], 2)
        self.assertEqual(c['excluded_ambiguous_same_day_or_code'], 2)
        c = Counter()
        new = obs('2026-11-05','bad',c)
        self.assertEqual(build_pairs(old+new,c), [])
        self.assertEqual(c['excluded_target_capture_missing'], 3)

    def test_bad_finish_time_and_nonpositive_rank(self):
        c = Counter()
        t = tree((0, 2, 3, 4), ('1','2','3','4'))
        t.findall('./Horses/HorseSummary')[1].find('FinishTime').set('Time','0:-1')
        records = event_observations(event('2026-11-05'), t, captured_at('2026-11-06T00:00:00Z'), c)
        self.assertTrue(all(r['outcome'] is None for r in records))
        self.assertEqual(c['rank_missing_or_invalid_rows'], 1)
        self.assertEqual(c['finish_missing_or_invalid_rows'], 1)

    def test_isolated_output_does_not_overwrite(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            path = Path(td)/'derived.json'
            write_isolated(path, {'rows': []})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                write_isolated(path, {})
            self.assertEqual(json.loads(path.read_text()), {'rows': []})
            with self.assertRaises(ValueError):
                write_isolated('/etc/prior-outcomes-test.json', {})


if __name__ == '__main__':
    unittest.main()
