import unittest
from datetime import date
from retirement_history import flag, first_round, pair_retirements

class TestRetirementHistory(unittest.TestCase):
    def test_window_and_strict_first_round(self):
        d=date.fromisoformat
        events=[(d('2022-01-01'),'x'),(d('2022-01-10'),'y'),(d('2022-01-11'),'z')]
        self.assertEqual(flag(events,'x',d('2022-01-31'),d('2022-01-10')),1)
        self.assertEqual(flag(events,'x',d('2022-02-01'),d('2022-01-10')),0)
        self.assertEqual(flag(events,'y',d('2022-01-12'),d('2022-01-10')),0)
        self.assertEqual(flag(events,'z',d('2022-01-11'),d('2022-01-12')),0)
    def test_missing_first_round(self):
        m={'date':date(2022,1,5),'odds':{'Tournament':'X','Location':'Y'}}
        self.assertIsNone(first_round(m,[]))
    def test_pair_requires_ret_and_played_score(self):
        source={'tourney_date':'20220103','winner_name':'Laslo Djere','loser_name':'Corentin Moutet',
                'surface':'Hard','score':'4-6 7-5 3-0 RET','loser_id':'42'}
        row={'Comment':'Retired','_date':date(2022,1,5),'Winner':'Djere L.','Loser':'Moutet C.',
             'Surface':'Hard','W1':'4','L1':'6','W2':'7','L2':'5','W3':'','L3':''}
        events,counts=pair_retirements([row],[source])
        self.assertEqual(events,[(date(2022,1,5),'42')])
        row['W1']=row['L1']=row['W2']=row['L2']=''
        self.assertEqual(pair_retirements([row],[source])[0],[])
    def test_walkover_excluded(self):
        self.assertEqual(pair_retirements([{'Comment':'Walkover'}],[])[0],[])

if __name__=='__main__': unittest.main()
