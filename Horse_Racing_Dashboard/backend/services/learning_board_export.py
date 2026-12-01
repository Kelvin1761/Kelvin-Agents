"""自學循環 → dashboard（Portfolio 頁「🧠 自學」面板，Kelvin 2026-11-26）。

AGENTS.md：Kelvin 睇得到嘅改動一定要有 dashboard 顯示。呢度只係抄 `<WongChoiControl>` 入面已經寫好嘅檔，唔重計：
  * `reviews/<au|hkjc|nba|tennis>/<日>.json`（Python 每日覆盤）＋`<日>.ai.json`（AI 解讀：Gemini 寫、Python 核、Sonnet 審）
  * `<日>.investigate.json`（AI 調查員：Hydrogen 讀賽前原文、Python 核引文，2026-11-29）
  * `learning/hypotheses.jsonl`（假設帳）
  * `health_sweep/<日>.json`（每週健康巡查）
  * `reviews/weekly/<日>.json`（每週 Opus 總結）
  * `learning/gap_report.json`（改善空間清單：填唔滿嘅輸入欄、可以重評嘅舊 REJECT；Kelvin：唔准假設已經做晒）
每個 domain 只帶最近 7 日、精簡欄位（避免 snapshot 太大）。冇檔 = 照列「未有」，唔扮有。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
DOMAINS = (("hkjc", "香港賽馬"), ("au", "AU 賽馬"), ("nba", "NBA"), ("tennis", "網球"))
DAYS = 7
MAX_COHORTS = 5
MAX_MISSES = 8


def control_root() -> Path:
    return Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (Path.home() / "WongChoiData" / "WongChoiControl"))


def _read(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _sibling(root: Path, key: str, p: Path, suffix: str) -> Path:
    """同日嘅 .ai.json／.investigate.json：先睇 p 隔離，再睇原目錄同歸檔。"""
    name = p.stem + suffix
    for cand in (p.with_name(name), root / "reviews" / key / name,
                 root / "reviews" / "_archive" / key / p.stem[:7] / name):
        if cand.exists():
            return cand
    return p.with_name(name)


def _cohorts(rv: dict) -> list[dict]:
    keep = ("label", "today_n", "today_hits", "today_resid_pp", "trail_model_resid_pp", "trail_model_ci_pp",
            "trail_market_resid_pp", "reading")
    rows = [c for c in rv.get("cohorts") or [] if c.get("trail_model_ci_pp")]
    rows.sort(key=lambda c: ("跨日同方向" not in str(c.get("reading")), -abs(c.get("today_resid_pp") or 0)))
    return [{k: c.get(k) for k in keep} for c in rows[:MAX_COHORTS]]


def _racing_misses(rv: dict) -> list[dict]:
    out = []
    for m in rv.get("meetings") or []:
        for r in m.get("races") or []:
            if r.get("label") not in ("Miss", "1 Hit"):
                continue
            over = (r.get("over") or [])[:1]
            under = (r.get("under") or [])[:1]
            out.append({"meeting": m.get("meeting"), "race": r.get("race"), "label": r.get("label"),
                        "bucket": r.get("bucket"),
                        "over": [{"name": x.get("name"), "rank": x.get("rank"), "pos": x.get("pos"),
                                  "why": x.get("why"), "incident": (x.get("incident") or {}).get("labels")} for x in over],
                        "under": [{"name": x.get("name"), "rank": x.get("rank"), "pos": x.get("pos"),
                                   "why": x.get("why")} for x in under]})
    return out[:MAX_MISSES]


def _fav_second(rv: dict) -> dict | None:
    """深入覆盤 L1.5 個案 a（大熱贏、模型排第二）：計數＋每場拆分（只抄 post_review 寫好嘅 pair_autopsy）。"""
    pa = rv.get("pair_autopsy")
    if not isinstance(pa, dict):
        return None
    if pa.get("error"):
        return {"error": str(pa["error"])[:200]}

    def part(p: dict) -> dict:
        return {"key": p.get("key"), "label": p.get("label") or p.get("key"), "kind": p.get("kind"),
                "contribution": round(float(p.get("contribution") or 0), 2),
                "top_value": p.get("top_value"), "win_value": p.get("win_value"),
                "top_weak": bool((p.get("top_evidence") or {}).get("weak")) if isinstance(p.get("top_evidence"), dict) else False,
                "win_weak": bool((p.get("win_evidence") or {}).get("weak")) if isinstance(p.get("win_evidence"), dict) else False}

    cases = []
    for c in (pa.get("cases") or [])[:MAX_MISSES]:
        sw = c.get("swap") or {}
        cases.append({"meeting": c.get("meeting"), "race": c.get("race"), "field_size": c.get("field_size"),
                      "top_pick": {k: (c.get("top_pick") or {}).get(k) for k in ("name", "sp", "pos")},
                      "winner": {k: (c.get("winner") or {}).get(k) for k in ("name", "sp")},
                      "gap": round(float(c.get("total_gap") or 0), 2), "swap_reason": sw.get("reason"),
                      "leaf_level_valid": c.get("leaf_level_valid"), "unexplained": c.get("unexplained"),
                      "top_reasons": [part(p) for p in c.get("top_reasons") or []],
                      "against": [part(p) for p in c.get("against") or []],
                      "weak": [part(p) for p in c.get("weak_evidence_reasons") or []]})
    keys = ("races_with_results", "fav_won", "fav_won_rank1", "fav_won_rank2", "fav_won_rank3plus", "sp_missing")
    return {"counters": {k: (pa.get("counters") or {}).get(k) for k in keys}, "cases": cases}


def _sgm(rv: dict) -> dict | None:
    """NBA SGM 組合覆盤（Kelvin 2026-11-27「same level of details and harshness」）：只抄 post_review_sports 寫好嘅 `sgm`。"""
    s = rv.get("sgm")
    if not isinstance(s, dict):
        return None
    keys = ("combos", "won", "lost", "void", "hit_rate", "mean_model_p", "mean_implied_p", "pnl_units", "roi",
            "one_leg_away", "one_leg_away_share", "bust_legs_total", "bust_by_market", "bust_by_miss_class",
            "bust_p80_plus", "mean_ev", "mean_correlation_discount")
    pick = lambda d: {k: (d or {}).get(k) for k in keys}  # noqa: E731
    trail = s.get("trailing_summary") or {}
    combos = []
    for c in (s.get("combos") or [])[:12]:
        dg = c.get("diagnosis") or {}
        combos.append({"event": c.get("event"), "kind": c.get("kind_label"), "state": c.get("state"),
                       "odds": c.get("odds"), "model_p": c.get("model_p"), "ev": c.get("ev"),
                       "correlation_discount": c.get("correlation_discount"),
                       "one_leg_away": dg.get("one_leg_away"), "bust_was_weakest_link": dg.get("bust_was_weakest_link"),
                       "morning_update_changed": dg.get("morning_update_changed"),
                       "would_21h_version_have_won": dg.get("would_21h_version_have_won"),
                       "legs": [{k: l.get(k) for k in ("selection", "state", "actual", "line", "model_p", "exp_minutes",
                                                       "act_minutes", "miss")} for l in c.get("legs") or []]})
    return {"day": pick(s.get("day_summary")), "trail": pick(trail), "trail_formal": pick(trail.get("formal")),
            "trail_research": pick(trail.get("research")), "trail_days": s.get("trail_days"), "combos": combos}


def _deep_bc(rv: dict) -> dict | None:
    """深入覆盤 L1.5 P2（Kelvin 2026-11-29）：個案 b（≥9 匹頭兩揀上名，第三匹上名馬）、個案 c（冷門 SP ≥10 上名）、
    部件排啱／排錯分母。只抄 post_review 寫好嘅 pair_autopsy；只係解釋，唔准用嚟調權重。"""
    pa = rv.get("pair_autopsy")
    if not isinstance(pa, dict) or pa.get("error") or not (pa.get("case_b") or pa.get("case_c") or pa.get("component_ledger")):
        return None

    def horse(h: dict | None) -> dict:
        return {k: (h or {}).get(k) for k in ("name", "rank", "sp", "pos")}

    def part(p: dict) -> dict:
        ev_t, ev_w = p.get("top_evidence"), p.get("win_evidence")
        return {"label": p.get("label") or p.get("key"), "contribution": round(float(p.get("contribution") or 0), 2),
                "top_weak": bool(isinstance(ev_t, dict) and ev_t.get("weak")),
                "win_weak": bool(isinstance(ev_w, dict) and ev_w.get("weak"))}

    def cf(x: dict | None) -> dict | None:
        if not isinstance(x, dict):
            return None
        top = [c for c in (x.get("top_feasible") or x.get("candidates") or []) if c.get("feasible")][:2]
        return {"gap": round(float(x.get("gap_to_target") or 0), 2), "cheapest_is_weak": bool(x.get("cheapest_is_weak_evidence")),
                "leaf_level_valid": x.get("leaf_level_valid", True) is not False, "approx": bool(x.get("approx")),
                "any_candidates": bool(x.get("candidates")),
                "fixes": [{"label": c.get("label") or c.get("key"), "from": round(float(c.get("current_value") or 0), 1),
                           "to": round(float(c.get("needed_value") or 0), 1),
                           "weak": bool((c.get("current_evidence") or {}).get("weak"))} for c in top]}

    def pair(c: dict) -> dict:
        return {"gap": round(float(c.get("total_gap") or 0), 2), "top_reasons": [part(p) for p in c.get("top_reasons") or []],
                "against": [part(p) for p in c.get("against") or []]}

    b = pa.get("case_b") or {}
    c = pa.get("case_c") or {}
    # 對手＝最後一對嘅 above（通常係我哋第 4；第 4 冇快照就係第 3），唔好一律叫「第 4」（Sol 2026-11-29）
    b_cases = [{"meeting": x.get("meeting"), "race": x.get("race"), "field_size": x.get("field_size"),
                "placer": horse(x.get("remaining_placer")),
                "model_4": horse(((x.get("pairs") or [{}])[-1].get("above")) or x.get("model_4")),
                "vs_4": pair((x.get("pairs") or [{}])[-1]), "cf": cf(x.get("counterfactual"))}
               for x in (b.get("cases") or [])[:10]]
    c_all = sorted(c.get("cases") or [], key=lambda x: float((x.get("counterfactual") or {}).get("gap_to_target") or 1e9))
    c_cases = [{"meeting": x.get("meeting"), "race": x.get("race"), "below": horse(x.get("below")),
                "above": horse(x.get("above")), **pair(x), "cf": cf(x.get("counterfactual"))} for x in c_all[:10]]
    led = pa.get("component_ledger") or {}
    rows = []
    for key, v in (led.get("components") or {}).items():
        hr, hw = int(v.get("helped_right") or 0), int(v.get("helped_wrong") or 0)
        if v.get("kind") == "leaf" or hr + hw == 0:
            continue
        rows.append({"label": v.get("label") or key, "helped_right": hr, "helped_wrong": hw,
                     "share": round(hr / (hr + hw), 3), "decisive_right": int(v.get("decisive_right") or 0),
                     "decisive_wrong": int(v.get("decisive_wrong") or 0)})
    rows.sort(key=lambda r: (r["decisive_wrong"] - r["decisive_right"]), reverse=True)
    keys_b = ("b_races", "b_top2_placed", "b_third_rank3", "b_third_rank4", "b_third_rank5plus", "b_third_unranked")
    keys_c = ("c_longshot_placers", "c_in_top4", "c_missed", "c_missed_unranked")
    return {"b": {"counters": {k: (b.get("counters") or {}).get(k) for k in keys_b}, "cases": b_cases},
            "c": {"counters": {k: (c.get("counters") or {}).get(k) for k in keys_c}, "cases": c_cases,
                  "weak_cheapest": sum(1 for x in c.get("cases") or [] if (x.get("counterfactual") or {}).get("cheapest_is_weak_evidence"))},
            "ledger": {"pairs": led.get("pairs"), "right": led.get("right"), "rows": rows[:8]}}


def _investigate(inv: dict | None) -> dict | None:
    """AI 調查員（2026-11-29）：Hydrogen 讀賽前原文、Python 核引文。只抄保留咗嘅發現（每條帶引文），唔帶被刪嘅。"""
    if not isinstance(inv, dict) or not isinstance(inv.get("cases"), list):
        return None
    if inv.get("version") in (None, "review-investigator-v1", "review-investigator-v2"):   # 舊版核實較鬆，唔顯示（Sol）
        return None
    zh = {"pre_race_hint": "賽前線索", "data_gap": "數據缺口", "extraction_error": "抽取錯誤",
          "model_misuse": "模型用錯", "post_race_explanation": "賽後解釋"}
    cases = []
    for c in inv["cases"]:
        kept = [f for f in c.get("findings_kept") or [] if f.get("type") in zh]
        if not kept:
            continue
        ref = c.get("case_ref") or {}
        cases.append({"ref": ref, "findings": [{"type": zh[f["type"]], "claim": str(f.get("claim") or "")[:200],
                                                 "confidence": f.get("confidence"),
                                                 "evidence": [f"{e.get('file')}:{e.get('line')}" for e in (f.get("evidence") or [])[:4]]}
                                                for f in kept[:4]]})
    return {"summary": inv.get("summary"), "status": inv.get("status"), "version": inv.get("version"), "cases": cases[:15]}


def _day(domain: str, rv: dict, ai: dict | None) -> dict:
    out = {"date": rv.get("date"), "summary": rv.get("summary") or {}, "cohorts": _cohorts(rv),
           "reconciliation_ok": (rv.get("reconciliation") or {}).get("ok")}
    if domain in ("au", "hkjc"):
        out["misses"] = _racing_misses(rv)
        labels: dict = {}
        for m in rv.get("meetings") or []:
            for k, v in (m.get("labels") or {}).items():
                labels[k] = labels.get(k, 0) + v
        out["labels"] = labels
        out["fav_second"] = _fav_second(rv)
        out["deep_bc"] = _deep_bc(rv)
    else:
        out["featured_summary"] = rv.get("featured_summary")
        out["confident_miss_classes"] = rv.get("confident_miss_classes")
        out["confident_total"] = rv.get("confident_total")
        if domain == "nba":
            out["sgm"] = _sgm(rv)
    if ai and ai.get("status") in ("ok", "partial"):
        out["ai"] = {"reviewer": ai.get("reviewer") if "reviewer" in ai else "sonnet", "narrative": str(ai.get("narrative") or "")[:2000], "dropped": len(ai.get("dropped_sentences") or []),
                     "hypotheses": [{"title": h.get("title"), "cohort": h.get("cohort"), "direction": h.get("direction"),
                                     "verdict": _verdict(h.get("review"))} for h in (ai.get("hypotheses") or [])[:5]
                                    if isinstance(h, dict)]}
    return out


def _verdict(rv: dict | None) -> str:
    if not rv:
        return "未審"
    if rv.get("leak"):
        return "洩漏"
    if rv.get("done_before"):
        return f"做過 {rv.get('done_before')}"
    return "值得驗證" if rv.get("worth") else "唔值得"


def export_learning_board(root: Path | None = None) -> dict:
    root = Path(root or control_root())
    domains = {}
    for key, label in DOMAINS:
        d = root / "reviews" / key
        by_day: dict[str, Path] = {}
        # 14 日後覆盤檔歸檔去 reviews/_archive/<domain>/<YYYY-MM>/；兩邊都讀、同日去重（原目錄優先）
        arch = root / "reviews" / "_archive" / key
        for src in (sorted(arch.glob("????-??/????-??-??.json")) if arch.is_dir() else []):
            by_day[src.stem] = src
        for src in (sorted(d.glob("????-??-??.json")) if d.is_dir() else []):
            by_day[src.stem] = src
        files = [by_day[k] for k in sorted(by_day)]
        days = []
        for p in files[-DAYS:][::-1]:
            rv = _read(p)
            if isinstance(rv, dict):
                try:      # 壞檔唔好拖死成個匯出（Sol）
                    day = _day(key, rv, _read(_sibling(root, key, p, ".ai.json")))
                    day["investigate"] = _investigate(_read(_sibling(root, key, p, ".investigate.json")))
                    days.append(day)
                except Exception:  # noqa: BLE001
                    days.append({"date": rv.get("date"), "summary": {}, "error": "覆盤檔格式唔啱"})
        domains[key] = {"label": label, "days": days}
    hyps = []
    ledger = root / "learning" / "hypotheses.jsonl"
    if ledger.exists():
        for line in ledger.read_text(encoding="utf-8").splitlines():
            try:
                h = json.loads(line)
            except ValueError:
                continue
            hyps.append({k: h.get(k) for k in ("id", "domain", "born", "title", "cohort", "direction", "state",
                                               "done_before", "progress", "result", "judged_at")})
    sweeps = sorted((root / "health_sweep").glob("????-??-??.json")) if (root / "health_sweep").is_dir() else []
    sweep = _read(sweeps[-1]) if sweeps else None
    if isinstance(sweep, dict):
        sweep = {k: sweep.get(k) for k in ("date", "checked_by", "samples", "confirmed_mismatches", "trend_flags")}
    weeklies = sorted((root / "reviews" / "weekly").glob("????-??-??.json")) if (root / "reviews" / "weekly").is_dir() else []
    weekly = _read(weeklies[-1]) if weeklies else None
    if isinstance(weekly, dict):
        weekly = {k: weekly.get(k) for k in ("since", "until", "text")}
    gap = _read(root / "learning" / "gap_report.json")
    if isinstance(gap, dict):
        gap = {"date": gap.get("date"), "domains": {
            k: {"gaps": (v or {}).get("gaps", [])[:8], "gaps_total": (v or {}).get("gaps_total"),
                "known_retired_total": (v or {}).get("known_retired_total"), "error": (v or {}).get("error"),
                "old_rejects": (v or {}).get("old_rejects", [])[:3]} for k, v in (gap.get("domains") or {}).items()}}
    return {"schema_version": SCHEMA_VERSION, "status": "valid",
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "domains": domains, "hypotheses": hyps[-40:][::-1], "health_sweep": sweep, "weekly": weekly, "gap_report": gap}
