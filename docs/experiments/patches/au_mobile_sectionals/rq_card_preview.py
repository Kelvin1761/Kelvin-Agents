"""Pre-off Cairns data coverage; no scoring, private data, results or persistence."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

from rq_identity import TODAY, SAMPLE, ZONE, clock, evidence, norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from au_hk_sectional_transfer.geometry import intervals  # noqa: E402

PIN = "25237effa5a909f2b4a018c54ab4a7bb5009b6856b2aaf399da46ddc7c207e8c"
MEETING = f"{TODAY}|Cairns"


RECHECKS = {
    "20260828": "962644fed8fd4488021f9d78c23d3fb8df3004270cf4097300b9be8313dd0059",
    "20260829": "d079e554cc50d8369a3ca75ae6880938e94feaccbdb4810970010d9cc7b25a32",
    "20261011": "33f21fdbcf4186a61d684f0581067eccab62e8ac3c754e4d1ec0dc1a80cf7f56",
}


def reacquired(base, now):
    """Proof of a new local observation only. Never fill a past race's clock."""
    from email.utils import parsedate_to_datetime
    observations = {}
    for day, pin in RECHECKS.items():
        name = day + "_Ladbrokes_Cannon_Park_T.zip"
        path = Path(base) / ("redownload-" + name + ".json")
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2048:
            raise ValueError("missing bounded receipt")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError("public recheck changed")
        obs = json.loads(raw)
        start, end = clock(obs["start"]), clock(obs["finished"])
        server = parsedate_to_datetime(obs["server_date"])
        if (obs["url"] != "https://www.racingqueensland.com.au/RacingFile.ashx?path=/Sectional/" + name
                or obs["status"] != 200 or not 0 < obs["bytes"] <= 8_000_000
                or server.utcoffset() is None or abs((end-server).total_seconds()) > 60
                or not start <= end <= now or start.astimezone(ZONE).date().isoformat() != TODAY
                or end.astimezone(ZONE).date().isoformat() != TODAY):
            raise ValueError("public recheck clock or identity mismatch")
        observations[obs["sha256"], day] = obs["finished"]
    return observations


def join_rechecks(linked, receipts):
    return {key: [dict(row, captured=receipts[row["archive_sha"], row["day"].replace("-", "")])
                  if row["captured"] is None else row for row in values]
            for key, values in linked.items()}


def _split_sample(row, match_time):
    captured = clock(row["captured"])
    segments = intervals(row["source_row"])
    values = row["relative"]
    if (not row["valid_splits"] or not segments or segments[-1]["end_m"] != row["distance"]
            or captured.astimezone(ZONE).date().isoformat() < row["day"] or captured > match_time
            or row["observed"] > match_time or row["day"] >= TODAY
            or len(values) != 3 or not all(math.isfinite(x) for x in values)):
        raise ValueError("missing or inconsistent sectional evidence")
    return {"day": row["day"], "event": (row["day"], row["race"]), "distance": row["distance"],
            "relative": values, "segments": segments}


def samples(cards, linked, now):
    """Collect exact measured intervals for the latest usable prior run and distance."""
    out, errors = {}, Counter()
    for f in cards:
        if not f["observed"] <= now < f["start"] or f["day"] != TODAY or f["previous"]:
            raise ValueError("outside pre-race window")
        for no in f["entries"]:
            key = f["race"], no
            candidates = linked.get(key, ())
            if not candidates:
                errors["unlinked"] += 1
                continue
            try:
                valid = [_split_sample(row, now) for row in candidates]
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                errors["invalid_trace"] += 1
                continue
            if len(set(row["day"] for row in valid)) != len(valid):
                errors["conflicting_day"] += 1
                continue
            valid.sort(key=lambda row: row["day"], reverse=True)
            same = next((r for r in valid if r["distance"] == f["distance"]), None)
            out[key] = valid[0], same
    return out, dict(errors)


def summary(rows):
    lengths, middle = Counter(), Counter()
    for row in rows:
        segments = row["segments"]
        lengths[segments[0]["length_m"]] += 1
        middle[len(segments)-2] += 1
    return {"rows": len(rows), "first_lengths_m": dict(sorted(lengths.items())),
            "middle_segment_counts": dict(sorted(middle.items())),
            "middle_200m_total": sum(k*n for k,n in middle.items()),
            "last_200m": len(rows)}


