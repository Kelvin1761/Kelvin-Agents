import copy
import math
import numpy as np
import screen
import tails


def sample():
    return [dict(day=f'2026-11-{d:02}', gid=str(d), pid=str(i), sd20=1+i,
                 PTS=dict(y=float(i+d%3), mu=4.+i, var=7.+i, rate=.3))
            for d in range(1, 5) for i in range(1, 6)]


def test_expanding_candidate_matches_original_and_ignores_future():
    rows=sample(); predictions=tails.predict(copy.deepcopy(rows))
    old=screen.candidate(copy.deepcopy(rows))
    scored=[tails.tail_record(r,max(1,math.ceil(r['PTS']['mu']))) for r in predictions]
    result=tails.summary(scored)
    assert np.isclose(result['delta'],old['delta'])
    assert np.allclose(result['delta_ci'],old['ci'])
    changed=copy.deepcopy(rows)
    for r in changed:
        if r['day']=='2026-11-04': r['PTS']['y']=1000
    later=tails.predict(changed)
    assert [(r['oldk'],r['newk']) for r in predictions] == [(r['oldk'],r['newk']) for r in later]


def test_summary_daily_cluster_and_calibration():
    rec=[['a',.4,.2,.7,.8,1],['a',.6,.5,.4,.5,0],['b',.3,.5,.6,.4,1]]
    result=tails.summary(rec)
    assert result['n']==3 and result['days']==2
    assert np.isclose(result['delta'],(.2+.5+.5-.4-.6-.3)/3)
    assert np.isclose(result['actual'],2/3)
    assert result['delta_ci'][0] <= result['delta'] <= result['delta_ci'][1]
