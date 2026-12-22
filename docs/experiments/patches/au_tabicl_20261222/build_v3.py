#!/usr/bin/env python3
"""Build AU TabICL dev v3 dataset by removing duplicate-result cards (streaming).

Reads `full_v2/{features,labels}.csv.gz` strictly in dev (< 2026-11-24), detects
cards on the same `(date, race_no)` that share a result race (overlapping matched
runners with identical `finish_pos` across all common matched runners), and
resolves each duplicate cluster using `match_v3.resolve_candidates`:
- Keep the card with more runners matched to the result (`matched`).
- Break ties by completeness (`Fraction(matched, roster_size)`) via `match_v3`.
- Drop ALL tied cards if still tied on completeness.

Any inconsistency (holdout date, misalignment between features and labels,
duplicate `(race_id, horse_no)`, bad `field_size`, bad `finish_pos`, conflicting
`finish_pos` inside a connected duplicate cluster, or exact raw-line verification
mismatch) raises immediately without continuing.

Writes atomically to `<out>/{features.csv.gz,labels.csv.gz,summary.json}` ONLY
after full raw-line verification passes. Memory stays well under 1 GB by keeping
only compact per-race metadata in Pass 1 and streaming verbatim lines in Passes
2 and 3.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import importlib.util
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

HOLDOUT_START = "2026-11-24"
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MATCH_V3_PATH = Path(__file__).resolve().with_name("match_v3.py")


def _load_match_v3():
    spec = importlib.util.spec_from_file_location("au_tabicl_match_v3", MATCH_V3_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load match_v3.py from {MATCH_V3_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod   # dataclass 要搵返自己個 module
    spec.loader.exec_module(mod)
    return mod


def normalize_horse_name(name: str) -> str:
    """Match `au_archive_calibrator.normalize_horse_name` without importing engine."""
    clean = re.sub(r"\s*\([^)]*\)", "", str(name or ""))
    return re.sub(r"[^a-z0-9]+", "", clean.lower())


def parse_race_id(race_id: str, expected_date: str) -> tuple[str, str, int]:
    parts = race_id.split("|")
    if len(parts) != 3:
        raise ValueError(f"Malformed race_id (expected date|meeting|race_no): {race_id!r}")
    r_date, meeting, r_no_str = parts[0].strip(), parts[1].strip(), parts[2].strip()
    if not ISO_DATE_RE.fullmatch(r_date):
        raise ValueError(f"Invalid date inside race_id: {race_id!r}")
    if r_date >= HOLDOUT_START:
        raise RuntimeError(f"Holdout date detected in race_id: {race_id!r}")
    if r_date != expected_date:
        raise ValueError(f"race_id date mismatch: race_id={race_id!r} vs date={expected_date!r}")
    if not meeting:
        raise ValueError(f"Empty meeting inside race_id: {race_id!r}")
    try:
        race_no = int(r_no_str)
    except ValueError as exc:
        raise ValueError(f"Invalid race_no inside race_id: {race_id!r}") from exc
    if race_no <= 0 or str(race_no) != r_no_str:
        raise ValueError(f"Non-canonical race_no inside race_id: {race_id!r}")
    return r_date, meeting, race_no


def parse_finish_pos(raw: str, race_id: str, horse_no: str) -> int | None:
    text = str(raw).strip()
    if text == "":
        return None
    try:
        val = float(text)
    except ValueError as exc:
        raise ValueError(
            f"Non-numeric finish_pos {raw!r} for race={race_id} horse_no={horse_no}"
        ) from exc
    if not val.is_integer() or int(val) <= 0:
        raise ValueError(
            f"Invalid finish_pos {raw!r} for race={race_id} horse_no={horse_no}"
        )
    return int(val)


def parse_positive_int(raw: str, label: str, race_id: str) -> int:
    text = str(raw).strip()
    if not text:
        raise ValueError(f"Missing {label} for race={race_id}")
    try:
        val = float(text)
    except ValueError as exc:
        raise ValueError(f"Non-numeric {label} {raw!r} for race={race_id}") from exc
    if not val.is_integer() or int(val) <= 0:
        raise ValueError(f"Invalid {label} {raw!r} for race={race_id}")
    return int(val)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class RaceMeta:
    race_id: str
    date: str
    meeting: str
    race_no: int
    field_size: int
    roster_size: int = 0
    matched_count: int = 0
    roster_slugs: set[str] = field(default_factory=set)
    matched_pos: dict[str, int] = field(default_factory=dict)


def _parse_csv_line(raw_line: str, expected_len: int, file_label: str, line_no: int) -> list[str]:
    parsed = next(csv.reader([raw_line]))
    if len(parsed) != expected_len:
        raise ValueError(
            f"{file_label} line {line_no}: expected {expected_len} columns, got {len(parsed)}"
        )
    return parsed


def _require_columns(header: list[str], required: tuple[str, ...], file_label: str) -> dict[str, int]:
    if len(header) != len(set(header)):
        raise ValueError(f"{file_label} contains duplicate header columns: {header}")
    idx = {col: i for i, col in enumerate(header)}
    missing = [col for col in required if col not in idx]
    if missing:
        raise ValueError(f"{file_label} missing required columns: {missing}")
    return idx


def scan_metadata(feat_path: Path, label_path: Path) -> tuple[dict[str, RaceMeta], str, str, int]:
    """Pass 1: stream features & labels in lockstep, validate, return per-race metadata."""
    races: dict[str, RaceMeta] = {}
    seen_keys: set[tuple[str, str]] = set()
    rows_total = 0

    with gzip.open(feat_path, "rt", encoding="utf-8", newline="") as ff, \
            gzip.open(label_path, "rt", encoding="utf-8", newline="") as lf:
        feat_header_raw = ff.readline()
        lbl_header_raw = lf.readline()
        if not feat_header_raw or not lbl_header_raw:
            raise ValueError("Input features.csv.gz or labels.csv.gz is empty (missing header)")

        feat_header = next(csv.reader([feat_header_raw]))
        lbl_header = next(csv.reader([lbl_header_raw]))
        f_idx = _require_columns(feat_header, ("race_id", "date", "horse_no", "horse", "field_size"), "features")
        l_idx = _require_columns(lbl_header, ("race_id", "horse_no", "finish_pos", "sp"), "labels")

        line_no = 1
        while True:
            f_raw = ff.readline()
            l_raw = lf.readline()
            if not f_raw and not l_raw:
                break
            if bool(f_raw) != bool(l_raw):
                raise ValueError(
                    f"Row count mismatch between features and labels after line {line_no}"
                )
            line_no += 1
            f_row = _parse_csv_line(f_raw, len(feat_header), "features", line_no)
            l_row = _parse_csv_line(l_raw, len(lbl_header), "labels", line_no)

            rid = f_row[f_idx["race_id"]].strip()
            l_rid = l_row[l_idx["race_id"]].strip()
            hno = f_row[f_idx["horse_no"]].strip()
            l_hno = l_row[l_idx["horse_no"]].strip()
            if not rid or not hno:
                raise ValueError(f"Empty race_id or horse_no at line {line_no}")
            if rid != l_rid or hno != l_hno:
                raise ValueError(
                    f"Misaligned features/labels at line {line_no}: "
                    f"features=({rid!r}, {hno!r}) vs labels=({l_rid!r}, {l_hno!r})"
                )
            key = (rid, hno)
            if key in seen_keys:
                raise ValueError(f"Duplicate (race_id, horse_no) at line {line_no}: {key!r}")
            seen_keys.add(key)

            r_date_col = f_row[f_idx["date"]].strip()
            if not ISO_DATE_RE.fullmatch(r_date_col):
                raise ValueError(f"Invalid date {r_date_col!r} at line {line_no}")
            if r_date_col >= HOLDOUT_START:
                raise RuntimeError(f"Holdout date detected at line {line_no}: {r_date_col}")

            r_date, meeting, race_no = parse_race_id(rid, r_date_col)
            field_size = parse_positive_int(f_row[f_idx["field_size"]], "field_size", rid)
            horse_slug = normalize_horse_name(f_row[f_idx["horse"]])
            if not horse_slug:
                raise ValueError(f"Empty normalized horse name at line {line_no}: race={rid} horse_no={hno}")
            pos = parse_finish_pos(l_row[l_idx["finish_pos"]], rid, hno)

            meta = races.get(rid)
            if meta is None:
                meta = RaceMeta(
                    race_id=rid,
                    date=r_date,
                    meeting=meeting,
                    race_no=race_no,
                    field_size=field_size,
                )
                races[rid] = meta
            else:
                if meta.date != r_date or meta.race_no != race_no:
                    raise ValueError(f"Inconsistent date/race_no inside race {rid}")
                if meta.field_size != field_size:
                    raise ValueError(
                        f"Inconsistent field_size inside race {rid}: {meta.field_size} vs {field_size}"
                    )

            if horse_slug in meta.roster_slugs:
                raise ValueError(
                    f"Duplicate normalized horse name {horse_slug!r} within race {rid}"
                )
            meta.roster_slugs.add(horse_slug)
            meta.roster_size += 1
            if pos is not None:
                meta.matched_pos[horse_slug] = pos
                meta.matched_count += 1
            rows_total += 1

    if rows_total == 0 or not races:
        raise ValueError("Input dataset contains 0 data rows")

    for meta in races.values():
        if meta.roster_size != meta.field_size:
            raise ValueError(
                f"field_size mismatch for {meta.race_id}: field_size={meta.field_size} vs rows={meta.roster_size}"
            )

    return races, feat_header_raw, lbl_header_raw, rows_total


def _overlap_status(a: RaceMeta, b: RaceMeta) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Compare two cards on the same `(date, race_no)`.

    Returns `(status, common_matched_slugs, conflicts)`:
    - `"same_result"`: at least 1 common matched runner AND every common matched runner
      has identical `finish_pos`.
    - `"conflict"`: at least 1 common matched runner has conflicting `finish_pos`.
    - `"disjoint"`: no common matched runners.
    """
    common_matched = sorted(set(a.matched_pos) & set(b.matched_pos))
    if not common_matched:
        return "disjoint", [], []
    conflicts = [
        {
            "horse_slug": slug,
            "pos_a": a.matched_pos[slug],
            "pos_b": b.matched_pos[slug],
        }
        for slug in common_matched
        if a.matched_pos[slug] != b.matched_pos[slug]
    ]
    if conflicts:
        return "conflict", common_matched, conflicts
    return "same_result", common_matched, []


