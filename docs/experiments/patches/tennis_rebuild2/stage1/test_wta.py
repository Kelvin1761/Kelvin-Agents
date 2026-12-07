import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import wta
from datetime import date
from wta import valid_date, devig, candidates

class WTATest(unittest.TestCase):
    def test_date_boundary(self):
        self.assertTrue(valid_date('20231231'))
        for x in ('20240101','20260101','bad','20171231'):
            self.assertFalse(valid_date(x))
    def test_loader_filters_future_before_accessing_other_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A later row lacks every modelling field: accessing it would fail.
            for year in range(2018, 2024):
                Path(tmp, f'{year}_wta.csv').write_text('tourney_date\n20240101\n20260101\n')
            with patch.object(wta, 'TML', Path(tmp)):
                matches, counts = wta.read_tml()
            self.assertEqual(matches, [])
            self.assertEqual(counts['dated_rows'], 0)
    def test_devig(self):
        p=devig(1.5,3.0)
        self.assertAlmostEqual(p,2/3)
        self.assertAlmostEqual(devig(3,1.5),1-p)
        with self.assertRaises(ValueError): devig(1,2)
    def test_match_date_and_names(self):
        m={'date':date(2023,1,2),'surface':'Hard','score':((6,4),(6,3)), 'raw':{'winner_name':'Iga Swiatek','loser_name':'Coco Gauff'}}
        row={'Date':'2023-01-03','Winner':'Swiatek I.','Loser':'Gauff C.','Surface':'Hard','W1':'6','L1':'4','W2':'6','L2':'3','W3':'','L3':''}
        self.assertEqual(len(candidates(row,[m])[0]),1)
        row['Date']='2023-01-04'; self.assertFalse(candidates(row,[m])[0])
        row['Date']='2023-01-03'; row['Winner']='Swiatek A.'; self.assertFalse(candidates(row,[m])[0])
        row['Winner']='Swiatek I.'; row['W1']='7'; self.assertFalse(candidates(row,[m])[0])
if __name__=='__main__': unittest.main()
