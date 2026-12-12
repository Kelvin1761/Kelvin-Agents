import sys
from unittest.mock import patch
sys.path.insert(0,'.agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests')
from test_nonwriting_score_replay import fixture, auto
from hkjc_racing_engine import joint_lock2, foreign_shadow, foreign_scored

def test_validation_neutral_rollback_with_lock2(tmp_path):
 path, logic = fixture(tmp_path)
 runner=auto.HKJCAutoOrchestrator(path)
 original_validate=auto.validate_logic_data
 def neutral(horses,*a,**kw): pass
 def invalid_foreign(horses,*a,**kw): horses['1']['test_foreign_invalid']=True
 def validate(data):
  if any(h.get('test_foreign_invalid') for h in data['horses'].values()): return ['forced foreign validation failure']
  return original_validate(data)
 with patch.object(joint_lock2,'ENABLED',True), patch.object(auto,'_get_profile_scraper',return_value=None), patch.object(foreign_scored,'FOREIGN_SCORE_LIVE',False), patch.object(foreign_scored,'build',return_value={}), patch.object(auto,'validate_logic_data',side_effect=validate):
  with patch.object(foreign_shadow,'apply',side_effect=neutral): expected=runner.score_logic_data(path,logic)
  with patch.object(foreign_shadow,'apply',side_effect=invalid_foreign): actual=runner.score_logic_data(path,logic)
 assert actual is not None and expected is not None
 assert actual['horses']==expected['horses']
 assert actual['python_auto_verdict']['ranking']==expected['python_auto_verdict']['ranking']

def test_j1_failure_preserves_complete_off_result(tmp_path):
 path, logic = fixture(tmp_path)
 runner=auto.HKJCAutoOrchestrator(path)
 with patch.object(joint_lock2,'ENABLED',False), patch.object(auto,'_get_profile_scraper',return_value=None):
  expected=runner.score_logic_data(path,logic)
 with patch.object(joint_lock2,'ENABLED',True), patch.object(auto,'_get_profile_scraper',return_value=None), patch.object(joint_lock2,'apply_j1',side_effect=ValueError('j1 failure')):
  actual=runner.score_logic_data(path,logic)
 assert actual == expected

def test_lock2_exception_restores_off_result(tmp_path):
 path, logic = fixture(tmp_path)
 runner=auto.HKJCAutoOrchestrator(path)
 with patch.object(joint_lock2,'ENABLED',False), patch.object(auto,'_get_profile_scraper',return_value=None):
  expected=runner.score_logic_data(path,logic)
 with patch.object(joint_lock2,'ENABLED',True), patch.object(auto,'_get_profile_scraper',return_value=None), patch.object(joint_lock2,'apply_lock2',side_effect=ValueError('reorder failure')):
  assert runner.score_logic_data(path,logic) == expected

def test_on_validation_failure_does_not_use_neutral_fallback(tmp_path):
 path, logic = fixture(tmp_path)
 runner=auto.HKJCAutoOrchestrator(path)
 with patch.object(joint_lock2,'ENABLED',False), patch.object(auto,'_get_profile_scraper',return_value=None):
  expected=runner.score_logic_data(path,logic)
 original=auto.validate_logic_data
 calls=[]
 def validate(data):
  calls.append(1)
  return ['invalid ON'] if len(calls) == 3 else original(data)
 with patch.object(joint_lock2,'ENABLED',True), patch.object(auto,'_get_profile_scraper',return_value=None), patch.object(auto,'validate_logic_data',side_effect=validate):
  actual=runner.score_logic_data(path,logic)
 assert actual == expected
 assert len(calls) == 3
