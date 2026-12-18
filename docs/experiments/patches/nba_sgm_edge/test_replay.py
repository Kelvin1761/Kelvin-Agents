import importlib.util
from pathlib import Path
s=importlib.util.spec_from_file_location('edge_replay',Path(__file__).with_name('replay.py'))
m=importlib.util.module_from_spec(s); s.loader.exec_module(m)

def test_selection_role_distinct_and_threshold():
 def leg(name,edge,role):
  return {'key':(name,'pts',10.0),'p':.5+edge,'odds':2,'y':1,'role':role,'family':'pts'}
 games=[{'day':'2026-11-01','tag':'A_B','legs':[leg('a',.2,True),leg('b',.15,True),leg('c',.1,False),leg('c',.09,False),leg('d',.04,False)]}]
 slips,_,_=m.select(games,{'pts':1},.05)
 assert [x['key'][0] for x in slips[0]['legs']]==['a','c']
 assert slips[0]['odds']==4 and slips[0]['hit']==1

def test_summary_void_and_return():
 leg={'y':1,'p':.6,'odds':2,'fair':.5,'role':False,'family':'fg3m'}
 slips=[{'day':'a','hit':1,'odds':4,'legs':[leg,leg]},{'day':'a','hit':None,'odds':3,'legs':[]}]
 result=m.summary(slips,['a','b'])
 assert result['roi_product']==3 and result['unsettled']==1
 assert result['roi_x09']==2.6 and result['star_3']['n']==2
