#!/usr/bin/env python3
"""馬匹往績索引 —— `claw_profile_scraper.py` 嘅替代品（賽績線用）。

**點解要換。** `inject_fact_anchors` 靠 shell out 去 `claw_profile_scraper.py` 查
「呢個對手之後有冇再出賽、有冇贏」。嗰個係 Racenet，而 Racenet 已經全封：

    $ python3 claw_profile_scraper.py --names "Stage 'n' Screen"
    {"stage-n-screen": {"error": "HTTP 202"}}

實測 2026-08-01 Flemington：**307/307 條對手行「查冊失敗」**，
`_formline_support_summary()` 見到 valid_rows=0，賽績線全場坐 60。
呢個唔止影響 Sportsbet —— 由封鎖嗰日起，**任何**新場次都一樣。

**點解唔用 `/Competitor/{id}/`。** 嗰版有齊 career/月度/場地狀況/路程統計，
但**冇逐場清單**（冇日期、冇馬場），而賽績線要嘅正正係「喺某個日期之後」。
月度統計最多做到月為單位，而且冇馬場就分唔到 Metro／省賽。

**點解呢個做法唔使多打一個請求。** 我哋每抓一場，`parse_runner_blocks` 已經
連埋每匹馬**成個往績清單**（日期、馬場、名次、馬群大細）。即係話索引係抽取嘅
副產品：抓過邊隻馬，就有嗰隻馬嘅完整往績。對手只要喺我哋抓過嘅任何一場出過賽，
就查得到 —— 唔使再去打對手嘅個人頁。

輸出格式**照抄** `claw_profile_scraper.py`，所以係 drop-in：

    {"stage-n-screen": {"runs": [{"date","date_full","venue","finish",
                                  "starters","is_placed","class"}, ...]}}

用法：
    python3 sb_horse_index.py --names "Stage 'n' Screen,Cherish Me"
    python3 sb_horse_index.py --stats
"""
from __future__ import annotations

import argparse
import fcntl
import tempfile
from contextlib import contextmanager
import json
import os
import re
import sys
import shutil
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

DEFAULT_INDEX = Path(os.environ.get("WC_SB_HORSE_INDEX", "")) if os.environ.get(
    "WC_SB_HORSE_INDEX") else Path(__file__).resolve().parent / ".sb_horse_index.json"

# 同 claw_profile_scraper.infer_class 一致 —— 賽績線嘅 Metro 判斷靠佢
METRO_VENUES = ("randwick", "rosehill", "flemington", "caulfield", "moonee valley",
                "eagle farm", "doomben", "sandown", "canterbury", "kensington",
                "warwick farm")


def build_slug(name: str) -> str:
    """'Stage 'n' Screen (NZL)' → 'stage-n-screen'。同舊 scraper 逐字一致。"""
    clean = re.sub(r"\s*\([^)]+\)", "", name or "")
    return re.sub(r"[^a-z0-9]+", "-", clean.lower().strip()).strip("-")


def infer_class(venue: str) -> str:
    if not venue:
        return "-"
    v = venue.lower().strip()
    return "Metro" if any(m in v for m in METRO_VENUES) else "省賽"


def _run_record(run: dict) -> dict | None:
    """由 `parse_runner_blocks` 嘅 run dict 砌一條索引記錄。"""
    from claw_sportsbet_form import run_date

    date = run_date(run)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
        return None
    venue = ((run.get("header") or {}).get("track") or "").strip()
    try:
        finish = int(run["pos"]) if run.get("pos") else None
    except (TypeError, ValueError):
        finish = None
    if finish is not None and finish <= 0:
        return None
    try:
        starters = int(run["field"]) if run.get("field") else None
    except (TypeError, ValueError):
        starters = None
    rec = {"date": date, "date_full": date, "venue": venue, "finish": finish,
            "starters": starters, "race_no": (run.get("header") or {}).get("race"),
            "is_trial": bool(run.get("is_trial")) or bool(re.search(r"trial", venue, re.I)),
            "is_placed": finish is not None and 1 <= finish <= 3,
            "class": infer_class(venue)}
    if (run.get("header") or {}).get("dist"):
        rec["distance"] = str(run["header"]["dist"]).strip()
    return rec


