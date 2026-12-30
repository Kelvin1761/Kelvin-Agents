"""Rebuild F2 on the original dev race universe. All paths under OUT are local research artifacts."""

import argparse
import csv
import datetime as dt
import gzip
import io
import itertools
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
HK = REPO / ".agents/skills/hkjc_racing"
sys.path[:0] = [
    str(HK / "hkjc_daily_auto"),
    str(HK / "hkjc_reflector/scripts"),
    str(HK / "hkjc_race_extractor/scripts"),
    str(REPO / ".agents/scripts"),
]
from hkjc_result_position import result_position
from hkjc_tabicl_features import CLEAN_VERSION, card_current, feature_values, load_runs
from hkjc_tabicl_paper import (
    FROZEN,
    card_class,
    card_conditions,
    digest,
    no_duplicates,
    _parse_racecard_meta,
)
from hkjc_history_replay_build import _code
from hkjc_racing_engine import market_history
from shared_wong_choi.learning_racing_time import hkjc_card_identity

ARCHIVE = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive")
SCRATCH = ARCHIVE / "scratch"
ROOT = SCRATCH / "hkjc-tabicl-20261222/v2/root"
DATA = ROOT / "work/data"
PACK = SCRATCH / "hkjc-surface-credit-20261222/pack2/corpus/hk_dev_racing"
OUT = SCRATCH / "hkjc-clean-20261229"
TRAIN = ARCHIVE / "hkjc-tabicl-paper"
START, END = "2020-09-01", "2024-07-31"
# No evidence of withdrawal timing at the prediction cutoff.
WXNR_EXCLUDED = frozenset({("2021-10-20", 3), ("2022-02-12", 5)})


def dev(day):
    if dt.date.fromisoformat(day).isoformat() != day or not START <= day <= END:
        raise ValueError(f"outside HK dev: {day}")
    return day


def cache_cards():
    """Sequentially cache just the approved dev cards locally, checking identity before use."""
    dest = OUT / "dev-cards.jsonl.gz"
    with tempfile.NamedTemporaryFile(dir=OUT) as temp:
        with (
            (ROOT / "results/base.jsonl").open() as base,
            gzip.GzipFile(fileobj=temp, filename="", mode="wb", mtime=0, compresslevel=3) as gz,
            io.TextIOWrapper(gz) as out,
        ):
            count = 0
            for race in map(json.loads, base):
                day = dev(race["date"])
                meeting, number = race["meeting"], race["race"]
                if not re.fullmatch(re.escape(day) + r"_(ShaTin|HappyValley)", meeting):
                    raise ValueError(f"invalid meeting {meeting}")
                path = DATA / "replay_dev" / meeting / f"{day[5:]} Race {number} 排位表.md"
                raw = path.read_bytes()
                hkjc_card_identity(raw, meeting, number)
                out.write(json.dumps([meeting, number, raw.decode()], ensure_ascii=False) + "\n")
                count += 1
                if count % 200 == 0:
                    print("cards", count, flush=True)
        temp.flush()
        if dest.exists():
            if digest(dest) != digest(Path(temp.name)):
                raise ValueError("existing dev card cache differs")
        else:
            os.link(temp.name, dest)
    return dest


def official_days(folder, start, end):
    """Bound filenames before opening any result. Fail on malformed contents."""
    for p in sorted(folder.glob("????-??-??.json")):
        if start <= p.stem <= end:
            yield p.stem, json.loads(p.read_text(), object_pairs_hook=no_duplicates)


def histories():
    import pandas as pd
    from hkjc_history_replay_pit import GAP_DAYS, recover_profile_rows
    from hkjc_pit_sections_build import clean_market_history, require_gap_coverage

    source = DATA / "pit_rows_dev.csv.gz"
    pit = pd.read_csv(source)
    if pit.Date.max() > END:
        raise ValueError("non-dev PIT source")
    recovered = recover_profile_rows(pit, DATA / "horses_dev.jsonl.gz")
    require_gap_coverage(pit, recovered)
    old = json.loads((PACK / "HKJC_Sections/market_history.json").read_text())
    if max(d for rows in old["horses"].values() for d, _ in rows) > END:
        raise ValueError("non-dev market history")
    # Confirm every old tabular overlap against the local raw official results.
    folder = Path((REPO / ".wongchoi_hk_data_root").read_text().strip()) / "_research_old_season_results"

    def days():
        for day, race in official_days(folder, str(pit.Date.min()), END):
            yield day, race

    fixed = clean_market_history(old, days())
    filled = clean_market_history(fixed, (), recovered.itertuples())
    filled["recovered_days"] = sorted(GAP_DAYS)
    print("recovered", recovered.groupby("Date").size().to_dict(), flush=True)
    return pit, recovered, old, fixed, filled


