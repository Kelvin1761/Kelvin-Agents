import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import joint_lock2
from hkjc_racing_engine.scoring import to_display_scale
from hkjc_racing_engine.renderer import ensure_verdict

def horses(nums, values):
 return {str(n):{'python_auto':{'ability_score_raw':v,'ability_score':round(to_display_scale(v),2)}} for n,v in zip(nums,values)}
def ranking(h):
 return [int(x['horse_number']) for x in ensure_verdict({'horses':h})['ranking']]
def test_ties_at_boundaries_and_inside():
 for values in ([10,9,8,8,6,5,4],[10,9,9,7,6,5,4],[10,9,8,7,6,5,5]):
  h=horses(range(1,8),values); before=ranking(h); j=horses(range(1,8),range(1,8)); joint_lock2.apply_lock2(h,j); assert ranking(h)==before

def test_display_tie_and_numeric_tiebreak():
 nums=[1,3,10,2,5,6,7]; h=horses(nums,[80,79,78.0001,78,77,76,75]); assert h['10']['python_auto']['ability_score']==h['2']['python_auto']['ability_score']; j=horses(nums,[80,79,40,40,30,20,10]); joint_lock2.apply_lock2(h,j); assert ranking(h)==[1,3,2,10,5,6,7]

def test_short():
 for size in (0,1,2):
  h=horses(range(1,size+1),range(size,0,-1)); before=ranking(h); joint_lock2.apply_lock2(h,h); assert ranking(h)==before

def test_missing_baseline_raw_skips_entire_race():
 import copy
 h=horses(range(1,8),[10,9,8,7,6,5,4]); h['2']['python_auto'].pop('ability_score_raw')
 before=copy.deepcopy(h); j=horses(range(1,8),range(1,8))
 joint_lock2.apply_lock2(h,j)
 assert h == before

def test_live_activation_recorded_only_once(tmp_path):
 marker = tmp_path / 'activation.json'
 joint_lock2.register_live_activation('2026-12-13', marker, enabled=False, live=True)
 assert not marker.exists()
 joint_lock2.register_live_activation('2026-12-13', marker, enabled=True, live=True)
 joint_lock2.register_live_activation('2026-12-20', marker, enabled=True, live=True)
 import json
 assert json.loads(marker.read_text())['joint_lock2_post_live'] == '2026-12-13'
