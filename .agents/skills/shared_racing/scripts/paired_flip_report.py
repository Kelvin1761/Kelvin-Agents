#!/usr/bin/env python3
"""配對重播翻轉報告（L1.5 §2，docs/plans/2026-11-27-deep-autopsy.md）。

比較同一批賽事喺 baseline 同 candidate 兩個版本之下嘅逐場輸出：
  - 兩個指標：「首選贏」（模型 #1 跑第 1）、「三匹上名全入頭四」（官方頭三全入模型頭四）
  - 逐個指標報：錯→啱、啱→錯、兩版啱、兩版錯，並列齊翻轉場次
  - 「有序前 K（預設 4）相同」場數＋保護日變動清單（變動清單空兼無缺場先算證明不變）
  - 兩邊覆蓋率、缺場、欠賽果一律顯式列出，絕不靜靜丟棄

注意：本報告係配合判決尺（docs/model-evaluation-contract.md）一齊交嘅描述性核對，
唔係 PASS／REJECT 判決；保護日一旦反覆用嚟望住調參就唔再係保護日。

用法：
  python3 paired_flip_report.py --platform hkjc --base A.jsonl --cand B.jsonl [--protected-days 2026-11-22] [--json out.json]
  python3 paired_flip_report.py --platform au --base-dirs dir1 ... --cand-dirs dir2 ... [--protected-days 2026-11-22] [--json out.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent
REPO = HERE.parents[3]
for _p in (str(HERE), str(SHARED), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from eval_metrics import race_metrics  # noqa: E402

DISCLAIMER_TEXT = (
    "本報告係配合判決尺（docs/model-evaluation-contract.md）一齊交嘅描述性核對，唔係判決；"
    "保護日一旦反覆用嚟望住調參就唔再係保護日，必須換一批新賽日。"
)

METRIC_SPECS = (
    ("first_pick_wins", "首選贏"),
    ("top3_all_in_top4", "三匹上名全入頭四"),
)

_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_RACE_CSV_RE = re.compile(r"Race_(\d+)_Auto_Scoring", re.IGNORECASE)


def _core():
    reflector_scripts = str(SHARED / "race_reflector" / "scripts")
    if reflector_scripts not in sys.path:
        sys.path.insert(0, reflector_scripts)
    import unified_reflector_core as core  # noqa: E402

    return core


# ---------------------------------------------------------------- 基本正規化與排名推導

def _norm_horse_id(val: Any) -> int | str | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            return None
        return int(val) if val.is_integer() else str(val)
    text = str(val).strip()
    if not text:
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.0+", text):
        return int(float(text))
    return text


def _horse_sort_key(hid: int | str) -> tuple[int, int | str]:
    return (0, hid) if isinstance(hid, int) else (1, str(hid))


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    text = str(val).strip()
    if not text or text.lower() in {"nan", "inf", "-inf", "none", "null"}:
        return None
    try:
        f = float(text)
    except ValueError:
        return None
    return f if math.isfinite(f) else None


def _first_float(mapping: Mapping[str, Any], keys: Sequence[str]) -> float | None:
    for key in keys:
        if key in mapping:
            val = _to_float(mapping.get(key))
            if val is not None:
                return val
    return None


def _parse_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if math.isfinite(val) and val.is_integer() else None
    text = str(val).strip()
    if not text:
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.0+", text):
        return int(float(text))
    return None


def _parse_rank(val: Any) -> int | None:
    r = _parse_int(val)
    if r is None or r <= 0 or r >= 999:
        return None
    return r


def _parse_pos(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    if isinstance(val, float):
        if math.isfinite(val) and val.is_integer():
            iv = int(val)
            return iv if iv > 0 else None
        return None
    text = str(val).strip()
    if not text:
        return None
    upper = text.upper()
    if upper.startswith("W") or text in {"退出", "---"}:
        return None
    m = re.match(r"^(\d+)", text)
    if not m:
        return None
    iv = int(m.group(1))
    return iv if iv > 0 else None


def _parse_race_id(val: Any) -> int | str | None:
    if val is None or isinstance(val, bool):
        return None
    iv = _parse_int(val)
    if iv is not None:
        return iv
    text = str(val).strip()
    if not text:
        return None
    m = re.search(r"(?:^|[_-])R(?:ace)?[_-]?(\d+)$", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return text


def _extract_date(meeting: str, explicit_date: str | None = None) -> str:
    if explicit_date:
        m = _DATE_PREFIX_RE.match(explicit_date.strip())
        if m:
            return m.group(1)
    m = _DATE_PREFIX_RE.match(str(meeting or "").strip())
    return m.group(1) if m else ""


def _derive_ranks(entries: Sequence[Mapping[str, Any]]) -> dict[int | str, int]:
    """從 rank 或 score 推導 1-based 排名；缺 rank 時按分數降序，同分按馬號穩定排列。"""
    deduped: dict[int | str, dict[str, Any]] = {}
    for entry in entries:
        hid = entry.get("horse")
        if hid is None:
            continue
        deduped[hid] = {
            "horse": hid,
            "rank": entry.get("rank"),
            "score": entry.get("score"),
        }
    items = list(deduped.values())
    if not items:
        return {}

    if all(item["rank"] is not None for item in items):
        items.sort(
            key=lambda item: (
                int(item["rank"]),
                -(float(item["score"]) if item["score"] is not None else 0.0),
                _horse_sort_key(item["horse"]),
            )
        )
        return {item["horse"]: idx for idx, item in enumerate(items, 1)}

    scored = [item for item in items if item["score"] is not None]
    if len(scored) == len(items):
        scored.sort(key=lambda item: (-float(item["score"]), _horse_sort_key(item["horse"])))
        return {item["horse"]: idx for idx, item in enumerate(scored, 1)}

    # 萬一只有部分馬有分數或名次：先排有分數／名次嘅，剩低按馬號放最後
    ranked = [item for item in items if item["rank"] is not None or item["score"] is not None]
    ranked.sort(
        key=lambda item: (
            0 if item["score"] is not None else 1,
            -(float(item["score"]) if item["score"] is not None else 0.0),
            int(item["rank"]) if item["rank"] is not None else 999999,
            _horse_sort_key(item["horse"]),
        )
    )
    unranked = sorted(
        (item for item in items if item["rank"] is None and item["score"] is None),
        key=lambda item: _horse_sort_key(item["horse"]),
    )
    ordered = ranked + unranked
    return {item["horse"]: idx for idx, item in enumerate(ordered, 1)}


def _ordered_picks(ranks: Mapping[Any, int]) -> list[Any]:
    return [
        hid
        for hid, _rank in sorted(
            ranks.items(),
            key=lambda kv: (int(kv[1]), _horse_sort_key(kv[0])),
        )
    ]


# ---------------------------------------------------------------- HKJC Adapter

def _extract_hkjc_horse_entry(h: Mapping[str, Any]) -> tuple[dict[str, Any] | None, int | None]:
    if h.get("scratched") or h.get("is_scratched"):
        return None, None
    hid = None
    for key in ("n", "horse_no", "horse_number", "horse_id", "horse"):
        if key in h and h.get(key) is not None:
            hid = _norm_horse_id(h.get(key))
            if hid is not None:
                break
    if hid is None:
        return None, None
    rank = _parse_rank(h.get("rank"))
    score = _first_float(h, ("raw", "ability_score_raw", "ability_score", "final_rank_score", "rank_score", "score"))
    pos = None
    for key in ("pos", "finish", "placing", "finish_position"):
        if key in h and h.get(key) is not None:
            pos = _parse_pos(h.get(key))
            if pos is not None:
                break
    return {"horse": hid, "rank": rank, "score": score}, pos


def load_hkjc_replay_jsonl(path: Path | str) -> dict[tuple[str, int | str], dict[str, Any]]:
    """讀取 HKJC 回放 JSONL（支援整場行 `horses`/`picks` 同逐馬行格式）。"""
    src = Path(path)
    out: dict[tuple[str, int | str], dict[str, Any]] = {}
    per_horse_groups: dict[tuple[str, int | str], dict[str, Any]] = {}

    for raw_line in src.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or "error" in row:
            continue

        meeting = str(row.get("meeting") or "").strip()
        date = _extract_date(meeting, str(row.get("date") or "").strip())
        if not meeting:
            meeting = date or str(row.get("venue") or "").strip()
        race = _parse_race_id(
            row.get("race")
            if row.get("race") is not None
            else row.get("race_no")
            if row.get("race_no") is not None
            else row.get("race_number")
            if row.get("race_number") is not None
            else row.get("race_id")
        )
        if race is None:
            continue
        race_key = (meeting, race)

        if "horses" in row and isinstance(row["horses"], list):
            entries = []
            finish: dict[int | str, int] = {}
            for h in row["horses"]:
                if not isinstance(h, Mapping):
                    continue
                entry, pos = _extract_hkjc_horse_entry(h)
                if entry is None:
                    continue
                entries.append(entry)
                if pos is not None:
                    finish[entry["horse"]] = pos
            ranks = _derive_ranks(entries)
            if not ranks and isinstance(row.get("picks"), list):
                picks = [_norm_horse_id(x) for x in row["picks"]]
                ranks = {hid: idx for idx, hid in enumerate([p for p in picks if p is not None], 1)}
            out[race_key] = {
                "date": date,
                "meeting": meeting,
                "race": race,
                "ranks": ranks,
                "finish": finish,
            }
            continue

        if "picks" in row and isinstance(row["picks"], list):
            picks = [_norm_horse_id(x) for x in row["picks"]]
            ranks = {hid: idx for idx, hid in enumerate([p for p in picks if p is not None], 1)}
            finish = {}
            pos_map = row.get("positions") or row.get("finish") or {}
            if isinstance(pos_map, Mapping):
                for raw_h, raw_pos in pos_map.items():
                    hid = _norm_horse_id(raw_h)
                    pos = _parse_pos(raw_pos)
                    if hid is not None and pos is not None:
                        finish[hid] = pos
            out[race_key] = {
                "date": date,
                "meeting": meeting,
                "race": race,
                "ranks": ranks,
                "finish": finish,
            }
            continue

        # 逐馬一行格式
        entry, pos = _extract_hkjc_horse_entry(row)
        if entry is None:
            continue
        grp = per_horse_groups.setdefault(
            race_key,
            {"date": date, "meeting": meeting, "race": race, "entries": [], "finish": {}},
        )
        if not grp["date"] and date:
            grp["date"] = date
        grp["entries"].append(entry)
        if pos is not None:
            grp["finish"][entry["horse"]] = pos

    for race_key, grp in per_horse_groups.items():
        if race_key in out:
            continue
        out[race_key] = {
            "date": grp["date"],
            "meeting": grp["meeting"],
            "race": grp["race"],
            "ranks": _derive_ranks(grp["entries"]),
            "finish": grp["finish"],
        }

    return out


# ---------------------------------------------------------------- AU Adapter

def _looks_like_meeting_dir(path: Path) -> bool:
    if _DATE_PREFIX_RE.match(path.name):
        return True
    markers = (
        "Meeting_Auto_Scoring.csv",
        "Race_Results_Reflector.md",
    )   # 唔用快照資料夾名做記號：快照可能已搬去外置碟，一律經 select_prerace_snapshot（AGENTS 規則）
    if any((path / name).exists() for name in markers):
        return True
    if list(path.glob("Race_*_Auto_Scoring.csv")) or list(path.glob("Race_Results_*.json")):
        return True
    return False


def _expand_au_meeting_dirs(meeting_dirs: Path | str | Iterable[Path | str]) -> list[Path]:
    raw_items = [meeting_dirs] if isinstance(meeting_dirs, (Path, str)) else list(meeting_dirs)
    resolved: list[Path] = []
    seen: set[Path] = set()
    for item in raw_items:
        p = Path(item)
        if p.is_dir() and not _looks_like_meeting_dir(p):
            from corpus_paths import meeting_dirs as discover_meeting_dirs

            children = discover_meeting_dirs(p)
            if children:
                for child in children:
                    key = child.resolve()
                    if key not in seen:
                        seen.add(key)
                        resolved.append(child)
                continue
        key = p.resolve()
        if key not in seen:
            seen.add(key)
            resolved.append(p)
    return resolved


def _load_au_scoring_from_dir(analysis_dir: Path, core) -> dict[int, list[dict[str, Any]]]:
    race_csvs = sorted(analysis_dir.glob("Race_*_Auto_Scoring.csv"))
    scoring_by_race: dict[int, list[dict[str, Any]]] = {}

    if race_csvs:
        for csv_path in race_csvs:
            m = _RACE_CSV_RE.search(csv_path.stem)
            fallback_rno = int(m.group(1)) if m else None
            with csv_path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    rno = _parse_int(row.get("race_number")) or fallback_rno
                    hid = _norm_horse_id(row.get("horse_number"))
                    if not rno or hid is None:
                        continue
                    scoring_by_race.setdefault(rno, []).append(
                        {
                            "horse": hid,
                            "horse_no": hid,
                            "horse_name": str(row.get("horse_name") or "").strip(),
                            "rank": _parse_rank(row.get("rank")),
                            "score": _first_float(row, ("ability_score", "final_rank_score", "rank_score", "composite_score")),
                        }
                    )
        return scoring_by_race

    meeting_csv = analysis_dir / "Meeting_Auto_Scoring.csv"
    if meeting_csv.exists():
        preds = core.load_prediction_rows(analysis_dir, "au")
        for rno, rows in preds.items():
            scoring_by_race[int(rno)] = [
                {
                    "horse": _norm_horse_id(r.get("horse_no")),
                    "horse_no": _norm_horse_id(r.get("horse_no")),
                    "horse_name": str(r.get("horse_name") or "").strip(),
                    "rank": _parse_rank(r.get("rank")),
                    "score": _first_float(r, ("ability_score", "rank_score", "composite_score")),
                }
                for r in rows
                if _norm_horse_id(r.get("horse_no")) is not None
            ]
    return scoring_by_race


def load_au_scoring_dirs(
    meeting_dirs: Path | str | Iterable[Path | str],
    use_snapshot: bool = False,
) -> dict[tuple[str, int], dict[str, Any]]:
    """讀取 AU 賽日目錄嘅 `Race_*_Auto_Scoring.csv` 同 reflector core 賽果。"""
    core = _core()
    out: dict[tuple[str, int], dict[str, Any]] = {}

    for meeting_dir in _expand_au_meeting_dirs(meeting_dirs):
        if not meeting_dir.is_dir():
            continue
        meeting_name = meeting_dir.name
        date = _extract_date(meeting_name)

        results_file = core.find_existing_results_file("au", meeting_dir)
        results = core.load_structured_results("au", Path(results_file)) if results_file else {}

        if not date and results:
            for race_res in results.values():
                meta = race_res.get("meta") or {}
                for k in ("date", "start_time", "race_date"):
                    d = _extract_date("", str(meta.get(k) or ""))
                    if d:
                        date = d
                        break
                if date:
                    break

        if use_snapshot:
            snapshot, _created, cutoff = core.select_prerace_snapshot(meeting_dir, "au")
            analysis_dir = Path(snapshot) if (snapshot is not None and cutoff is not None) else None
        else:
            analysis_dir = meeting_dir

        if analysis_dir is None:
            continue

        scoring_by_race = _load_au_scoring_from_dir(analysis_dir, core)
        for rno in sorted(scoring_by_race):
            pred_rows = scoring_by_race[rno]
            race_result = results.get(rno) or {}
            scratched = core.scratched_numbers(race_result, pred_rows) if race_result else set()
            active_entries = [row for row in pred_rows if row["horse"] not in scratched]
            ranks = _derive_ranks(active_entries)

            finish: dict[int | str, int] = {}
            for row in race_result.get("results") or []:
                hno = _norm_horse_id(row.get("horse_no"))
                pos = _parse_pos(row.get("placing"))
                if hno is not None and hno not in scratched and pos is not None:
                    finish[hno] = pos

            out[(meeting_name, int(rno))] = {
                "date": date,
                "meeting": meeting_name,
                "race": int(rno),
                "ranks": ranks,
                "finish": finish,
            }

    return out


# ---------------------------------------------------------------- 配對比較

def _race_sort_key(key: Any, row: Mapping[str, Any]) -> tuple[str, str, int, str]:
    race_val = row.get("race")
    race_int = race_val if isinstance(race_val, int) else (_parse_int(race_val) or 0)
    return (
        str(row.get("date") or ""),
        str(row.get("meeting") or ""),
        race_int,
        str(race_val if race_val is not None else key),
    )


def _race_ref(key: Any, row: Mapping[str, Any]) -> dict[str, Any]:
    meeting = str(row.get("meeting") or "")
    race = row.get("race")
    race_key_str = f"{meeting}#R{race}" if isinstance(key, tuple) else str(key)
    return {
        "race_key": race_key_str,
        "date": str(row.get("date") or ""),
        "meeting": meeting,
        "race": race,
    }


def _normalize_protected_days(protected_days: str | Iterable[str] | None) -> list[str]:
    if not protected_days:
        return []
    raw_tokens = [protected_days] if isinstance(protected_days, str) else list(protected_days)
    days: set[str] = set()
    for token in raw_tokens:
        for part in str(token).split(","):
            cleaned = part.strip()
            if cleaned:
                days.add(cleaned)
    return sorted(days)


def _summarize_metric(records: Sequence[Mapping[str, Any]], key: str, label: str) -> dict[str, Any]:
    counts = {
        "wrong_to_right": 0,
        "right_to_wrong": 0,
        "both_right": 0,
        "both_wrong": 0,
    }
    flipped_races: list[dict[str, Any]] = []
    evaluable = 0

    for rec in records:
        outcome = rec.get(key)
        if outcome is None:
            continue
        evaluable += 1
        b_ok = bool(outcome["base"])
        c_ok = bool(outcome["cand"])
        if not b_ok and c_ok:
            counts["wrong_to_right"] += 1
            direction = "wrong_to_right"
        elif b_ok and not c_ok:
            counts["right_to_wrong"] += 1
            direction = "right_to_wrong"
        elif b_ok and c_ok:
            counts["both_right"] += 1
            continue
        else:
            counts["both_wrong"] += 1
            continue

        flipped_races.append(
            {
                "race_key": rec["race_key"],
                "date": rec["date"],
                "meeting": rec["meeting"],
                "race": rec["race"],
                "direction": direction,
                "base_outcome": b_ok,
                "cand_outcome": c_ok,
                "base_topk": rec["base_topk"],
                "cand_topk": rec["cand_topk"],
                "winners": rec["winners"],
                "actual_top3": rec["actual_top3"],
            }
        )

    base_hits = counts["right_to_wrong"] + counts["both_right"]
    cand_hits = counts["wrong_to_right"] + counts["both_right"]
    return {
        "label": label,
        "evaluable_races": evaluable,
        "counts": counts,
        "base_hits": base_hits,
        "cand_hits": cand_hits,
        "net_delta": cand_hits - base_hits,
        "flipped_races": flipped_races,
    }


def _summarize_identical_topk(records: Sequence[Mapping[str, Any]], top_k: int) -> dict[str, Any]:
    identical_races: list[dict[str, Any]] = []
    changed_races: list[dict[str, Any]] = []

    for rec in records:
        ref = {
            "race_key": rec["race_key"],
            "date": rec["date"],
            "meeting": rec["meeting"],
            "race": rec["race"],
        }
        if rec["identical_topk"]:
            identical_races.append(ref)
        else:
            changed_races.append(
                {
                    **ref,
                    "base_topk": rec["base_topk"],
                    "cand_topk": rec["cand_topk"],
                }
            )

    total = len(records)
    return {
        "top_k": top_k,
        "identical_count": len(identical_races),
        "changed_count": len(changed_races),
        "total_paired": total,
        "identical_rate": (len(identical_races) / total) if total else None,
        "identical_races": identical_races,
        "changed_races": changed_races,
    }


def _evaluate_race_side(picks: Sequence[Any], finish: Mapping[Any, int]) -> tuple[dict[str, Any] | None, list[Any], list[Any]]:
    if not picks or not finish:
        return None, [], []
    ordered_finish = sorted(finish.items(), key=lambda kv: (int(kv[1]), _horse_sort_key(kv[0])))
    actual_top3 = [h for h, pos in ordered_finish if 1 <= int(pos) <= 3]
    winners = [h for h, pos in ordered_finish if int(pos) == 1]
    if not actual_top3 and not winners:
        return None, [], []
    metrics = race_metrics(picks, actual_top3, actual_pos=finish)
    return metrics, actual_top3, winners


def compare(
    base: Mapping[Any, Mapping[str, Any]],
    cand: Mapping[Any, Mapping[str, Any]],
    protected_days: str | Iterable[str] | None = None,
    top_k: int = 4,
) -> dict[str, Any]:
    """對比 baseline 同 candidate 逐場排名與賽果，產出配對翻轉結構。"""
    if top_k < 1:
        raise ValueError("top_k 必須 ≥ 1")

    prot_list = _normalize_protected_days(protected_days)
    prot_set = set(prot_list)

    base_keys = set(base)
    cand_keys = set(cand)
    common_keys = sorted(base_keys & cand_keys, key=lambda k: _race_sort_key(k, base[k]))
    missing_in_cand = [
        _race_ref(k, base[k])
        for k in sorted(base_keys - cand_keys, key=lambda k: _race_sort_key(k, base[k]))
    ]
    missing_in_base = [
        _race_ref(k, cand[k])
        for k in sorted(cand_keys - base_keys, key=lambda k: _race_sort_key(k, cand[k]))
    ]

    per_race: list[dict[str, Any]] = []
    unevaluable_winner: list[dict[str, Any]] = []
    unevaluable_top3: list[dict[str, Any]] = []
    finish_mismatches: list[dict[str, Any]] = []

    for key in common_keys:
        b = base[key]
        c = cand[key]
        ref = _race_ref(key, b)
        b_picks = _ordered_picks(b.get("ranks") or {})
        c_picks = _ordered_picks(c.get("ranks") or {})
        b_topk = b_picks[:top_k]
        c_topk = c_picks[:top_k]
        identical_topk = bool(b_picks) and bool(c_picks) and (b_topk == c_topk)

        b_fin = b.get("finish") or {}
        c_fin = c.get("finish") or {}
        if b_fin and c_fin and dict(b_fin) != dict(c_fin):
            finish_mismatches.append(ref)

        b_eff_fin = b_fin or c_fin
        c_eff_fin = c_fin or b_fin
        b_metrics, b_top3, b_winners = _evaluate_race_side(b_picks, b_eff_fin)
        c_metrics, c_top3, c_winners = _evaluate_race_side(c_picks, c_eff_fin)

        first_pick_wins = None
        if b_metrics is not None and c_metrics is not None and b_winners and c_winners:
            first_pick_wins = {
                "base": bool(b_metrics["champion"]),
                "cand": bool(c_metrics["champion"]),
            }
        else:
            unevaluable_winner.append(ref)

        top3_all_in_top4 = None
        if b_metrics is not None and c_metrics is not None and len(b_top3) >= 3 and len(c_top3) >= 3:
            top3_all_in_top4 = {
                "base": bool(b_metrics["gold"]),
                "cand": bool(c_metrics["gold"]),
            }
        else:
            unevaluable_top3.append(ref)

        per_race.append(
            {
                **ref,
                "base_topk": b_topk,
                "cand_topk": c_topk,
                "identical_topk": identical_topk,
                "winners": b_winners or c_winners,
                "actual_top3": b_top3 or c_top3,
                "first_pick_wins": first_pick_wins,
                "top3_all_in_top4": top3_all_in_top4,
            }
        )

    metrics_summary = {
        key: _summarize_metric(per_race, key, label)
        for key, label in METRIC_SPECS
    }
    identical_summary = _summarize_identical_topk(per_race, top_k)

    protected_block = None
    if prot_list:
        prot_races = [r for r in per_race if r["date"] in prot_set]
        prot_missing_in_cand = [r for r in missing_in_cand if r["date"] in prot_set]
        prot_missing_in_base = [r for r in missing_in_base if r["date"] in prot_set]
        prot_finish_mismatches = [r for r in finish_mismatches if r["date"] in prot_set]
        present_days = {r["date"] for r in prot_races}
        missing_days = [d for d in prot_list if d not in present_days]
        prot_identical = _summarize_identical_topk(prot_races, top_k)
        unchanged_proven = bool(
            len(prot_races) > 0
            and not missing_days
            and not prot_missing_in_cand
            and not prot_missing_in_base
            and not prot_finish_mismatches
            and prot_identical["changed_count"] == 0
        )
        protected_block = {
            "days": prot_list,
            "paired_races": len(prot_races),
            "missing_days": missing_days,
            "missing_in_cand": prot_missing_in_cand,
            "missing_in_base": prot_missing_in_base,
            "finish_mismatches": prot_finish_mismatches,
            "metrics": {
                key: _summarize_metric(prot_races, key, label)
                for key, label in METRIC_SPECS
            },
            "identical_topk": prot_identical,
            "unchanged_proven": unchanged_proven,
        }

    return {
        "top_k": top_k,
        "protected_days": prot_list,
        "disclaimer": DISCLAIMER_TEXT,
        "coverage": {
            "base_total": len(base),
            "cand_total": len(cand),
            "paired_total": len(common_keys),
            "base_dates": sorted({str(r.get("date") or "") for r in base.values() if r.get("date")}),
            "cand_dates": sorted({str(r.get("date") or "") for r in cand.values() if r.get("date")}),
            "missing_in_cand": missing_in_cand,
            "missing_in_base": missing_in_base,
            "unevaluable_winner": unevaluable_winner,
            "unevaluable_top3": unevaluable_top3,
            "finish_mismatches": finish_mismatches,
        },
        "metrics": metrics_summary,
        "identical_topk": identical_summary,
        "protected": protected_block,
        "per_race": per_race,
    }


# ---------------------------------------------------------------- 報告輸出（香港廣東話 Markdown）

def _fmt_race(r: Mapping[str, Any]) -> str:
    return f"{r['meeting']} 第{r['race']}場（{r['date'] or '無日期'}）"


def _fmt_picks(picks: Sequence[Any]) -> str:
    return "[" + ", ".join(str(x) for x in picks) + "]" if picks else "[]"


def _render_metric_table(metrics: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 指標 | 可評估場數 | Baseline 命中 | Candidate 命中 | 淨變化 | 錯→啱 | 啱→錯 | 兩版啱 | 兩版錯 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, _label in METRIC_SPECS:
        m = metrics[key]
        c = m["counts"]
        lines.append(
            f"| {m['label']} | {m['evaluable_races']} | {m['base_hits']} | {m['cand_hits']} | "
            f"{m['net_delta']:+d} | {c['wrong_to_right']} | {c['right_to_wrong']} | "
            f"{c['both_right']} | {c['both_wrong']} |"
        )
    return lines


def _render_flips(metrics: Mapping[str, Any], top_k: int) -> list[str]:
    lines: list[str] = []
    for key, _label in METRIC_SPECS:
        m = metrics[key]
        flips = m["flipped_races"]
        lines.append(f"### {m['label']} — 翻轉場次（共 {len(flips)} 場）")
        if not flips:
            lines.append("- 無翻轉場次。")
            continue
        for f in flips:
            arrow = "錯→啱 ✅" if f["direction"] == "wrong_to_right" else "啱→錯 ❌"
            target = f"頭馬 {f['winners']}" if key == "first_pick_wins" else f"官方頭三 {f['actual_top3']}"
            lines.append(
                f"- [{arrow}] {_fmt_race(f)}｜Base 前{top_k}: {_fmt_picks(f['base_topk'])} → "
                f"Cand 前{top_k}: {_fmt_picks(f['cand_topk'])}｜{target}"
            )
    return lines


def render_markdown(report: Mapping[str, Any], platform: str | None = None) -> str:
    """輸出香港廣東話 Markdown 配對重播翻轉報告。"""
    top_k = int(report["top_k"])
    plat_tag = f"（{platform.upper()}）" if platform else ""
    cov = report["coverage"]

    lines: list[str] = [
        f"# 配對重播翻轉報告{plat_tag}",
        "",
        "> ⚠️ **定位聲明（非判決）**：本報告係配合判決尺（`docs/model-evaluation-contract.md`）一齊交嘅**描述性核對**，**唔係** PASS／REJECT 判決。",
        "> ⚠️ **保護日紀律**：保護日一旦反覆用嚟望住調參，就已經用咗嚟開發、**唔再係保護日**，必須換一批新賽日。",
        "",
        "## 覆蓋率與缺場核數",
        f"- Baseline：{cov['base_total']} 場（{len(cov['base_dates'])} 日）",
        f"- Candidate：{cov['cand_total']} 場（{len(cov['cand_dates'])} 日）",
        f"- 成功配對：{cov['paired_total']} 場",
    ]

    missing_items = (
        ("Baseline 有、Candidate 缺", cov["missing_in_cand"]),
        ("Candidate 有、Baseline 缺", cov["missing_in_base"]),
        ("欠有效頭馬賽果（首選贏不可評）", cov["unevaluable_winner"]),
        ("欠完整頭三賽果（頭四全包不可評）", cov["unevaluable_top3"]),
        ("兩邊賽果名次唔一致", cov["finish_mismatches"]),
    )
    has_gap = any(items for _title, items in missing_items)
    if not has_gap:
        lines.append("- ✅ 兩邊場次與賽果完全對齊，無缺漏場次。")
    else:
        for title, items in missing_items:
            if not items:
                continue
            lines.append(f"- ⚠️ {title}（{len(items)} 場）：" + "、".join(_fmt_race(r) for r in items))

    prot = report.get("protected")
    if prot is not None:
        lines.extend(["", f"## 保護日核對（{', '.join(prot['days'])}）"])
        ident = prot["identical_topk"]
        rate_str = f"（{ident['identical_rate'] * 100:.1f}%）" if ident["identical_rate"] is not None else ""
        lines.append(
            f"- 配對場數：{prot['paired_races']} 場｜有序前 {top_k} 完全相同：{ident['identical_count']}/{ident['total_paired']}{rate_str}"
            f"｜有序前 {top_k} 有變動：{ident['changed_count']} 場"
        )
        if prot["unchanged_proven"]:
            lines.append(f"- ✅ **已證明保護日有序前 {top_k} 完全不變**（變動場數 = 0，且無缺日／缺場）。")
        else:
            lines.append(f"- ❌ **未能證明保護日有序前 {top_k} 完全不變**：")
            if prot["paired_races"] == 0:
                lines.append("  - 保護日配對場數為 0。")
            if prot["missing_days"]:
                lines.append(f"  - 缺失保護日（無任何配對場次）：{', '.join(prot['missing_days'])}")
            if prot["missing_in_cand"]:
                lines.append("  - Baseline 有、Candidate 缺：" + "、".join(_fmt_race(r) for r in prot["missing_in_cand"]))
            if prot["missing_in_base"]:
                lines.append("  - Candidate 有、Baseline 缺：" + "、".join(_fmt_race(r) for r in prot["missing_in_base"]))
            if prot["finish_mismatches"]:
                lines.append("  - 兩邊賽果唔一致：" + "、".join(_fmt_race(r) for r in prot["finish_mismatches"]))
            for ch in ident["changed_races"]:
                lines.append(
                    f"  - 變動場次：{_fmt_race(ch)}｜Base 前{top_k}: {_fmt_picks(ch['base_topk'])} → "
                    f"Cand 前{top_k}: {_fmt_picks(ch['cand_topk'])}"
                )
        lines.append("")
        lines.extend(_render_metric_table(prot["metrics"]))
        lines.append("")
        lines.extend(_render_flips(prot["metrics"], top_k))

    lines.extend(["", "## 全量配對結果", ""])
    lines.extend(_render_metric_table(report["metrics"]))
    lines.append("")
    lines.extend(_render_flips(report["metrics"], top_k))

    ident_all = report["identical_topk"]
    rate_all = f"（{ident_all['identical_rate'] * 100:.1f}%）" if ident_all["identical_rate"] is not None else ""
    lines.extend([
        "",
        f"## 有序前 {top_k} 一致性（全量）",
        f"- 完全相同：{ident_all['identical_count']}/{ident_all['total_paired']}{rate_all}｜有變動：{ident_all['changed_count']} 場",
    ])
    for ch in ident_all["changed_races"]:
        lines.append(
            f"- {_fmt_race(ch)}｜Base 前{top_k}: {_fmt_picks(ch['base_topk'])} → Cand 前{top_k}: {_fmt_picks(ch['cand_topk'])}"
        )

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- CLI

def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="配對重播翻轉報告（HKJC JSONL / AU Scoring CSV）")
    ap.add_argument("--platform", required=True, choices=("hkjc", "au"), help="平台：hkjc 或 au")
    ap.add_argument("--base", help="HKJC baseline JSONL 路徑")
    ap.add_argument("--cand", help="HKJC candidate JSONL 路徑")
    ap.add_argument("--base-dirs", nargs="+", help="AU baseline 賽日目錄（可多個）")
    ap.add_argument("--cand-dirs", nargs="+", help="AU candidate 賽日目錄（可多個）")
    ap.add_argument("--use-snapshot", action="store_true", help="AU 模式改讀賽前快照目錄（預設讀目錄本身）")
    ap.add_argument("--protected-days", nargs="*", default=None, help="保護賽日（YYYY-MM-DD，逗號或空白分隔）")
    ap.add_argument("--top-k", type=int, default=4, help="有序前 K 比較長度（預設 4）")
    ap.add_argument("--json", dest="json_out", help="寫出 JSON 報告路徑")
    ap.add_argument("--md", dest="md_out", help="寫出 Markdown 報告路徑（預設印去 stdout）")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)

    if args.platform == "hkjc":
        if not args.base or not args.cand:
            ap.error("--platform hkjc 必須同時提供 --base 同 --cand")
        base_data = load_hkjc_replay_jsonl(args.base)
        cand_data = load_hkjc_replay_jsonl(args.cand)
    else:
        if not args.base_dirs or not args.cand_dirs:
            ap.error("--platform au 必須同時提供 --base-dirs 同 --cand-dirs")
        base_data = load_au_scoring_dirs(args.base_dirs, use_snapshot=args.use_snapshot)
        cand_data = load_au_scoring_dirs(args.cand_dirs, use_snapshot=args.use_snapshot)

    report = compare(base_data, cand_data, protected_days=args.protected_days, top_k=args.top_k)
    md_text = render_markdown(report, platform=args.platform)

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.md_out:
        md_path = Path(args.md_out)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md_text, encoding="utf-8")
    else:
        print(md_text, end="")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
