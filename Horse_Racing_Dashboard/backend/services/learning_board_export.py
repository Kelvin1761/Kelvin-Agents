"""自學循環 → dashboard（Portfolio 頁「🧠 自學」面板，Kelvin 2026-11-26）。

AGENTS.md：Kelvin 睇得到嘅改動一定要有 dashboard 顯示。呢度只係抄 `<WongChoiControl>` 入面已經寫好嘅檔，唔重計：
  * `reviews/<au|hkjc|nba|tennis>/<日>.json`（Python 每日覆盤）＋`<日>.ai.json`（AI 解讀：Gemini 寫、Python 核、Sonnet 審）
  * `<日>.investigate.json`（AI 調查員：Hydrogen 讀賽前原文、Python 核引文，2026-11-29）
  * `learning/hypotheses.jsonl`（假設帳）
  * `health_sweep/<日>.json`（每週健康巡查）
  * `self_repair/boards.json`（每個板自動跟到邊，board_intake.py 每半個鐘寫）
  * `reviews/weekly/<日>.json`（每週 Opus 總結）
  * `learning/gap_report.json`（改善空間清單：填唔滿嘅輸入欄、可以重評嘅舊 REJECT；Kelvin：唔准假設已經做晒）
每個 domain 只帶最近 7 日、精簡欄位（避免 snapshot 太大）。冇檔 = 照列「未有」，唔扮有。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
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
        doc = json.loads(p.read_text(encoding="utf-8"))
        json.dumps(doc, ensure_ascii=False).encode("utf-8")     # dashboard 寫唔出嘅字元或者太深：當讀唔到，唔好整停成個發佈
        return doc
    except (OSError, ValueError, RecursionError):      # UnicodeError 係 ValueError 一種；疊得太深會爆 RecursionError
        return None


def dimension_check(root: Path) -> dict | None:
    """維度體檢（dimension_check.py 寫）；只帶卡片要用嘅欄位。"""
    d = _read(root / "learning" / "dimension_checks" / "hkjc.json")
    daily = dimension_daily(root)
    if not isinstance(d, dict) or not isinstance(d.get("dimensions"), list):
        return {"dimensions": [], "daily": daily} if daily else None      # 舊體檢檔壞咗都要見到每日結果
    rows = [{k: r.get(k) for k in ("label", "conclusion", "multiplier", "venue")} for r in d["dimensions"] if isinstance(r, dict)]
    return {**{k: d.get(k) for k in ("generated_at", "date_from", "date_to", "races")}, "dimensions": rows, "daily": daily}


def colab_db(root: Path) -> dict:
    """Read the experiment index without creating or changing it."""
    scripts = str(Path(__file__).resolve().parents[3] / '.agents/scripts')
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import colab_db as module
        return module.export(root / 'learning/colab_experiments.db')
    except (OSError, ValueError, ImportError, __import__('sqlite3').DatabaseError):
        return {"rows": [], "counts": {}}


def colab_next_steps(root: Path) -> list[dict]:
    """Colab 結果嘅人話同建議下一步（colab_next_steps.py 寫），最新 12 項。"""
    d = _read(root / "learning" / "colab_next_steps.json")
    rows = d.get("items") if isinstance(d, dict) else None
    items = [{k: r.get(k) for k in ("id", "title", "meaning", "next", "next_text", "step", "at")}
             for r in (rows if isinstance(rows, list) else [])[:12] if isinstance(r, dict)]
    scripts = str(Path(__file__).resolve().parents[3] / '.agents/scripts')
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import colab_db as module
        records = module.rows(root / 'learning/colab_experiments.db')
        indexed = {r['id']: r for r in records}
        for row in records:
            alias = module.dimension_alias(row.get('dimension'))
            if alias:
                indexed[alias] = row
        for item in items:
            row = indexed.get(item.get('id'))
            if row:
                verdict, stale = module.verdict_and_stale({**row, 'step_kind': item.get('next'),
                    'next_step': '；'.join(str(item.get(k) or '') for k in ('next_text', 'step', 'meaning'))})
                if stale:
                    item.update(next_text=module.clean(verdict or row.get('judge_text') or row.get('followup')), meaning='', step='')
    except (OSError, ValueError, ImportError, __import__('sqlite3').DatabaseError):
        pass
    return items


def weekly_scorecards(root: Path) -> list[dict]:
    """每週輪值成績單（weekly_scorecard.py 寫），最新 6 張有效嘅；期間讀唔到嘅照列出，唔好靜靜少一張。"""
    out, good = [], 0
    for path in sorted((root / "learning" / "weekly_scorecards").glob("????-??-??.json"), reverse=True)[:14]:
        r = _read(path)
        parts = r.get("sections") if isinstance(r, dict) else None      # 同 weekly_scorecard.valid 一樣：有一段壞就當成張壞
        if (not isinstance(parts, list) or not isinstance(r.get("todo"), list) or r.get("day") != path.stem or not isinstance(r.get("name"), str)
                or r.get("notify") not in ("pending", "sending", "sent", "unknown")
                or not all(isinstance(s, list) and len(s) == 2 and isinstance(s[1], list) for s in parts)):
            out.append({"day": path.stem, "name": "成績單讀唔到", "ok": False, "sections": [], "todo": ["檔案損壞，要重新產生"]})
            continue
        rows = [[str(s[0]), [str(x) for x in s[1]]] for s in parts]
        todo = [str(x) for x in r["todo"]] + (["Telegram 通知未確認送到"] if r.get("notify") != "sent" else [])
        if r.get("ok") is not True and not r["todo"]:
            todo.insert(0, "檢查未過，睇下面內容")
        out.append({"day": path.stem, "name": r["name"], "ok": not todo, "sections": rows, "todo": todo, "rebuilt": r.get("rebuilt") is True, "generated_at": r.get("generated_at")})
        good += 1
        if good == 6:
            break
    return out


DAILY_PLATFORMS = (("hkjc", "香港馬"), ("au", "澳洲馬"), ("nba", "NBA"), ("tennis", "網球"))


def dimension_daily(root: Path) -> list[dict]:
    """每日維度深入查（dimension_daily.py 寫）每個旺財最新一轉；底線開頭嘅係派工記錄。"""
    out = []
    for key, platform in DAILY_PLATFORMS:
        rounds = [p for p in (root / "learning" / "dimension_checks" / f"{key}_daily").glob("*") if p.is_dir()]
        if not rounds:
            continue
        files = max(rounds, key=lambda p: p.stat().st_mtime).glob("[!_.]*.json")
        rows = [r for r in map(_read, files) if isinstance(r, dict) and r.get("conclusion")]
        rows.sort(key=lambda r: str(r.get("finished")), reverse=True)
        out += [{"platform": platform, **{k: r.get(k) for k in ("label", "conclusion", "finished", "total")}} for r in rows]
    return out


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
        return {"error": "深入覆盤失敗，請查看內部記錄"}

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


def _investigate(inv: dict | None, *, full: bool = False, domain: str = "") -> dict | None:
    """AI 調查員（2026-11-29）：Hydrogen 讀賽前原文、Python 核引文。只抄保留咗嘅發現（每條帶引文），唔帶被刪嘅。"""
    if not isinstance(inv, dict) or not isinstance(inv.get("cases"), list):
        return None
    if inv.get("version") in (None, "review-investigator-v1", "review-investigator-v2"):   # 舊版核實較鬆，唔顯示（Sol）
        return None
    skills = str(Path(__file__).resolve().parents[3] / ".agents" / "skills")
    if skills not in sys.path:
        sys.path.insert(0, skills)
    from shared_wong_choi.investigator_design import relabel
    zh = {"pre_race_hint": "賽前線索", "data_gap": "數據缺口", "extraction_error": "抽取錯誤",
          "model_misuse": "模型用錯", "post_race_explanation": "賽後解釋"}
    cases = []
    for c in inv["cases"]:
        kept = [relabel(domain, f) for f in c.get("findings_kept") or [] if f.get("type") in zh]
        if not kept:
            continue
        ref = c.get("case_ref") or {}
        cases.append({"ref": ref, "findings": [{"type": zh[f["type"]], "claim": str(f.get("claim") or "")[:200],
                                                 "confidence": f.get("confidence"), "label": f.get("label"), "reason": f.get("reason"),
                                                 "evidence": [f"{e.get('file')}:{e.get('line')}" for e in (f.get("evidence") or [])[:4]]}
                                                for f in (kept if full else kept[:4])]})
    return {"summary": inv.get("summary"), "status": inv.get("status"), "version": inv.get("version"), "cases": cases if full else cases[:15]}


def _day(domain: str, rv: dict, ai: dict | None) -> dict:
    out = {"date": rv.get("date"), "summary": rv.get("summary") or {}, "cohorts": _cohorts(rv),
           "reconciliation_ok": (rv.get("reconciliation") or {}).get("ok")}
    if domain in ("au", "hkjc"):
        out["reconciliation_meetings"] = [
            {"meeting": m.get("meeting"), "missing": m.get("missing"), "reason_text":
             ('封存快照損壞／讀取失敗' if str(m.get('reason') or '').startswith('封存快照壞咗')
              or str(m.get('reason_text') or '').startswith('封存快照壞咗') else
              m.get('reason_text') or ('未有合資格快照（舊覆盤未細分）' if m.get('reason') == 'no_snapshot'
                                       else '原因未知（舊覆盤未細分）'))}
            for m in (rv.get("reconciliation") or {}).get("meetings", []) if m.get("missing")
        ]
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


def _problem_day(root: Path, domain: str, p: Path, ledger: list[dict], ledger_error: bool,
                 ai: dict | None, inv: dict | None, inv_status: str, review_ai) -> dict:
    """只輸出已核實線索；每類最多五項。"""
    day = p.stem
    ai_path = _sibling(root, domain, p, ".ai.json")
    inv_path = _sibling(root, domain, p, ".investigate.json")
    items = []
    design_items = []
    source = lambda path: str(path.relative_to(root))[:200]  # noqa: E731
    for case in (inv or {}).get("cases", []):
        for f in case.get("findings", []):
            item = {"category": f["type"], "text": f["claim"][:200], "source": source(inv_path),
                    "evidence": [str(e)[:200] for e in f.get("evidence", [])[:2]]}
            if f.get("label") == "設計（非 bug）":
                item["reason"] = f.get("reason")
                design_items.append(item)
            else:
                items.append(item)
    if ai:
        for h in (ai.get("hypotheses") or []) + (ai.get("rejected_hypotheses") or []):
            if not isinstance(h, dict):
                raise ValueError("假設格式唔啱")
            review = h.get("review") or {}
            if not isinstance(review, dict):
                raise ValueError("假設審核格式唔啱")
            cohort, direction = h.get("cohort"), h.get("direction")
            row = None
            if isinstance(cohort, list) and cohort and all(isinstance(c, str) for c in cohort) and direction in ("model_under", "model_over"):
                key = review_ai.mechanism_key(domain, cohort, direction)
                row = next((x for x in ledger if x.get("domain") == domain and not x.get("merged_into")
                            and isinstance(x.get("cohort"), list) and all(isinstance(c, str) for c in x["cohort"])
                            and review_ai.mechanism_key(domain, x["cohort"], x.get("direction")) == key
                            and review_ai.effective_state(x) == "covered"), None)
            reviewer = str(ai.get("reviewer") or "未審")[:200]
            if h.get("rejected"):
                verdict, reviewer = "拒絕：" + str(h["rejected"]), "Python 規則"
            elif review.get("leak"):
                verdict = "拒絕：洩漏 " + str(review.get("note") or "")
            elif review.get("done_before"):
                verdict = "重複舊實驗：" + str(review["done_before"])
            elif review and review.get("worth") is False:
                verdict = "拒絕：" + str(review.get("note") or "未列原因")
            elif ledger_error:
                verdict = "假設帳讀取失敗，未能確認登記"
            elif row:
                verdict = "已登記 forward arm：" + str(row["arm"])
            elif review.get("worth") is True:
                verdict = "值得驗證；未確認登記 forward"
            else:
                verdict = "未審"
            items.append({"category": "AI 假設", "text": str(h.get("title") or "未有標題")[:200],
                          "direction": str(direction or "")[:200], "verdict": verdict[:200],
                          "reviewer": reviewer, "source": source(ai_path)})
    counts = {}
    limited = []
    for item in items:
        category = item["category"]
        counts[category] = counts.get(category, 0) + 1
        if counts[category] <= 5:
            limited.append(item)
    return {"date": day, "items": limited, "counts": counts, "total": len(items),
            "design_count": len(design_items), "design_items": design_items, "investigate_status": inv_status}


def _optional_dict(path: Path) -> dict | None:
    if not path.exists():
        return None
    value = _read(path)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 讀取失敗或格式唔啱")
    return value


def export_learning_board(root: Path | None = None) -> dict:
    root = Path(root or control_root())
    domains = {}
    problem_domains = {}
    skills = str(Path(__file__).resolve().parents[3] / ".agents" / "skills")
    if skills not in sys.path:
        sys.path.insert(0, skills)
    from shared_wong_choi import review_ai, hypothesis_status

    ledger_rows = []
    ledger_error = False
    ledger_path = root / "learning" / "hypotheses.jsonl"
    try:
        if ledger_path.exists():
            for line in ledger_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("假設帳格式唔啱")
                    ledger_rows.append(row)
    except (OSError, ValueError, UnicodeError):
        ledger_rows = []
        ledger_error = True
    today = datetime.now(ZoneInfo("Australia/Sydney")).date()
    since = (today - timedelta(days=6)).isoformat()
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
        problem_days = []
        days = []
        for p in files[::-1]:
            if p not in files[-DAYS:] and not (since <= p.stem <= today.isoformat()):
                continue
            errors = []
            try:
                rv = _optional_dict(p)
                if rv is None:
                    raise ValueError("覆盤檔讀取失敗")
                day = _day(key, rv, None)
                if key in ("au", "hkjc") and (coverage := review_ai.PR.result_coverage(rv.get("reconciliation") or {})):
                    day["result_coverage"] = coverage
            except Exception:  # noqa: BLE001
                rv = None
                day = {"date": p.stem, "summary": {}}
                errors.append("覆盤檔格式唔啱或讀取失敗")
            ai = None
            try:
                ai = _optional_dict(_sibling(root, key, p, ".ai.json"))
                if ai and ai.get("review_sha256") and (rv is None or
                        ai["review_sha256"] != review_ai.review_digest(rv)):
                    errors.append("覆盤資料已改，AI 解讀待更新")
                    ai = None
                if ai is not None:
                    # Reuse the existing projection to validate nested AI fields.
                    projected = _day(key, {"date": p.stem}, ai)
                    if "ai" in projected:
                        day["ai"] = projected["ai"]
                    for field in ("hypotheses", "rejected_hypotheses"):
                        if field in ai and not isinstance(ai[field], list):
                            raise ValueError("假設清單格式唔啱")
            except Exception:  # noqa: BLE001
                ai = None
                day.pop("ai", None)
                errors.append("AI 檔格式唔啱或讀取失敗")
            inv = None
            inv_path = _sibling(root, key, p, ".investigate.json")
            inv_status = "missing"
            failed_cases = 0
            read_cases = 0
            try:
                raw_inv = _optional_dict(inv_path)
                if raw_inv is not None:
                    if not isinstance(raw_inv.get("cases"), list):
                        raise ValueError("調查格式唔啱")
                    failed_cases = sum(1 for case in raw_inv["cases"] if isinstance(case, dict) and case.get("error"))
                    read_cases = len(raw_inv["cases"]) - failed_cases
                    inv = _investigate(raw_inv, full=True, domain=key)
                    inv_status = ("unsupported" if inv is None else
                                  "available" if not failed_cases and raw_inv.get("status") in (None, "ok") else "partial")
                    day["investigate"] = _investigate(raw_inv, domain=key)
            except Exception:  # noqa: BLE001
                inv_status = "error"
                errors.append("調查檔格式唔啱或讀取失敗")
            problem = {"date": p.stem, "items": [], "investigate_status": inv_status,
                       "investigate_failed_cases": failed_cases, "investigate_read_cases": read_cases,
                       "ai_status": "python_fallback" if ai and ai.get("writer") == "python_fallback" and not (ai.get("hypotheses") or ai.get("rejected_hypotheses")) else "available" if ai else "unavailable"}
            for source_name, source_ai, source_inv in (("調查", None, inv), ("AI 假設", ai, None)):
                try:
                    part = _problem_day(root, key, p, ledger_rows, ledger_error, source_ai, source_inv, inv_status, review_ai)
                    problem["items"].extend(part["items"])
                    problem["total"] = problem.get("total", 0) + part["total"]
                    problem.setdefault("counts", {}).update(part["counts"])
                    problem["design_count"] = problem.get("design_count", 0) + part["design_count"]
                    problem.setdefault("design_items", []).extend(part["design_items"])
                except Exception:  # noqa: BLE001
                    errors.append(f"{source_name}欄位格式唔啱")
                    if source_name == "AI 假設":
                        problem["ai_status"] = "error"
                    else:
                        problem["investigate_status"] = "error"
            day["investigate_status"] = problem["investigate_status"]
            day["investigate_failed_cases"] = failed_cases
            day["investigate_read_cases"] = read_cases
            if errors:
                day["error"] = "；".join(errors)
                problem["error"] = day["error"]
            if p in files[-DAYS:]:
                days.append(day)
            if since <= p.stem <= today.isoformat():
                problem_days.append(problem)
        problem_domains[key] = {"label": label, "days": problem_days}
        domains[key] = {"label": label, "days": days}
    experiments = hypothesis_status.experiment_index()
    hyps = [{**{k: h.get(k) for k in ("id", "domain", "born", "title", "cohort", "direction", "state",
                                     "done_before", "result", "judged_at")},
             **hypothesis_status.hypothesis_status(h, experiments)} for h in ledger_rows]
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
        try:
            domains_gap = gap.get("domains") or {}
            if not isinstance(domains_gap, dict):
                raise ValueError("domains 格式唔啱")
            projected_gap = {}
            for k, v in domains_gap.items():
                try:
                    if not isinstance(v, dict):
                        raise ValueError("範疇格式唔啱")
                    gaps = v.get("gaps", [])
                    rejects = v.get("old_rejects", [])
                    if not isinstance(gaps, list) or not isinstance(rejects, list):
                        raise ValueError("清單格式唔啱")
                    for item in gaps:
                        if not isinstance(item, dict) or any(not isinstance(item.get(field, []), list) for field in ("ongoing_experiments", "related_rejects")):
                            raise ValueError("缺口格式唔啱")
                    projected_gap[k] = {"gaps": gaps[:8], "gaps_total": v.get("gaps_total"),
                                        "known_retired_total": v.get("known_retired_total"), "error": v.get("error"),
                                        "old_rejects": rejects[:3]}
                except (TypeError, ValueError):
                    projected_gap[k] = {"error": "改善空間資料格式唔啱"}
            gap = {"date": gap.get("date"), "domains": projected_gap, "self_repair_weekly": gap.get("self_repair_weekly")}
        except (TypeError, ValueError):
            gap = {"date": gap.get("date"), "domains": {"unknown": {"error": "改善空間資料格式唔啱"}}}
    try:
        shared = str(Path(skills) / "shared_wong_choi")
        if shared not in sys.path:
            sys.path.insert(0, shared)
        import learning_proposer
        proposal_summary = learning_proposer.status(root)
    except Exception as exc:  # Keep existing board fields available if new data is corrupt.
        proposal_summary = {"error": str(exc)}
    try:
        from services.decision_center import export_center
        center = export_center(root)
    except (ImportError, OSError, TypeError, AttributeError, ValueError):
        center = {"status": "unavailable"}
    return {"decision_center": center, "proposal_summary": proposal_summary, "schema_version": SCHEMA_VERSION, "status": "valid",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "hypotheses_error": "假設帳讀取失敗" if ledger_error else None,
            "domains": domains, "daily_problem_board": {"domains": problem_domains}, "hypotheses": hyps[-40:][::-1], "health_sweep": sweep, "weekly": weekly, "gap_report": gap, "auto_follow": _optional_dict(root / "self_repair" / "boards.json"),
            "dimension_check": dimension_check(root),
            "colab_next_steps": colab_next_steps(root), "colab_db": colab_db(root),
            "weekly_scorecards": weekly_scorecards(root)}
