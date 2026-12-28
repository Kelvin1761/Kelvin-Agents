#!/usr/bin/env python3
"""AU 試閘兩臂（T1/T2）＋人造地（S1）正式評估腳本（只讀，唔改評分、唔開 holdout）。

底（主判）= 現行正式排名（混合分 `base_mix`）；診斷另報純引擎底（`base_engine`）。
對每隻有提供 dump 嘅候選臂：
  mix_cand_ability = base_mix_ability + (cand_engine_ability - base_engine_ability)
再用：
  1. `au_logloss_ruler.evaluate(..., version="v2", nnull=N)`
  2. `market_ruler.evaluate(..., price_key="sp")`（如有 bsp 亦報 `--price bsp`）
  3. Holm 多重比較（分母固定 = 3：T1、T2、S1；跳過／缺臂 p 當 1.0）

用法：
  python3 docs/experiments/patches/au_dimpit_candidates_20261228/eval_candidates.py \\
    --base-engine BASE.json \\
    --base-mix MIX.json_or_csv \\
    --cand-t1 T1.json --cand-t2 T2.json --cand-s1 S1.json \\
    --out OUT.json [--nnull 200] [--with-bsp]
"""
from __future__ import annotations

import argparse
import csv
import json
import runpy
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
AU_SCRIPTS = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
SHARED_SCRIPTS = REPO / ".agents/skills/shared_racing/scripts"
for p in (AU_SCRIPTS, SHARED_SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import au_logloss_ruler as R  # noqa: E402
import market_ruler as M  # noqa: E402

holm = runpy.run_path(str(REPO / "docs/experiments/patches/dim_confirm_20261226/judge.py"))["holm"]

HOLDOUT_AFTER = "2026-11-23"
FAMILY = ("T1", "T2", "S1")
LABELS = {
    "T1": "試閘名次比例（WC_AU_TRIAL_PLACE_FRAC_CAND）",
    "T2": "試閘備戰密度＋日數（WC_AU_TRIAL_RECENCY_CAND）",
    "S1": "人造地往績／初轉（WC_AU_SYNTH_CAND）",
}


def _check_dev_only(races: list[dict], name: str) -> None:
    bad = sorted({str(r.get("date") or "") for r in races if str(r.get("date") or "") > HOLDOUT_AFTER})
    if bad:
        raise SystemExit(f"{name} 含有 holdout 日期（>{HOLDOUT_AFTER}）：{bad[:5]}；拒絕執行")


def _load_races(path: Path, name: str) -> list[dict]:
    if path.suffix.lower() == ".csv":
        grouped: dict[tuple[str, str, int], list[dict]] = defaultdict(list)
        with path.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("finish_pos") in (None, ""):
                    continue
                rid = str(row["race_id"]).split("|")
                key = (str(row["date"]), rid[1], int(rid[2]))
                grouped[key].append({
                    "n": int(row["horse_no"]),
                    "pos": int(float(row["finish_pos"])),
                    "ability": float(row["ability"]),
                })
        races = [
            {"date": d, "meeting": mt, "race": rn, "rows": sorted(rows, key=lambda x: x["n"])}
            for (d, mt, rn), rows in grouped.items()
        ]
    else:
        races = json.loads(path.read_text(encoding="utf-8"))["races"]
    _check_dev_only(races, name)
    return R.eligible(races)


def _index_races(races: list[dict]) -> dict[tuple[str, str, int], dict]:
    return {(str(r["date"]), str(r["meeting"]), int(r["race"])): r for r in races}


def _build_mix_pair(base_mix: list[dict], base_eng: list[dict], cand_eng: list[dict]):
    """對齊三份場次，計算 `mix_cand = base_mix + (cand_eng - base_eng)`。"""
    bm = _index_races(base_mix)
    be = _index_races(base_eng)
    ce = _index_races(cand_eng)
    common = sorted(set(bm) & set(be) & set(ce))
    out_bm, out_mc, out_be, out_ce = [], [], [], []
    changed_runners = 0
    total_runners = 0
    for key in common:
        rm, rb, rc = bm[key], be[key], ce[key]
        mb = {int(x["n"]): float(x["ability"]) for x in rb["rows"]}
        mc = {int(x["n"]): float(x["ability"]) for x in rc["rows"]}
        if set(mb) != set(mc):
            continue
        rows_bm, rows_mc, rows_be, rows_ce = [], [], [], []
        for x in rm["rows"]:
            n = int(x["n"])
            if n not in mb:
                continue
            delta = mc[n] - mb[n]
            total_runners += 1
            if abs(delta) > 1e-9:
                changed_runners += 1
            rb_row = next(r for r in rb["rows"] if int(r["n"]) == n)
            rc_row = next(r for r in rc["rows"] if int(r["n"]) == n)
            rows_bm.append({**rb_row, "ability": float(x["ability"])})
            rows_mc.append({**rb_row, "ability": float(x["ability"]) + delta})
            rows_be.append(rb_row)
            rows_ce.append(rc_row)
        if sum(r["pos"] <= 3 for r in rows_bm) < 3 or not any(r["pos"] == 1 for r in rows_bm):
            continue
        meta = {"date": key[0], "meeting": key[1], "race": key[2]}
        out_bm.append({**meta, "rows": rows_bm})
        out_mc.append({**meta, "rows": rows_mc})
        out_be.append({**meta, "rows": rows_be})
        out_ce.append({**meta, "rows": rows_ce})
    return out_bm, out_mc, out_be, out_ce, changed_runners, total_runners


def _market_summary(base: list[dict], cand: list[dict], price_key: str) -> dict:
    try:
        res = M.evaluate(base, cand, price_key=price_key, since=R.CLEAN_SINCE)
        paired = res.get("paired") or {}
        gap = paired.get("gap_change") or {}
        return {
            "price": price_key,
            "common_races": res.get("common_races", 0),
            "verdict": paired.get("verdict"),
            "win_delta": (paired.get("win") or {}).get("dll_per_race"),
            "win_ci": (paired.get("win") or {}).get("ci"),
            "top3_delta": (paired.get("top3") or {}).get("dll_per_race"),
            "gap_change": gap.get("dll_per_race"),
            "gap_ci": gap.get("ci"),
            "closer_to_market": gap.get("closer_to_market"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"price": price_key, "error": f"{type(exc).__name__}: {exc}"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-engine", required=True)
    ap.add_argument("--base-mix", required=True)
    ap.add_argument("--cand-t1")
    ap.add_argument("--cand-t2")
    ap.add_argument("--cand-s1")
    ap.add_argument("--nnull", type=int, default=200)
    ap.add_argument("--with-bsp", action="store_true")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    base_eng = _load_races(Path(args.base_engine), "base_engine")
    base_mix = _load_races(Path(args.base_mix), "base_mix")
    cands = {"T1": args.cand_t1, "T2": args.cand_t2, "S1": args.cand_s1}

    arms: dict[str, dict] = {}
    p_values: dict[str, float] = {}
    for arm in FAMILY:
        path = cands[arm]
        if not path:
            arms[arm] = {"label": LABELS[arm], "skipped": True}
            p_values[arm] = 1.0
            continue
        cand_eng = _load_races(Path(path), arm)
        bm, mc, be, ce, changed, total = _build_mix_pair(base_mix, base_eng, cand_eng)
        if not bm:
            arms[arm] = {"label": LABELS[arm], "error": "no_common_races"}
            p_values[arm] = 1.0
            continue
        mix_eval = R.evaluate(bm, mc, nnull=args.nnull, seed=0, version="v2")
        eng_eval = R.evaluate(be, ce, nnull=args.nnull, seed=0, version="v2")
        sp_eval = _market_summary(bm, mc, "sp")
        bsp_eval = _market_summary(bm, mc, "bsp") if args.with_bsp else None
        p = mix_eval.get("p_dlogloss_ge0_boot")
        p_values[arm] = float(p) if p is not None else 1.0
        arms[arm] = {
            "label": LABELS[arm],
            "races": len(bm),
            "runners": total,
            "changed_runners": changed,
            "changed_share": round(changed / max(1, total), 4),
            "mix_ruler_v2": mix_eval,
            "engine_ruler_v2_diag": eng_eval,
            "market_sp": sp_eval,
            "market_bsp": bsp_eval,
        }

    adj = holm(p_values)
    for arm in FAMILY:
        entry = arms[arm]
        entry["holm_p_of_3"] = adj[arm]
        if entry.get("skipped") or entry.get("error"):
            entry["verdict"] = "FAIL"
            entry["fails"] = ["未跑／冇對齊場次"]
            continue
        gap = (entry["market_sp"] or {}).get("gap_change")
        fails = [
            name for name, ok in (
                ("混合底正式尺 v2", entry["mix_ruler_v2"]["verdict"] == "PASS"),
                ("Holm(3) < 0.05", adj[arm] < 0.05),
                ("市場尺 SP gap_change ≤ 0", gap is not None and gap <= 0),
            ) if not ok
        ]
        entry["verdict"] = "PASS" if not fails else "FAIL"
        entry["fails"] = fails

    payload = {
        "holdout_after": HOLDOUT_AFTER,
        "family": list(FAMILY),
        "nnull": args.nnull,
        "caveat": "mix_cand = base_mix + (cand_engine - base_engine)（固定混合分疊加引擎差值）；"
                  "過關後如需正式入混合，應另開 TabICL 重訓／forward 確認。",
        "arms": arms,
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    for arm in FAMILY:
        e = arms[arm]
        if e.get("skipped") or e.get("error"):
            print(f"⚪ {arm} {LABELS[arm]}：跳過／錯誤（Holm p={e['holm_p_of_3']:.3g}）")
            continue
        m = e["mix_ruler_v2"]
        d = m["dlogloss"]
        g = e["market_sp"].get("gap_change")
        print(
            f"{'✅ PASS' if e['verdict'] == 'PASS' else '❌ FAIL'} {arm} {LABELS[arm]}｜"
            f"混合底 Δll {d[0]:+.5f} [{d[1]:+.5f},{d[2]:+.5f}]｜Holm(3)={e['holm_p_of_3']:.3g}｜"
            f"SP gap={('None' if g is None else f'{g:+.5f}')}｜"
            f"郁分 {e['changed_runners']}/{e['runners']}（{e['changed_share']:.1%}）"
            + (f"｜唔過：{'、'.join(e['fails'])}" if e["fails"] else "")
        )
    print(f"結果已寫 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
