import unittest
from morning import summarize, snapshot_log

class TestMorning(unittest.TestCase):
    def test_latest_missing_does_not_erase_earlier_priced_evidence(self):
        m={'state':'partial','operations':[{'detail':{'source_payload':{'steps':[
            {'step':'odds-snapshot','meeting':'A','status':'partial','races':4},
            {'step':'odds-snapshot','meeting':'A','status':'missing','races':0},
            {'step':'outcome','status':'partial','reasons':['odds_missing']}]}}}]}
        r=summarize([m])[0]
        self.assertEqual(r['latest_odds']['A']['status'],'missing')
        self.assertEqual(r['ever_partial_or_ok'],['A'])
        self.assertEqual(r['outcomes'][0]['reasons'],['odds_missing'])
    def test_log_day_filter_and_no_price_contents(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x';p.write_text('[2026-12-19T10:00:00+11:00] [odds-snapshot] missing {"meeting":"2026-12-19 X","races":0,"price":99}\n[2026-12-20T10:00:00+11:00] [odds-snapshot] ok {"meeting":"2026-12-20 X"}\n')
            out=snapshot_log(p)
            self.assertEqual(out['counts']['entries'],1)
            self.assertNotIn('price',out['entries'][0])
