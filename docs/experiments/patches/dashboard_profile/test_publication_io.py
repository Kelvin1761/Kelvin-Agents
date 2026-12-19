import hashlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'Horse_Racing_Dashboard/backend'))
from services import nba_published_analysis as N
from publication_io import PublicationIOProbe


def fixture(root):
    folder = Path(root) / 'synthetic-day'
    snap = folder / '_prediction_snapshots' / 'synthetic'
    snap.mkdir(parents=True)
    files = {'Game_SYN_Full_Analysis.md': b'synthetic report',
             'Sportsbet_Odds_SYN.json': b'{"event_start_time":"2020-01-02T00:00:00+00:00"}',
             'Game_SYN_Full_Analysis.md.market_legs.json': b'{}',
             'nba_game_data_SYN.json': b'{}'}
    rows=[]
    for name, body in files.items():
        (snap/name).write_bytes(body)
        rows.append({'name':name,'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()})
    manifest={'sport':'nba','target_date':'2020-01-01','append_only':True,
              'snapshot_role':'production','created_at':'2020-01-01T00:00:00+00:00',
              'game_tags':['SYN'],'files':rows}
    (snap/'manifest.json').write_text(json.dumps(manifest))
    return folder,snap


class PublicationTests(unittest.TestCase):
    def test_same_result_observes_mutations_and_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder,snap=fixture(tmp)
            firewall=lambda report, odds, **kw: (True,[])
            t=types.SimpleNamespace(verified_published_reports=N.verified_published_reports,
                                    build_tracking=lambda: None)
            before=N.verified_published_reports(folder,'2020-01-01',firewall,all_publications=True)
            original_read=Path.read_bytes
            with PublicationIOProbe(t) as probe:
                result=t.verified_published_reports(folder,'2020-01-01',firewall,all_publications=True)
                self.assertEqual(result,before)
                (snap/'Game_SYN_Full_Analysis.md').write_bytes(b'changed')
                self.assertEqual(t.verified_published_reports(folder,'2020-01-01',firewall,all_publications=True),[])
            self.assertIs(Path.read_bytes,original_read)
            metrics=probe.snapshot()
            self.assertEqual(metrics['timings']['publication.total']['calls'],2)
            self.assertEqual(metrics['timings']['firewall.total']['calls'],1)
            self.assertGreater(metrics['timings']['publication.read_bytes.report']['calls'],0)
            self.assertNotIn('SYN',str(metrics))
            self.assertNotIn(tmp,str(metrics))
    def test_firewall_rejection_and_exception_match_uninstrumented(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder,_=fixture(tmp)
            t=types.SimpleNamespace(verified_published_reports=N.verified_published_reports,build_tracking=lambda:None)
            for firewall in (lambda *a,**kw:(False,[]), lambda *a,**kw: (_ for _ in ()).throw(ValueError('fixture'))):
                expected=N.verified_published_reports(folder,'2020-01-01',firewall)
                with PublicationIOProbe(t) as probe:
                    got=t.verified_published_reports(folder,'2020-01-01',firewall)
                self.assertEqual(expected,got)
                self.assertEqual(probe.snapshot()['timings']['firewall.total']['calls'],1)
    def test_tracking_and_sidecar_nested_category(self):
        m=types.SimpleNamespace()
        f=types.SimpleNamespace(nba_report_sidecar=lambda p: p.read_text())
        m.verified_published_reports=lambda *a,**kw: []
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'Game_SYN_Full_Analysis.md';p.write_text('abc')
            m.build_tracking=lambda: f.nba_report_sidecar(p)
            with PublicationIOProbe(m,f) as probe:
                self.assertEqual(m.build_tracking(),'abc')
            t=probe.snapshot()['timings']
            self.assertEqual(t['tracking.total']['calls'],1)
            self.assertEqual(t['sidecar_check.read_text.report']['calls'],1)

    def test_mutation_during_firewall_is_not_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder,snap=fixture(tmp)
            report=snap/'Game_SYN_Full_Analysis.md'
            def mutate(report_path, odds, **kw):
                report_path.write_bytes(b'changed during validation')
                return True,[]
            baseline=N.verified_published_reports(folder,'2020-01-01',mutate)
            report.write_bytes(b'synthetic report')
            t=types.SimpleNamespace(verified_published_reports=N.verified_published_reports,build_tracking=lambda:None)
            with PublicationIOProbe(t):
                actual=t.verified_published_reports(folder,'2020-01-01',mutate)
            self.assertEqual(actual,baseline)
            self.assertEqual(N.verified_published_reports(folder,'2020-01-01',lambda *a,**kw:(True,[])),[])

    def test_missing_source_stays_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder,snap=fixture(tmp)
            (snap/'Sportsbet_Odds_SYN.json').unlink()
            firewall=lambda *a,**kw:(True,[])
            t=types.SimpleNamespace(verified_published_reports=N.verified_published_reports,build_tracking=lambda:None)
            baseline=N.verified_published_reports(folder,'2020-01-01',firewall)
            with PublicationIOProbe(t) as probe:
                actual=t.verified_published_reports(folder,'2020-01-01',firewall)
            self.assertEqual(actual,baseline)
            self.assertEqual(actual,[])
            self.assertNotIn('firewall.total',probe.snapshot()['timings'])