def load(path=DEFAULT_INDEX) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _load_for_write(path) -> dict:
    """寫入前用：檔案存在但讀唔到就拋錯，唔准當空表再覆寫走成個索引。"""
    try:
        os.lstat(path)      # 唔用 exists()：新版 Python 會將讀碟錯誤當成「冇檔」
    except FileNotFoundError:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _fsync_dir(directory):
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def _write_lock(path):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(str(p) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _save_unlocked(index, path):
    p = Path(path)
    fd, name = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, p)
        _fsync_dir(p.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def save(index: dict, path=DEFAULT_INDEX) -> None:
    with _write_lock(path):
        _save_unlocked(index, path)


_ORD = {"1st": 1, "2nd": 2, "3rd": 3}


def _opponent_records(run):
    """由一條往績行嘅對手名單砌記錄 —— **零額外請求**。

    往績行「Newcastle R7 2026-03-06 … / 1-Emery, 2-Beaumista, 3-Gogmagog」
    同時話咗我哋知 Emery 喺嗰日嗰個馬場贏咗。即係每一條往績行都係三隻**對手**
    嘅 run 記錄，而唔止係嗰匹馬自己嘅。

    ⚠️ **呢啲記錄係有系統性偏差嘅** —— 我哋只會喺對手入到前三嗰陣見到佢。
    佢跑第八嗰次係隱形嘅。所以標記 `partial: True`：
      * `future_wins` / `future_places` 只代表已觀察到嘅勝出／上名次數，
        唔保證涵蓋全部出賽。
      * `future_runs`（做分母算上名率）**用唔得** —— 會永遠得出 100%。
    消費者要按 `partial` 分開處理，見 `inject_fact_anchors.compute_form_lines_via_api`。
    """
    from claw_sportsbet_form import run_date

    h = run.get("header") or {}
    date = run_date(run)
    venue = (h.get("track") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
        return
    try:
        starters = int(run["field"]) if run.get("field") else None
    except (TypeError, ValueError):
        starters = None
    for o in run.get("opponents") or []:
        finish = _ORD.get(o.get("ord"))
        name = (o.get("name") or "").strip()
        if not finish or not name:
            continue
        rec = {"date": date, "date_full": date, "venue": venue,
                     "finish": finish, "starters": starters, "is_placed": True,
                     "race_no": h.get("race"), "is_trial": bool(run.get("is_trial")) or bool(re.search(r"trial", venue, re.I)),
                     "class": infer_class(venue), "partial": True}
        if h.get("dist"):
            rec["distance"] = str(h["dist"]).strip()
        yield name, rec


def _identity(rec):
    venue = re.sub(r"^First\s*Start\s+", "", rec.get("venue") or "", flags=re.I)
    venue = re.sub(r"\s+", " ", venue).strip().casefold()
    race = str(rec.get("race_no") or "").strip()
    return rec.get("date"), venue, "" if race in {"?", "-"} else race


def _is_first_start(rec):
    return bool(re.match(r"^First\s*Start\s+", rec.get("venue") or "", flags=re.I))


def _pair(a, b, unique):
    da, va, ra = _identity(a)
    db, vb, rb = _identity(b)
    if not da or not va or (da, va) != (db, vb):
        return False
    if _conflict(a, b):
        return False
    ta, tb = a.get("is_trial"), b.get("is_trial")
    # Streaming cannot establish uniqueness with incomplete identity.
    return unique or (bool(ra and rb) and type(ta) is bool and type(tb) is bool)


def _blank(field, value):
    """缺值：None／空字串；race_no 嘅「?」「-」係佔位，同缺值一樣（Sol r2：唔可以蓋過已知 race_no）。"""
    return (value is None or (isinstance(value, str) and not value.strip())
            or (field == "race_no" and str(value).strip() in {"?", "-"}))


def _merge_known(base, preferred):
    merged = dict(base)
    conflicts = dict(base.get("merge_conflicts") or {})
    conflicts.update(preferred.get("merge_conflicts") or {})
    for field, value in preferred.items():
        if field in {"partial", "merge_conflicts"}:
            if field == "partial":
                merged[field] = value
            continue
        old = base.get(field)
        if not _blank(field, old) and not _blank(field, value) and old != value:
            conflicts[field] = [old, value]
        if not _blank(field, value) or field not in merged:
            merged[field] = value
    if conflicts:
        merged["merge_conflicts"] = conflicts
    return merged


def _merge_partial_full(partial, full):
    merged = _merge_known(partial, full)
    conflicts = dict(partial.get("merge_conflicts") or {})
    conflicts.update(full.get("merge_conflicts") or {})
    for field in partial.keys() & full.keys():
        if field in {"partial", "merge_conflicts"}:
            continue
        a, b = partial[field], full[field]
        if not _blank(field, a) and not _blank(field, b) and a != b:
            conflicts[field] = [a, b]
    if conflicts:
        merged["merge_conflicts"] = conflicts
    merged["partial"] = False
    return merged


def _merge(entry, rec):
    identity = _identity(rec)[:2]
    key = json.dumps(identity, ensure_ascii=True)
    sources = entry.setdefault("_merge_observations", {})
    group = sources.get(key, [r for r in entry["runs"] if _identity(r)[:2] == identity])
    if any(json.dumps(rec, sort_keys=True) == json.dumps(r, sort_keys=True) for r in group):
        if not sources:
            entry.pop("_merge_observations", None)
        return False
    group = [*group, rec]
    result, removed, counts = dedupe_runs(group)
    entry["runs"] = [r for r in entry["runs"] if _identity(r)[:2] != identity] + result
    entry["runs"].sort(key=lambda r: json.dumps(r, sort_keys=True, ensure_ascii=True))
    entry["runs"].sort(key=lambda r: r.get("date") or "", reverse=True)
    # Retain sources only when a merge hid them: a later conflicting distance
    # must restore the observations, including after saving and loading JSON.
    if removed:
        sources[key] = group
    else:
        sources.pop(key, None)
    if not sources:
        entry.pop("_merge_observations", None)
    if counts["distance_conflict"]:
        conflict = _distance_conflict_record(identity, group)
        conflicts = entry.setdefault("merge_conflicts", [])
        conflicts[:] = [c for c in conflicts if not (c.get("reason") == "distance_conflict"
                        and (c.get("date"), c.get("venue")) == identity)]
        conflicts.append(conflict)
    return True


def _conflict(a, b):
    """Return the first known incompatibility, or None for compatible records."""
    if a.get("finish") is None or b.get("finish") is None:
        return "missing_finish"
    if a.get("finish") != b.get("finish"):
        return "different_finish"
    ra, rb = _identity(a)[2], _identity(b)[2]
    if ra and rb and ra != rb:
        return "race_no_conflict"
    fields = [("distance", "distance_conflict"), ("is_trial", "trial_flag_conflict")]
    for field, reason in fields:
        x, y = a.get(field), b.get(field)
        if _blank(field, x) or _blank(field, y):
            continue
        if field == "distance":
            try:
                x, y = float(x), float(y)
            except (ValueError, TypeError):
                pass
        if x != y:
            return reason
    return None


def _group_distance_conflict(records):
    """Check every pair even when another identity field also disagrees."""
    for i, a in enumerate(records):
        for b in records[i + 1:]:
            x, y = a.get("distance"), b.get("distance")
            if _blank("distance", x) or _blank("distance", y):
                continue
            try:
                x, y = float(x), float(y)
            except (ValueError, TypeError):
                pass
            if x != y:
                return True
    return False


def _distance_conflict_record(identity, records):
    return {"reason": "distance_conflict", "date": identity[0],
            "venue": identity[1], "ambiguous": True,
            "distances": sorted({str(r["distance"]) for r in records
                                 if not _blank("distance", r.get("distance"))})}


def dedupe_runs(runs):
    """Merge pairwise compatible records; preserve every ambiguous observation."""
    unique, seen = [], set()
    for rec in runs:
        key = json.dumps(rec, sort_keys=True, ensure_ascii=True)
        if key not in seen:
            seen.add(key)
            unique.append(rec)
    duplicates = len(runs) - len(unique)
    runs = unique
    runs = sorted(runs, key=lambda r: json.dumps(r, sort_keys=True, ensure_ascii=True))
    runs.sort(key=lambda r: r.get("date") or "", reverse=True)
    groups = {}
    for i, rec in enumerate(runs):
        groups.setdefault(_identity(rec)[:2], []).append(i)
    counts = {k: 0 for k in ("multiple_candidates", "different_finish", "race_no_conflict",
                              "trial_flag_conflict", "starters_conflict", "missing_finish",
                              "distance_conflict")}
    removed, replacements = set(), {}
    for (date, venue), ids in groups.items():
        if not date or not venue:
            continue
        if _group_distance_conflict([runs[i] for i in ids]):
            counts["distance_conflict"] += 1
            counts["multiple_candidates"] += len(ids)
            continue
        neighbors = {i: set() for i in ids}
        reasons = set()
        for pos, i in enumerate(ids):
            for j in ids[pos + 1:]:
                reason = _conflict(runs[i], runs[j])
                if reason:
                    reasons.add(reason)
                else:
                    neighbors[i].add(j)
                    neighbors[j].add(i)
        for reason in reasons:
            counts[reason] += 1
        ambiguous = {i for i in ids if any(
            k not in neighbors[j] for j in neighbors[i] for k in neighbors[i] if j != k)}
        counts["multiple_candidates"] += len(ambiguous)
        remaining = set(ids) - ambiguous
        while remaining:
            i = min(remaining)
            component = {i} | (neighbors[i] & remaining)
            # Non-ambiguous vertices form complete components.
            remaining -= component
            if len(component) < 2:
                continue
            ordered = sorted(component, key=lambda j: (bool(runs[j].get("partial")),
                                                        _is_first_start(runs[j]), j))
            merged = {}
            for j in reversed(ordered):
                rec = runs[j]
                if merged and bool(merged.get("partial")) != bool(rec.get("partial")):
                    partial, full = (merged, rec) if merged.get("partial") else (rec, merged)
                    merged = _merge_partial_full(partial, full)
                else:
                    merged = _merge_known(merged, rec)
            merged["venue"] = re.sub(r"^First\s*Start\s+", "", merged.get("venue") or "", flags=re.I)
            if any("partial" in runs[j] for j in ordered):
                merged["partial"] = all(bool(runs[j].get("partial")) for j in ordered)
            replacements[ordered[0]] = merged
            removed.update(ordered[1:])
    result = [replacements.get(i, r) for i, r in enumerate(runs) if i not in removed]
    # Merging can change the JSON tie-breaker; sort the final records again so
    # a second dedupe retains the same order, including within the same date.
    result.sort(key=lambda r: json.dumps(r, sort_keys=True, ensure_ascii=True))
    result.sort(key=lambda r: r.get("date") or "", reverse=True)
    return result, len(removed) + duplicates, counts


def counting_runs(runs):
    """One representative per known date/venue, without altering observations."""
    groups = {}
    for i, rec in enumerate(runs):
        identity = _identity(rec)[:2]
        key = identity if all(identity) else (None, i)
        groups.setdefault(key, []).append(rec)
    result = []
    for records in groups.values():
        ordered = sorted(records, key=lambda r: (bool(r.get('partial')),
                                                  json.dumps(r, sort_keys=True)))
        representative = dict(ordered[0])
        finishes = [r.get('finish') for r in records
                    if isinstance(r.get('finish'), int) and r['finish'] > 0]
        if finishes:
            representative['finish'] = min(finishes)
        representative['_complete_placed'] = any(
            not r.get('partial') and isinstance(r.get('finish'), int)
            and 1 <= r['finish'] <= 3 for r in records)
        result.append(representative)
    return result


def dedupe_existing(index):
    result, merged = {}, 0
    counts = {"multiple_candidates": 0, "different_finish": 0, "race_no_conflict": 0, "trial_flag_conflict": 0, "starters_conflict": 0, "missing_finish": 0, "distance_conflict": 0}
    for slug, entry in index.items():
        runs, n, c = dedupe_runs(entry.get("runs") or [])
        updated = {**entry, "runs": runs} if n else dict(entry)
        if n:
            sources = dict(entry.get("_merge_observations") or {})
            groups = {}
            for rec in entry.get("runs") or []:
                groups.setdefault(_identity(rec)[:2], []).append(rec)
            for identity, records in groups.items():
                if len([r for r in runs if _identity(r)[:2] == identity]) < len(records):
                    sources.setdefault(json.dumps(identity, ensure_ascii=True), records)
            if sources:
                updated["_merge_observations"] = sources
        if c["distance_conflict"]:
            groups = {}
            for rec in entry.get("runs") or []:
                groups.setdefault(_identity(rec)[:2], []).append(rec)
            conflicts = list(entry.get("merge_conflicts") or [])
            for identity, records in groups.items():
                if all(identity) and _group_distance_conflict(records):
                    conflicts = [x for x in conflicts if not (x.get("reason") == "distance_conflict"
                                 and (x.get("date"), x.get("venue")) == identity)]
                    conflicts.append(_distance_conflict_record(identity, records))
            updated["merge_conflicts"] = conflicts
        result[slug] = updated
        merged += n
        for key in counts:
            counts[key] += c[key]
    return result, {"merged_groups": merged, "pending_review": counts}


def update(blocks, index=None, path=DEFAULT_INDEX, save_now=True,
           opponents=True) -> dict:
    """把一場（或一個馬場）嘅 runner blocks 併入索引。回傳統計。

    同日同場優先比場次號；舊記錄冇場次號時比名次及已知距離。

    `opponents=True` 額外由每條往績行嘅對手名單砌記錄。實測呢個係最大嘅
    覆蓋來源：836 個 Formguide 引用咗 **15,713 隻**唯一對手，而由 runner
    block 砌嘅索引只有 5,583 隻 —— 即係只命中 12.8%。對手記錄唔使多打一個
    請求就補到餘下嗰批。
    """
    if save_now:
        with _write_lock(path):
            current = _load_for_write(path) if index is None else index
            stats = update(blocks, index=current, path=path, save_now=False, opponents=opponents)
            _save_unlocked(current, path)
            return stats
    index = load(path) if index is None else index
    horses = added = opp_added = 0
    for blk in blocks or []:
        slug = build_slug(blk.get("name"))
        if not slug:
            continue
        horses += 1
        entry = index.setdefault(slug, {"name": blk.get("name"), "runs": []})
        for run in blk.get("runs", []):
            rec = _run_record(run)
            if rec and _merge(entry, rec):
                added += 1
            if not opponents:
                continue
            for oname, orec in _opponent_records(run):
                oslug = build_slug(oname)
                if not oslug:
                    continue
                oentry = index.setdefault(oslug, {"name": oname, "runs": []})
                if _merge(oentry, orec):
                    opp_added += 1
    for entry in index.values():
        entry["runs"].sort(key=lambda r: r["date"], reverse=True)
    return {"horses": horses, "runs_added": added,
            "opponent_runs_added": opp_added, "index_size": len(index)}


def lookup(names, path=DEFAULT_INDEX, as_of="", index=None) -> dict:
    """`--names` 嘅查詢。查唔到就出 `{"error": ...}`，同舊 scraper 一致 ——
    上游會譯做「查冊失敗」，唔會靜靜當成「未有出賽」（0 勝）而扣分。

    ⚠️ `as_of` = 我哋要預測嗰場嘅日期，**當日或之後嘅往績一律剔走**。索引係由
    賽後頁面砌嘅，入面有埋當日賽果；唔設呢個閘，對手今日贏咗嗰場會被
    `compute_form_lines_via_api` 當成「後續走勢」計入賽績線 —— 同表格頁嗰個
    賽後洩漏一模一樣，只係由另一道門入。
    """
    # `index` 俾 in-process caller 傳一份已 load 嘅索引入嚟（唯讀，下面只砌新
    # dict），慳返每匹馬重讀一次 34 MB JSON。
    if index is None:
        index = load(path)
    out = {}
    for name in names:
        slug = build_slug(name)
        if not slug:
            continue
        hit = index.get(slug)
        if not hit:
            out[slug] = {"error": "not in index"}
            continue
        runs, _, _ = dedupe_runs(hit["runs"])
        if as_of:
            runs = [r for r in runs if r["date"] < as_of]
        # Reclassify cached venue labels without rewriting the history or
        # changing the as-of boundary. Old indexes omitted Warwick Farm.
        out[slug] = {"runs": [{**r, "class": infer_class(r.get("venue", ""))}
                             for r in runs]}
    return out


def main():
    ap = argparse.ArgumentParser(description="Sportsbet 馬匹往績索引")
    ap.add_argument("--names", help="逗號分隔嘅馬名")
    ap.add_argument("--slugs", help="逗號分隔嘅 slug")
    ap.add_argument("--index", default=str(DEFAULT_INDEX))
    ap.add_argument("--as-of", default="",
                    help="場次日期 YYYY-MM-DD —— 當日或之後嘅往績會被剔走")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--dedupe-existing", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--path", help="索引路徑（清理用）")
    args = ap.parse_args()

    if args.dedupe_existing:
        path = Path(args.path or args.index)
        def clean():
            # Unlike load(), fail closed on missing or corrupt files.
            index = json.loads(path.read_text(encoding="utf-8"))
            cleaned, stats = dedupe_existing(index)
            if not args.dry_run:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                backup = path.with_name(path.name + ".bak-" + stamp)
                shutil.copy2(path, backup)
                with open(backup, "rb") as bf:
                    os.fsync(bf.fileno())
                _fsync_dir(backup.parent)
                _save_unlocked(cleaned, path)
                stats["backup"] = str(backup)
            return stats
        if args.dry_run:
            stats = clean()
        else:
            with _write_lock(path):
                stats = clean()
        print(json.dumps(stats, ensure_ascii=False))
        return 0

    if args.stats:
        idx = load(args.index)
        runs = sum(len(counting_runs(v.get("runs") or [])) for v in idx.values())
        print(f"索引：{len(idx):,} 匹馬、{runs:,} 條往績 → {args.index}")
        return 0

    names = []
    if args.names:
        names += [n.strip() for n in args.names.split(",") if n.strip()]
    if args.slugs:
        names += [s.strip() for s in args.slugs.split(",") if s.strip()]
    if not names:
        print(json.dumps({"error": "No names provided"}))
        return 1
    print(json.dumps(lookup(names, args.index, args.as_of), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
