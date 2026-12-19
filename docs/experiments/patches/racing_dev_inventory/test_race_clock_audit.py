from datetime import datetime, timezone
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import race_clock_audit as m


def t(hour):return datetime(2026,11,1,hour,tzinfo=timezone.utc)


class Seal:
    def __init__(self,completed=t(2)):
        self.created=t(1);self.completed=completed
        self.files={'Race_1_Auto_Scoring.csv':{'sha256':'a'*64},
                    'Race_Start_Times.json':{'sha256':'b'*64},
                    'Race_Start_Times.sealed.json':{'sha256':'c'*64}}
    def verified(self,name):
        if name not in self.files:raise KeyError(name)
        return b'synthetic timetable'


class RaceClockTests(unittest.TestCase):
    def test_only_dev_identities_and_dont_filter_results(self):
        base=[{'date':'2026-11-01','meeting':'2026-11-01 X Race 1-2','race':1,'rows':[{'pos':1}]},
              {'date':'2026-11-01','meeting':'2026-11-01 X Race 1-2','race':2,'rows':[{'pos':999}]}]
        first=m.identities(base,expected_races=2,expected_days=1)
        base[0]['rows']=[];base[1]['rows']=[{'pos':'ignored'}]
        self.assertEqual(first,m.identities(base,expected_races=2,expected_days=1))
        base[1]['race']=1
        with self.assertRaises(ValueError):m.identities(base,expected_races=2,expected_days=1)
        base[1]['date']='2026-12-01'
        with self.assertRaises(ValueError):m.identities(base,expected_races=2,expected_days=1)

    def test_receipt_matched_missing_conflict_and_io(self):
        raw=b'fake manifest';ident='wc:au:prediction:'+hashlib.sha256(raw).hexdigest()[:24]
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td,patch.dict(m.os.environ,{'WONGCHOI_CONTROL_STATE_ROOT':td}):
            self.assertEqual(m.receipt_status(Path('meeting'),Path('manifest'),raw,t(1)),'unexamined_store_unavailable')
            folder=Path(td)/'evidence/records/prediction';folder.mkdir(parents=True)
            self.assertEqual(m.receipt_status(Path('meeting'),Path('manifest'),raw,t(1)),'missing')
            record=folder/(m.quote(ident,safe='._-')+'.json');record.write_text('{}')
            with patch.object(m,'_registered',return_value=None):
                self.assertEqual(m.receipt_status(Path('meeting'),Path('manifest'),raw,t(1)),'matched')
            with patch.object(m,'_registered',side_effect=FileNotFoundError(ident)):
                self.assertEqual(m.receipt_status(Path('meeting'),Path('manifest'),raw,t(1)),'unexamined_io')
            with patch.object(m,'_registered',side_effect=FileNotFoundError('/unavailable')):
                self.assertEqual(m.receipt_status(Path('meeting'),Path('manifest'),raw,t(1)),'unexamined_io')
            with patch.object(m,'_registered',side_effect=m.EvidenceConflictError('synthetic')):
                self.assertEqual(m.receipt_status(Path('meeting'),Path('manifest'),raw,t(1)),'conflict')
            record.unlink();record.symlink_to(Path(td)/'other')
            self.assertEqual(m.receipt_status(Path('meeting'),Path('manifest'),raw,t(1)),'conflict')

    def test_sealed_source_missing_invalid_partial_and_valid(self):
        seal=Seal();manifest={'created_at':t(1).isoformat()}
        with patch.object(m,'_verify_racing_timetable',return_value=True),patch.object(m,'sealed_race_times',return_value=(t(4),t(3))):
            self.assertEqual(m.timetable(m.prepare_timetable(seal,manifest),manifest,1),('validated_source_consistency',t(4),t(3)))
        with patch.object(m,'_verify_racing_timetable',return_value=False):
            self.assertEqual(m.prepare_timetable(seal,manifest)[0],'partial_unverified')
        with patch.object(m,'_verify_racing_timetable',side_effect=ValueError('hash')):
            self.assertEqual(m.prepare_timetable(seal,manifest)[0],'invalid_timetable')
        with patch.object(m,'_verify_racing_timetable',side_effect=ValueError('source_hash_mismatch')):
            self.assertEqual(m.prepare_timetable(seal,manifest)[0],'source_hash_conflict')
        seal.files.pop('Race_Start_Times.json')
        self.assertEqual(m.prepare_timetable(seal,manifest)[0],'missing_source')

    def test_time_boundaries(self):
        self.assertEqual(m.compare_clock(t(2),t(3)),'before')
        self.assertEqual(m.compare_clock(t(3),t(3)),'late_or_equal')
        self.assertEqual(m.compare_clock(None,t(3)),'missing')
        self.assertEqual(m.compare_clock(t(3),None),'unexamined')
        self.assertEqual(m.compare_clock(datetime(2026,1,1),t(3)),'unexamined')

    def test_roster_only_aggregate_and_no_score_or_witness_reads(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            root=Path(td);name='2026-11-01 X Race 1-2';(root/name).mkdir()
            snapshot=root/name/'fake';snapshot.mkdir()
            keys=[('2026-11-01',name,1),('2026-11-01',name,2)]
            seal=Seal(completed=t(3))
            # Exact per-meeting manifest is bounded-read, score contents never opened.
            def read(path):
                assert Path(path).name=='manifest.json'
                return b'{}'
            with patch.object(m,'select_meeting',return_value=('selected',snapshot,t(1),t(3))), \
                 patch.object(m,'seal_manifest',return_value=seal),patch.object(m,'bounded_regular_read',side_effect=read), \
                 patch.object(m,'receipt_status',return_value='matched'), \
                 patch.object(m,'prepare_timetable',return_value=('validated_source_consistency',b'x')), \
                 patch.object(m,'timetable',side_effect=[('validated_source_consistency',t(4),t(3)),('missing_sealed',None,None)]):
                out=m.audit(keys,root,include_races=True)
            self.assertEqual(out['dev_races'],2)
            self.assertEqual(out['independent_witness'],'unexamined_mixed_scope')
            self.assertEqual(out['counts']['completion_vs_cutoff__late_or_equal'],2)
            self.assertEqual(out['counts']['score_manifest__declared_unread'],1)
            self.assertEqual(out['counts']['score_manifest__missing'],1)
            self.assertEqual(out['counts']['completion_vs_start__before'],1)
            self.assertEqual(out['counts']['completion_vs_start__unexamined'],1)
            self.assertNotIn('rows',str(out))

    def test_missing_conflict_and_unexamined_not_conflated(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            root=Path(td);name='2026-11-01 X Race 1-1';keys=[('2026-11-01',name,1)]
            self.assertEqual(m.audit(keys,root)['counts']['selection__meeting_missing'],1)
            (root/name).mkdir();(root/'Archive'/name).mkdir(parents=True)
            self.assertEqual(m.audit(keys,root)['counts']['selection__meeting_conflict'],1)
            (root/'Archive'/name).rmdir()
            with patch.object(m,'select_meeting',return_value=('unexamined_archive_offline',None,None,None)):
                self.assertEqual(m.audit(keys,root)['counts']['selection__unexamined_archive_offline'],1)

if __name__=='__main__':unittest.main()
