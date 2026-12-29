"""One-shot confirmation on an independently sealed local inventory. No default data discovery."""

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
import gzip
import hashlib
import json
import math
from pathlib import Path
import re

import judge
import pack
import sectionals as s
from au_mobile_sectionals import SYDNEY
from threadpoolctl import threadpool_limits

START, END = "2026-11-24", "2026-12-28"


def clock(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("ambiguous receipt time")
    return stamp


def read_blob(root, digest):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid SHA256")
    path = root / digest
    if path.is_symlink():
        raise ValueError("blob must be a regular sealed local file")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("sealed bytes changed")
    return data


def witnesses(root, pages, score, day):
    rows, first = [], {}
    cutoff = (date.fromisoformat(day) - timedelta(days=3)).isoformat()
    events = {}
    for p in pages:
        admitted = clock(p["archived_at"])
        if admitted >= score or p["day"] >= day:
            continue
        payload = json.loads(gzip.decompress(read_blob(root, p["sha256"])))
        captured = clock(payload["fetched_at"])
        if captured > admitted:
            raise ValueError("capture after archive")
        if events.setdefault(p["event_id"], p["day"]) != p["day"]:
            raise ValueError("event identity conflict")
        for r in pack.project_through(payload, p["day"], p["event_id"], cutoff):
            if r["date"] > captured.astimezone(SYDNEY).date().isoformat():
                raise ValueError("start after source capture")
            rows.append(r)
            key = s.identity(r)
            stamp = captured.astimezone(SYDNEY).date().isoformat()
            first[key] = min(stamp, first.get(key, stamp))
    return s.unique(rows, day)[0], first


def before_labels(root, roster, pages):
    fields, by_score = {}, defaultdict(dict)
    for r in roster:
        day, meeting, number = r["race_id"].split("|")
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (.+) Race 1-\d+", meeting)
        if not m or m[1] != day or not START <= day <= END:
            raise ValueError("outside confirmation roster")
        key = (day, s.venue_key(m[2]), int(number))
        score, jump = map(clock, (r["score_at"], r["jump_at"]))
        if (
            clock(r["guide_archived_at"]) >= score
            or not score <= clock(r["scores_archived_at"]) < jump
            or jump.astimezone(SYDNEY).date().isoformat() != day
        ):
            raise ValueError("unverified pre-race field")
        if any(
            type(h["n"]) is not int
            or not math.isfinite(h["engine"])
            or (h["d11"] is not None and not math.isfinite(h["d11"]))
            for h in r["rows"]
        ):
            raise ValueError("invalid sealed scores")
        horses = {h["n"]: (s._norm(h["name"]), r["distance"]) for h in r["rows"]}
        if (
            key in fields
            or not horses
            or len(horses) != len(r["rows"])
            or len(set(horses.values())) != len(horses)
            or any(not n or n < 1 or not name for n, (name, _) in horses.items())
        ):
            raise ValueError("ambiguous field identity")
        field = dict(id=r["race_id"], horses=horses, receipt=r, meeting=meeting, venue=m[2])
        fields[key] = field
        by_score[score, day][key] = field
    output = []
    prior_fields = {}
    earlier_witnesses = defaultdict(set)
    for (score, day), batch in sorted(by_score.items()):
        raw, first = witnesses(root, pages, score, day)

        def load_card(key, field):
            r = field["receipt"]
            text = read_blob(root, r["guide_sha256"]).decode("utf-8-sig")
            return pack.form_records(text), pack.formguide_runs(text), s.condition_key(r["going"])

        priors = pack.heat_index(prior_fields)
        rows = pack.feature_rows(raw, first, batch, priors, day, load_card, earlier_witnesses=earlier_witnesses)
        by_key = {(h["race_id"], h["horse_no"]): h for h in rows}
        for key, field in batch.items():
            r = field["receipt"]
            horses = []
            for h in r["rows"]:
                entry = by_key[field["id"], h["n"]]
                horse = {k: h[k] for k in ("name", "n", "engine", "d11")}
                for arm in s.ARMS:
                    for suffix in ("", "_older"):
                        horse[arm + suffix] = dict(zip(s.feature_names(arm), entry[arm + suffix]))
                horses.append(horse)
            output.append(
                dict(
                    id=field["id"],
                    score_at=r["score_at"],
                    jump_at=r["jump_at"],
                    date=day,
                    meeting=field["meeting"],
                    venue=field["venue"],
                    race=key[2],
                    distance=r["distance"],
                    rows=horses,
                )
            )
        prior_fields.update(batch)
    return output


def open_labels_once(marker, load):
    with marker.open("x") as f:
        f.write("Confirmation labels opened once. Preserve this receipt on interruption.\n")
    return load()


def labeled(fields, labels):
    expected = {r["id"] for r in fields}
    if set(labels) != expected:
        raise ValueError("incomplete confirmation inventory")
    accepted = []
    released = {}
    for r in fields:
        results = labels[r["id"]]
        if set(results) != {str(h["n"]) for h in r["rows"]}:
            raise ValueError("incomplete confirmation field")
        for h in r["rows"]:
            result = results[str(h["n"])]
            if result.get("pos") is not None:
                stamp = clock(result["settled_at"])
                if stamp < clock(r["jump_at"]):
                    raise ValueError("settled before jump")
                released[r["date"]] = max(released.get(r["date"], stamp), stamp)
            h.update({k: result[k] for k in ("pos", "sp", "bsp")})
        if (
            all(isinstance(h["pos"], int) and h["pos"] > 0 for h in r["rows"])
            and len(r["rows"]) >= 4
            and sum(h["pos"] == 1 for h in r["rows"]) == 1
        ):
            accepted.append(r)
    for r in accepted:
        if any(stamp >= clock(r["score_at"]) for day, stamp in released.items() if day < r["date"]):
            raise ValueError("prior label unavailable at prediction")
    return judge.ruler.eligible(accepted)


@threadpool_limits.wrap(limits=1)
def confirm(root, plan, dev, marker):
    if (plan["start"], plan["end"]) != (START, END):
        raise ValueError("confirmation dates differ from registration")
    winners = [a for a in s.ARMS if dev["screens"][a] == "worth_confirmation"]
    if not winners or plan["arm"] != min(winners, key=lambda a: (dev["holm"][a]["p_holm"], a)):
        raise ValueError("no eligible frozen dev winner")
    if dev.get("program_sha256") != judge.program_hashes():
        raise ValueError("registered implementation differs from dev")
    arm = plan["arm"]
    roster = json.loads(read_blob(root, plan["roster_sha256"]))
    pages = json.loads(read_blob(root, plan["page_ledger_sha256"]))
    fields = before_labels(root, roster, pages)
    if not fields:
        raise ValueError("empty confirmation inventory")
    labels = open_labels_once(marker, lambda: json.loads(read_blob(root, plan["labels_sha256"])))
    accepted = labeled(fields, labels)
    report = dict(arm=arm, registered_fields=len(fields), eligible_fields=len(accepted), comparisons={}, coverage={})
    for base in ("engine", "d11"):
        races = judge.dump([r for r in accepted if all(h[base] is not None for h in r["rows"])], base)
        report["coverage"][base] = judge.coverage(races, arm)
        if judge.ruler.scored_days(races):
            report["comparisons"][base] = judge.compare(races, arm)
    primary = report["comparisons"].get("engine")
    report["supported"] = bool(primary and judge.primary_supported(primary))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sealed-directory", type=Path, required=True)
    p.add_argument("--approved-plan-sha256", required=True)
    args = p.parse_args()
    plan = json.loads(read_blob(args.sealed_directory, args.approved_plan_sha256))
    dev = json.loads(read_blob(args.sealed_directory, plan["dev_result_sha256"]))
    result = confirm(args.sealed_directory, plan, dev, pack.OUT / "confirmation-opened.txt")
    judge.atomic_json(pack.OUT / "confirmation-result.json", result)
    print("判決：" + ("值得交總指揮覆核" if result["supported"] else "確認窗未支持升級"))


if __name__ == "__main__":
    main()
