"""核對 `au_hypothesis_forward` 建議 diff：同一批合成場次行晒所有 arm。

用法：python3 呢個檔 <repo 根> <輸出.json> <on|off>；改前改後、開同關各行一次，再用 cmp 比。
"""
import sys, json, random, tempfile
from pathlib import Path
root=Path(sys.argv[1]); blended=sys.argv[3]=='on'
sys.path[:0]=[str(root/'.agents/skills/au_racing/au_wong_choi_auto/tests'), str(root/'.agents/skills/au_racing/au_wong_choi_auto/scripts'),
              str(root/'.agents/skills/shared_racing/race_reflector/scripts')]
import test_au_hypothesis_forward as T, unified_reflector_core as core
from au_racing_engine.renderer import render_race_csv
F=T.F; F.learning_sealed_extract.validate_sealed_extract=lambda *a,**k:(True,None,{'observed_at':'x'}); work=Path(tempfile.mkdtemp())
rng=random.Random(11); res={}
class Core(T.FakeCore):
    def load_structured_results(self,*a): return {1:{"results":[{"horse_no":i,"placing":i,"odds":"4"} for i in range(1,self.n+1)],"scratched_horse_numbers":[]}}
    def load_prediction_rows(self,d,platform): return core.prediction_rows_from_csvs([self.csv])
total=0
for k in range(60):
    n=rng.randint(4,14); horses={}
    for i in range(1,n+1):
        raw=round(rng.uniform(45,75),4); d=round(rng.uniform(-5,5),4)
        s=round(raw+d,4) if blended else raw
        fs={f:round(rng.uniform(40,80),2) for f in ("jockey_score","trainer_score","trial_score","preparation_score")}
        a={"ability_score":s,"rank":i,"feature_scores":fs,"preparation_cycle":{"days_since_last_run":rng.choice((7,20,45,100,""))}}
        if blended: a.update(model_blend_delta=d,model_blend_p=.1)
        horses[str(i)]={"horse_number":str(i),"horse_name":f"H{i}","jockey":"J","trainer":"T","python_auto":a,"_data":{"track_stats_line":rng.choice(("3:0-0-0","4:1-1-0")),"form_quality_runs":[{"distance":rng.choice((1200,1600))}],
          "fg_trials":[{"date":"2026-11-20","finish_pos":rng.randint(1,10),"starters":10}],"fg_last_formal_date":""}}
    logic={"race_analysis":{"race_number":1,"distance":"1200m","track_profile":{"venue":"Randwick"}},"horses":horses}
    m=work/'2026-12-01 Randwick Race 1-8'; m.mkdir(exist_ok=True); snap=work/'snap'; snap.mkdir(exist_ok=True)
    (snap/'Race_1_Logic.json').write_text(json.dumps(logic)); p=snap/'Race_1_Auto_Scoring.csv'; p.write_text(render_race_csv(logic))
    (snap/"manifest.json").write_text('{"files": []}'); c=Core(snap); c.n=n; c.csv=p
    for arm in F.ARMS.values():
        try: races,info=F.collect_meeting(arm,m,c,F.load_frozen(arm))
        except Exception as e: races,info=[repr(type(e).__name__)],{}
        total+=sum(isinstance(r,dict) for r in races)
        res[f"{k}|{arm.id}"]=[races,info.get("skipped_races")]
Path(sys.argv[2]).write_text(json.dumps(res,sort_keys=True,default=str)); print(root.name,sys.argv[3],"有效場次×arm",total,{a.split('|')[1]:sum(isinstance(r,dict) for k,v in res.items() if k.endswith(a.split('|')[1]) for r in v[0]) for a in res if a.startswith('0|')})
