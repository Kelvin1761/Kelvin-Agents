import unittest
from r3 import choose, evaluate, grouped_ci

class FrozenProtocolTests(unittest.TestCase):
    def test_select_only_highest_edge_and_strict_threshold(self):
        row={'residual':.5,'market':.5,'prices':{'Max':(2.2,2.4),'PS':(2.,2.),'B365':None}}
        self.assertEqual(choose(row,'residual','Max'),1)
        self.assertIsNone(choose(row,'residual','PS'))
        self.assertIsNone(choose(row,'residual','B365'))
        row['prices']['PS']=(2.04,2.)
        self.assertIsNone(choose(row,'residual','PS'))

    def test_settlement_and_missing_price(self):
        rows=[{'date':'2022-03-01','residual':.6,'market':.5,'prices':{'Max':(2.,2.2),'PS':(1.9,2.1),'B365':None}},
              {'date':'2022-03-08','residual':.4,'market':.5,'prices':{'Max':(2.,2.2),'PS':(1.9,2.1),'B365':(1.8,2.)}}]
        strategies=evaluate(rows)['strategies']
        max_bets=strategies['residual_select_Max_settle_Max']
        self.assertEqual(max_bets['settled'],2)
        self.assertAlmostEqual(max_bets['roi']['estimate'],0.)
        b365=strategies['residual_select_Max_settle_B365']
        self.assertEqual((b365['selected'],b365['settled'],b365['missing_price']),(2,1,1))
        self.assertEqual(b365['roi']['estimate'],-1.)
        self.assertIsNone(grouped_ci([],[],1))

if __name__=='__main__': unittest.main()
