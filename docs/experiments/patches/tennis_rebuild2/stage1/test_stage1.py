import random
import unittest
from datetime import date, timedelta
from kernel import hold, tiebreak, distribution
from run import History, predict, score_raw, name_key, walk_forward

class Stage1Tests(unittest.TestCase):
    def test_known_symmetric_probabilities(self):
        self.assertAlmostEqual(hold(.5),.5)
        self.assertAlmostEqual(tiebreak(.5,.5,0),.5)
        self.assertAlmostEqual(tiebreak(.65,.65,0),.5)
        d=distribution(.65,.65)
        self.assertAlmostEqual(sum(d.values()),1,places=12)
        self.assertAlmostEqual(sum(p for (a,b,_,_),p in d.items() if a>b),.5,places=12)
        self.assertTrue(all(max(a,b)==2 and min(a,b)<=1 for a,b,_,_ in d))
    def test_mirror_and_tiebreak_first_server(self):
        self.assertAlmostEqual(tiebreak(.72,.58,0),1-tiebreak(.58,.72,1),places=12)
        a=distribution(.72,.58); b=distribution(.58,.72)
        for (sa,sb,ga,gb),p in a.items(): self.assertAlmostEqual(p,b[(sb,sa,gb,ga)],places=12)
    def test_tiebreak_against_independent_point_simulation(self):
        rng=random.Random(46); pa,pb=.72,.59; wins=0; n=30000
        for _ in range(n):
            a=b=point=0
            while max(a,b)<7 or abs(a-b)<2:
                server=0 if point==0 or (point-1)//2%2==1 else 1
                p=pa if server==0 else 1-pb
                if rng.random()<p: a+=1
                else: b+=1
                point+=1
            wins+=a>b
        self.assertLess(abs(wins/n-tiebreak(pa,pb,0)),.01)

    def test_as_of_and_surface(self):
        h=History(); d=date(2023,1,2)
        m={'date':d,'surface':'Hard','w':'1','l':'2','wp':(70,100),'lp':(50,100)}
        before=predict(h,'1','2','Hard',d)
        # Predictions for a whole day are taken before any same-day updates.
        self.assertEqual(before,predict(h,'1','2','Hard',d))
        h.update(m)
        after=predict(h,'1','2','Hard',d+timedelta(days=1))
        self.assertGreater(after[0],before[0]); self.assertLess(after[1],before[1])
    def test_walk_forward_ignores_future_and_same_day(self):
        d=date(2023,1,2)
        def match(day, won):
            return {'date':day,'surface':'Hard','w':'1','l':'2',
                    'wp':(won,100),'lp':(55,100)}
        base=match(d,70); later=match(d+timedelta(days=1),80)
        same=match(d,80)
        initial=list(walk_forward([base]))[0][1:]
        self.assertEqual(initial,list(walk_forward([later,base]))[0][1:])
        self.assertEqual(initial,list(walk_forward([same,base]))[1][1:])
        self.assertNotEqual(initial,list(walk_forward([base,later]))[1][1:])

    def test_names_and_score(self):
        self.assertEqual(name_key('Giron M.',True),name_key('Marcos Giron'))
        self.assertEqual(score_raw('7-6(10) 6-3'),((7,6),(6,3)))
        self.assertIsNone(score_raw('6-3 RET'))

if __name__=='__main__': unittest.main()
