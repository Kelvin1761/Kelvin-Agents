"""EXP-20261224-47：只用 11 月 dev 日對數。目標日只讀賽程，候選取各隊之前十場近況。

python parity.py <repo> <hoopR> <feat.2027.csv> <pred27.npz> <輸出目錄> --days D1 D2 D3 D4 D5 [...] [--espn]
--espn 用生產 ESPN 既有快取。兩種來源都只讀，逐欄同 build27 比，逐條尾機率同 pred27 比。
"""
import argparse
import csv
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dev_inputs import HOLDOUT, feature_rows, parquet_dates, prediction_rows

STATS = ("PTS", "REB", "AST", "FG3M")
SCHEDULE_COLUMNS = ("game_date", "game_id", "season_type", "home_id", "home_abbreviation", "away_id", "away_abbreviation")


def tails(p):
    return np.cumsum(p[::-1])[::-1][1:]


def require_complete_history(source):
    if source["games_without_meta"] or source.get("games_missing_box", 0):
        raise SystemExit(f"歷史資料不完整，不能對數：{source}")


def require_paired_days(info, pidx, variant):
    paired_days = {d for d, pid, _ in info if (d, pid) in pidx}
    if len(paired_days) < 5:
        raise SystemExit(f"{variant} 實際有配對預測不足五日：{sorted(paired_days)}")


def candidates(games, history, canonical_team):
    out = {}
    for game in games:
        if game["season_type"] not in (2, 3):
            continue
        for side, opp in (("home", "away"), ("away", "home")):
            tid = game[f"{side}_id"]
            abbr = canonical_team(game[f"{side}_abbreviation"])
            roster = history.roster.get((tid, history.year), ())
            for pid in sorted({pid for past in roster for pid in past}):
                last = history.logs.get(pid)
                if not last or last[-1]["team"] != abbr:
                    continue
                row = dict(athlete_id=pid, team_id=tid, team_abbreviation=abbr,
                           opponent_team_id=game[f"{opp}_id"], home=side == "home",
                           season_type=game["season_type"], pos=history.last_pos(pid))
                if pid in out and out[pid] != row:
                    raise ValueError(f"賽程互相矛盾：{pid}")
                out[pid] = row
    return out


