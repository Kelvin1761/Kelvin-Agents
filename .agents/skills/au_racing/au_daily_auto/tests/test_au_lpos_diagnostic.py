from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / 'au_wong_choi_auto/scripts'))
sys.path.insert(0, str(BASE / 'au_daily_auto'))
from au_lpos_diagnostic import diagnose

NOW = datetime(2026, 12, 18, 2, tzinfo=timezone.utc)


def fixture():
    page = {'event_id':123, 'day':'2026-12-18', 'venue':'Venue', 'race':1,
            'fetched_at':(NOW-timedelta(minutes=1)).isoformat(),
            'runners':[{'name':'A','number':1}, {'name':'B','number':2}]}
    logic = {'race_analysis':{'race_number':1,'date':'2026-12-18','venue':'Venue'}, 'horses':{
        '1':{'horse_name':'A','horse_number':1,'python_auto':{'lpos_status':'ok','lpos_avg4':.1}},
        '2':{'horse_name':'B','horse_number':2,'python_auto':{'lpos_status':'no_history'}}}}
    args = {'expected_event_id':123, 'race_day':'2026-12-18', 'venue':'Venue', 'race_number':1,
            'scored_at':NOW, 'sealed_at':NOW+timedelta(minutes=1), 'jump_at':NOW+timedelta(hours=1)}
    return page, logic, args


def test_observed_status_does_not_claim_ingestion_or_mutate_inputs():
    page, logic, args = fixture(); original = deepcopy((page,logic,args))
    result = diagnose(page, logic, **args)
    assert result['code'] == 'observed_status_only'
    assert result['counts']['status_ok'] == 1 and result['counts']['no_history'] == 1
    assert result['counts']['exact_runner_matches'] == 2
    assert (page,logic,args) == original
    assert 'A' not in str(result) and '123' not in str(result)


@pytest.mark.parametrize('kind,code', [('absent','missing_page'), ('event','page_identity_mismatch'),
    ('no_id','unknown_event_id'), ('late','page_time_or_shape_invalid'), ('naive','unknown_time'),
    ('postjump','invalid_time_order'), ('badlogic','logic_identity_mismatch'),
    ('runner','runner_match_unverified'), ('duplicate','runner_match_unverified'), ('status','status_unverified')])
def test_missing_or_conflicting_evidence_is_not_proven(kind,code):
    page, logic, args = fixture()
    if kind == 'absent': page = None
    elif kind == 'event': page['event_id'] = 124
    elif kind == 'no_id': args['expected_event_id'] = None
    elif kind == 'late': page['fetched_at'] = NOW.isoformat()
    elif kind == 'naive': args['scored_at'] = NOW.replace(tzinfo=None)
    elif kind == 'postjump': args['sealed_at'] = args['jump_at']
    elif kind == 'badlogic': logic['race_analysis']['race_number'] = 2
    elif kind == 'runner': page['runners'][0]['number'] = 10
    elif kind == 'duplicate': page['runners'].append(dict(page['runners'][0]))
    elif kind == 'status': logic['horses']['1']['python_auto']['lpos_avg4'] = float('nan')
    assert diagnose(page, logic, **args)['code'] == code