def write_histories():
    pit, extra, _, fixed, filled = histories()
    import pandas as pd

    dest = OUT / "history"
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        p = Path(tmp) / "history"
        p.mkdir()
        extra.to_csv(p / "recovered.csv", index=False)
        pd.concat([pit, extra]).sort_values(["Date", "RaceNo", "HorseID"]).to_csv(
            p / "pit_rows_dev.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
        )
        for name, table in [("starts", fixed), ("complete", filled)]:
            (p / f"market_{name}.json").write_text(json.dumps(table, sort_keys=True, ensure_ascii=False))
        publish_dir(p, dest)


def write_auxiliary():
    import pandas as pd
    from hkjc_pit_sections_build import supplement_run_style
    old = PACK / "HKJC_Sections/run_style.json"
    table = json.loads(old.read_text())
    if any(d > END for rows in table["horses"].values() for d, _ in rows):
        raise ValueError("non-dev run style history")
    extra = pd.read_csv(OUT / "history/recovered.csv")
    base = pd.read_csv(DATA / "pit_rows_dev.csv.gz")
    fixed = supplement_run_style(table, extra, base)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        dest = Path(tmp) / "auxiliary"
        dest.mkdir()
        (dest / "run_style_complete.json").write_text(json.dumps(fixed, sort_keys=True))
        publish_dir(dest, OUT / "auxiliary")
    print("run style additions", sum(map(len, fixed["horses"].values())) - sum(map(len, table["horses"].values())),
          "incomplete fields", fixed["incomplete_fields"])


def publish_dir(source, dest):
    try:
        source.rename(dest)
    except OSError:
        if not dest.is_dir():
            raise

        def files(folder):
            return {p.relative_to(folder): digest(p) for p in folder.rglob("*") if p.is_file()}

        if files(source) != files(dest):
            raise ValueError(f"existing output differs: {dest}")


def result_labels(race, card, archived):
    """Use official number + horse ID + meeting + race. Return starters and verified SP."""
    from pit_sources import strict_venue_key
    from hkjc_pit_sections_build import official_start_price

    if (
        race["racedate"] != archived["date"]
        or str(race["race_no"]) != str(archived["race"])
        or not strict_venue_key(race["venue"])
        or strict_venue_key(race["venue"]) != strict_venue_key(archived["meeting"][11:])
    ):
        raise ValueError("result identity mismatch")
    labels = {}
    for row in race["results"]:
        status, started, sp = official_start_price(row)
        text = str(row.get("horse_no") or "").strip()
        if not text.isdigit():
            if started:
                raise ValueError("started horse without number")
            continue
        n = int(text)
        # Official result pages can include withdrawals outside the replay field.
        if n not in card and not started:
            continue
        code = _code(row["horse_name"])
        if n not in card or n in labels or not code or card[n]["hkjc_horse_id"].rsplit("_", 1)[-1] != code:
            raise ValueError(f"conflicting result/horse identity #{n}")
        pos = result_position(status)
        if status.isdigit() and (pos is None or pos >= 99):
            raise ValueError(f"invalid official placing {status}")
        labels[n] = (pos or 99, started, status, sp)
    expected = {h["n"]: h["pos"] or 99 for h in archived["horses"]}
    if {n: v[0] for n, v in labels.items()} != expected:
        raise ValueError("official field or placing disagrees with archived race")
    return labels


def check_wxnr_card(day, number, card, labels):
    from hkjc_auto_orchestrator import _is_withdrawn_runner

    for n, (_, _, status, _) in labels.items():
        if status == "WXNR" and not _is_withdrawn_runner(card[n]):
            if (day, int(number)) not in WXNR_EXCLUDED:
                raise ValueError(f"unverified WXNR card withdrawal: {day} R{number} #{n}")


def frozen_rows():
    frozen = json.loads(FROZEN.read_text())
    for name, sha in sorted(frozen["training_sha256"].items()):
        path = TRAIN / name
        if digest(path) != sha:
            raise ValueError(f"changed frozen CSV {name}")
        with path.open() as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != frozen["training_columns"]:
                raise ValueError("schema mismatch")
            for row in reader:
                dev(row["date"])
                yield row


