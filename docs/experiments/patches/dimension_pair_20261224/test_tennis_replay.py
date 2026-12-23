import importlib.util
from pathlib import Path

spec=importlib.util.spec_from_file_location('tennis_replay',Path(__file__).with_name('tennis_replay.py'))
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)


def pair(i,day,a,b,winner):
    base={'tour':'ATP','match_date':day,'surface':'hard','tournament_level':'ATP_250','round':'R32','format':'BO3','source_provider':'jeff_sackmann','canonical_event_key':None,'opponent_elo':None}
    return [dict(base,id=i,provider_match_id=f'{i}-winner',player_id=a,opponent_id=b,won=int(winner==a)),dict(base,id=i+1,provider_match_id=f'{i}-loser',player_id=b,opponent_id=a,won=int(winner==b))]


def test_future_history_does_not_change_earlier_rows():
    rows=pair(1,'2021-01-01',1,2,1)+pair(3,'2021-08-01',1,2,2)+pair(5,'2021-08-02',1,2,1)
    before=m.replay(rows[:4],{}, {})[0]
    assert before==m.replay(rows,{}, {})[0][:len(before)]


def test_match_outcome_cannot_change_own_features():
    rows=pair(1,'2021-01-01',1,2,1)+pair(3,'2021-08-01',1,2,2)
    before=m.replay(rows,{}, {})[0][0]
    rows[-2]['won'],rows[-1]['won']=rows[-1]['won'],rows[-2]['won']
    after=m.replay(rows,{}, {})[0][0]
    assert {k:v for k,v in before.items() if k.startswith('z_')}=={k:v for k,v in after.items() if k.startswith('z_')}
    assert before['y']!=after['y']


def test_same_day_not_visible():
    rows=pair(1,'2021-08-01',1,2,1)+pair(3,'2021-08-01',1,3,3)
    r=m.replay(rows,{}, {})[0]
    assert all(x['z_form_n90_gap']==0 for x in r)


def test_future_or_same_day_record_with_early_created_timestamp_is_excluded():
    history={1: [dict(pair(1,'2021-08-01',1,2,1)[0], created_at='2021-07-01T00:00:00Z'),
                 dict(pair(3,'2021-08-02',1,3,1)[0], created_at='2021-07-01T00:00:00Z')]}
    p=m.payload(history,1,2,'2021-08-01','hard','ATP_250','R32',{}, {})
    assert p['_n90']==0
    assert p['fatigue']['rest_days'] is None


def test_side_assignment_does_not_depend_on_winner():
    rows=pair(3,'2021-08-01',1,2,1)
    first=m.replay(rows,{}, {})[0][0]
    rows[0]['won'],rows[1]['won']=rows[1]['won'],rows[0]['won']
    second=m.replay(rows,{}, {})[0][0]
    assert first['y'] == 1-second['y']
    assert {k:v for k,v in first.items() if k.startswith('z_')} == {k:v for k,v in second.items() if k.startswith('z_')}