def _public_field(race):
    active, names = {}, set()
    for h in race["horses"]:
        flags = [h.get(k) for k in ("scratched", "is_scratched") if h.get(k) is not None]
        if any(type(flag) is not bool for flag in flags) or len(set(flags)) > 1:
            raise ValueError("ambiguous runner status")
        if any(flags):
            continue
        no = h["horse_number"]
        name = norm(h["horse_name"])
        if (type(no) is not int or not 1 <= no <= 99 or no in active or not name or name in names):
            raise ValueError("invalid public field")
        active[no] = name
        names.add(name)
    if not active:
        raise ValueError("empty field")
    return active


def compare(cards, available, payload, now):
    """Only the observed public field; timestamps in the JSON header can be naive."""
    meeting = payload["races"][MEETING]
    meta = meeting["meeting"]
    if (meta["date"], meta["venue"], meta["region"], meta["state"]) != (TODAY, "Cairns", "au", "QLD"):
        raise ValueError("meeting mismatch")
    races = meeting["races_by_analyst"]["Kelvin"]
    expected = {f["race"]: f for f in cards}
    numbers = [r["race_number"] for r in races]
    if (len(numbers) != len(expected) or set(numbers) != set(expected) or len(cards) != len(expected)
            or not all(type(n) is int for n in numbers)):
        raise ValueError("public race scope mismatch")
    status = Counter()
    table, seen_names = [], Counter()
    for race in races:
        n = race["race_number"]
        card = expected[n]
        if card["day"] != TODAY or card["previous"] or not card["observed"] <= now < card["start"]:
            raise ValueError("not observed before off")
        active = _public_field(race)
        seen_names.update(active.values())
        table.append((card, race, active))
    for card, race, active in table:
        n = race["race_number"]
        rq = {k: v["name"] for k,v in card["entries"].items()}
        status["official_populated"] += len(rq)
        status["public_active"] += len(active)
        if type(race["start_time"]) is not int or race["start_time"] != card["start"].timestamp():
            status["time_mismatch"] += 1
        elif race["distance"] != f'{card["distance"]}m':
            status["distance_mismatch"] += 1
        elif active != rq:
            status["field_mismatch"] += 1
            status["official_only"] += len(rq.keys()-active.keys())
            status["public_only"] += len(active.keys()-rq.keys())
            status["different_name"] += sum(active[k] != rq[k] for k in active.keys() & rq.keys())
        elif any(seen_names[v] != 1 for v in active.values()):
            status["repeated_horse"] += 1
        else:
            status["complete_fields"] += 1
            status["verified_rows"] += len(rq)
            verified = [available[n,k] for k in rq if (n,k) in available]
            status["usable_prior"] += len(verified)
            status["usable_same_distance"] += sum(same is not None for _,same in verified)
    return dict(sorted(status.items()))


def preview(base, archives, public=None, *, recheck=False):
    raw = None
    if public is not None:
        path = Path(public)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024**2:
            raise ValueError("invalid public snapshot")
        raw = path.read_bytes()
    checked = datetime.now(timezone.utc)
    report, cards, linked = evidence(base, archives, SAMPLE, now=checked)
    if report["evidence_set"] != PIN:
        raise ValueError("outside fixed evidence set")
    initial, gaps = samples(cards, linked, checked)
    if recheck:
        linked = join_rechecks(linked, reacquired(base, checked))
    data, errors = samples(cards, linked, checked)
    out = {"scoring": False, "identity": "research_only", "evidence_set": PIN,
           "source_clocks_only": {"rows": len(initial), "gaps": gaps},
           "same_bytes_today": len(data) - len(initial), "recheck": recheck,
           "observed_check": checked.isoformat(), "current": report["current"], "gaps": errors,
           "latest": summary([p[0] for p in data.values()]),
           "same_distance": summary([p[1] for p in data.values() if p[1]])}
    if raw is not None:
        out["public"] = compare(cards, data, json.loads(raw), checked)
        out["public_hash"] = hashlib.sha256(raw).hexdigest()
    if not datetime.now(timezone.utc) < min(card["start"] for card in cards):
        raise ValueError("race window closed")
    return out


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--race-dir", required=True)
    parser.add_argument("--xml-dir", required=True)
    parser.add_argument("--public")
    parser.add_argument("--recheck", action="store_true")
    args = parser.parse_args()
    print(json.dumps(preview(args.race_dir, args.xml_dir, args.public, recheck=args.recheck), allow_nan=False, sort_keys=True))
