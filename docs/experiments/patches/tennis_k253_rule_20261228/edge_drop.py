"""K253 ⑤：11 月每日「模型有優勢」約 14.8 場，12 月上半跌到約 6.9 場——邊個定價改動令到？只列證據，唔改任何嘢。

用法：
  python3 edge_drop.py --db <tennis_wc.db> [--repo <repo 根目錄，列 git 改動>] [--out 檔.json]

逐日（主要賽事＝props.match_tier，同每日頁一樣）：
  priced      有 prop_tracker 行嘅場
  complete    有一行過數據完整度（雙方發球 profile 可用＋質素 ≥0.65）
  value       complete 入面有 is_value 行（精選玩法＋formal profile）——即每日頁「模型有優勢」
  value_any   唔理完整度，有 is_value 行
  raw_pass    a 邊（記分行一定寫）用而家嘅門檻計 raw−fair 過唔過 value 測試（反事實；門檻以前改過就唔準，見 note）
  stripped    raw_pass 但 is_value=0 嘅場；原因由定價證據：quality_ok=False、fallback.used、冇 p_a
  disagreement 每個玩法 a 邊 |model_prob_raw − market_prob_fair| 平均（模型有冇向市場靠攏）
  p_a_missing 定價證據 replay_inputs.p_a 係 None 嘅場（冇勝算預測 → 好多玩法唔定價）
  evidence_keys 定價證據頂層同 replay_inputs 嘅鍵；第一次出現嘅日子 = 定價 code 改動嘅指紋
  model_markers predictions.pricing_json 入面 model 嘅版本欄（elo_version／elo_code／feature_set_version）第一次出現日
另外：三段時期平均、轉折日（前後 7 日平均差最大）、--repo 有就列 11-20 至 12-06 改過定價／模型檔嘅 git commit（唯讀 git log）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter, defaultdict

from _ro import dump, has_table, open_ro

PERIODS = (("11-06 至 11-30", "2026-11-06", "2026-11-30"),
           ("12-01 至 12-13", "2026-12-01", "2026-12-13"),
           ("12-14 至 12-21", "2026-12-14", "2026-12-21"))
WATCH_PATHS = ("tennis-wong-choi/src/tennis_wc/pricing", "tennis-wong-choi/src/tennis_wc/model",
               "tennis-wong-choi/src/tennis_wc/store/evidence.py", "tennis-wong-choi/src/tennis_wc/select/featured.py")


def _json(text):
    try:
        value = json.loads(text) if text else None
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def build(conn, since: str, until: str) -> dict:
    from tennis_wc.pricing.families import family_for_market, is_value_selection, value_profile
    from tennis_wc.pricing.props import BETTABLE_TIERS, match_tier
    from tennis_wc.select import featured

    if not has_table(conn, "prop_tracker"):
        raise SystemExit("缺 prop_tracker")
    tier_cache: dict = {}
    days: dict = defaultdict(lambda: {"priced": set(), "complete": set(), "value": set(), "value_any": set(),
                                      "raw_pass": set(), "stripped": set(), "strip_reasons": Counter(),
                                      "p_a_missing": set(), "dis": defaultdict(list), "value_by_family": Counter(),
                                      "low_tier_priced": set()})
    first_key: dict = {}
    for r in conn.execute("""
            SELECT p.match_id, p.match_date, p.market_key, p.is_value, p.decimal_odds, p.edge, p.ev,
                   p.model_prob_raw, p.blended_prob, p.market_prob_fair, p.pricing_evidence_json,
                   m.player_a_id, m.player_b_id
            FROM prop_tracker p JOIN matches m ON m.id = p.match_id
            WHERE p.match_date BETWEEN ? AND ? ORDER BY p.match_date""", (since, until)):
        mid, day = int(r["match_id"]), r["match_date"]
        if mid not in tier_cache:
            tier_cache[mid] = match_tier(conn, mid)[0]
        d = days[day]
        if tier_cache[mid] not in BETTABLE_TIERS:
            d["low_tier_priced"].add(mid)
            continue
        d["priced"].add(mid)
        evidence = _json(r["pricing_evidence_json"]) or {}
        for k in list(evidence) + [f"replay_inputs.{k}" for k in (evidence.get("replay_inputs") or {})]:
            first_key.setdefault(k, day)
        family = family_for_market(r["market_key"] or "")
        complete = (featured.data_complete(r["pricing_evidence_json"], (r["player_a_id"], r["player_b_id"]))
                    and (featured._live_quality(r["pricing_evidence_json"]) or 0.0) >= featured.MIN_DATA_QUALITY)
        if complete:
            d["complete"].add(mid)
        is_value = (r["is_value"] == 1 and family in featured.FAMILIES and featured.meets_formal_profile(
            r["market_key"], r["model_prob_raw"], r["blended_prob"], r["decimal_odds"],
            featured._live_quality(r["pricing_evidence_json"]), r["edge"], r["ev"]))
        if is_value:
            d["value_any"].add(mid)
            d["value_by_family"][family] += 1
            if complete:
                d["value"].add(mid)
        replay = evidence.get("replay_inputs") or {}
        if "p_a" in replay and replay.get("p_a") is None:
            d["p_a_missing"].add(mid)
        raw, fair, odds = r["model_prob_raw"], r["market_prob_fair"], r["decimal_odds"]
        try:
            raw, fair, odds = float(raw), float(fair), float(odds)
        except (TypeError, ValueError):
            continue
        d["dis"][family].append(abs(raw - fair))
        if family in featured.FAMILIES and is_value_selection(raw, fair, odds, value_profile(r["market_key"] or "")):
            d["raw_pass"].add(mid)
            if r["is_value"] != 1:
                d["stripped"].add(mid)
                fallback = evidence.get("fallback") or {}
                if replay.get("quality_ok") is False:
                    d["strip_reasons"]["quality_ok=False（質素 <0.65 或者級別唔係 TOUR／CHALLENGER）"] += 1
                if isinstance(fallback, dict) and fallback.get("used"):
                    d["strip_reasons"]["fallback.used（發球 profile 唔可用，用 closed form）"] += 1
                if "p_a" in replay and replay.get("p_a") is None:
                    d["strip_reasons"]["冇 p_a"] += 1
                if replay.get("quality_ok") is not False and not (isinstance(fallback, dict) and fallback.get("used")):
                    d["strip_reasons"]["證據講唔到（例如 win_a_set b 邊、首盤勝方冇 hold）"] += 1

    table = []
    for day in sorted(days):
        d = days[day]
        table.append({"day": day, **{k: len(d[k]) for k in ("priced", "complete", "value", "value_any", "raw_pass",
                                                             "stripped", "p_a_missing", "low_tier_priced")},
                      "strip_reasons": dict(d["strip_reasons"]), "value_by_family": dict(d["value_by_family"]),
                      "disagreement": {f: round(sum(v) / len(v), 4) for f, v in sorted(d["dis"].items()) if v}})

    def mean(rows, key):
        vals = [r[key] for r in rows]
        return round(sum(vals) / len(vals), 2) if vals else None

    periods = []
    for label, a, b in PERIODS:
        rows = [r for r in table if a <= r["day"] <= b]
        fam_dis = defaultdict(list)
        for r in rows:
            for f, v in r["disagreement"].items():
                fam_dis[f].append(v)
        periods.append({"period": label, "days": len(rows),
                        **{f"{k}_per_day": mean(rows, k) for k in ("priced", "complete", "value", "value_any",
                                                                   "raw_pass", "stripped", "p_a_missing")},
                        "disagreement": {f: round(sum(v) / len(v), 4) for f, v in sorted(fam_dis.items())}})
    turning = []
    for i in range(7, len(table) - 6):
        before = sum(r["value"] for r in table[i - 7:i]) / 7
        after = sum(r["value"] for r in table[i:i + 7]) / 7
        turning.append({"day": table[i]["day"], "value_before_7d": round(before, 2), "value_after_7d": round(after, 2),
                        "drop": round(before - after, 2)})
    turning.sort(key=lambda x: -x["drop"])

    markers: dict = {}
    if has_table(conn, "predictions"):
        for r in conn.execute("""SELECT m.match_date, p.feature_set_version, p.pricing_json FROM predictions p
                                 JOIN matches m ON m.id = p.match_id WHERE m.match_date BETWEEN ? AND ?
                                 ORDER BY m.match_date""", (since, until)):
            model = ((_json(r["pricing_json"]) or {}).get("pricing") or {}).get("model") or {}
            for k in ("elo_version", "elo_code"):
                if k in model:
                    markers.setdefault(f"model.{k}={model[k]}", r["match_date"])
            markers.setdefault(f"feature_set_version={r['feature_set_version']}", r["match_date"])
            for k in model:
                markers.setdefault(f"model key {k}", r["match_date"])
    return {"window": [since, until], "periods": periods, "turning_points": turning[:5], "days": table,
            "evidence_keys_first_seen": dict(sorted(first_key.items(), key=lambda x: x[1])),
            "model_markers_first_seen": dict(sorted(markers.items(), key=lambda x: x[1])),
            "note": ("raw_pass 用而家嘅 value 門檻；如果門檻喺期內改過，反事實會偏。"
                     "evidence／model 第一次出現日只係指紋，要同 git commit 對先算證據；呢個腳本唔改任何嘢。")}


def git_changes(repo: str, since: str, until: str) -> list[dict]:
    cmd = ["git", "-C", repo, "log", f"--since={since}", f"--until={until}", "--date=iso-strict",
           "--format=%H%x09%ad%x09%s", "--", *WATCH_PATHS]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        return [{"error": str(exc)}]
    rows = []
    for line in out.splitlines():
        sha, when, subject = (line.split("\t", 2) + ["", ""])[:3]
        files = subprocess.run(["git", "-C", repo, "show", "--name-only", "--format=", sha],
                               capture_output=True, text=True).stdout.split()
        rows.append({"commit": sha[:10], "at": when, "subject": subject,
                     "files": [f for f in files if f.startswith(WATCH_PATHS)]})
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--since", default="2026-11-06")
    ap.add_argument("--until", default="2026-12-21")
    ap.add_argument("--repo")
    ap.add_argument("--git-since", default="2026-11-20")
    ap.add_argument("--git-until", default="2026-12-06")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    conn = open_ro(args.db)
    try:
        result = build(conn, args.since, args.until)
    finally:
        conn.close()
    if args.repo:
        result["git_changes"] = git_changes(args.repo, args.git_since, args.git_until)
    dump(result, args.out)
    for p in result["periods"]:
        print(f"{p['period']}：{p['days']} 日｜有盤 {p['priced_per_day']}｜資料齊 {p['complete_per_day']}｜"
              f"有優勢 {p['value_per_day']}（唔理資料 {p['value_any_per_day']}）｜反事實過門檻 {p['raw_pass_per_day']}｜"
              f"被剷 {p['stripped_per_day']}｜冇 p_a {p['p_a_missing_per_day']}")


if __name__ == "__main__":
    main()
