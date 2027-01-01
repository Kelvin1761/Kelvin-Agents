"""EXP-20270102-08 design sensitivity. Inputs are the date, field size and race identity only."""
import hashlib
import json
import math
from collections import Counter
from datetime import date
from pathlib import Path
from statistics import NormalDist

ARCHIVE = Path("/Volumes/Kelvin Hardisk 1")
REPLAY = ARCHIVE / "WongChoi-Archive/scratch/hkjc-surface-credit-20261222/trialprod/blend2/x_full.jsonl"
REPLAY_SHA = "6dcf5a6eb6f27bef20a284a08869c177fc0f107af92cefafdacde0d7675db1ef"


def design(records):
    ids = set()
    daily, seasons = Counter(), Counter()
    log_sizes = []
    for r in records:
        day = date.fromisoformat(r["date"])
        if not date(2020, 9, 1) <= day <= date(2024, 7, 31):
            raise ValueError("race outside development window")
        if not isinstance(r["meeting"], str) or not r["meeting"].startswith(day.isoformat() + "_"):
            raise ValueError("conflicting meeting date")
        identity = (r["meeting"], r["race"])
        if identity in ids or type(r["race"]) is not int or r["race"] < 1:
            raise ValueError("duplicate or invalid race")
        ids.add(identity)
        field = r.get("field")
        if type(field) is not int or field < 2:
            raise ValueError("invalid published field size")
        season = day.year - (day.month < 8)
        if season >= 2021:
            seasons[season] += 1
            daily[day] += 1
            log_sizes.append(math.log(field))
    if set(seasons) != {2021, 2022, 2023}:
        raise ValueError("need all three evaluation seasons")

    races = len(log_sizes)
    n = min(races, 2440)  # Actual final-price coverage in EXP-20270101-05.
    mean_log_field = math.fsum(log_sizes) / races
    sum_squared = sum(count**2 for count in daily.values())
    effective_days = races**2 / sum_squared
    # Scale historical CI to the actual day weights, keeping at least its reported SE.
    historical_se = (.00026 + .00067) / (2 * 1.96) * max(1, math.sqrt(264 / effective_days))
    weighted_size = n * sum_squared / races**2
    inflation = 1 + .10 * max(0, weighted_size - 1)
    normal = NormalDist()
    critical = normal.inv_cdf(1 - .05 / (2 * 4))
    power = {}
    for increment in (.0178, .001, .0002):
        gain = increment * mean_log_field
        se = historical_se + math.sqrt(2 * gain * inflation / n)
        power[str(increment)] = normal.cdf(gain / se - critical)
    return dict(races=races, days=len(daily), season_races=dict(sorted(seasons.items())),
                usable_races_assumed=n, effective_days=effective_days, mean_log_field=mean_log_field,
                historical_se=historical_se, design_effect=inflation, power=power)


def main():
    if not ARCHIVE.is_mount():
        raise SystemExit("archive offline")
    with REPLAY.open("rb") as source:
        digest = hashlib.sha256()
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != REPLAY_SHA:
            raise SystemExit("development replay fingerprint changed")
        source.seek(0)
        result = design(map(json.loads, source))
    print(json.dumps(dict(result, source=str(REPLAY), sha256=REPLAY_SHA), indent=2))


if __name__ == "__main__":
    main()