def main():
    ap = argparse.ArgumentParser()
    for k in ("repo", "hoopr", "feat", "pred", "out"):
        ap.add_argument(k)
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--espn", action="store_true")
    a = ap.parse_args()
    days = sorted(set(a.days))
    if len(days) < 5 or any(d in HOLDOUT or not "2026-11-01" <= d <= "2026-11-30"
                            or date.fromisoformat(d).isoformat() != d for d in days):
        raise SystemExit("--days 要最少 5 日、喺 2026-11-01..11-30、唔可以係留底日")
    sys.path.insert(0, str(Path(a.repo) / ".agents/skills/nba"))
    import nba_new_base_features as F
    from nba_engine import new_base

    prior, career, teams, _ = F.load_prior()
    model = new_base.load_model()
    def hoopr_history(day):
        frame = parquet_dates(Path(a.hoopr) / "player/player_box_2027.parquet", "game_date", before=day)
        return F.normalize([F.from_hoopr(r) for r in frame.to_dict("records")], 2027, team_ids=teams.values())

    mine, source = {}, {}
    for day in days:
        games = parquet_dates(Path(a.hoopr) / "schedule/nba_schedule_master.parquet", "game_date",
                              days={day}, columns=list(SCHEDULE_COLUMNS)).to_dict("records")
        if not games:
            raise SystemExit(f"{day} 缺賽程")
        if a.espn:
            date_to = (date.fromisoformat(day) - timedelta(days=1)).strftime("%m/%d/%Y")
            raw, source[day] = F.espn_records("2026-27", date_to, offline=True)
            require_complete_history(source[day])
            current = F.normalize(raw, 2027, team_ids=teams.values())
            if day == days[-1]:
                ref = {(r["game_id"], r["athlete_id"]): r for r in hoopr_history(day)}
                espn = {(r["game_id"], r["athlete_id"]): r for r in current}
                counts = Counter(c for key in espn.keys() & ref.keys() for c in espn[key]
                                 if espn[key][c] != ref[key][c])
                source[day]["history_vs_hoopr"] = {"paired": len(espn.keys() & ref.keys()),
                                                   "espn_only": len(espn.keys() - ref.keys()),
                                                   "hoopr_only": len(ref.keys() - espn.keys()),
                                                   "different_values": dict(counts)}
        else:
            current = hoopr_history(day)
            source[day] = {"source": "hoopR", "before": day}
        (_, group), = F.walk(prior + current, 2027, career, [day],
                            lambda _, h: candidates(games, h, F.canonical_team_abbr))
        mine.update({(day, pid): value for pid, value in group.items()})
    columns, features = feature_rows(a.feat, days=set(days))
    cols = columns[2:]
    if not cols or set(cols) != set(model.columns):
        raise SystemExit("feat CSV 欄同模型唔同")
    want = {(r["date"], int(r["player_id"])): r for r in features}
    z = prediction_rows(a.pred, STATS, set(days))
    pidx = {(str(d), int(p)): i for i, (d, p) in enumerate(zip(z["date"], z["player_id"]))}

    keys = sorted(set(want) | set(mine))
    rows, cells, batch, info = [], [], [], []
    col_bad, missing = Counter(), Counter()
    for day, pid in keys:
        f, why = mine.get((day, pid), (None, "not_in_prior_roster"))
        w = want.get((day, pid))
        row = {"date": day, "player_id": pid}
        if f is None or w is None or (day, pid) not in pidx:
            status = (f"missing:{why}" if w is not None and f is None else
                      f"extra_vs_build27:{why or 'features_present'}" if w is None else "no_pred27_row")
            missing[status] += 1
            rows.append({**row, "status": status})
            continue
        rebuilt = {c: ("%.5g" % f[c]) if isinstance(f[c], float) else str(f[c]) for c in cols}
        bad = [c for c in cols if rebuilt[c] != w[c]]
        cells.extend((day, pid, c, rebuilt[c], w[c]) for c in bad)
        col_bad.update(bad)
        batch += [f, {c: int(w[c]) if w[c].lstrip("-").isdigit() else float(w[c]) for c in cols}]
        info.append((day, pid, bad))
    require_paired_days(info, pidx, "pregame")
    dists = model.distributions(batch)
    p_new, p_csv = [], []
    for i, (day, pid, bad) in enumerate(info):
        j = pidx[day, pid]
        errors = [max(float(np.abs(tails(dists[k][s]) - tails(z[s][j].astype(np.float64))).max())
                      for s in STATS) for k in (2 * i, 2 * i + 1)]
        p_new.append(errors[0])
        p_csv.append(errors[1])
        rows.append(dict(date=day, player_id=pid, status="ok", n_feature_mismatch=len(bad), mismatched=";".join(bad),
                         p_new_vs_pred27=errors[0], p_csv_vs_pred27=errors[1]))
    def quantiles(values):
        return {k: float(np.quantile(values, x)) for k, x in (("p50", .5), ("p95", .95), ("max", 1))}
    groups = {"位置": {"z_usage_posg", "z_usage_posc"},
              "缺陣": {"z_minutes_missed", "z_minutes_vacated", "z_minutes_vacpos"}}
    groups["對手及節奏"] = {c for c in cols if c.startswith(("z_opp_", "z_pace_", "z_rest_opp"))}
    groups["球員近況及賽程"] = set(cols).difference(*groups.values())
    group_counts = {g: {"columns": len(cc), "mismatch_cells": sum(col_bad[c] for c in cc),
                        "affected_players": sum(bool(cc.intersection(bad)) for _, _, bad in info)}
                    for g, cc in groups.items()}
    per_day = Counter(day for day, _, _ in info)
    summary = {"days": days, "source": source, "model": model.model_id, "compared": len(info),
               "feature_groups": group_counts, "paired_per_day": dict(per_day), "all_102_exact": sum(not bad for _, _, bad in info),
               "build27_rows": len(want), "missing_or_extra": dict(missing), "columns_mismatch": dict(col_bad),
               "p_new_vs_pred27_tail_abs": quantiles(p_new), "p_csv_vs_pred27_tail_abs": quantiles(p_csv)}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    names = ["date", "player_id", "status", "n_feature_mismatch", "mismatched", "p_new_vs_pred27", "p_csv_vs_pred27"]
    with (out / "parity_rows.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, names)
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["date"], r["player_id"])))
    with (out / "parity_feature_cells.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(("date", "player_id", "feature", "rebuilt", "reference"))
        writer.writerows(cells)
    rendered = json.dumps(summary, ensure_ascii=False, indent=2)
    (out / "parity_summary.json").write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
