import copy
from datetime import datetime, timezone
import unittest

from candidate import classify


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.args = dict(domain='nba', day='2026-12-19', now=datetime(2026, 12, 19, 14, tzinfo=timezone.utc),
                         report={'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19',
                                 'generated_at': '2026-12-19T10:00:00+00:00', 'summary': {'legs': 3},
                                 'reconciliation': {'ok': True, 'legs_settled': 3, 'featured_unsettled': 0}},
                         evidence={'same_day_verified_postgame': True, 'report_digest_verified': True,
                                   'no_prior_ai_effects_verified': True},
                         inventory={k: False for k in ('ai_file', 'ai_lock', 'ai_telegram_marker', 'ai_section',
                                                      'investigator_file', 'hypothesis_effects', 'archive_duplicate')},
                         config={'daily_enabled': True, 'research_review_paused': True, 'max_age_days': 2})

    def test_candidate_is_only_read_only_and_pause_distinct(self):
        self.assertEqual(classify(**self.args)['status'], 'candidate_only')
        self.assertTrue(classify(**self.args)['research_review_paused'])
        self.assertEqual(classify(**self.args), classify(**self.args))

    def test_no_events_vs_unverified_or_wrong_schema(self):
        a = copy.deepcopy(self.args); a['report']['summary']['legs'] = 0
        self.assertEqual(classify(**a)['status'], 'no_numeric_events')
        for change in ('wrong', 'pending', 'different_day', 'count'):
            a = copy.deepcopy(self.args)
            if change == 'wrong': a['report']['version'] = 'v0'
            if change == 'pending': a['report']['reconciliation']['featured_unsettled'] = 1
            if change == 'different_day': a['report']['date'] = '2026-12-18'
            if change == 'count': a['report']['summary']['legs'] = True
            self.assertEqual(classify(**a)['status'], 'blocked')

    def test_each_prior_side_effect_or_unknown_vetoes(self):
        for field in self.args['inventory']:
            for value in (True, None):
                a = copy.deepcopy(self.args); a['inventory'][field] = value
                self.assertEqual(classify(**a)['status'], 'blocked', (field, value))

    def test_proof_disable_and_other_domains_veto(self):
        for field in self.args['evidence']:
            a = copy.deepcopy(self.args); a['evidence'][field] = False
            self.assertEqual(classify(**a)['reason'], 'missing_trusted_proof')
        a = copy.deepcopy(self.args); a['config']['daily_enabled'] = False
        self.assertEqual(classify(**a)['status'], 'blocked')
        a = copy.deepcopy(self.args); a['domain'] = 'tennis'
        self.assertEqual(classify(**a)['reason'], 'unsupported_domain')

    def test_sydney_date_boundary_age_clock_and_future(self):
        a = copy.deepcopy(self.args)
        # UTC 14:00 = next local Sydney day; 2-day inclusive window covers yesterday.
        self.assertEqual(classify(**a)['status'], 'candidate_only')
        a['config']['max_age_days'] = 1
        self.assertEqual(classify(**a)['reason'], 'outside_window')
        a = copy.deepcopy(self.args); a['report']['generated_at'] = '2026-12-20T00:00:00+00:00'
        self.assertEqual(classify(**a)['reason'], 'report_clock')
        a = copy.deepcopy(self.args); a['now'] = datetime(2026, 12, 19, 14)
        self.assertEqual(classify(**a)['reason'], 'invalid_clock')


if __name__ == '__main__': unittest.main()