def resolve_duplicate_clusters(
    races: dict[str, RaceMeta],
) -> tuple[set[str], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect and resolve duplicate-result cards sharing `(date, race_no)`.

    Returns `(dropped_ids, dropped_records, cluster_records, conflicting_overlaps, rule_diffs)`.
    """
    match_v3 = _load_match_v3()

    by_slot: dict[tuple[str, int], list[RaceMeta]] = defaultdict(list)
    for meta in sorted(races.values(), key=lambda m: m.race_id):
        if meta.matched_count > 0:
            by_slot[(meta.date, meta.race_no)].append(meta)

    dropped_ids: set[str] = set()
    dropped_records: list[dict[str, Any]] = []
    cluster_records: list[dict[str, Any]] = []
    conflicting_overlaps: list[dict[str, Any]] = []
    rule_diffs: list[dict[str, Any]] = []

    for (r_date, race_no), group in sorted(by_slot.items()):
        if len(group) < 2:
            continue

        # Union-Find over cards connected by `"same_result"`.
        parent = {m.race_id: m.race_id for m in group}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(x: str, y: str) -> None:
            rx, ry = find(x), find(y)
            if rx != ry:
                if rx < ry:
                    parent[ry] = rx
                else:
                    parent[rx] = ry

        pair_status: dict[tuple[str, str], tuple[str, list[str]]] = {}
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                status, common_matched, conflicts = _overlap_status(a, b)
                pair_status[(a.race_id, b.race_id)] = (status, common_matched)
                if status == "same_result":
                    union(a.race_id, b.race_id)
                elif status == "conflict":
                    conflicting_overlaps.append({
                        "date": r_date,
                        "race_no": race_no,
                        "race_a": a.race_id,
                        "race_b": b.race_id,
                        "matched_a": a.matched_count,
                        "matched_b": b.matched_count,
                        "conflicts": conflicts,
                    })

        components: dict[str, list[RaceMeta]] = defaultdict(list)
        for m in group:
            components[find(m.race_id)].append(m)

        for comp_idx, comp in enumerate(sorted(components.values(), key=lambda c: c[0].race_id), 1):
            if len(comp) < 2:
                continue

            # Guard: no pair inside a single resolved cluster may have conflicting finish_pos.
            for i in range(len(comp)):
                for j in range(i + 1, len(comp)):
                    st, _ = pair_status.get((comp[i].race_id, comp[j].race_id), ("disjoint", []))
                    if st == "conflict":
                        raise ValueError(
                            f"Conflicting finish_pos inside connected duplicate cluster "
                            f"({r_date} R{race_no}): {comp[i].race_id} vs {comp[j].race_id}"
                        )

            cluster_id = f"{r_date}|R{race_no}|C{comp_idx}"

            # 1) Pure match_v3 ranking (Fraction(matched, roster_size)) for transparency diff.
            all_cands = [(m.race_id, cluster_id, m.matched_count, m.roster_size) for m in comp]
            mv3_assigned, _mv3_dropped = match_v3.resolve_candidates(all_cands)
            mv3_winner = next(iter(mv3_assigned), None)

            # 2) Applied rule per v3 brief: higher `matched` first, then completeness via match_v3,
            #    and drop ALL tied cards if still tied.
            max_matched = max(m.matched_count for m in comp)
            top_by_matched = [m for m in comp if m.matched_count == max_matched]
            top_cands = [
                (m.race_id, cluster_id, m.matched_count, m.roster_size)
                for m in top_by_matched
            ]
            assigned, tied_or_loser_drops = match_v3.resolve_candidates(top_cands)
            kept_id = next(iter(assigned), None)
            if len(assigned) > 1:
                raise RuntimeError(f"Multiple winners resolved for cluster {cluster_id}: {assigned}")

            comp_dropped: list[str] = []
            for m in comp:
                if m.race_id == kept_id:
                    continue
                if m.race_id in dropped_ids:
                    raise RuntimeError(f"Race dropped twice: {m.race_id}")
                dropped_ids.add(m.race_id)
                comp_dropped.append(m.race_id)
                if kept_id is None:
                    reason = "duplicate_result_tie_drop_all"
                elif m.matched_count < max_matched:
                    reason = "duplicate_result_lower_matched_count"
                elif m.race_id in tied_or_loser_drops:
                    reason = "duplicate_result_lower_completeness"
                else:
                    raise RuntimeError(f"Unexpected drop state for {m.race_id} in {cluster_id}")
                dropped_records.append({
                    "race_id": m.race_id,
                    "date": m.date,
                    "race_no": m.race_no,
                    "cluster_id": cluster_id,
                    "reason": reason,
                    "matched": m.matched_count,
                    "roster_size": m.roster_size,
                    "completeness": round(float(Fraction(m.matched_count, m.roster_size)), 6),
                    "kept_race_id": kept_id,
                })

            if mv3_winner != kept_id:
                rule_diffs.append({
                    "cluster_id": cluster_id,
                    "date": r_date,
                    "race_no": race_no,
                    "matched_first_winner": kept_id,
                    "pure_match_v3_fraction_winner": mv3_winner,
                    "cards": [
                        {
                            "race_id": m.race_id,
                            "matched": m.matched_count,
                            "roster_size": m.roster_size,
                            "completeness": round(float(Fraction(m.matched_count, m.roster_size)), 6),
                        }
                        for m in comp
                    ],
                })

            pair_overlaps = []
            for i in range(len(comp)):
                for j in range(i + 1, len(comp)):
                    a, b = comp[i], comp[j]
                    st, common_matched = pair_status.get((a.race_id, b.race_id), ("disjoint", []))
                    if st == "same_result":
                        pair_overlaps.append({
                            "race_a": a.race_id,
                            "race_b": b.race_id,
                            "common_matched_horses": len(common_matched),
                            "common_roster_horses": len(a.roster_slugs & b.roster_slugs),
                        })

            cluster_records.append({
                "cluster_id": cluster_id,
                "date": r_date,
                "race_no": race_no,
                "kept_race_id": kept_id,
                "dropped_race_ids": comp_dropped,
                "tie_dropped_all": kept_id is None,
                "pure_match_v3_fraction_winner": mv3_winner,
                "cards": [
                    {
                        "race_id": m.race_id,
                        "matched": m.matched_count,
                        "roster_size": m.roster_size,
                        "completeness": round(float(Fraction(m.matched_count, m.roster_size)), 6),
                        "action": "keep" if m.race_id == kept_id else "drop",
                    }
                    for m in comp
                ],
                "pair_overlaps": pair_overlaps,
            })

    dropped_records.sort(key=lambda r: (r["date"], r["race_no"], r["race_id"]))
    return dropped_ids, dropped_records, cluster_records, conflicting_overlaps, rule_diffs


def write_filtered_streams(
    feat_in: Path,
    label_in: Path,
    feat_tmp: Path,
    label_tmp: Path,
    dropped_ids: set[str],
    feat_header_raw: str,
    lbl_header_raw: str,
) -> dict[str, int]:
    """Pass 2: stream verbatim lines, dropping only `race_id in dropped_ids`."""
    feat_header = next(csv.reader([feat_header_raw]))
    lbl_header = next(csv.reader([lbl_header_raw]))
    f_rid_idx = feat_header.index("race_id")
    l_rid_idx = lbl_header.index("race_id")

    kept_rows = 0
    dropped_rows = 0
    kept_races_seen: set[str] = set()
    dropped_races_seen: set[str] = set()

    with gzip.open(feat_in, "rt", encoding="utf-8", newline="") as fi, \
            gzip.open(label_in, "rt", encoding="utf-8", newline="") as li, \
            gzip.open(feat_tmp, "wt", encoding="utf-8", newline="") as fo, \
            gzip.open(label_tmp, "wt", encoding="utf-8", newline="") as lo:
        fh_in = fi.readline()
        lh_in = li.readline()
        if fh_in != feat_header_raw or lh_in != lbl_header_raw:
            raise ValueError("Input headers changed between Pass 1 and Pass 2")
        fo.write(fh_in)
        lo.write(lh_in)

        line_no = 1
        while True:
            f_raw = fi.readline()
            l_raw = li.readline()
            if not f_raw and not l_raw:
                break
            if bool(f_raw) != bool(l_raw):
                raise ValueError(f"Pass 2 row count mismatch after line {line_no}")
            line_no += 1
            f_row = _parse_csv_line(f_raw, len(feat_header), "features(pass2)", line_no)
            l_row = _parse_csv_line(l_raw, len(lbl_header), "labels(pass2)", line_no)
            f_rid = f_row[f_rid_idx].strip()
            l_rid = l_row[l_rid_idx].strip()
            if f_rid != l_rid:
                raise ValueError(f"Pass 2 race_id mismatch at line {line_no}: {f_rid!r} vs {l_rid!r}")
            if f_rid in dropped_ids:
                dropped_rows += 1
                dropped_races_seen.add(f_rid)
                continue
            fo.write(f_raw)
            lo.write(l_raw)
            kept_rows += 1
            kept_races_seen.add(f_rid)

    if dropped_races_seen != dropped_ids:
        missing = sorted(dropped_ids - dropped_races_seen)
        raise ValueError(f"Not all dropped_ids encountered during Pass 2: {missing}")

    return {
        "kept_rows": kept_rows,
        "dropped_rows": dropped_rows,
        "kept_races": len(kept_races_seen),
        "dropped_races": len(dropped_races_seen),
    }


def verify_exact_lines(
    feat_in: Path,
    label_in: Path,
    feat_out: Path,
    label_out: Path,
    dropped_ids: set[str],
) -> dict[str, Any]:
    """Pass 3: verify every kept raw line in both files matches input verbatim."""
    with gzip.open(feat_in, "rt", encoding="utf-8", newline="") as fi, \
            gzip.open(label_in, "rt", encoding="utf-8", newline="") as li, \
            gzip.open(feat_out, "rt", encoding="utf-8", newline="") as fo, \
            gzip.open(label_out, "rt", encoding="utf-8", newline="") as lo:
        fh_in, fh_out = fi.readline(), fo.readline()
        lh_in, lh_out = li.readline(), lo.readline()
        if fh_in != fh_out:
            raise ValueError("features.csv.gz header exact-match verification failed")
        if lh_in != lh_out:
            raise ValueError("labels.csv.gz header exact-match verification failed")

        f_header = next(csv.reader([fh_in]))
        l_header = next(csv.reader([lh_in]))
        f_rid_idx = f_header.index("race_id")
        l_rid_idx = l_header.index("race_id")

        f_kept = l_kept = f_dropped = l_dropped = 0
        dropped_seen: set[str] = set()
        line_no = 1
        while True:
            f_in_raw = fi.readline()
            l_in_raw = li.readline()
            if not f_in_raw and not l_in_raw:
                break
            if bool(f_in_raw) != bool(l_in_raw):
                raise ValueError(f"Pass 3 input row count mismatch after line {line_no}")
            line_no += 1
            f_rid = _parse_csv_line(f_in_raw, len(f_header), "features(verify_in)", line_no)[f_rid_idx].strip()
            l_rid = _parse_csv_line(l_in_raw, len(l_header), "labels(verify_in)", line_no)[l_rid_idx].strip()
            if f_rid != l_rid:
                raise ValueError(f"Pass 3 input race_id mismatch at line {line_no}: {f_rid!r} vs {l_rid!r}")
            if f_rid in dropped_ids:
                f_dropped += 1
                l_dropped += 1
                dropped_seen.add(f_rid)
                continue
            f_out_raw = fo.readline()
            l_out_raw = lo.readline()
            if f_out_raw != f_in_raw:
                raise ValueError(
                    f"features.csv.gz exact line mismatch at input line {line_no} (race={f_rid})"
                )
            if l_out_raw != l_in_raw:
                raise ValueError(
                    f"labels.csv.gz exact line mismatch at input line {line_no} (race={l_rid})"
                )
            f_kept += 1
            l_kept += 1

        if fo.readline() != "":
            raise ValueError("features.csv.gz output contains unexpected extra trailing lines")
        if lo.readline() != "":
            raise ValueError("labels.csv.gz output contains unexpected extra trailing lines")
        if dropped_seen != dropped_ids:
            raise ValueError(
                f"Pass 3 dropped race set mismatch: expected {len(dropped_ids)}, saw {len(dropped_seen)}"
            )

    return {
        "passed": True,
        "features_header_exact_match": True,
        "labels_header_exact_match": True,
        "features_kept_lines_exact": f_kept,
        "labels_kept_lines_exact": l_kept,
        "features_dropped_lines": f_dropped,
        "labels_dropped_lines": l_dropped,
        "dropped_race_ids_verified": len(dropped_seen),
    }


def build_v3(
    feat_in: Path,
    label_in: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Build `full_v3/{features.csv.gz,labels.csv.gz,summary.json}` from `full_v2`."""
    if not feat_in.is_file():
        raise FileNotFoundError(f"Input features not found: {feat_in}")
    if not label_in.is_file():
        raise FileNotFoundError(f"Input labels not found: {label_in}")

    out_dir.mkdir(parents=True, exist_ok=True)
    feat_out = out_dir / "features.csv.gz"
    label_out = out_dir / "labels.csv.gz"
    summary_out = out_dir / "summary.json"

    feat_tmp = out_dir / "features.csv.gz.tmp"
    label_tmp = out_dir / "labels.csv.gz.tmp"
    summary_tmp = out_dir / "summary.json.tmp"

    races, feat_header_raw, lbl_header_raw, rows_before = scan_metadata(feat_in, label_in)
    dropped_ids, dropped_records, cluster_records, conflicting_overlaps, rule_diffs = (
        resolve_duplicate_clusters(races)
    )

    write_stats = write_filtered_streams(
        feat_in,
        label_in,
        feat_tmp,
        label_tmp,
        dropped_ids,
        feat_header_raw,
        lbl_header_raw,
    )
    exact_check = verify_exact_lines(feat_in, label_in, feat_tmp, label_tmp, dropped_ids)

    races_before = len(races)
    races_dropped = len(dropped_ids)
    races_after = races_before - races_dropped
    runners_dropped = write_stats["dropped_rows"]
    runners_after = rows_before - runners_dropped

    if (
        write_stats["kept_races"] != races_after
        or write_stats["dropped_races"] != races_dropped
        or write_stats["kept_rows"] != runners_after
        or exact_check["features_kept_lines_exact"] != runners_after
        or exact_check["labels_kept_lines_exact"] != runners_after
        or exact_check["features_dropped_lines"] != runners_dropped
        or exact_check["labels_dropped_lines"] != runners_dropped
    ):
        raise RuntimeError("Reconciliation mismatch after build_v3 filtering/verification")

    kept_dates = sorted({m.date for m in races.values() if m.race_id not in dropped_ids})
    summary: dict[str, Any] = {
        "schema": "au-tabicl-v3-dedup/v1",
        "holdout_start": HOLDOUT_START,
        "input_features": str(feat_in),
        "input_labels": str(label_in),
        "output_dir": str(out_dir),
        "features_sha256_before": _sha256_file(feat_in),
        "labels_sha256_before": _sha256_file(label_in),
        "features_sha256_after": _sha256_file(feat_tmp),
        "labels_sha256_after": _sha256_file(label_tmp),
        "races_before": races_before,
        "races_after": races_after,
        "races_dropped": races_dropped,
        "runners_before": rows_before,
        "runners_after": runners_after,
        "runners_dropped": runners_dropped,
        "days_after": len(kept_dates),
        "first_date_after": kept_dates[0] if kept_dates else None,
        "last_date_after": kept_dates[-1] if kept_dates else None,
        "duplicate_clusters_found": len(cluster_records),
        "duplicate_clusters": cluster_records,
        "dropped_races": dropped_records,
        "conflicting_matched_overlaps": conflicting_overlaps,
        "match_v3_vs_matched_first_differences": rule_diffs,
        "resolution_rule": (
            "Group cards sharing (date, race_no) with >=1 common matched runner and "
            "identical finish_pos on all common matched runners. Prefer higher matched "
            "count, then exact Fraction(matched, roster_size) via match_v3.resolve_candidates; "
            "drop all tied cards on remaining tie."
        ),
        "exact_line_check": exact_check,
    }
    summary_tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # Promote atomically only after Pass 3 exact verification passed.
    feat_tmp.replace(feat_out)
    label_tmp.replace(label_out)
    summary_tmp.replace(summary_out)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in-dir", default=None, help="Input directory containing features.csv.gz and labels.csv.gz")
    ap.add_argument("--features", default=None, help="Override path to input features.csv.gz")
    ap.add_argument("--labels", default=None, help="Override path to input labels.csv.gz")
    ap.add_argument("--out", required=True, help="Output directory (e.g. full_v3)")
    args = ap.parse_args(argv)

    if args.in_dir is None and not (args.features and args.labels):
        ap.error("Provide --in-dir or both --features and --labels")
    in_dir = Path(args.in_dir) if args.in_dir else None
    feat_in = Path(args.features) if args.features else (in_dir / "features.csv.gz")
    label_in = Path(args.labels) if args.labels else (in_dir / "labels.csv.gz")
    out_dir = Path(args.out)

    summary = build_v3(feat_in, label_in, out_dir)
    print(json.dumps({
        "races_before": summary["races_before"],
        "races_after": summary["races_after"],
        "races_dropped": summary["races_dropped"],
        "runners_before": summary["runners_before"],
        "runners_after": summary["runners_after"],
        "runners_dropped": summary["runners_dropped"],
        "duplicate_clusters_found": summary["duplicate_clusters_found"],
        "conflicting_matched_overlaps": len(summary["conflicting_matched_overlaps"]),
        "rule_diffs_vs_pure_match_v3": len(summary["match_v3_vs_matched_first_differences"]),
        "exact_line_check_passed": summary["exact_line_check"]["passed"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
