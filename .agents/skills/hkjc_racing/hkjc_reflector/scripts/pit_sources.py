"""Read-only, identity-checked supplements for the HKJC PIT result table.

This module never writes historical files and never admits a row past the
caller's as-of filter. Supplementation fixes source coverage, not model weights.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
import re

import pandas as pd


def horse_key(value):
    # Horse names are unique per HKJC meeting; do not join by horse number alone.
    return re.sub(r"\s+|[（(][A-Z]\d{3}[)）]", "", str(value or ""))


def horse_id(value):
    match = re.search(r"[（(]([A-Z]\d{3})[)）]", str(value or ""))
    return match[1] if match else ""


def strict_venue_key(value):
    """Resolve a venue field, rather than a free-form meeting folder name."""
    key = re.sub(r"[\s_]", "", str(value or "")).casefold()
    return {"沙田": "沙田", "shatin": "沙田", "st": "沙田",
            "跑馬地": "跑馬地", "happyvalley": "跑馬地", "hv": "跑馬地"}.get(key, "")


def venue_key(value):
    value = str(value or "")
    direct = strict_venue_key(value)
    if direct:
        return direct
    # Meeting folders start with a date; avoid accepting ambiguous venue fields.
    match = re.match(r"^\d{4}-\d{2}-\d{2}_(.+)$", value)
    if match:
        venue = strict_venue_key(match.group(1))
        if venue:
            return venue
    if any(s in value for s in ("沙田", "ShaTin", "Sha Tin", "ST")):
        return "沙田"
    if any(s in value for s in ("跑馬地", "HappyValley", "Happy Valley", "HV")):
        return "跑馬地"
    return value


def season_tag(day: str) -> str:
    """HKJC 季度標籤（8 月起計新季）：2026-12-23 → `26_27`。主表、舊季、後補共用。"""
    year, month = int(day[:4]), int(day[5:7])
    start = year if month >= 8 else year - 1
    return f"{start % 100:02d}_{(start + 1) % 100:02d}"


_BCS = None


def _result_schema():
    """`build_comprehensive_stats`（主表 append 用嘅 `result_row`／`race_header`），按路徑載入一次。"""
    global _BCS
    if _BCS is None:
        import importlib.util
        path = Path(__file__).resolve().parents[4] / "scripts" / "build_comprehensive_stats.py"
        spec = importlib.util.spec_from_file_location("build_comprehensive_stats", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _BCS = module
    return _BCS


RACECARD_NAME = re.compile(r"Race\s*(\d+)\s*排位表\.md$", re.I)


def racecard_contexts(racecard_paths, read):
    """`(day, race, horse_no, name)` → metadata, from `* Race N 排位表.md`.

    A meeting that was never scored has no `Race_*_Logic.json`, so the Logic
    pass leaves its distance and class empty for every runner. 2026-07-15
    (跑馬地, 107 rows) was exactly that: results present, metadata 100% absent
    — and the results payload itself carries no distance
    (`racedate/race_no/venue/results/sectional_times/...` only). The racecard
    does carry it, is pre-race, and is already on disk.

    Same discipline as the Logic pass: the race number in the filename must
    agree with 場次, the venue must resolve, and nothing is invented — a field
    the racecard does not state stays absent.
    """
    contexts = {}
    for path in sorted(map(Path, racecard_paths)):
        match = RACECARD_NAME.search(path.name)
        if not match:
            continue
        day = path.parent.name[:10]
        date.fromisoformat(day)
        rn = int(match[1])
        text = path.read_bytes()
        read.setdefault(str(path), hashlib.sha256(text).hexdigest())
        body = text.decode("utf-8", errors="replace")

        stated = re.search(r"^場次:\s*第(\d+)場", body, re.M)
        if stated and int(stated[1]) != rn:
            raise ValueError(f"Conflicting racecard race: {path}")
        venue = venue_key((re.search(r"^地點:\s*(.+)$", body, re.M) or [None, ""])[1].strip())
        if venue not in ("沙田", "跑馬地"):
            venue = venue_key(path.parent.name)
        distance_text = re.search(r"^路程:\s*(\d{3,4})\s*米", body, re.M)
        race_class = re.search(r"^班次:\s*(.+)$", body, re.M)
        meta = dict(
            Venue=venue,
            Distance=int(distance_text[1]) if distance_text else None,
            RaceNo=rn,
            RaceClass=race_class[1].strip() if race_class else None,
        )

        # 每匹馬一段，`馬號:` 開頭。
        for block in body.split("馬號: ")[1:]:
            number = re.match(r"(\d+)", block.strip())
            name_text = re.search(r"^馬名:\s*(.+)$", block, re.M)
            if not number or not name_text:
                continue
            key = (day, rn, int(number[1]), horse_key(name_text[1]))
            if key in contexts and contexts[key] != meta:
                raise ValueError(f"Conflicting racecard metadata: {key}")
            contexts[key] = meta
    return contexts


def supplement_rows(base, result_paths, logic_paths, racecard_paths=()):
    """Merge missing results and fill metadata only on verified identities.

    Existing settled outcomes are authoritative; contradictory copies fail
    closed. Logic supplies distance only after date/race/name/number alignment.
    An absent Logic file leaves metadata absent, never fabricates a value —
    unless the meeting's racecard is on disk, which is the same pre-race fact
    from a different file (see `racecard_contexts`). Logic stays authoritative
    where both exist.
    """
    counts = Counter()
    sources = {}
    rows = {}
    def read(path):
        payload = Path(path).read_bytes()
        sources[str(path)] = hashlib.sha256(payload).hexdigest()
        return json.loads(payload)

    for row in base.to_dict("records"):
        day = str(row["Date"])
        date.fromisoformat(day)
        key = (day, horse_key(row["Horse"]))
        if not key[1] or key in rows:
            raise ValueError(f"Empty/duplicate PIT base identity: {key}")
        row["Venue"] = venue_key(row["Venue"])
        rows[key] = row

    base_keys = set(rows)
    contexts = {}
    for path in sorted(map(Path, logic_paths)):
        day = path.parent.name[:10]
        date.fromisoformat(day)
        match = re.fullmatch(r"Race_(\d+)_Logic.json", path.name)
        if not match:
            continue
        rn = int(match[1])
        logic = read(path)
        ctx = logic.get("race_analysis", {})
        if ctx.get("race_date") and ctx["race_date"] != day:
            raise ValueError(f"Conflicting Logic date: {path}")
        if ctx.get("race_number") and int(ctx["race_number"]) != rn:
            raise ValueError(f"Conflicting Logic race: {path}")
        distance = re.fullmatch(r"(\d{3,4})(?:m)?", str(ctx.get("distance", "")).strip())
        venue = venue_key(ctx.get("venue") or path.parent.name)
        if venue not in ("沙田", "跑馬地"):
            venue = venue_key(path.parent.name)
        for hn, horse in logic.get("horses", {}).items():
            name = horse_key(horse.get("horse_name"))
            key = (day, rn, int(hn), name)
            meta = dict(Venue=venue, Distance=int(distance[1]) if distance else None,
                        RaceNo=rn, RaceClass=ctx.get("race_class"))
            if key in contexts and contexts[key] != meta:
                raise ValueError(f"Conflicting Logic metadata: {key}")
            contexts[key] = meta

    for key, meta in racecard_contexts(racecard_paths, sources).items():
        if key not in contexts:
            contexts[key] = meta
            counts["racecard_contexts"] += 1

    for path in sorted(set(map(Path, result_paths))):
        data = read(path)
        for race_key, race in data.items():
            if not str(race_key).isdigit() or not isinstance(race, dict):
                continue
            rn = int(race_key)
            fallback = re.search(r"20\d{2}-\d{2}-\d{2}", str(path))
            day = str(race.get("racedate") or (fallback[0] if fallback else "")).replace("/", "-")
            date.fromisoformat(day)
            if race.get("race_no") and int(race["race_no"]) != rn:
                raise ValueError(f"Conflicting result race: {path} R{rn}")
            if fallback and day != fallback[0]:
                raise ValueError(f"Conflicting result date: {path}")
            bcs = _result_schema()
            try:
                header = bcs.race_header(race)
            except (TypeError, ValueError):
                header = {"RaceClass": None, "Going": "Unknown", "Course": "Unknown"}
            for result in race.get("results", []):
                # 同主表 append 共用 `result_row`（審計 #6）：平頭馬「1 DH」照收，
                # HorseID／Odds／檔位等欄齊全；季度由日期計，唔再硬編碼 25_26。
                pos = str(result.get("pos") or "").strip()
                if re.search(r"\d", pos) and not re.fullmatch(r"[1-9]\d*(?:\s+(?:DH|平頭馬))?", pos, re.I):
                    raise ValueError(f"Invalid result placing: {pos!r} in {path}")
                row = bcs.result_row(day, race_key, race, result, header)
                if row is None:
                    counts["non_finish_rows_excluded"] += 1
                    continue
                rank = int(row["Rank"])
                name = horse_key(result.get("horse_name"))
                if not name:
                    raise ValueError(f"Empty result identity: {path} R{rn}")
                key = (day, name)
                inferred_venue = venue_key(race.get("venue") or path.parent.name)
                if inferred_venue not in ("沙田", "跑馬地"):
                    inferred_venue = ""
                # 身份／metadata 欄沿用原有紀律：場地照推斷、路程同班次只由 Logic／排位表核對後補。
                incoming = {**row, "Horse": result["horse_name"], "RaceNo": rn,
                            "Venue": inferred_venue, "Rank": rank, "Win": int(rank == 1),
                            "Place": int(rank <= 3), "Distance": None, "RaceClass": None,
                            "SeasonTag": season_tag(day)}
                if key in rows:
                    current = rows[key]
                    old_id, new_id = horse_id(current["Horse"]), horse_id(incoming["Horse"])
                    if old_id and new_id and old_id != new_id:
                        raise ValueError(f"Conflicting horse ID: {key}: {old_id} != {new_id}")
                    for field in ("Rank", "Win", "Place", "Jockey", "Trainer", "Venue"):
                        if field == "Venue" and not incoming[field]:
                            continue
                        if current.get(field) != incoming[field]:
                            raise ValueError(f"Conflicting result {key} {field}: "
                                             f"{current.get(field)} != {incoming[field]}")
                    if pd.notna(current.get("RaceNo")) and int(current["RaceNo"]) != rn:
                        raise ValueError(f"Conflicting result race identity: {key}")
                    current["RaceNo"] = rn
                    if key not in base_keys:
                        for field in ("HorseID", "Odds"):
                            old, new = current.get(field), incoming.get(field)
                            if pd.notna(old) and pd.notna(new) and old != new:
                                raise ValueError(f"Conflicting result {key} {field}: {old} != {new}")
                            if pd.isna(old) and pd.notna(new):
                                current[field] = new
                                if field == "HorseID":
                                    current["Horse"] = incoming["Horse"]
                                elif field == "Odds":
                                    current["OddsBucket"] = incoming["OddsBucket"]
                                    current["Profit"] = incoming["Profit"]
                    counts["duplicate_rows_verified"] += 1
                else:
                    rows[key] = incoming
                    counts["added_rows"] += 1
                current = rows[key]
                hn = str(result.get("horse_no", ""))
                meta = contexts.get((day, rn, int(hn), name)) if hn.isdigit() else None
                if not meta:
                    counts["metadata_unmatched"] += 1
                    continue
                if current["Venue"] and meta["Venue"] != current["Venue"]:
                    raise ValueError(f"Conflicting metadata venue: {key}")
                current["Venue"] = meta["Venue"]
                for field in ("Distance", "RaceClass"):
                    value = meta[field]
                    if value is not None and pd.isna(current.get(field)):
                        current[field] = value
                        counts[f"filled_{field}"] += 1
                    elif field == "Distance" and value and float(current[field]) != value:
                        raise ValueError(f"Conflicting metadata distance: {key}")

    out = pd.DataFrame(rows.values()).sort_values(["Date", "Horse"]).reset_index(drop=True)
    # Keep IDs in Horse for cross-date jockey-change grouping. Different IDs may
    # share a display name; normalizing them would silently join different horses.
    out.attrs["source_audit"] = dict(counts=counts, sources=sources,
        added_dates=sorted(set(out.Date) - set(base.Date)),
        distance_missing=int(out.Distance.isna().sum()))
    return out
