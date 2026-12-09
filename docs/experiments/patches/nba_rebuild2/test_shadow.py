import copy,unittest
from audit import cutoff,timestamp
from shadow import shadow_leg,weights,pick_events

class ShadowTest(unittest.TestCase):
 def setUp(self):
  self.roster=[{'player_id':'a','minutes_m3':30.,'minutes_interval':[25.,35.],'pts_per_min':.7,'attempts_per_min':{'two':.25,'three':.15,'ft':.1},'conversion':{'two':.5,'three':.36,'ft':.8}}, {'player_id':'b','minutes_m3':20.,'minutes_interval':[15.,25.],'pts_per_min':.5,'attempts_per_min':{'two':.2,'three':.2,'ft':.1},'conversion':{'two':.5,'three':.36,'ft':.8}}]
  self.leg={'player_id':'a','team':'X','line':19.5,'p_final':.53,'over':1.9,'under':1.9,'nb_k':10.}; self.attempts={'two':50.,'three':35.,'ft':20.}; self.c='2026-10-27T10:00:00+00:00'
 def test_shares_and_probability(self):
  for t in self.attempts: self.assertAlmostEqual(sum(weights(self.roster,t).values()),1.)
  r=shadow_leg(self.leg,self.roster,[],self.c,self.attempts,True,roster_complete=True)
  self.assertAlmostEqual(r['market_no_vig'],.5)
  self.assertEqual(r['p_shots'],r['p_injury'])
  self.assertTrue(all(0<=r[k]<=1 for k in ('p_season','p_shots','p_injury')))
 def test_late_and_missing_timestamp_injection(self):
  events=[{'player_id':'b','status':'active','observed_at':'2026-10-27T09:59:00+00:00'}]
  base=shadow_leg(self.leg,self.roster,events,self.c,self.attempts,True,roster_complete=True)
  injected=events+[{'player_id':'b','status':'out','observed_at':'2026-10-27T10:00:00.000001+00:00'},{'player_id':'a','status':'out'}]
  self.assertEqual(base,shadow_leg(self.leg,self.roster,injected,self.c,self.attempts,True,roster_complete=True))
  ontime=events+[{'player_id':'b','status':'out','observed_at':self.c}]
  result=shadow_leg(self.leg,self.roster,ontime,self.c,self.attempts,True,roster_complete=True)
  self.assertGreater(result['p_injury'],base['p_injury'])
  for t in self.attempts:self.assertAlmostEqual(sum(weights(self.roster,t,{'b'}).values()),1.)
 def test_missing_no_implicit_m3(self):
  roster=copy.deepcopy(self.roster); del roster[0]['minutes_m3']
  r=shadow_leg(self.leg,roster,[],self.c,self.attempts,True,roster_complete=True)
  self.assertIsNone(r['p_season']); self.assertIn('missing_m3_minutes_or_interval',r['missing_reasons'])
 def test_unverified_roster(self):
  r=shadow_leg(self.leg,self.roster,[],self.c,self.attempts,True)
  self.assertIsNotNone(r['p_season']); self.assertIsNone(r['p_shots']); self.assertIn('roster_completeness_unverified',r['missing_reasons'])
 def test_unverified_injuries(self):
  r=shadow_leg(self.leg,self.roster,[],self.c,self.attempts,False,roster_complete=True)
  self.assertIsNone(r['p_injury']); self.assertIn('injury_snapshot_not_verified',r['missing_reasons'])
 def test_cutoff_dst(self):
  self.assertEqual(cutoff('2026-10-28').isoformat(),'2026-10-27T10:00:00+00:00')
  self.assertEqual(cutoff('2026-07-28').isoformat(),'2026-07-27T11:00:00+00:00')
  self.assertIsNone(timestamp('2026-10-27T09:00:00'))
 def test_ambiguous_events(self):
  with self.assertRaises(ValueError): pick_events([{'player_id':'b','status':'out','observed_at':self.c},{'player_id':'b','status':'active','observed_at':self.c}],self.c)
if __name__=='__main__': unittest.main()