def value(x):
    if x is None or x == "" or isinstance(x, float) and math.isnan(x):
        return ""
    return float(x)


def changed(left, right):
    return [k for k in left if k != "date" and value(left[k]) != value(right[k])]


def csv_out(stack, path, columns):
    raw = stack.enter_context(path.open("xb"))
    gz = stack.enter_context(gzip.GzipFile(fileobj=raw, mode="w", mtime=0, compresslevel=3))
    stream = stack.enter_context(io.TextIOWrapper(gz, encoding="utf-8", newline=""))
    writer = csv.DictWriter(stream, columns)
    writer.writeheader()
    return writer


def table_rows(out):
    """Keep feature-only arms separate from the parts that require a full PIT replay."""
    columns = json.loads(FROZEN.read_text())["training_columns"]
    archive = load_runs(DATA / "horses_dev.jsonl.gz")
    old_price = json.loads((PACK / "HKJC_Sections/market_history.json").read_text())
    starts, complete = (
        json.loads((OUT / "history" / name).read_text())
        for name in ("market_starts.json", "market_complete.json")
    )
    base = frozen_rows()
    folder = Path((REPO / ".wongchoi_hk_data_root").read_text().strip()) / "_research_old_season_results"
    day_results, result_hashes = {}, {}
    count, hits, prior_odds = Counter(), Counter(), Counter()
    prev_day = None
    arms = ["history", "card", "labels", "market", "gap_market"]
    with ExitStack() as stack:
        writers = {a: csv_out(stack, out / (a + ".csv.gz"), columns) for a in arms}
        identity = csv_out(
            stack,
            out / "runner_keys.csv.gz",
            ["race", "date", "meeting", "number", "n", "id", "status", "sp"],
        )
        odds_diff = csv_out(
            stack,
            out / "prior_odds_diff.csv.gz",
            ["race", "n", "date", "id", "original", "valid_starts", "with_gaps"],
        )
        diff = csv_out(stack, out / "row_diff.csv.gz", ["race", "n", "arm", "field", "old", "new"])
        cards = map(json.loads, stack.enter_context(gzip.open(OUT / "dev-cards.jsonl.gz", "rt")))
        races = map(json.loads, stack.enter_context((ROOT / "results/base.jsonl").open()))
        rid = 0
        for race, cache in itertools.zip_longest(races, cards):
            if race is None or cache is None:
                raise ValueError("incomplete card or replay cohort")
            day = dev(race["date"])
            meeting, number, text = cache
            hkjc_card_identity(text.encode(), meeting, number)
            if (meeting, number) != (race["meeting"], race["race"]) or race.get("race_date_mismatch"):
                raise ValueError(f"card/base mismatch {meeting} R{number}")
            if sum(0 < (h["pos"] or 99) <= 3 for h in race["horses"]) < 3:
                continue
            rid += 1
            if day != prev_day:
                official_file = folder / (day + ".json")
                result_hashes[day] = digest(official_file)
                day_results = json.loads(official_file.read_text(), object_pairs_hook=no_duplicates)
                prev_day = day
            cls, meta = _parse_racecard_meta(text)
            card = {int(n): row for n, row in meta.items() if n.isdigit()}
            numbers = [int(n) for n in re.findall(r"^馬號: (\d+)[ \t]*$", text, re.M)]
            if (
                len(numbers) != len(set(numbers))
                or set(numbers) != set(card)
                or len({r["hkjc_horse_id"] for r in card.values()}) != len(card)
            ):
                raise ValueError(f"duplicate or missing card identities {meeting} R{number}")
            labels = result_labels(day_results[str(number)], card, race)
            check_wxnr_card(day, number, card, labels)
            surf = "awt" if race["awt"] else "turf"
            header = dict(re.findall(r"^(場地|路程|地點):[ \t]*(.*)$", text, re.M))
            card_surf, card_dist = card_conditions(header)
            if (
                card_surf != surf
                or card_dist != float(race["distance"])
                or ("跑馬地" in header["地點"]) != ("跑馬地" in race["venue"])
            ):
                raise ValueError(f"card and frozen race conditions differ {meeting} R{number}")
            size = len(labels)
            field = {n: card[n] for n in labels if labels[n][1]}
            # Reuse the engine's centred adjustment; only change the price table.
            previous = market_history.adjustments(field, day, old_price)
            prices = [market_history.adjustments(field, day, table) for table in (starts, complete)]
            opts = (day, surf, float(race["distance"]), race["venue"])
            for h in race["horses"]:
                n = h["n"]
                ident = card[n]["hkjc_horse_id"]
                pos, ran, status, sp = labels[n]
                detail = dict(
                    race=rid, n=n, date=day, meeting=meeting, number=number, id=ident, status=status, sp=sp
                )
                identity.writerow(detail)
                rr = archive[ident]
                today = next((q for q in rr if q["d"] == day), None)
                old = next(base)
                if (old["date"], int(old["race"]), int(old["n"]), int(old["pos"])) != (day, rid, n, pos):
                    raise ValueError(f"frozen row order mismatch {detail}")
                context = dict(race=rid, n=n, date=day, pos=pos)

                def make(current, field_size, clean):
                    features = feature_values(h, current, rr, *opts, field_size, clean=clean)
                    return {**dict.fromkeys(columns, ""), **context, **features}

                check = make(today, size, False)
                if changed(old, check):
                    raise ValueError(f"frozen baseline mismatch {detail}: {changed(old, check)}")
                hist = make(today, size, True)
                now = card_current(card[n], card_class(cls))
                by_card = dict(hist, **{"x_" + k: v for k, v in now.items()})
                by_label = dict(by_card, x_field=len(field)) if ran else None
                stages = [hist, by_card, by_label]
                if ran:
                    log_prices = [
                        market_history.prev_log_odds(ident.rsplit("_", 1)[-1], day, t)
                        for t in (old_price, starts, complete)
                    ]
                    if len(set(log_prices)) > 1:
                        values = [round(math.exp(x), 8) if x is not None else None for x in log_prices]
                        odds_diff.writerow(
                            dict(
                                race=rid,
                                n=n,
                                date=day,
                                id=ident,
                                original=values[0],
                                valid_starts=values[1],
                                with_gaps=values[2],
                            )
                        )
                    prior_odds["nonfinisher"] += log_prices[0] != log_prices[1]
                    prior_odds["gap"] += log_prices[1] != log_prices[2]
                    stages.extend(
                        dict(by_label, raw=round(h["raw"] + adj[n] - previous[n], 4)) for adj in prices
                    )
                else:
                    stages.extend([None, None])
                last = old
                for arm, row in zip(arms, stages):
                    if row is not None:
                        writers[arm].writerow(
                            {k: "" if value(v) == "" else v for k, v in row.items() if k != "date"}
                            | {"date": day}
                        )
                        count[arm] += 1
                    if last is not None:
                        delta = changed(last, row) if row else ["row"]
                        hits[arm] += bool(delta)
                        for k in delta:
                            diff.writerow(
                                dict(
                                    race=rid,
                                    n=n,
                                    arm=arm,
                                    field=k,
                                    old=value(last[k]) if row else status,
                                    new=value(row[k]) if row else "removed",
                                )
                            )
                    last = row
            if rid % 400 == 0:
                print("reconciled", rid, flush=True)
        if next(base, None) is not None:
            raise ValueError("unmatched frozen rows")
    return {
        "races": rid,
        "rows": count,
        "successive_rows_changed": hits,
        "direct_prior_odds_changed": prior_odds,
        "daily_official_sha256": result_hashes,
        "version": CLEAN_VERSION,
        "engine_input": "frozen 20261222; market and gap_market adjust market delta only",
        "source_sha256": {
            str(p): digest(p)
            for p in (
                ROOT / "results/base.jsonl",
                DATA / "horses_dev.jsonl.gz",
                OUT / "dev-cards.jsonl.gz",
                OUT / "history/market_complete.json",
                FROZEN,
            )
        },
    }


def tables():
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        p = Path(tmp) / "tables"
        p.mkdir()
        stats = table_rows(p)
        stats["sha256"] = {f.name: digest(f) for f in p.iterdir()}
        print(stats["successive_rows_changed"], flush=True)
        (p / "manifest.json").write_text(json.dumps(stats, indent=2, sort_keys=True))
        publish_dir(p, OUT / "tables")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("cards", "history", "auxiliary", "tables"))
    args = parser.parse_args()
    if not ARCHIVE.parent.is_mount():
        raise RuntimeError("external archive is offline")
    OUT.mkdir(exist_ok=True)
    {"cards": cache_cards, "history": write_histories, "auxiliary": write_auxiliary, "tables": tables}[args.step]()
