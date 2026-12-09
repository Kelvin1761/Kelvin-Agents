import unittest
import pandas as pd
import stage1_minutes2 as m

class PriorOnly(unittest.TestCase):
    def test_current_and_future_boxes_do_not_change_features(self):
        rows=[]
        for day in range(1,7):
            for team,opp,pid,home in [(1,2,11,'home'),(2,1,22,'away')]:
                rows.append(dict(date=pd.Timestamp(f'2025-01-{day:02}'),game_id=day,team_id=team,opponent_team_id=opp,athlete_id=pid,season=2025,MIN=20+day,PTS=20+day,starter=True,did_not_play=False,pre_MIN=20.,pre_rest_days=0,home_away=home))
        f=pd.DataFrame(rows); x=m.build(f); changed=f.copy(); mask=changed.date>=pd.Timestamp('2025-01-04')
        changed.loc[mask,'MIN']=2.; changed.loc[mask,'PTS']=99.; changed.loc[mask,'starter']=False;changed.loc[mask,'did_not_play']=True
        y=m.build(changed); cols=['a']+m.EXTRA
        pd.testing.assert_frame_equal(x.loc[x.date<=pd.Timestamp('2025-01-04'),cols].reset_index(drop=True),y.loc[y.date<=pd.Timestamp('2025-01-04'),cols].reset_index(drop=True))

if __name__=='__main__':unittest.main()
