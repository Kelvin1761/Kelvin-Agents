"""EXP-20261226-12：由正式引擎分逐匹拎走兩項速度加減分（全程速度 S2、頭馬時間速度）。strip_speed.py <features> <components> <out>"""
import sys
import pandas as pd

F, C = pd.read_csv(sys.argv[1]), pd.read_csv(sys.argv[2])
K, S = ["race_id", "horse_no"], ["full_time_speed_feature", "winning_time_speed_feature"]
assert F[K].equals(C[K]) and (F["ability"] - C["ability_score"]).abs().max() < 1e-3
PARTS = ["pure_7d_score", "wet_form_feature", "draw_feature", "old_horse_feature", "trainer_residual_feature", "people_prize_feature", "lpos_adj", *S]
assert (C["ability_score"] - C[PARTS].fillna(0).sum(axis=1)).abs().max() < 1e-3, "加減分加唔返總分"
take = C[S].fillna(0).sum(axis=1)
F["ability"] = (F["ability"] - take).round(4)
F.to_csv(sys.argv[3], index=False)
print("匹", len(F), "有郁", int((take.abs() > 1e-9).sum()), "平均|差|", round(float(take.abs().mean()), 4), "最大", round(float(take.abs().max()), 3))
