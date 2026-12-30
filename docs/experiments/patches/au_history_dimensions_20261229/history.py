"""Local-only AU horse/start census. Materialise observations separately from predictors."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta
import gzip
import hashlib
import itertools
import json
from pathlib import Path
import re
import sys
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
SCRIPTS = ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
sys.path[:0] = list(
    map(
        str,
        (
            ROOT,
            SCRIPTS,
            ROOT / ".agents/skills/shared_racing/scripts",
            ROOT / ".agents/skills/shared_wong_choi",
            HERE.parent / "au_runner_splits_retest",
            HERE.parent / "au_mobile_sectionals",
        ),
    )
)
from corpus_paths import corpus_roots, MEETING_NAME
from dev_inventory import AU_REPLAY_END
from au_logloss_ruler import CLEAN_SINCE
from au_result_identity import normalize_venue_name
from au_result_times import derive_time
from au_racing_engine.full_time_speed import condition_key
from au_racing_engine.source_alignment import RACECARD_HORSE_RE, RACECARD_META_RE, normalize_horse_name, normalize_going
from au_racing_engine.data_prep import _formguide_run_context, _parse_running_position
from au_sectional_split_quality import segments
from au_sectional_sentinel import TAIL, tail_placeholder
from coverage_precheck import SYDNEY, classify, mobile
from ft_rerun_b2 import PRIOR

END = AU_REPLAY_END.isoformat()
AFTER = (AU_REPLAY_END + timedelta(days=1)).isoformat()
BASE_SHA = {
    "features": "ba51b267d9a91d609ac60da70ba114ed771c8873e1ebdae87b2a8b2d728663a9",
    "labels": "823bace86b4e52bcd9983d8a46c05bd4749b9841dc3af9788bd9b15042507bc6",
    "tabicl": "0a75992c3a1ab8880f5987a6a8f0fec2e8929366d5776dec076a7d73d1261b80",
}
EXTRA_LABELS = {("2026-10-24|2026-10-24 Gold Coast Race 1-8|1", n) for n in range(1, 8)}


def require_frozen(path, name):
    if not path or hashlib.sha256(Path(path).read_bytes()).hexdigest() != BASE_SHA[name]:
        raise ValueError("wrong frozen development " + name)


FIELDS = (
    "distance",
    "going",
    "grade",
    "barrier",
    "weight",
    "jockey",
    "trainer",
    "sp",
    "last_fluc",
    "pos_1200",
    "pos_800",
    "pos_400",
    "pos_settled",
    "margin",
    "finish",
    "starters",
    "race_class",
    "prize",
    "hc",
    "race_l600",
    "runner_l600",
    *(f"split_{cell}" for cell in TAIL),
    "winning_time",
    "raw_time",
    "raw_time_source",
)
RACE_FIELDS = ("distance", "going", "grade", "starters", "prize", "race_class", "race_l600", "winning_time")
HEADER = re.compile(r"^\[(\d+)\]\s+(.+?)(?:\s+\((\d+|None|-)\))?\s*$")
RESULT = re.compile(r"(?:^|,\s*)(\d+)-(.+?)\s+\((?:[\d.]+|None)kg\)(?:\s+([\d.]+)L)?")
RIDER = re.compile(r"\$[\d,]+\s+(.*?)\s*\(([^()]*)\)\s+(\S+?)kg\b")
CASH = re.compile(r"\$([\d,]+)")
MARKET = re.compile(r"Flucs:(\$[-\w.]+(?:\s+\$[-\w.]+)*)")
CLASS = re.compile(r"RaceClass:\[([^\]]+)\]")
MARGIN = re.compile(r"\bmargin:([\d.]+)L?(?:[. ]|$)")
STARTERS = re.compile(r"\bstarters:(\d+)\b")
HC = re.compile(r"\bHC:(\d+)\b")
MISSING = ("", "none", "nan", "-", "?", "unknown", "n/a", "—")


def number(raw, integer=False):
    s = str(raw or "").strip().removeprefix("$").removesuffix("kg").removesuffix("L").strip()
    if not re.fullmatch(r"\d+" if integer else r"\d+(?:\.\d+)?", s):
        return None
    return int(s) if integer else float(s)


def token(pattern, text):
    m = pattern.search(text)
    return m[1] if m else ""


def surface(raw):
    raw = str(raw or "").strip()
    families = re.findall(r"Firm|Good|Soft|Heavy|Synthetic|Slow", raw, re.I)
    if len({f.lower() for f in families}) > 1:
        return {"going": " ".join(raw.casefold().split()), "grade": None}
    short = re.fullmatch(r"([FGSH])(\d{1,2})", raw, re.I)
    if raw.isdigit() or short:
        digits = short[2] if short else raw
        family = condition_key(digits).title()
        if family == digits or short and short[1].upper() != family[0]:
            return {"going": raw.upper(), "grade": None} if short else {}
        raw = family + digits
    parts = normalize_going(raw).split()
    if not parts or parts[0].casefold() in MISSING:
        return {}
    return {"going": parts[0].lower().title(), "grade": number(parts[1], True) if len(parts) > 1 else None}


class Key(NamedTuple):
    day: str
    venue: str
    race: int
    trial: bool
    horse: str


def form_rows(text, card_day, counts):
    """Never use a current owner/trainer, career summary or approximate name to fill an old start."""
    blocks = re.split(r"(?m)(?=^\[\d+\])", text)[1:]
    headers = [HEADER.fullmatch(b.partition("\n")[0]) for b in blocks]
    names = Counter(normalize_horse_name(h[2]) for h in headers if h)
    numbers = Counter(h[1] for h in headers if h)
    for header, body in zip(headers, blocks):
        if not header or names[normalize_horse_name(header[2])] != 1 or numbers[header[1]] != 1:
            counts["ambiguous_card_header"] += 1
            continue
        horse = normalize_horse_name(header[2])
        lines = body.splitlines()
        for i, line in enumerate(lines):
            m = PRIOR.match(line)
            if not m:
                counts["unparsed_run"] += " cond:" in line and " R" in line
                continue
            venue, race, day, distance, going = m.groups()
            # The shared header matcher ends at the first space in old "Good (4)" forms.
            condition, separator, _ = line[m.start(5) :].partition(" $")
            if separator:
                going = condition.strip()
            try:
                date.fromisoformat(day)
            except ValueError:
                counts["bad_history_date"] += 1
                continue
            if day >= card_day:
                counts["nonprior_on_card"] += 1
                continue
            cls = token(CLASS, line)
            trial = "(TRIAL)" in venue or bool(re.search(r"trial|jump out|-bt\b", cls, re.I))
            venue = normalize_venue_name(venue.replace("**(TRIAL)**", ""))
            key = Key(day, venue, int(race), trial, horse)
            ctx = _formguide_run_context(line)
            pos, n = ctx.get("finish"), ctx.get("starters")
            stated = number(token(STARTERS, line), True)
            invalid = "ResultStatus:" in line or ("finish:" in line and pos is None)
            invalid |= bool(n and stated and n != stated)
            result = lines[i + 1] if i + 1 < len(lines) and lines[i + 1].startswith("1-") else ""
            exact = [x for x in RESULT.finditer(result) if normalize_horse_name(x[2]) == horse]
            margin = number(token(MARGIN, line))
            header_margin = margin is not None
            if exact:
                rank = int(exact[0][1])
                invalid |= len(exact) != 1 or pos is not None and pos != rank
                pos = rank
                if margin is None:
                    margin = number(exact[0][3])
            n = n or stated
            invalid |= bool(pos is not None and (pos < 1 or n is not None and pos > n))
            rider = RIDER.search(line)
            prices = token(MARKET, line).split()
            purse = number(token(CASH, line).replace(",", ""), True)
            # $0 alone can mean an unreported purse. Do not classify it as a trial.
            row = dict(
                distance=int(distance),
                **surface(going),
                finish=pos,
                starters=n,
                margin=0.0 if pos == 1 else margin,
                race_class=cls.upper() or None,
                prize=purse or None,
                hc=number(token(HC, line), True),
                race_l600=ctx.get("race_l600"),
                winning_time=derive_time(ctx.get("winning_time"), 0, distance, "1"),
                pos_1200=_parse_running_position(line, "1200m"),
                sp=number(prices[-1]) if prices and prices[0] == "$-" else None,
                last_fluc=number(prices[-1]) if prices and prices[0] != "$-" else None,
            )
            for k in ("pos_400", "pos_800", "pos_settled"):
                row[k] = ctx.get(k)
            if rider:
                row.update(
                    jockey=rider[1].strip().casefold(),
                    barrier=number(rider[2], True),
                    weight=number(rider[3]),
                )
            if header_margin:
                row["header_margin"] = True
            if invalid:
                row["invalid"] = True
            yield key, row


def card_runners(lines):
    """An unambiguous numbered roster. Skip only entries explicitly marked scratched."""
    runners = []
    nums, names = set(), set()
    for block in re.split(r"(?m)(?=^\d+\.)", "\n".join(lines))[1:]:
        head, *body = block.splitlines()
        active = RACECARD_HORSE_RE.fullmatch(head)
        scratched = re.fullmatch(r"\d+\. (.+?) - status:Scratched", head)
        if not active and not scratched:
            return []
        n = int(head.partition(".")[0])
        name = normalize_horse_name((active or scratched)[1])
        if not n or not name or n in nums or name in names:
            return []
        nums.add(n)
        names.add(name)
        if active:
            b = int(active[2])
            if not b:
                return []
            runners.append((n, name, b, body))
    return runners if len({r[2] for r in runners}) == len(runners) else []


def card_claims(root):
    """An attested base/net pair, attached to one race, horse, barrier and named rider."""
    cards = defaultdict(list)
    for parent in corpus_roots(root):
        for folder in parent.iterdir():
            day = folder.name[:10]
            if not MEETING_NAME.match(folder.name) or day > END or not folder.is_dir():
                continue
            for path in folder.glob("*Racecard.md"):
                m = re.fullmatch(r"(\d{2}-\d{2}) Race (\d+) Racecard\.md", path.name)
                if m and m[1] == day[5:]:
                    cards[day, normalize_venue_name(folder.name), int(m[2])].append(path)
    proofs = {}
    for (day, venue, race), paths in cards.items():
        if len(paths) != 1 or datetime.fromtimestamp(paths[0].stat().st_mtime, SYDNEY).date().isoformat() > day:
            continue
        lines = paths[0].read_text(encoding="utf-8-sig").splitlines()
        if not lines or not re.match(rf"^RACE {race} [—-]", lines[0], re.I):
            continue
        for _, name, barrier, body in card_runners(lines):
            metas = [line for line in body if line.startswith("Trainer:")]
            if len(metas) != 1:
                continue
            meta = RACECARD_META_RE.match(metas[0])
            if not meta or meta["jockey"].strip().casefold() in MISSING:
                continue
            weight = metas[0].partition("Weight:")[2].partition("|")[0].strip()
            old = re.fullmatch(r"([0-9.]+)kg \(Base ([0-9.]+)kg, Claim -([0-9.]+)kg\)", weight)
            modern = re.fullmatch(r"([0-9.]+)(?:kg)? \(Claim ([0-9.]+)kg, Carried ([0-9.]+)kg\)", weight)
            if old:
                net, base, claim = map(number, old.groups())
            elif modern:
                base, claim, net = map(number, modern.groups())
            else:
                continue
            if not all((base, net, claim)) or round(base - net, 2) != claim:
                continue
            key = Key(day, venue, race, False, name)
            proofs[key] = (meta["jockey"].strip().casefold(), barrier, base, net)
    return proofs


class Facts:
    """First evidence per value and earliest date a contradiction was knowable."""

    __slots__ = ("fields", "bad", "disputed", "multiple_sources")

    def __init__(self):
        self.fields = {}
        self.bad = AFTER
        self.disputed = {}
        self.multiple_sources = set()

    def add(self, day, row, counts, origin):
        for k, v in row.items():
            if v is None or v == "" or isinstance(v, str) and v in MISSING:
                continue
            if k == "invalid":
                self.bad = min(self.bad, day)
                counts["invalid_observations"] += 1
                continue
            prev = self.fields.get(k)
            if prev and origin != prev[2]:
                self.multiple_sources.add(k)
            if prev and v != prev[1]:
                self.disputed.setdefault(k, {prev[1]: prev[0]})
                counts["conflicting_observations_" + k] += 1
            if k in self.disputed:
                dates = self.disputed[k]
                dates[v] = min(day, dates.get(v, day))
                # The second distinct value can become known earlier when an older file arrives.
                self.bad = min(self.bad, sorted(dates.values())[1])
            if prev is None or day < prev[0]:
                self.fields[k] = day, v, origin


class Census:
    def __init__(self):
        self.rows = defaultdict(Facts)
        self.races = defaultdict(Facts)
        self.identities = defaultdict(Facts)
        self.sources = defaultdict(set)
        self.counts = Counter()
        self.mobile_months = defaultdict(Counter)
        self.claims = {}
        self.weight_proofs_used = set()

    def add(self, key, seen, values, source="form", origin=None):
        if not key.horse or not key.venue or key.race <= 0 or not key.day <= seen <= END:
            self.counts["outside_identity_or_window"] += 1
            return
        origin = origin or source
        claim = self.claims.get(key)
        if claim and (values.get("jockey"), values.get("barrier"), values.get("weight")) == (
            claim[0],
            claim[1],
            claim[3],
        ):
            values = dict(values, weight=claim[2])
            self.weight_proofs_used.add(key)
            self.counts["corroborated_net_weight_observations"] += 1
        self.rows[key].add(seen, values, self.counts, origin)
        self.races[key[:4]].add(seen, {k: values.get(k) for k in RACE_FIELDS}, self.counts, origin)
        self.identities[key.day, key.horse].add(seen, {"event": key[1:4]}, self.counts, origin)
        self.sources[key].add(source)
        self.check_rank(key)

    def check_rank(self, key):
        row = self.rows[key]
        finish = row.fields.get("finish")
        size = self.races[key[:4]].fields.get("starters")
        if finish and size and finish[1] > size[1]:
            row.bad = min(row.bad, max(finish[0], size[0]))
            self.counts["finish_outside_field_observations"] += 1

    def check_fields(self):
        finish_dates = defaultdict(list)
        for k, row in self.rows.items():
            self.check_rank(k)
            if "finish" in row.fields and row.fields["finish"][0] < row.bad:
                finish_dates[k[:4]].append(row.fields["finish"][0])
        for race, dates in finish_dates.items():
            facts = self.races[race]
            size = facts.fields.get("starters")
            if size and len(dates) > size[1]:
                facts.bad = min(facts.bad, max(size[0], sorted(dates)[size[1]]))
                self.counts["overfull_races"] += 1

    def bad_day(self, k):
        return min(self.rows[k].bad, self.races[k[:4]].bad, self.identities[k.day, k.horse].bad)

    def prior(self, k, day):
        if k.day >= day or self.bad_day(k) < day:
            return {}
        return {f: val for f, (seen, val, _) in self.rows[k].fields.items() if seen < day}


def mobile_runs(root, through, counts, *, retrospective=False):
    """Filter on historical event date before accessing runner identity or any run contents."""
    until = date.fromisoformat(through) + timedelta(days=1)
    for folder in sorted(mobile.store_dir(root).glob("????-??-??")):
        if folder.name > through:
            continue
        for page in mobile.load_day(folder.name, root):
            counts["mobile_pages"] += 1
            if page.get("day") != folder.name:
                counts["mobile_bad_page"] += 1
                continue
            for runner in page.get("runners", []):
                for run in runner.get("runs", []):
                    day = run.get("date")
                    if not isinstance(day, str) or not day or day > END or day >= folder.name:
                        counts["mobile_unavailable"] += 1
                        continue
                    status = classify(run, page, until)
                    if status != "eligible_run_upper_bound":
                        counts["mobile_" + status] += 1
                        if not retrospective or status == "invalid_source_day":
                            counts["mobile_unavailable"] += 1
                            continue
                    venue = normalize_venue_name(run.get("track"))
                    name = normalize_horse_name(runner.get("name"))
                    if not venue or not name:
                        counts["mobile_unknown_identity"] += 1
                        continue
                    yield (day, venue, name), run, folder.name, page


def mobile_census(root, through, counts, months, attach=None):
    versions = defaultdict(set)
    for key_id, run, card, page in mobile_runs(root, through, counts, retrospective=through > END):
        cells = segments(run)
        tail = tuple(run["split"][c] for c in TAIL) if set(TAIL) <= cells.keys() and not tail_placeholder(run) else None
        observed = tuple(run["split"][c] if c in cells else None for c in TAIL)
        signature = tuple(number(str(run.get(k)), True) for k in ("distance", "starters", "pos"))
        versions[key_id].add((*signature, *observed, tail is not None))
        months[key_id[0][:7]]["observations"] += 1
        if tail is None:
            counts["mobile_missing_tail"] += 1
        if attach is not None and any(value is not None for value in observed):
            values = {f"split_{c}": v for c, v in zip(TAIL, observed) if v is not None}
            if tail is not None:
                values["runner_l600"] = round(sum(tail), 4)
            attach(key_id, run, card, page, values)

    for (day, _, _), observations in versions.items():
        month = months[day[:7]]
        month["starts"] += 1
        columns = list(zip(*observations))
        if any(len(set(col) - {None}) > 1 for col in columns[:-1]):
            month["conflicting"] += 1
        elif any(columns[-1]):
            month["three_cells"] += 1


def add_mobile(census, root):
    index = defaultdict(list)
    for k in census.rows:
        if not k.trial:
            index[k.day, k.venue, k.horse].append(k)

    def attach(key_id, run, card, page, values):
        fetched = datetime.fromisoformat(page["fetched_at"])
        observed = (
            (fetched + timedelta(hours=14) if fetched.utcoffset() is None else fetched.astimezone(SYDNEY))
            .date()
            .isoformat()
        )
        seen = max(card, observed)
        keys = index.get(key_id, ())
        if len(keys) != 1:
            census.counts["mobile_unmatched"] += 1
            return
        key = keys[0]
        # Identity evidence must already exist when the feature becomes available.
        row = census.rows[key].fields
        signature = dict(
            distance=run.get("distance"),
            starters=run.get("starters"),
            finish=number(str(run.get("pos")), True),
        )
        if any(k not in row or row[k][1] != value for k, value in signature.items()):
            census.counts["mobile_unmatched"] += 1
            return
        seen = max(seen, *(row[k][0] for k in signature))
        census.add(
            key,
            seen,
            values,
            "mobile",
            origin=(card, page.get("event_id")),
        )
        census.counts["mobile_matched_observations" if "runner_l600" in values else "mobile_matched_partial"] += 1

    mobile_census(root, END, census.counts, census.mobile_months, attach)


def write_mobile_months(path, months):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        columns = ("starts", "three_cells", "conflicting", "observations")
        w.writerow(["old_race_month", *columns, "three_cell_rate"])
        for month, cnt in sorted(months.items()):
            w.writerow([month, *(cnt[col] for col in columns), cnt["three_cells"] / cnt["starts"]])


def later_inventory(root, out):
    # Coverage census only. This function has no training panel or attachment callback.
    counts, months = Counter(), defaultdict(Counter)
    mobile_census(root, "2026-12-29", counts, months)
    write_mobile_months(out / "mobile_monthly_retrospective.csv", months)
    (out / "mobile_retrospective.json").write_text(json.dumps(counts, indent=2) + "\n")


def direct_results(raw):
    result = {}
    for end in ("2026-08-01", CLEAN_SINCE):
        fields = defaultdict(list)
        for key, facts in raw.rows.items():
            if key.day < end:
                pos = facts.fields.get("finish")
                fields[key[:4]].append(pos[1] if pos else 0)
        days = [k[0] for k in fields]
        result[end] = dict(
            raw_races=len(fields),
            unique_horse_starts=sum(map(len, fields.values())),
            contiguous_ranks=sum(sorted(v) == list(range(1, len(v) + 1)) for v in fields.values()),
            earliest=min(days, default=None),
            latest=max(days, default=None),
        )
    return result


def load_raw(root):
    c = Census()
    c.claims = card_claims(root)
    raw = root / "AU_Historical_Raw_Race_Results.csv"
    with raw.open(encoding="utf-8-sig", newline="") as f:
        # Date is the first schema column. Discard non-dev lines before decoding results.
        head = next(f)
        if not head.startswith("Date,"):
            raise ValueError("unexpected result schema")
        lines = (line for line in f if re.match(r"^\d{4}-\d\d-\d\d,", line) and line[:10] <= END)
        for r in csv.DictReader(itertools.chain([head], lines)):
            day = date.fromisoformat(r["Date"]).isoformat()
            k = Key(
                day,
                normalize_venue_name(r["Track"]),
                number(r["Race"], True) or 0,
                False,
                normalize_horse_name(r["Horse"]),
            )
            pos = number(r["Pos"], True)
            row = dict(
                distance=number(r["Distance"], True),
                **surface(r["Condition"]),
                finish=pos,
                barrier=number(r["Barrier"], True),
                weight=number(r["Weight"]),
                margin=0.0 if pos == 1 else number(r["Margin"]),
                sp=number(r["SP"]),
                raw_time=r.get("Time"),
                raw_time_source=r.get("Time_Source"),
                jockey=r["Jockey"].strip().casefold(),
                trainer=r["Trainer"].strip().casefold(),
            )
            if not pos:
                row["invalid"] = True
            c.add(k, day, row, "raw")
            c.counts["raw_rows"] += 1
    return c


def load_sources(root):
    c = load_raw(root)
    c.direct = direct_results(c)
    for base in corpus_roots(root):
        for folder in sorted(base.iterdir()):
            day = folder.name[:10]
            if not MEETING_NAME.match(folder.name) or day > END or not folder.is_dir():
                continue
            for file in sorted(folder.glob("*Formguide.md")):
                seen = max(day, datetime.fromtimestamp(file.stat().st_mtime, SYDNEY).date().isoformat())
                if seen > END:
                    c.counts["file_version_after_dev"] += 1
                    continue
                c.counts["archive_files" if base != root else "top_level_files"] += 1
                for k, row in form_rows(file.read_text(encoding="utf-8-sig"), day, c.counts):
                    c.add(k, seen, row, origin=file)
                    c.counts["form_observations"] += 1
                if (c.counts["archive_files"] + c.counts["top_level_files"]) % 1000 == 0:
                    print(f"{folder.name}: {len(c.rows):,} distinct horse/starts", flush=True)
    c.check_fields()
    add_mobile(c, root)
    return c


def report(census, out):
    out.mkdir(parents=True, exist_ok=True)
    months = defaultdict(Counter)
    totals = Counter()
    field_sizes = defaultdict(list)
    survival = defaultdict(Counter)
    disputed_events = set()
    reasons = Counter()
    differences = Counter()
    with gzip.open(out / "history.csv.gz", "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow([*Key._fields, "sources", "first_seen_by_field", *FIELDS])
        for key in sorted(census.rows):
            row = census.prior(key, AFTER)
            if "raw" in census.sources[key] and not key.trial and key.day < CLEAN_SINCE:
                rank = census.rows[key].fields.get("finish")
                if rank:
                    b = survival["placed" if rank[1] <= 3 else "unplaced"]
                    b["raw_runners"] += 1
                    b["also_in_formguide"] += "form" in census.sources[key]
                    b["accepted"] += bool(row)
            if not row:
                totals["rejected_keys"] += 1
                entries = (census.rows[key], census.races[key[:4]], census.identities[key.day, key.horse])
                fields = set().union(*(e.disputed.keys() & e.multiple_sources for e in entries))
                if fields:
                    differences.update(fields)
                    if fields == {"weight"}:
                        reason = "weight_basis_unverified_only"
                    elif fields <= {"going", "grade"}:
                        reason = "different_normalized_going_only"
                    elif len(fields) > 1:
                        reason = "multiple_disputed_fields"
                    else:
                        reason = "different_recorded_" + next(iter(fields))
                    reasons[reason] += 1
                    totals["cross_file_rejected_keys"] += 1
                    disputed_events.add(key[:4])
                else:
                    reasons["invalid_or_single_source"] += 1
                continue
            known = {k: v[0] for k, v in census.rows[key].fields.items() if k in FIELDS}
            w.writerow(
                [
                    *key,
                    "+".join(sorted(census.sources[key])),
                    json.dumps(known, separators=(",", ":")),
                    *(row.get(s) for s in FIELDS),
                ]
            )
            m = months[key.day[:7], key.trial]
            m["rows"] += 1
            m.update(k for k in FIELDS if row.get(k) is not None)
            field_sizes[key[:4]].append((key, row))
    coverage = Counter()
    pre_dev = Counter()
    for (day, venue, race, trial), rows in field_sizes.items():
        if trial:
            totals["trial_events"] += 1
            continue
        sizes = {r["starters"] for _, r in rows if r.get("starters")}
        n = next(iter(sizes)) if len(sizes) == 1 else None
        placed = [r["finish"] for _, r in rows if r.get("finish")]
        complete = bool(n and sorted(placed) == list(range(1, n + 1)) and len(rows) == n)
        for cnt in [coverage, pre_dev] if day < CLEAN_SINCE else [coverage]:
            cnt["races"] += 1
            cnt["runners"] += len(rows)
            cnt["at_least_two_known_finishes"] += len(set(placed)) >= 2
            cnt["explicit_complete"] += complete
            cnt["unknown_field_size"] += n is None
            cnt["form_only_races"] += all("raw" not in census.sources[k] for k, _ in rows)
            cnt["raw_races"] += any("raw" in census.sources[k] for k, _ in rows)
            cnt["single_seen_runner"] += len(rows) == 1
    with (out / "monthly.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["month", "trial", "rows", *FIELDS])
        for (month, trial), counts in sorted(months.items()):
            w.writerow([month, int(trial), counts["rows"], *(round(counts[k] / counts["rows"], 6) for k in FIELDS)])
    write_mobile_months(out / "mobile_monthly.csv", census.mobile_months)
    if hasattr(census, "direct"):
        (out / "direct-results.json").write_text(json.dumps(census.direct, indent=2) + "\n")
    audit = dict(
        racecard_claims=dict(eligible_proofs=len(census.claims), used_keys=len(census.weight_proofs_used)),
        rejection_classes=reasons,
        affected_keys_by_disputed_field=differences,
        cross_file_affected_events=len(disputed_events),
        sources=dict(census.counts),
        keys=len(census.rows),
        **totals,
        all_formal=dict(coverage),
        before_dev=dict(pre_dev),
        raw_form_survival=survival,
    )
    (out / "audit.json").write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n")
    return audit


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    census = load_sources(args.root)
    print(json.dumps(report(census, args.out), indent=2))
