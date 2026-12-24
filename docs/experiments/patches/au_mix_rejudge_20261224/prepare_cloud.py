#!/usr/bin/env python3
"""EXP-20261224-61：砌上雲檔（冇馬名、冇 SP），對齊 v3 名單，並造自足 run.py。"""
import gzip, sys
from pathlib import Path
import pandas as pd

full, v3dir, out = map(Path, sys.argv[1:4])
out.mkdir(parents=True, exist_ok=True)
K = ["race_id", "horse_no"]
new, old = pd.read_csv(full / "features.csv.gz"), pd.read_csv(v3dir / "features.csv.gz")
lab = pd.read_csv(v3dir / "labels.csv.gz")
assert list(new.columns) == list(old.columns), "欄位唔同"
assert set(map(tuple, new[K].values)) == set(map(tuple, old[K].values)) and not new.duplicated(K).any(), "名單唔同"
new = new.set_index(K).loc[pd.MultiIndex.from_frame(old[K])].reset_index()[old.columns]   # 行次序跟 v3
new.to_csv(out / "features_local.csv.gz", index=False)
m = new.drop(columns="horse").merge(lab[K + ["finish_pos"]], on=K, how="left", validate="one_to_one")
assert m["date"].max() <= "2026-11-23"
n = 3
size = -(-len(m) // n)
for i in range(n):
    m.iloc[i * size:(i + 1) * size].to_csv(out / f"au_rows_{i}.csv", index=False)
src = (Path(__file__).resolve().parent.parent / "au_tabicl_20261222/run_tabicl.py").read_text(encoding="utf-8")
body, tail = src.split('\nif __name__ == "__main__":\n')
(out / "run.py").write_text(body + f'''
if __name__ == "__main__":
    import pandas as _pd
    _d = _pd.concat([_pd.read_csv(f"/content/au_rows_{{i}}.csv") for i in range({n})], ignore_index=True)
    _d[["race_id", "horse_no", "finish_pos"]].to_csv("/content/labels.csv", index=False)
    _d.drop(columns="finish_pos").to_csv("/content/features.csv.gz", index=False)
    raise SystemExit(main(["--features", "/content/features.csv.gz", "--labels", "/content/labels.csv", "--out", "/content/pred.csv"]))
''', encoding="utf-8")
a, b = new["ability"], old["ability"]
print("匹", len(m), "場", m.race_id.nunique(), "分變咗", int((abs(a - b) > 1e-6).sum()), "平均|差|", round(float(abs(a - b).mean()), 4))
