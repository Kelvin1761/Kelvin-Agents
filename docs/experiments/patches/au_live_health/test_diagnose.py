import unittest
from unittest.mock import patch
from diagnose import D

class TestHealthStatus(unittest.TestCase):
    def test_unknown_expected_is_error_not_absent_or_dormant(self):
        unknown = {'known':False,'reason':'discover unavailable','meetings':[], 'odds_not_open':set()}
        with patch.object(D, 'au_expected', return_value=unknown):
            sources = [s for s in D.build_sources(1_800_000_000, None) if s.domain == 'au' and s.name.startswith(('Racecard', 'Formguide', 'Sportsbet 賠率'))]
            out = D.check_sources(sources, 1_800_000_000, {'au':(None,'unknown')})
        self.assertEqual([x['status'] for x in out], ['error'] * 3)
        self.assertTrue(all('discover unavailable' in x['error'] for x in out))
    def test_betfair_not_due_is_not_missing(self):
        from datetime import datetime
        from pathlib import Path
        now = datetime(2026,12,20,2,38).timestamp()
        expected = {'known':True,'reason':'confirmed','meetings':[('2026-12-20','Track')],'odds_not_open':set()}
        with patch.object(D,'au_expected',return_value=expected), patch.object(D,'au_meeting_dir',return_value=Path('/nonexistent')), patch.object(D,'au_first_start',return_value=now+7200):
            src = next(s for s in D.build_sources(now,None) if s.domain == 'au' and s.name.startswith('Betfair 賠率'))
            self.assertEqual(D.check_sources([src],now,{'au':(True,'active')})[0]['status'], 'ok')

    def test_fresh_source_warns_if_activity_unknown(self):
        now = 1_800_000_000
        source = D.Source('au','fresh file',72,lambda:now-60)
        out = D.check_sources([source],now,{'au':(None,'no relevant manifest')})[0]
        self.assertEqual(out['status'],'warn')
        self.assertTrue(out['fresh'])
    def test_betfair_due_missing_is_dead(self):
        from pathlib import Path
        now = 1_800_000_000
        expected = {'known':True,'reason':'confirmed','meetings':[('2026-12-20','Track')],'odds_not_open':set()}
        with patch.object(D,'au_expected',return_value=expected), patch.object(D,'au_meeting_dir',return_value=Path('/nonexistent')), patch.object(D,'au_first_start',return_value=now+1800):
            src = next(s for s in D.build_sources(now,None) if s.domain == 'au' and s.name.startswith('Betfair 賠率'))
            self.assertEqual(D.check_sources([src],now,{'au':(True,'active')})[0]['status'], 'dead')
