"""EXP-20261227-05：核對關 S2 重播只郁到三個欄。check_s2_off.py <有 S2 嘅 features> <關 S2 嘅 features>"""
import sys
import pandas as pd

A, B = pd.read_csv(sys.argv[1]), pd.read_csv(sys.argv[2])
K = ["race_id", "horse_no"]
assert list(A) == list(B) and A[K].equals(B[K]), "名單或欄位唔同"
moved = {c for c in A.columns if not A[c].equals(B[c])}
assert moved == {"ability", "m_pace_perf", "f_pace_figure_score"}, f"郁咗嘅欄同預期唔同：{moved}"
d = (A["ability"] - B["ability"]).abs()
print("匹", len(A), "S2 有郁", int((d > 1e-9).sum()), "平均|差|", round(float(d.mean()), 4), "最大", round(float(d.max()), 3))
