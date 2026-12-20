from datetime import datetime, timezone, timedelta
import unittest
from consistency import inspect, fb

NOW = datetime(2026,12,20,tzinfo=timezone.utc)
class ConsistencyTest(unittest.TestCase):
    def test_duplicate_missing_extra_and_known_stop(self):
        p={'domain':'nba','updated_at':NOW.isoformat(),'tests':[
            {'key':'a','status':'stop','count':5,'minimum':5},
            {'key':'a','status':'stop','count':5,'minimum':5},
            {'key':'learn_new','status':'collecting','count':9,'minimum':5}]}
        out=inspect('nba',p,['a','b'],['a'],NOW)
        self.assertEqual(out['duplicate_key_values'],1)
        self.assertEqual(out['static_registry_keys_absent'],1)
        self.assertEqual(out['board_keys_outside_static_registry'],1)
        self.assertEqual(out['explicitly_stopped_registry_not_stopped_on_board'],0)
        self.assertEqual(out['dynamic_rows_timestamp_unverified'],1)
        self.assertEqual(out['collecting_at_or_above_displayed_minimum'],1)
    def test_stale_is_policy_not_proof_of_failure(self):
        p={'domain':'hkjc','updated_at':(NOW-timedelta(hours=fb.STALE_HOURS['hkjc']+1)).isoformat(),'tests':[]}
        self.assertTrue(inspect('hkjc',p,[],[],NOW)['board_stale_by_existing_policy'])
    def test_invalid_time_status_and_numbers(self):
        p={'domain':'au','updated_at':'bad','tests':[{'key':'a','status':'mystery','count':-1,'minimum':None}]}
        out=inspect('au',p,['a'],[],NOW)
        self.assertEqual(out['invalid_updated_at'],1)
        self.assertEqual(out['unknown_status_rows'],1)
        self.assertEqual(out['negative_numeric_fields'],1)
    def test_fresh_header_does_not_hide_stale_dynamic_rows(self):
        old=(NOW-timedelta(hours=fb.STALE_HOURS['nba']+1)).isoformat()
        p={'domain':'nba','updated_at':NOW.isoformat(),'rows_updated_at':old,'tests':[{'key':'learn_x','status':'collecting','count':1,'minimum':3}]}
        out=inspect('nba',p,[],[],NOW)
        self.assertFalse(out['board_stale_by_existing_policy'])
        self.assertTrue(out['dynamic_rows_stale_by_existing_policy'])

    def test_duplicate_json_fields_are_rejected_and_no_file_write(self):
        import tempfile
        from pathlib import Path
        from consistency import read_payload
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'au.json'
            path.write_text('{"domain":"au","tests":[],"tests":[]}')
            before=path.read_bytes()
            with self.assertRaises(ValueError):
                read_payload(path)
            self.assertEqual(path.read_bytes(),before)

    def test_external_ready_is_descriptive_not_a_failure(self):
        p={'domain':'au','updated_at':NOW.isoformat(),'tests':[{'key':'multi','status':'collecting','count':5,'minimum':5}]}
        out=inspect('au',p,['multi'],[],NOW,['multi'])
        self.assertEqual(out['of_those_using_external_ready_flag'],1)
        self.assertEqual(out['statuses']['collecting'],1)
