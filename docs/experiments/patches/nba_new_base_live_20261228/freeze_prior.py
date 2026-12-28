"""EXP-20261224-47 試上線 ①：凍結往季檔 —— 2025-26 逐場、2002–2025 季場數、30 隊 ESPN id（全部係開季前已有嘅公開數據）。

用法（要 pandas＋pyarrow，例如 nba-model-20261224/venv）：
  python -I freeze_prior.py <hoopR 資料夾> <repo> <輸出資料夾（資料根，同樹檔一齊）> [--force]
篩法 = build27 load()（往季 ≥40 場先算正式球隊、有上場、常規賽＋季後賽）；career = build27 嘅 range(2002, 2026)。
寫 <輸出資料夾>/new_base_prior_2026.npz，再將 sha256 寫入 repo nba_engine/new_base_model.json 嘅 prior。
只讀 hoopR；唔讀 2026-27 季任何嘢。
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("hoopr"), ap.add_argument("repo"), ap.add_argument("out"), ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    import pandas as pd
    sys.path.insert(0, str(Path(a.repo) / ".agents/skills/nba"))
    import nba_new_base_features as F

    def load(y):
        frame = pd.read_parquet(Path(a.hoopr) / f"player/player_box_{y}.parquet")
        return F.normalize([F.from_hoopr(r) for r in frame.to_dict("records")], y, min_team_games=40)

    rows = load(2026)
    career = Counter()
    for y in range(2002, 2026):
        career.update(r["athlete_id"] for r in load(y))
    teams = {}
    for r in rows:
        if teams.setdefault(r["team_abbreviation"], r["team_id"]) != r["team_id"]:
            raise SystemExit(f"{r['team_abbreviation']} 有兩個 team_id")
    if len(teams) != 30 or len(set(teams.values())) != 30:
        raise SystemExit(f"正式球隊唔係 30 隊：{sorted(teams)}")
    meta = dict(exp=F.EXP, season=2026, career_seasons=[2002, 2025], source="hoopR player_box", rows=len(rows))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    final, tmp = out / "new_base_prior_2026.npz", out / "new_base_prior_2026.npz.tmp"
    if final.exists() and not a.force:
        raise SystemExit(f"{final} 已存在（要覆蓋先加 --force）")
    with open(tmp, "wb") as fh:
        np.savez_compressed(fh, **F.prior_arrays(rows, dict(career), teams, meta))
    os.replace(tmp, final)
    sha = sha256(final)
    path = Path(a.repo) / ".agents/skills/nba/nba_engine/new_base_model.json"
    man = json.loads(path.read_text(encoding="utf-8"))
    man["prior"] = {"file": final.name, "sha256": sha}
    path.write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    back, back_career, back_teams, _ = F.load_prior(final)            # 讀返一次（經 sha 檢查）
    assert len(back) == len(rows) and back_career == dict(career) and back_teams == teams
    same = lambda r: json.dumps({**r, "starter": F._starter(r["starter"])}, sort_keys=True)  # noqa: E731  NaN 都對得上
    assert all(same(x) == same(y) for x, y in zip(back, rows)), "往季檔讀返出嚟同寫入唔一樣"
    print(json.dumps({"file": str(final), "sha256": sha, "rows_2025_26": len(rows), "career_players": len(career),
                      "teams": teams, "dates": [rows[0]["date"], rows[-1]["date"]] if rows else None}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
