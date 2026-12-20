import unittest
from snapshot_inventory import names_match

class TestNames(unittest.TestCase):
    def test_exact_identity_and_no_duplicate(self):
        rows = [{'n':1,'name':'One'}, {'n':2,'name':'Two'}]
        self.assertTrue(names_match(rows, [{'horse_no':1,'horse_name':'ONE'}, {'horse_no':2,'horse_name':'Two'}]))
        self.assertFalse(names_match(rows, [{'horse_no':1,'horse_name':'One'}]))
        self.assertFalse(names_match(rows, [{'horse_no':1,'horse_name':'One'}, {'horse_no':1,'horse_name':'One'}]))
        self.assertFalse(names_match(rows, [{'horse_no':2,'horse_name':'One'}, {'horse_no':1,'horse_name':'Two'}]))

    def test_manifest_and_file_hash(self):
        import hashlib, json, tempfile
        from pathlib import Path
        from snapshot_inventory import seal_manifest
        with tempfile.TemporaryDirectory() as root:
            meeting = Path(root) / '2026-11-01 Track Race 1-1'; meeting.mkdir()
            body = {'files':[{'name':'Race_1_Auto_Scoring.csv', 'bytes': 3,
                              'sha256': hashlib.sha256(b'abc').hexdigest()}], 'recommendations': []}
            sig = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False).encode()).hexdigest()
            folder = meeting / ('20261101T010000.000000+0000-' + sig[:12]); folder.mkdir()
            meta = dict(body, domain='au', event_id=meeting.name, append_only=True,
                        schema_version='wong-choi-prediction-snapshot/v1', created_at='2026-11-01T01:00:00+00:00', signature=sig)
            (folder / 'manifest.json').write_text(json.dumps(meta))
            (folder / 'Race_1_Auto_Scoring.csv').write_bytes(b'abc')
            seal = seal_manifest(meeting, folder)
            self.assertEqual(seal.verified('Race_1_Auto_Scoring.csv'), b'abc')
            (folder / 'Race_1_Auto_Scoring.csv').write_bytes(b'xyz')
            with self.assertRaises(ValueError):
                seal.verified('Race_1_Auto_Scoring.csv')
            meta['event_id'] = 'wrong'
            (folder / 'manifest.json').write_text(json.dumps(meta))
            with self.assertRaises(ValueError):
                seal_manifest(meeting, folder)
