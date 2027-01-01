#!/usr/bin/env python3
"""每日自動覆盤（自學循環 L1，Kelvin 2026-11-26；設計 docs/plans/2026-11-26-self-learning-loop.md）。

照 11-18 跑馬地人手覆盤嘅做法，每個賽日自動出一份：
  1. **對市場**：模型頭三入前三 vs 市場（SP 頭三）、首選贏 vs 大熱贏、頭馬喺模型頭五。
  2. **失手分類**：直接讀 `Miss_Autopsy.json`（輸入有問題／擠迫／市場都估唔中／模型判錯）同 Gold／Good 標籤。
  3. **逐場表**：被低估（入前三、模型 ≥4）同被高估（模型頭三、唔入前三）嘅馬，附「邊個維度推高／拉低」——
     直接用 Logic `python_auto.tags`（同 dashboard chip 同一份，`impact` = 對綜合分嘅貢獻），唔另計。
  4. **跨日核實（描述，唔係判決）**：今日嘅組別（tag／備戰階段／相隔日數／模型獨家睇好）喺之前 N 個 live 賽日
     嘅模型殘差（實際 − 賽前校準機率）同市場殘差（實際 − 去水市場機率），按賽日 cluster bootstrap 95% CI。
     **唔會**據此改模型；篩選／判決係 L3／L4 嘅事（每季、Holm、預先登記 forward）。
  5. **核數**：每個場次應有幾多場（有賽果）、用到幾多場、冇用嘅原因；有缺就喺報告頂寫明。

機率：`model_probability.walk_forward`（每個賽日只用之前賽日 fit），同校準板同一條公式；市場 = SP（HKJC 最終獨贏）
`devig.power` 去水，入頭三用 `market_ruler.harville_top3`。賠率只做賽後評估，唔入模型。

輸出：`<WongChoiControl>/reviews/<platform>/<date>.json`＋`.md`。

    python3 post_review.py --platform au --date 2026-11-25 [--trail-days 20] [--telegram]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import os
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent
REPO = HERE.parents[3]
for _p in (str(HERE), str(SHARED), str(REPO), str(SHARED.parent / "shared_wong_choi")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import model_probability as M  # noqa: E402
from sealed_snapshot import SealedSnapshot, SnapshotCorrupt  # noqa: E402
from cohort_defs import days_bin, hkjc_days_from_logic  # noqa: E402
from au_learning_atoms import ATOMS as AU_NEW_ATOMS, atom_value as au_atom_value  # noqa: E402
from learning_snapshot_observer import WitnessChanged, WitnessOffline  # noqa: E402

VERSION = "post-review-v1"
TRAIL_DAYS = {"au": 20, "hkjc": 10}
BOOT = 1000
MIN_COHORT_N = 30          # 跨日樣本少過呢個唔報 CI
TODAY_MIN_N = 4            # 今日組別最少幾匹先列


# ---------------------------------------------------------------- 讀數

def _core():
    return M._core()


def snapshot_reason(meeting_dir: Path, core, cutoff) -> dict:
    """Display diagnosis only; selection and statistical eligibility stay unchanged."""
    try:
        return _snapshot_reason(meeting_dir, core, cutoff)
    except OSError:
        return {'reason': 'snapshot_read_error'}
    except SnapshotCorrupt as exc:
        if isinstance(exc.__cause__, OSError):
            return {'reason': 'snapshot_read_error'}
        raise


def _snapshot_reason(meeting_dir: Path, core, cutoff) -> dict:
    from wongchoi_paths import prediction_snapshot_dir
    from sealed_snapshot import load_manifest

    full, per_race, other = [], False, False
    for name in core.SNAPSHOT_DIRS:
        root = prediction_snapshot_dir(meeting_dir, name)
        try:
            entries = list(os.scandir(root))
        except FileNotFoundError:
            continue
        for entry in entries:
            if entry.name.startswith('.') or not entry.is_dir():
                continue
            manifest = Path(entry.path) / 'manifest.json'
            try:
                manifest.stat()
            except FileNotFoundError:
                continue
            # Path.glob/is_file can hide access errors; check every entry explicitly.
            with os.scandir(entry.path) as files:
                for file in files:
                    file.stat()
            try:
                created = datetime.fromisoformat(load_manifest(manifest)[0]['created_at'])
                if created.tzinfo is None:
                    raise ValueError('missing timezone')
                sealed = SealedSnapshot(manifest.parent)
                scope = json.loads(sealed.read('Race_Snapshot_Scope.json')) if sealed.names('Race_Snapshot_Scope.json') else {}
                if not isinstance(scope, dict):
                    raise ValueError('invalid scope')
                if scope.get('scope') == 'per_race':
                    per_race = True
                elif sealed.names('Race_*_Auto_Scoring.csv'):
                    full.append(created)
                else:
                    other = True
            except (ValueError, KeyError, TypeError) as exc:
                raise SnapshotCorrupt(f'{manifest}：快照資料壞咗') from exc
    if full and min(full) >= cutoff:
        return {'reason': 'late_snapshot', 'earliest_snapshot': min(full).isoformat()}
    if full or other:
        return {'reason': 'snapshot_unusable'}
    return {'reason': 'per_race_only' if per_race else 'no_snapshot'}


def reason_text(row: dict) -> str:
    reason = row.get('reason')
    if isinstance(reason, str) and reason.startswith('封存快照壞咗'):
        return '封存快照損壞／讀取失敗'
    if reason == 'no_snapshot' and 'reason_text' not in row:
        return '未有合資格快照（舊覆盤未細分）'
    if reason == 'late_snapshot':
        return '全場快照遲過截止（最早 ' + row.get('earliest_snapshot', '時間未知') + '）'
    if reason == 'excluded':
        return '刻意剔走（' + row.get('exclusion_reason', '原因未知') + '）'
    return {'no_results': '冇賽果，原因未能核實', 'void': '已取消，冇賽果', 'per_race_only': '只有逐場快照', 'no_snapshot': '完全冇快照', 'snapshot_read_error': '快照讀取失敗',
            'snapshot_unusable': '快照資料不完整'}.get(reason, reason or ('預測唔齊' if row.get('missing') else ''))


def _logic_doc(analysis_dir: Path, race_num: int):
    p = Path(analysis_dir) / f"Race_{race_num}_Logic.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _horses_from_doc(doc):
    out = {}
    horses = doc.get("horses") if isinstance(doc, dict) else None
    if not isinstance(horses, dict):
        return {}
    for key, h in horses.items():
        if not isinstance(h, dict):
            continue
        try:
            n = int(float(h.get("horse_number") or key))
        except (TypeError, ValueError, OverflowError):
            continue
        out[n] = h
    return out


def _logic_horses(analysis_dir: Path, race_num: int) -> dict[int, dict]:
    return _horses_from_doc(_logic_doc(analysis_dir, race_num))


def _comparison_field(seal, race, predictions):
    doc = json.loads(seal.verified(f"Race_{race}_Logic.json"))
    entries = doc["horses"]
    if not isinstance(entries, dict) or any(not isinstance(h, dict) or str(h.get("horse_number", key)) != key
                                            for key, h in entries.items()):
        raise ValueError("Logic 馬號同名單索引對唔上")
    horses = _horses_from_doc(doc)
    field = {}
    for row in predictions:
        no, name = row["horse_no"], row["horse_name"]
        horse = horses.get(no) or {}
        if not name or horse.get("horse_name") != name or no in field:
            raise ValueError("馬號或馬名對唔上")
        rank = row.get("rank")
        engine_rank = row.get("engine_rank", rank)
        field[no] = {"name": name, "rank": rank if rank and 0 < rank < 999 else None,
                     "engine_rank": engine_rank if engine_rank and 0 < engine_rank < 999 else None, "jockey": horse.get("jockey") or None}
    if not field or set(field) != {n for n, h in horses.items() if not h.get("scratched")}:
        raise ValueError("出馬名單同評分列對唔上")
    return field


def au_race_updates(meeting, baseline, core):
    """Compare only independently sealed updates completed after the official baseline and before jump."""
    directory = str(SHARED.parent / "au_racing/au_wong_choi_auto/scripts")
    if directory not in sys.path:
        sys.path.insert(0, directory)
    import au_sectional_audit as audit
    match = audit._MEETING.fullmatch(meeting.name)
    if not match:
        return {}
    day, _, count = match.groups()
    updates = {}
    try:
        options, jumps = audit._options(meeting, day, int(count), Counter())
        predictions = core.official_prediction_rows(baseline, "au")
        results_file = core.find_existing_results_file("au", meeting)
        results = core.load_structured_results("au", results_file) if results_file else {}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        return {"status": f"逐場對照未核實（{type(exc).__name__}）"}
    for race, rows in predictions.items():
        item = updates[str(race)] = {"baseline": baseline.name, "status": "未有可核實嘅逐場更新"}
        pool = options.get(race, [])
        base = next((s for s, scoped in pool if not scoped and s.path == baseline), None)
        if not base:
            continue
        candidates = [s for s, scoped in pool if scoped and s.completed and
                      (base.completed or base.created) < s.created <= s.completed < jumps[race]]
        if not candidates:
            continue
        latest = max(s.completed for s in candidates)
        choices = [s for s in candidates if s.completed == latest]
        if len(choices) != 1:
            item["status"] = "同時有多份逐場更新，未能識別"
            continue
        update = choices[0]
        try:
            old = _comparison_field(base, race, rows)
            new = _comparison_field(update, race, core.official_prediction_rows(update.path, "au")[race])
            scratched = core.scratched_numbers(results.get(race) or {}, rows)
            changes = []
            for n in sorted(old.keys() | new.keys()):
                a, b = old.get(n), new.get(n)
                if a and b and a["name"] != b["name"]:
                    raise ValueError("兩版馬名唔一致")
                if a != b:
                    changes.append({"no": n, "before": a, "after": b,
                                    "status": "新增" if not a else "更新" if b else "退出" if n in scratched else "逐場未列"})
            item.update(status="已核實", update=update.path.name, completed_at=latest.isoformat(), changes=changes)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            item["status"] = f"逐場資料未核實（{type(exc).__name__}）"
    return updates


def render_race_update(item):
    lines = [f"全日 {item['baseline']} → 逐場 {item.get('update', '—')}（{item['status']}）"]
    for change in item.get("changes", []):
        a, b = change["before"] or {}, change["after"] or {}
        lines.append(f"#{change['no']} {a.get('name') or b['name']}（{change['status']}）："
                     f"騎師 {a.get('jockey') or '—'} → {b.get('jockey') or '—'}，"
                     f"正式排名 {a.get('rank') or '—'} → {b.get('rank') or '—'}，"
                     f"引擎排名 {a.get('engine_rank') or '—'} → {b.get('engine_rank') or '—'}")
    return "；".join(lines)


def _au_candidates(doc, horse_no):
    """Only discard definite negatives for the exact uniquely identified horse."""
    try:
        horses = doc["horses"]
        race = doc["race_analysis"]
        if not isinstance(horses, dict) or not isinstance(race, dict):
            return AU_NEW_ATOMS
        matches = [h for k, h in horses.items() if isinstance(h, dict)
                   and str(h.get("horse_number") or k) == str(horse_no)]
        if len(matches) != 1:
            return AU_NEW_ATOMS
        values = [au_atom_value(matches[0], race, atom) for atom in AU_NEW_ATOMS]
        # Missing evidence for one atom still requires verification of that atom.
        # Independent, explicitly false atoms cannot be members.
        return tuple(atom for atom, value in zip(AU_NEW_ATOMS, values) if value is not False)
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return AU_NEW_ATOMS


from contextvars import ContextVar  # noqa: E402
_SKIP_NEW_ATOMS = ContextVar("post_review_skip_new_atoms", default=False)


def _au_sealed_atoms(snapshot, meeting: str, race_num: int, horse_no: int, candidates=AU_NEW_ATOMS) -> list[str]:
    if _SKIP_NEW_ATOMS.get() or not candidates:
        return []
    from learning_sealed_extract import verified_au_atoms
    key = {"meeting": meeting, "race": race_num, "horse_no": horse_no}
    return sorted(verified_au_atoms(snapshot, key, candidates))


def _tags(pa: dict) -> list[dict]:
    """AU：python_auto.tags；HKJC：python_auto.summary.tags（同 dashboard chip 同一份）。"""
    pa = pa if isinstance(pa, dict) else {}
    summary = pa.get("summary") if isinstance(pa.get("summary"), dict) else {}
    t = pa.get("tags") or summary.get("tags") or {}
    t = t if isinstance(t, dict) else {}
    rows = []
    for tone in ("good", "bad", "note", "info"):
        entries = t.get(tone)
        for x in entries if isinstance(entries, list) else []:
            if isinstance(x, dict) and isinstance(x.get("key"), str) and x["key"]:
                label = x.get("label") if isinstance(x.get("label"), str) and x.get("label") else x["key"]
                rows.append({"key": x["key"], "label": label, "tone": tone,
                             "impact": x.get("impact"), "scored": bool(x.get("scored"))})
    return rows


def _days_bin(d) -> str | None:
    """相隔日數組別：定義喺 `cohort_defs.days_bin`（覆盤同 AU forward arm 共用一份）。"""
    return days_bin(d)


INCIDENT_LABELS = {"B": "受阻", "S": "出閘慢", "W": "走外疊冇遮擋", "M": "醫療事故", "R": "騎法被查詢"}


def hkjc_incidents(results_file: Path) -> dict[int, dict[int, dict]]:
    """HKJC 賽後競賽事件報告 → {場: {馬號: {"text", "flags", "labels"}}}（Kelvin 2026-11-26：覆盤要睇埋賽後報告）。

    拆句用回放嘅 `hkjc_history_replay_build._incident_by_horse`、分類用引擎 `incident_history.flags`
    （同入分嘅「上仗走外疊／醫療」同一份 regex，唔另寫）。賽後資訊：只做覆盤解讀，**唔入組別、唔入模型**。"""
    sys.path.insert(0, str(REPO / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"))
    sys.path.insert(0, str(REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
    import hkjc_history_replay_build as rb
    from hkjc_racing_engine.incident_history import flags

    raw = json.loads(Path(results_file).read_text(encoding="utf-8"))
    out: dict[int, dict[int, dict]] = {}
    for key, race in (raw.items() if isinstance(raw, dict) else []):
        if not isinstance(race, dict):
            continue
        try:
            race_no = int(race.get("race_no") or key)
        except (TypeError, ValueError):
            continue
        by_code = rb._incident_by_horse(race.get("incident_report") or "")
        per = {}
        for row in race.get("results") or []:
            m = re.search(r"\(([A-Z]\d{3})\)", str(row.get("horse_name") or ""))
            try:
                n = int(str(row.get("horse_no") or "").strip())
            except ValueError:
                continue
            if m and m.group(1) in by_code:
                text = by_code[m.group(1)]
                f = flags(text) or ""
                per[n] = {"text": text, "flags": f, "labels": [INCIDENT_LABELS[c] for c in f if c in INCIDENT_LABELS]}
        out[race_no] = per
    return out


def meeting_detail(platform: str, meeting_dir: Path, core, *, snapshot_out=None) -> tuple[dict, dict]:
    from learning_snapshot_observer import observation_batch
    from live_record_exclusions import exclusion
    with observation_batch():
        details, recon = _meeting_detail(platform, meeting_dir, core, snapshot_out=snapshot_out)
    excluded = exclusion(platform, meeting_dir)
    if excluded:
        recon.update(reason='excluded', exclusion_reason=excluded.get('detail') or excluded['reason'])
    return details, recon


def _meeting_detail(platform: str, meeting_dir: Path, core, *, snapshot_out=None) -> tuple[dict, dict]:
    """→ ({(race, 馬號): detail}, 核數)。detail = 名、排名、tags、組別、名次、SP。只讀賽前快照。"""
    from wongchoi_paths import SnapshotArchiveOffline

    recon = {"meeting": meeting_dir.name, "results_races": 0, "detail_races": 0, "reason": None}
    results_file = (sorted(meeting_dir.glob("*全日賽果.json")) or [None])[0] if platform == "hkjc" \
        else core.find_existing_results_file(platform, meeting_dir)
    results = core.load_structured_results(platform, Path(results_file)) if results_file else {}
    if not results:
        recon["reason"] = "no_results"
        if platform == "au":
            daily = str(SHARED.parent / "au_racing" / "au_daily_auto")
            if daily not in sys.path:
                sys.path.insert(0, daily)
            from au_research_evidence import resolve_settlement_evidence
            try:
                proof = resolve_settlement_evidence(meeting_dir, event_id=meeting_dir.name)
                if proof["settlement_state"] == "void" and proof["summary"]["races_with_results"] == []:
                    recon["reason"] = "void"
            except (OSError, ValueError, AttributeError):
                pass  # Missing or conflicting evidence cannot establish cancellation.
        return {}, recon
    recon["results_races"] = len(results)
    try:
        snapshot, _created, _cut = core.select_prerace_snapshot(meeting_dir, platform)
        if snapshot is not None:
            SealedSnapshot(snapshot).verify()
    except SnapshotArchiveOffline:
        recon["reason"] = "offline"
        return {}, recon
    except SnapshotCorrupt as exc:
        recon["reason"] = f"封存快照壞咗：{exc}"
        return {}, recon
    if _cut is None:
        recon["reason"] = "缺開跑時間"
        return {}, recon
    if snapshot is None:
        try:
            recon.update(snapshot_reason(meeting_dir, core, _cut))
        except SnapshotArchiveOffline:
            recon['reason'] = 'offline'
        except SnapshotCorrupt as exc:
            recon['reason'] = f'封存快照壞咗：{exc}'
        return {}, recon
    if snapshot_out is not None:
        snapshot_out[meeting_dir.name] = Path(snapshot)
    # rank 跟正式（已發佈）排名；有混合收據嘅場次另帶 engine_rank（純引擎，組別用）
    preds = getattr(core, "official_prediction_rows", core.load_prediction_rows)(Path(snapshot), platform)
    incidents = {}
    if platform == "hkjc":
        try:
            incidents = hkjc_incidents(Path(results_file))
        except Exception as exc:  # noqa: BLE001 — 冇事件報告唔阻覆盤，但要寫低
            recon["incident_error"] = f"{type(exc).__name__}: {exc}"
        recon["incident_races"] = sum(1 for v in incidents.values() if v)
    out = {}
    for race_num in sorted(results):
        logic_path = Path(snapshot) / f"Race_{race_num}_Logic.json"
        race_info = (json.loads(logic_path.read_text(encoding="utf-8")).get("race_analysis") or {}) if platform == "hkjc" and logic_path.exists() else {}
        if platform == "au":
            doc = _logic_doc(Path(snapshot), int(race_num))
            logic = _horses_from_doc(doc)
        else:
            logic = _logic_horses(Path(snapshot), int(race_num))
        res = {r["horse_no"]: r for r in results[race_num].get("results") or [] if r.get("horse_no")}
        ranks = {p["horse_no"]: p for p in preds.get(race_num, [])}
        if not ranks:
            continue
        engine = {n: p["engine_rank"] for n, p in ranks.items() if "engine_rank" in p}
        recon["detail_races"] += 1
        for n, p in ranks.items():
            horse = logic.get(n, {})
            pa = horse.get("python_auto") if isinstance(horse.get("python_auto"), dict) else {}
            prep = pa.get("preparation_cycle") if isinstance(pa.get("preparation_cycle"), dict) else {}
            cohorts = [_cohort_key(t) for t in _tags(pa)]
            if platform == "au":
                try:
                    cohorts.extend(_au_sealed_atoms(snapshot, meeting_dir.name, int(race_num), int(n),
                                                    _au_candidates(doc, int(n))))
                except (WitnessOffline, WitnessChanged):
                    # 見證離線／變動：日報照出舊組別，新組別標待補（唔令成份覆盤中止）。
                    recon["atoms_pending"] = recon.get("atoms_pending", 0) + 1
            if prep.get("label"):
                cohorts.append(f"prep:{prep['label']}")
            days = hkjc_days_from_logic(horse, race_info) if platform == "hkjc" else (prep.get("days_since_last_run") if prep else horse.get("days_since_last"))
            b = _days_bin(days)
            if b:
                cohorts.append(f"days:{b}")
            r = res.get(n) or {}
            out[(int(race_num), n)] = {
                "name": p.get("horse_name"),
                "rank": p.get("rank") if (p.get("rank") or 999) < 999 else p.get("derived_rank"),
                "tags": _tags(pa), "cohorts": cohorts,
                "placing": int(r.get("placing") or 0), "sp": M._float(r.get("odds")),
                "incident": (incidents.get(int(race_num)) or {}).get(n),
                **({"engine_rank": engine[n]} if engine else {}),
            }
    return out, recon


# ---------------------------------------------------------------- 機率

def race_probs(race: dict, params: dict, platform: str) -> list[dict]:
    """race = model_probability 嘅場次（rows：n、ability、pos、sp）→ 每匹加 p_top3、p_win、m_top3、m_win。"""
    from calibration_board import _market     # 同校準板同一個去水（power）＋Harville
    ab = [x["ability"] for x in race["rows"]]
    t3 = M.top3_probs(ab, params, platform)
    w = M.win_probs(ab, params["beta_win"])
    mk = _market(race)
    mw, mt3 = (mk if mk else (None, None))
    rows = []
    for i, x in enumerate(race["rows"]):
        rows.append(dict(x, p_top3=float(t3[i]), p_win=float(w[i]),
                         m_top3=float(mt3[i]) if mt3 is not None else None,
                         m_win=float(mw[i]) if mw is not None else None, hit3=int(x["pos"] <= 3)))
    return rows


def _boot_ci(by_day: dict[str, list[float]], rng) -> list[float] | None:
    days = [d for d in by_day if by_day[d]]
    if len(days) < 3:
        return None
    sums = np.array([sum(by_day[d]) for d in days])
    cnts = np.array([len(by_day[d]) for d in days])
    idx = rng.integers(0, len(days), size=(BOOT, len(days)))
    est = sums[idx].sum(1) / cnts[idx].sum(1)
    return [float(np.quantile(est, 0.025)), float(np.quantile(est, 0.975))]


# ---------------------------------------------------------------- 主流程

def _next_day(d: str) -> str:
    return (Date.fromisoformat(d) + timedelta(days=1)).isoformat()


def build(platform: str, day: str, root: Path | None = None, trail_days: int | None = None, seed: int = 7) -> dict:
    from learning_snapshot_observer import observation_batch
    result = None
    try:
        with observation_batch():
            result = _build(platform, day, root, trail_days, seed)
    except (WitnessOffline, WitnessChanged):
        # 收尾見證離線／有新衝突：唔用已失效嘅新組別 —— 剔走新組別重出日報，標「待補」。
        token = _SKIP_NEW_ATOMS.set(True)
        try:
            result = _build(platform, day, root, trail_days, seed)
        finally:
            _SKIP_NEW_ATOMS.reset(token)
        result["atoms_witness"] = "pending"
    return result


def _build(platform: str, day: str, root: Path | None = None, trail_days: int | None = None, seed: int = 7) -> dict:
    root = Path(root) if root else M.default_root(platform)
    trail_days = trail_days or TRAIL_DAYS[platform]
    core = _core()
    races, sources = M.collect(platform, root, until=_next_day(day), shared_au=True)
    # 機率、校準、組別偏差一律用純引擎分（引擎檔永遠純引擎；engine_races 只確認冇混合欄位）；
    # `rank` 係已發佈（正式）排名，即係用戶見到嗰個（meeting_detail 讀收據）。
    races = M.engine_races(races)
    # 只計有賽前快照嘅場（Sol 2026-11-26）：model_probability 冇快照會退返讀場次目錄（可能係賽後重評）
    no_snapshot = Counter(r["meeting"] for r in races if not r.get("published_at"))
    meeting_paths = {m.name: m for m in M.meeting_list(platform, root)}
    missing_cutoff = {name for name, meeting in meeting_paths.items()
                      if (core.first_post_time(meeting) if platform == "hkjc" else core.au_prerace_cutoff(meeting)) is None}
    races = [r for r in races if r.get("published_at") and r["meeting"] in meeting_paths and r["meeting"] not in missing_cutoff]
    # Keep the full chronological training history. This report only reads
    # predictions for the recent window (including today when available).
    wf = M.walk_forward(races, platform, output_days=trail_days + 1 if trail_days > 0 else None)
    # 摘要／組別／核數同校準用同一份逐場合資格清單（`M.eligible`）；剔走嘅場另列原因入核數。
    excluded = M.ineligible(races, platform)
    races = M.eligible(races, platform)
    live_days = sorted(d for d in wf if d <= day)
    window = live_days[-(trail_days + 1):]            # 今日 + 之前 N 日
    if day not in wf:
        window = [d for d in window if d < day][-trail_days:]
    window_dates = set(window)
    meetings = {r["meeting"] for r in races if r["date"] == day or r["date"] in window_dates}
    detail, recon, updates = {}, [], {}
    for m in sorted(M.meeting_list(platform, root), key=lambda p: p.name):
        if m.name not in meetings and m.name[:10] != day:
            continue
        snapshots = {}
        got, rc = meeting_detail(platform, m, core, snapshot_out=snapshots)
        if platform == "au" and m.name[:10] == day and m.name in snapshots:
            updates[m.name] = au_race_updates(m, snapshots[m.name], core)
        if m.name[:10] == day:
            recon.append(rc)
        for (race, n), v in got.items():
            detail[(m.name, race, n)] = v

    rows = []                                           # 每匹：日期、場次、機率、組別
    join_missing = Counter()                            # 機率有、detail（排名／tags）冇 = 配唔到
    for r in races:
        if r["date"] not in window_dates or r["date"] not in wf:
            continue
        for x in race_probs(r, wf[r["date"]], platform):
            d = detail.get((r["meeting"], r["race"], x["n"]))
            if d is None or not d.get("rank"):
                join_missing[r["meeting"]] += 1
                d = d or {}
            rows.append(dict(x, date=r["date"], meeting=r["meeting"], race=r["race"],
                             rank=d.get("rank"), tags=d.get("tags") or [], cohorts=list(d.get("cohorts") or []),
                incident=d.get("incident"), **({"engine_rank": d["engine_rank"]} if "engine_rank" in d else {})))
    # 模型獨家睇好：模型頭三、市場（SP）第 6 或之後 —— 用 SP 分組只係賽後評估
    by_race = defaultdict(list)
    for x in rows:
        by_race[(x["meeting"], x["race"])].append(x)
    for rr in by_race.values():
        sp_rank = {x["n"]: i + 1 for i, x in enumerate(sorted((y for y in rr if y.get("sp")), key=lambda y: y["sp"]))}
        for x in rr:
            x["sp_rank"] = sp_rank.get(x["n"])
            rank = x.get("engine_rank") or x.get("rank")      # 組別定義跟純引擎，唔跟混合排名
            if rank and rank <= 3 and (sp_rank.get(x["n"]) or 0) >= 6:
                x["cohorts"].append("model:模型獨家睇好（模型頭三、SP 第 6+；用賽後 SP 分組，只做評估）")

    today = [x for x in rows if x["date"] == day]
    review = {
        "version": VERSION, "platform": platform, "date": day,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "probability": {"source": "model_probability.walk_forward（只用之前賽日 fit）",
                        "available": day in wf, "params": wf.get(day)},
        "reconciliation": _reconcile(recon, races, day, join_missing, no_snapshot, excluded),
        "summary": _summary(today, by_race, day),
        **({"race_updates": updates} if platform == "au" else {}),
        "meetings": _meetings(platform, root, day, by_race, detail),
        "cohorts": _cohorts(rows, day, window, np.random.default_rng(seed)),
        "window": {"days": [d for d in window if d < day], "n_days": len([d for d in window if d < day])},
        "sources": sources,
        "rules": "描述唔係判決：唔會據此改模型；篩選每季做（Holm），判決經預先登記 forward（設計 §2–§4）。",
    }
    review["pair_autopsy"] = _pair_autopsy(platform, day, root)
    if platform == "au" and (usage := _blend_usage(day, root)) is not None:
        review["blend_usage"] = usage
    return review


def _blend_usage(day: str, root: Path) -> dict | None:
    """AU 混合排名逐場用量（I436／I407，`au_blend_usage.py`）：只描述，失敗唔可以令覆盤失敗。"""
    try:
        path = str(REPO / ".agents/skills/au_racing/au_daily_auto")
        if path not in sys.path:
            sys.path.append(path)          # 排最後：唔好遮住其他同名 module
        import au_blend_usage
        return au_blend_usage.review_block(root, day)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _pair_autopsy(platform: str, day: str, root: Path | None) -> dict:
    """深入覆盤 L1.5 P1（docs/plans/2026-11-27-deep-autopsy.md §1 個案 a）：大熱贏但模型排第二，逐項拆分差。
    只係解釋：唔准用嚟調權重（EXP-20261013-01）。失敗唔可以令覆盤失敗。"""
    try:
        import pair_autopsy as PA
        return PA.autopsy_day(platform, day, root)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _reconcile(recon: list[dict], races: list[dict], day: str, join_missing: Counter | None = None,
               no_snapshot: Counter | None = None, excluded: list[dict] | None = None) -> dict:
    used = Counter(r["meeting"] for r in races if r["date"] == day)
    join_missing, no_snapshot = join_missing or Counter(), no_snapshot or Counter()
    ineligible = defaultdict(list)
    for e in excluded or []:
        if e["date"] == day:
            ineligible[e["meeting"]].append({"race": e["race"], "reason": e["reason"]})
    rows, missing, unjoined = [], 0, 0
    for rc in recon:
        n_used = used.get(rc["meeting"], 0)
        gap = rc["results_races"] - n_used
        missing += max(gap, 0)
        unjoined += join_missing.get(rc["meeting"], 0)
        bad = ineligible.get(rc["meeting"], [])
        row = dict(rc, prob_races=n_used, missing=max(gap, 0),
                   unjoined_horses=join_missing.get(rc["meeting"], 0), ineligible_races=bad,
                   reason=rc["reason"] or ("no_snapshot" if no_snapshot.get(rc["meeting"]) else None)
                   or ("ineligible:" + "、".join(sorted({b["reason"] for b in bad})) if bad else None))
        row['reason_text'] = ''
        row['reason_text'] = reason_text(row)
        rows.append(row)
    return {"meetings": rows, "missing_races": missing, "unjoined_horses": unjoined, "ok": missing == 0 and unjoined == 0,
            "note": "missing = 有賽果但機率／配對用唔到嘅場（冇賽前快照、斷碟、預測唔齊、唔合校準資格，後者逐場列喺 ineligible_races）；"
                    "unjoined = 有機率但搵唔到排名／tags 嘅馬（唔入低估／高估表）。機率只喺完賽馬入面計（同校準板）。"}


def _summary(today: list[dict], by_race: dict, day: str) -> dict:
    races = [rr for (m, _r), rr in by_race.items() if rr and rr[0]["date"] == day]
    out = {"races": len(races), "model_top3_hits": 0, "market_top3_hits": 0, "slots": 0,
           "model_top1_wins": 0, "fav_wins": 0, "winner_in_model_top5": 0,
           "model_logloss_top3": None, "market_logloss_top3": None,
           "market_races": 0, "market_horses": 0}      # log-loss 實際計咗幾多場、幾多匹（有市場機率嘅先計）
    ll_m, ll_k = [], []
    for rr in races:
        top3 = {x["n"] for x in rr if x["pos"] <= 3}
        mod = [x for x in rr if x.get("rank") and x["rank"] <= 3]
        mkt = [x for x in rr if x.get("sp_rank") and x["sp_rank"] <= 3]
        out["slots"] += min(3, len(rr))
        out["model_top3_hits"] += sum(x["n"] in top3 for x in mod)
        out["market_top3_hits"] += sum(x["n"] in top3 for x in mkt)
        out["model_top1_wins"] += any(x.get("rank") == 1 and x["pos"] == 1 for x in rr)
        out["fav_wins"] += any(x.get("sp_rank") == 1 and x["pos"] == 1 for x in rr)
        out["winner_in_model_top5"] += any(x["pos"] == 1 and x.get("rank") and x["rank"] <= 5 for x in rr)
        out["market_races"] += any(x.get("m_top3") is not None for x in rr)
        for x in rr:
            if x.get("m_top3") is not None:
                ll_m.append(_ll(x["p_top3"], x["hit3"]))
                ll_k.append(_ll(x["m_top3"], x["hit3"]))
    out["market_horses"] = len(ll_m)
    if ll_m:
        out["model_logloss_top3"], out["market_logloss_top3"] = float(np.mean(ll_m)), float(np.mean(ll_k))
    return out


def _ll(p, y):
    p = min(max(p, 1e-9), 1 - 1e-9)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def _autopsy(meeting_dir: Path) -> dict[int, dict]:
    p = meeting_dir / "Miss_Autopsy.json"
    try:
        return {int(r["race"]): r for r in json.loads(p.read_text(encoding="utf-8")).get("races") or []}
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def _label(picks: list[dict], actual: list[dict]) -> str:
    """Gold／Good／Pass／1 Hit／Miss —— 經 reflector 共用函數（eval_metrics.exclusive_label），唔另計。"""
    return _core().performance_label_from_rows(picks, actual)


def _generic(label: str) -> str:
    """組別名去走個別數字／人名：「久休 179 日復出」→「久休 N 日復出」、「騎練實績弱（X）」→「騎練實績弱」。"""
    label = re.sub(r"[（(][^）)]*[）)]", "", label)
    return re.sub(r"\d+(?:\.\d+)?", "N", label).strip()


def _cohort_key(t: dict) -> str:
    label = _generic(t["label"]) if t.get("label") else t["key"]
    prefix = {"同場未上過名": "venue", "大幅縮程": "trip", "休後第三仗": "prep"}.get(label, "tag")
    return f"{prefix}:{label}"


def _explain(x: dict, over: bool) -> list[str]:
    tags = [t for t in x.get("tags") or [] if isinstance(t.get("impact"), (int, float))]
    pick = sorted((t for t in tags if (t["impact"] > 0) == over), key=lambda t: -abs(t["impact"]))[:2]
    return [f"{t['label']}（{t['impact']:+.1f}）" for t in pick]


def _meetings(platform: str, root: Path, day: str, by_race: dict, detail: dict) -> list[dict]:
    dirs = {m.name: m for m in M.meeting_list(platform, root) if m.name[:10] == day}
    out = []
    for name in sorted(dirs):
        autopsy = _autopsy(dirs[name])
        races = []
        for (m, race), rr in sorted(by_race.items()):
            if m != name:
                continue
            a = autopsy.get(race) or {}
            picks = [{"horse_no": x["n"]} for x in sorted((y for y in rr if y.get("rank")), key=lambda y: y["rank"])]
            actual = [{"horse_no": x["n"], "placing": x["pos"]} for x in rr if x["pos"] <= 3]
            computed_label = _label(picks, actual)
            if computed_label is None:
                continue
            label = a.get("label") or computed_label
            under = [x for x in rr if x.get("rank") and x["pos"] <= 3 and x["rank"] >= 4]
            over = [x for x in rr if x.get("rank") and x["rank"] <= 3 and x["pos"] > 3]
            fmt = lambda x, ov: {"n": x["n"], "name": x.get("name"), "rank": x.get("rank"), "pos": x["pos"],  # noqa: E731
                                 "sp": x.get("sp"), "p_top3": round(x["p_top3"], 3),
                                 "m_top3": None if x.get("m_top3") is None else round(x["m_top3"], 3),
                                 "why": _explain(x, ov), "incident": x.get("incident")}
            report = [{"n": x["n"], "name": x.get("name"), "rank": x["rank"], "pos": x["pos"],
                       "labels": x["incident"]["labels"], "text": x["incident"]["text"]}
                      for x in sorted((y for y in rr if y.get("rank") and y["rank"] <= 3 and y.get("incident")),
                                      key=lambda y: y["rank"])]
            races.append({"race": race, "label": label, "bucket": a.get("bucket"), "model_top3_report": report,
                          "triggers": a.get("triggers") or [],
                          "under": [fmt(x, False) for x in sorted(under, key=lambda y: y["pos"])],
                          "over": [fmt(x, True) for x in sorted(over, key=lambda y: y.get("rank") or 99)]})
        labels = Counter(r["label"] for r in races if r["label"])
        buckets = Counter(r["bucket"] for r in races if r["bucket"])
        over = [x for r in races for x in r["over"]]
        excused = [x for x in over if (x.get("incident") or {}).get("labels")]
        out.append({"meeting": name, "races": races, "labels": dict(labels), "buckets": dict(buckets),
                    "incident_reports": any(r["model_top3_report"] for r in races) or any(x.get("incident") for x in over),
                    "over_total": len(over), "over_with_incident": len(excused)})
    return out


def _cohorts(rows: list[dict], day: str, window: list[str], rng) -> list[dict]:
    """今日出現過嘅組別：今日數字＋之前窗口（唔包今日）嘅殘差 CI。只描述。"""
    labels = {}
    for x in rows:
        for t in x.get("tags") or []:
            labels.setdefault(_cohort_key(t), _generic(t["label"]))
    today_c = defaultdict(list)
    trail_c = defaultdict(lambda: {"model": defaultdict(list), "market": defaultdict(list), "paired": defaultdict(list), "n": 0})
    for x in rows:
        # Iterating an unordered set gave cohorts different bootstrap draws
        # in different Python processes even for a fixed seed and sealed data.
        old = sorted(set(x["cohorts"]).difference(AU_NEW_ATOMS))
        new = sorted(set(x["cohorts"]) & set(AU_NEW_ATOMS))
        for c in (*old, *new):
            if x["date"] == day:
                today_c[c].append(x)
            else:   # 模型殘差計晒；市場殘差只計有市場價嘅（NBA 好多腿冇雙邊去水價）
                t = trail_c[c]
                t["model"][x["date"]].append(x["hit3"] - x["p_top3"])
                if x.get("m_top3") is not None:
                    t["market"][x["date"]].append(x["hit3"] - x["m_top3"])
                    t["paired"][x["date"]].append(_ll(x["m_top3"], x["hit3"]) - _ll(x["p_top3"], x["hit3"]))
                t["n"] += 1
    # New atoms get their own stream without advancing the legacy bootstrap.
    state = json.dumps(rng.bit_generator.state, sort_keys=True, default=str).encode()
    new_rng = np.random.default_rng(int.from_bytes(hashlib.sha256(state).digest()[:8], 'big'))
    out = []
    for c, xs in today_c.items():
        if len(xs) < TODAY_MIN_N:
            continue
        hit = sum(x["hit3"] for x in xs)
        exp = sum(x["p_top3"] for x in xs)
        t = trail_c.get(c)
        entry = {"cohort": c, "label": labels.get(c, c.split(":", 1)[-1]), "today_n": len(xs), "today_hits": hit,
                 "today_model_expected": round(exp, 2), "today_resid_pp": round(100 * (hit - exp) / len(xs), 1),
                 "trail_n": t["n"] if t else 0}
        if t and t["n"] >= MIN_COHORT_N:
            cohort_rng = new_rng if c in AU_NEW_ATOMS else rng
            mm = [v for d in t["model"].values() for v in d]
            km = [v for d in t["market"].values() for v in d]
            entry.update(trail_model_resid_pp=round(100 * float(np.mean(mm)), 1),
                         trail_model_ci_pp=[round(100 * v, 1) for v in (_boot_ci(t["model"], cohort_rng) or [])] or None,
                         trail_market_n=len(km),
                         trail_market_resid_pp=round(100 * float(np.mean(km)), 1) if km else None,
                         trail_market_ci_pp=([round(100 * v, 1) for v in (_boot_ci(t["market"], cohort_rng) or [])] or None)
                         if len(km) >= MIN_COHORT_N else None)
            paired = [v for values in t["paired"].values() for v in values]
            entry["trail_paired_n"] = len(paired)
            entry["trail_paired_ll_ci"] = (_boot_ci(t["paired"], np.random.default_rng(7))
                                          if len(paired) >= MIN_COHORT_N else None)
            entry["reading"] = _reading(entry)
        else:
            entry["reading"] = "跨日樣本唔夠，唔講"
        out.append(entry)
    out.sort(key=lambda e: -abs(e["today_resid_pp"]) * math.sqrt(e["today_n"]))
    return out


def _reading(e: dict) -> str:
    ci = e.get("trail_model_ci_pp")
    if not ci:
        return "跨日樣本唔夠，唔講"
    today_up = e["today_resid_pp"] > 0
    if ci[0] > 0 or ci[1] < 0:
        same = (ci[0] > 0) == today_up
        paired = e.get("trail_paired_ll_ci")
        mkt = ("；配對市場價樣本唔夠" if not paired else
               "；配對 log-loss 市場較佳" if paired[1] < 0 else
               "；配對 log-loss 模型較佳" if paired[0] > 0 else "；配對 log-loss 未分出高低")
        return ("跨日同方向" if same else "跨日方向相反（今晚係反常）") + mkt + "（描述，唔係判決）"
    return "今晚現象：跨日 CI 包 0"


# ---------------------------------------------------------------- 輸出

def result_coverage(rc):
    return [f"{m['meeting']}（{reason_text(m)}）" for m in rc.get("meetings", [])
            if m.get("reason") in ("no_results", "void")]


def render_md(rv: dict) -> str:
    s = rv["summary"]
    plat = {"au": "AU", "hkjc": "HKJC"}[rv["platform"]]
    L = [f"# {plat} 自動覆盤 {rv['date']}", ""]
    rc = rv["reconciliation"]
    if coverage := result_coverage(rc):
        L += ["> 賽果覆蓋：" + "、".join(coverage), ""]
    if rc.get("unjoined_horses"):
        L += [f"> ⚠️ 核數：{rc['unjoined_horses']} 匹馬有機率但配唔到排名／tags（唔入低估／高估表）", ""]
    if rc["missing_races"]:
        L += [f"> ⚠️ 核數：有 {rc['missing_races']} 場有賽果但用唔到（" +
              "、".join(f"{m['meeting']} 缺 {m['missing']}（{reason_text(m)}）" for m in rc["meetings"] if m["missing"]) + "）", ""]
    if s["races"]:
        L += ["| | 模型 | 市場（SP） |", "|---|---|---|",
              f"| 頭三入前三 | {s['model_top3_hits']}/{s['slots']} | {s['market_top3_hits']}/{s['slots']} |",
              f"| 首選／大熱贏 | {s['model_top1_wins']}/{s['races']} | {s['fav_wins']}/{s['races']} |",
              f"| 頭馬喺模型頭五 | {s['winner_in_model_top5']}/{s['races']} | — |"]
        if s["model_logloss_top3"] is not None:
            L.append(f"| 入頭三 log-loss（越細越準） | {s['model_logloss_top3']:.4f} | {s['market_logloss_top3']:.4f} |")
        L.append("")
    for m in rv["meetings"]:
        lab = "、".join(f"{k} {v}" for k, v in sorted(m["labels"].items()))
        L += [f"## {m['meeting']}", f"標籤：{lab or '—'}；失手分類：" +
              ("、".join(f"{k} {v}" for k, v in sorted(m["buckets"].items())) or "—"), ""]
        has_inc = m.get("incident_reports")
        if has_inc and m.get("over_total"):
            L += [f"賽後報告：被高估嘅 {m['over_total']} 匹入面，{m['over_with_incident']} 匹有賽中事件（受阻／出閘慢／走外疊／醫療／騎法）"
                  "—— 屬賽前預測唔到，唔係模型盲點嘅證據。", ""]
        head = "| 場 | 標籤 | 分類 | 被低估（入前三、模型 ≥4） | 被高估（模型頭三、唔入前三） |" + (" 賽後報告（模型頭三） |" if has_inc else "")
        L += [head, "|---|---|---|---|---|" + ("---|" if has_inc else "")]

        def cell(x):
            inc = x.get("incident") or {}
            tag = f"〔{'、'.join(inc['labels'])}〕" if inc.get("labels") else ""
            return f"{x['name']}（模型{x['rank']}→第{x['pos']}，${x['sp']}）{tag}{'／'.join(x['why'])}"
        for r in m["races"]:
            u = "；".join(cell(x) for x in r["under"]) or "—"
            o = "；".join(cell(x) for x in r["over"]) or "—"
            line = f"| R{r['race']} | {r['label'] or '—'} | {r['bucket'] or '—'} | {u} | {o} |"
            if has_inc:
                rep_ = "；".join(f"{x['name']}（模型{x['rank']}→第{x['pos']}）{_short(x['text'])}" for x in r["model_top3_report"]) or "—"
                line += f" {rep_} |"
            L.append(line)
        L.append("")
    if rv.get("race_updates"):
        L += ["## 逐場更新對照（正式評估沿用全日快照）", ""]
        for meeting, updates in rv["race_updates"].items():
            L.append(f"### {meeting}")
            for race, item in updates.items():
                L.append(f"- R{race} {render_race_update(item)}" if race != "status" else item)
        L.append("")
    if rv["cohorts"]:
        L += [f"## 今晚嘅組別，同之前 {rv['window']['n_days']} 個 live 賽日比（描述，唔係判決）", "",
              "| 組別 | 今晚 | 今晚殘差 | 跨日模型殘差 [95% CI] | 跨日市場殘差 | 讀法 |", "|---|---|---|---|---|---|"]
        for c in rv["cohorts"][:12]:
            ci = c.get("trail_model_ci_pp")
            tm = f"{c['trail_model_resid_pp']:+.1f}pp [{ci[0]:+.1f}, {ci[1]:+.1f}]（n={c['trail_n']}）" if ci else f"—（n={c['trail_n']}）"
            km = f"{c['trail_market_resid_pp']:+.1f}pp" if c.get("trail_market_resid_pp") is not None else "—"
            L.append(f"| {c['label']} | {c['today_hits']}/{c['today_n']} 入位（模型預 {c['today_model_expected']}） | "
                     f"{c['today_resid_pp']:+.1f}pp | {tm} | {km} | {c['reading']} |")
        L += ["", "殘差 = 實際入頭三 − 賽前校準機率；正 = 被低估。CI 按賽日抽樣。" + rv["rules"]]
    usage = rv.get("blend_usage")
    if usage and usage.get("error"):
        L += [f"> ⚠️ 混合排名用量出錯：{usage['error']}", ""]
    elif usage:
        try:
            import au_blend_usage
            L += ["", *au_blend_usage.render_md(usage, rv["date"])]
        except Exception as exc:  # noqa: BLE001
            L += [f"> ⚠️ 混合排名用量顯示出錯：{type(exc).__name__}: {exc}", ""]
    pa = rv.get("pair_autopsy") or {}
    if pa.get("error"):
        L += ["", f"> ⚠️ 逐對深入覆盤出錯：{pa['error']}"]
    elif pa:
        try:
            import pair_autopsy as PA
            L += ["", PA.render_md(pa).replace("# ", "## ", 1)]
        except Exception as exc:  # noqa: BLE001 —— 深入覆盤出錯唔可以令覆盤失敗
            L += ["", f"> ⚠️ 逐對深入覆盤顯示出錯：{type(exc).__name__}: {exc}"]
    return "\n".join(L) + "\n"


def _short(text: str, n: int = 70) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip().replace("|", "／")
    return text if len(text) <= n else text[: n - 1] + "…"


def telegram_text(rv: dict) -> str:
    s = rv["summary"]
    plat = {"au": "AU", "hkjc": "HKJC"}[rv["platform"]]
    labels = Counter()
    for m in rv["meetings"]:
        labels.update(m["labels"])
    lines = [f"📋 {plat} 自動覆盤 {rv['date']}（{s['races']} 場）",
             f"頭三入前三：模型 {s['model_top3_hits']}/{s['slots']}・市場 {s['market_top3_hits']}/{s['slots']}",
             f"首選贏 {s['model_top1_wins']}・大熱贏 {s['fav_wins']}・頭馬喺頭五 {s['winner_in_model_top5']}/{s['races']}",
             "標籤：" + ("、".join(f"{k} {v}" for k, v in sorted(labels.items())) or "—")]
    over = sum(m.get("over_total", 0) for m in rv["meetings"] if m.get("incident_reports"))
    excused = sum(m.get("over_with_incident", 0) for m in rv["meetings"] if m.get("incident_reports"))
    if over:
        lines.append(f"賽後報告：被高估 {over} 匹入面 {excused} 匹有賽中事件（預測唔到）")
    notable = [c for c in rv["cohorts"] if c.get("trail_model_ci_pp") and "跨日同方向" in c.get("reading", "")][:3]
    if notable:
        lines.append("跨日都見到（描述，未判）：")
        lines += [f"・{c['label']}：今晚 {c['today_resid_pp']:+.0f}pp，跨日 {c['trail_model_resid_pp']:+.1f}pp" for c in notable]
    return "\n".join(lines)


def output_dir(platform: str) -> Path:
    root = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or str(Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(root) / "reviews" / platform


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def review_file(out: Path, name: str) -> Path:
    """覆盤檔位置：原目錄優先；冇就跟 `reviews/_archive/<domain>/<YYYY-MM>/` 搵（14 日後歸檔，重跑／補審仍要讀到）。"""
    p = Path(out) / name
    if p.exists():
        return p
    arch = Path(out).parent / "_archive" / Path(out).name / name[:7] / name
    return arch if arch.exists() else p


def write_review(out, day, review, markdown):
    from wongchoi_roi import _locked
    with _locked(out / ".review-publication"):
        serialized = json.dumps(review, ensure_ascii=False, indent=1, default=str)
        _atomic(out / f"{day}.json", serialized)
        ai_path = review_file(out, f"{day}.ai.json")
        if ai_path.exists():
            try:
                from review_ai import _with_ai_section
                result = json.loads(ai_path.read_text(encoding="utf-8"))
                markdown = _with_ai_section(markdown, json.loads(serialized), result)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                print(f"{ai_path.name} 解讀讀取失敗：{exc}", file=sys.stderr)
        _atomic(out / f"{day}.md", markdown)


def health(today: str | None = None, *, now: datetime | None = None) -> tuple[bool, list[str]]:
    """健康.sh 用：最近一個已完賽賽日（尋日或之前）有冇覆盤；最新覆盤核數有冇缺。未開始過 = 提示唔當錯。"""
    explicit_today = today is not None
    today = today or Date.today().isoformat()
    cutoff = (Date.fromisoformat(today) - timedelta(days=1)).isoformat()
    # HKJC 賽日一律用香港日期（AGENTS.md）。部 Mac 喺悉尼，本機日期 21:00 HKT 就轉日，
    # 跑馬地夜賽未跑完都會當「尋日完賽」。caller 明確畀 `today` 就照用（測試／回溯）。
    if explicit_today:
        hk_today = Date.fromisoformat(today)
    elif now is None:
        hk_today = Date.fromisoformat(M.default_target("hkjc"))
    else:
        sys.path.insert(0, str(M.HKJC_SCRIPTS))
        from hkjc_racing_engine.live_priors import HKJC_TZ
        hk_today = now.astimezone(HKJC_TZ).date()
    hk_cutoff = (hk_today - timedelta(days=1)).isoformat()
    ok, lines = True, []
    for plat in ("au", "hkjc", "nba", "tennis"):
        plat_cutoff = hk_cutoff if plat == "hkjc" else cutoff
        files = sorted(output_dir(plat).glob("????-??-??.json"))
        last = files[-1].stem if files else None
        try:
            if plat in ("nba", "tennis"):   # NBA／網球（2026-11-26）：最近有已結算數據嘅日子
                sys.path.insert(0, str(REPO / ".agents" / "skills" / "shared_wong_choi"))
                import post_review_sports as S
                latest = S.latest_settled(plat, cutoff)
                days = [latest] if latest else []
            else:
                days = sorted({m.name[:10] for m in M.meeting_list(plat, M.default_root(plat)) if m.name[:10] <= plat_cutoff})
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"{plat}：讀唔到賽日（{type(exc).__name__}）")
            continue
        want = days[-1] if days else None
        if last is None:
            lines.append(f"{plat}：未有覆盤（自動覆盤 2026-11-26 先開始）")
            continue
        if want and last < want:
            ok = False
            note = ""
            if plat == "tennis" and want == cutoff:
                try:
                    from control_plane import Domain, FIXED_MODE_SLOTS, SYDNEY
                    clock = now or datetime.now(timezone.utc)
                    if clock.utcoffset() is None:
                        raise ValueError("clock must be timezone-aware")
                    local = clock.astimezone(SYDNEY)
                    slot = FIXED_MODE_SLOTS[(Domain.TENNIS, "daily")]
                    deadline = datetime.strptime(slot, "%H:%M").time()
                    if local.date().isoformat() == today and local.time().replace(tzinfo=None) < deadline:
                        note = f"；等今日 {slot} 排程"
                except (ImportError, KeyError, ValueError, TypeError):
                    pass  # A missing schedule cannot change existing health verdicts.
            lines.append(f"{plat}：最近完賽 {want} 未有覆盤（最新 {last}）{note}")
            continue
        rc = json.loads(files[-1].read_text(encoding="utf-8")).get("reconciliation") or {}
        coverage = result_coverage(rc)
        if rc.get("ok") is False and plat in ("nba", "tennis"):
            ok = False
            lines.append(f"{plat}：{last} 覆盤核數未通過，請查看覆盤詳情")
            continue
        if rc.get("ok") is False:
            ok = False
            # `_reconcile`：ok = 冇缺場 *而且* 冇配唔到嘅馬；兩樣都要講，唔係淨係配唔到馬會印「0 場用唔到」。
            parts = []
            if rc.get("missing_races") or not rc.get("unjoined_horses"):
                parts.append(f"{rc.get('missing_races')} 場用唔到")
            if rc.get("unjoined_horses"):
                parts.append(f"{rc['unjoined_horses']} 匹馬配唔到排名／tags")
            lines.append(f"{plat}：{last} 覆盤核數有 " + "、".join(parts))
        else:
            scope = "有賽果場次" if coverage else ""
            lines.append(f"{plat}：最新覆盤 {last}，{scope}核數 OK")
        if coverage:
            lines[-1] += "；賽果覆蓋：" + "、".join(coverage)
    return ok, lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", choices=["au", "hkjc"])
    ap.add_argument("--date")
    ap.add_argument("--health", action="store_true", help="健康.sh：覆盤有冇出、核數")
    ap.add_argument("--trail-days", type=int)
    ap.add_argument("--data-root")
    ap.add_argument("--output-dir")
    ap.add_argument("--telegram", action="store_true", help="發 content 摘要（Kelvin＋Heison）")
    a = ap.parse_args(argv)
    if a.health:
        good, lines = health()
        print("\n".join(lines))
        return 0 if good else 1
    if not (a.platform and a.date):
        ap.error("要 --platform 同 --date")
    rv = build(a.platform, a.date, Path(a.data_root) if a.data_root else None, a.trail_days)
    out = Path(a.output_dir) if a.output_dir else output_dir(a.platform)
    write_review(out, a.date, rv, render_md(rv))
    rc = rv["reconciliation"]
    coverage = result_coverage(rc)
    note = "；賽果覆蓋：" + "、".join(coverage) if coverage else ""
    scope = "有賽果場次" if coverage else ""
    print(f"{out / (a.date + '.md')}：{rv['summary']['races']} 場；{scope}核數 {'OK' if rc['ok'] else '有缺'}{note}")
    marker = out / f".{a.date}.telegram-sent"
    if a.telegram and rv["summary"]["races"] and not marker.exists():   # 同一日只發一次（重跑唔重發）
        sys.path.insert(0, str(SHARED / "scripts"))
        import racing_telegram as T
        res = T.send_message(telegram_text(rv), audience="content")
        if T.delivered(res):
            _atomic(marker, datetime.now(timezone.utc).isoformat())
    if a.telegram and rv["summary"]["races"]:   # 排程先開 AI 解讀（L2，背景；人手跑唔開）
        sys.path.insert(0, str(REPO / ".agents" / "skills" / "shared_wong_choi"))
        import review_ai
        review_ai.spawn_daily(a.platform, a.date)
    return 0


if __name__ == "__main__":
    sys.exit(main())
