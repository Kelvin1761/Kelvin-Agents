import copy
from datetime import datetime, timedelta, timezone
import unittest

from queue_audit import audit

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def sample():
    at = (NOW - timedelta(hours=1)).isoformat()
    return {'worker': {'status': 'ok', 'mode': 'all', 'started_at': at, 'completed_at': at,
                       'research_task': {'status': 'ok', 'screen_status': 'blocked_no_verified_full_dev',
                                         'completed_at': at}},
            'screen': {'status': 'blocked_no_verified_full_dev', 'evaluated': 0,
                       'counts': {'blocked_full_dev_unverified': 7, 'blocked_no_dev_adapter': 2}},
            'jobs': {'total': 2, 'succeeded': 1, 'failed': 1, 'unknown': 0,
                     'cu_measured_jobs': 1, 'measured_cu': .2}}


class TestAudit(unittest.TestCase):
    def run_audit(self, s): return audit(s, now=NOW, stale_hours=24)

    def test_ok_worker_does_not_imply_dev_evaluated(self):
        out = self.run_audit(sample())
        self.assertEqual(out['triage_counts']['blocked_full_dev_unverified'], 7)
        for issue in ('screen_blocked_full_dev', 'no_dev_verdicts', 'job_cost_or_outcome_incomplete'):
            self.assertIn(issue, out['issue_counts'])
        self.assertTrue(out['diagnostic_only'])

    def test_old_running_failed_and_stale_task(self):
        s = sample(); old = (NOW - timedelta(hours=25)).isoformat()
        s['worker'].update(status='running', started_at=old, completed_at=None)
        s['worker']['research_task'].update(status='error', completed_at=old)
        issues = self.run_audit(s)['issue_counts']
        for issue in ('worker_running_old', 'research_task_old', 'research_task_error'):
            self.assertIn(issue, issues)

    def test_health_mode_retains_old_task_not_current_success(self):
        s = sample(); s['worker']['mode'] = 'health'
        s['worker']['research_task']['completed_at'] = (NOW - timedelta(days=3)).isoformat()
        issues = self.run_audit(s)['issue_counts']
        self.assertIn('health_mode_does_not_refresh_research', issues)
        self.assertIn('research_task_old', issues)

    def test_empty_queue_and_mismatch(self):
        s = sample(); s['screen'].update(status='missing_queue', counts={})
        issues = self.run_audit(s)['issue_counts']
        self.assertIn('no_queue_or_drafts', issues)
        self.assertIn('screen_snapshot_mismatch', issues)
        self.assertIn('no_dev_verdicts', issues)

    def test_unknown_cu_missing_and_invalid_never_fabricated(self):
        s = sample(); s['jobs'].update(cu_measured_jobs=0, measured_cu=None)
        self.assertIsNone(self.run_audit(s)['measured_cu'])
        s['jobs']['measured_cu'] = 0
        self.assertIn('jobs_invalid', self.run_audit(s)['issue_counts'])
        s = sample(); s['jobs']['failed'] = True
        self.assertIn('jobs_invalid', self.run_audit(s)['issue_counts'])

    def test_invalid_and_extra_input_rejected(self):
        s = sample(); s['raw_queue'] = ['private']
        with self.assertRaises(ValueError): self.run_audit(s)
        with self.assertRaises(ValueError): audit(sample(), now=NOW.replace(tzinfo=None), stale_hours=24)
        s = sample(); s['screen']['counts']['invented'] = 10
        self.assertIn('screen_invalid', self.run_audit(s)['issue_counts'])


if __name__ == '__main__': unittest.main()
