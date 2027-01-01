"""I552. Build one completed dev season at a time, with no network or model fits."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from datetime import datetime, time, timedelta
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path[:0] = [str(HERE.parent), str(REPO / ".agents/skills/nba")]
from nba_absence_share_20261231 import build as absence
from nba_opp_adv_20261231 import build as opp
from nba_absence_share_20261231.judge_sealed_ref import season_of
from nba_tipoff_20270101.judge import AVAILABILITY_RULE
from nba_identity import availability_name_key
from nba_new_base_features import list_status
from nba_schedule import canonical_team_abbr

KEY = ["game_id", "date", "player_id", "team_id"]
BASE_HEADER = "2434fff3bed3981dba35140a2d7f0cb7aa9a31c14ca9f81a02cfa3f6f8142ba4"
L = absence.L_COLS
A = [c.replace("_l", "_inactive_", 1) for c in L]
S = [
    "z_minutes_sbknown",
    "z_minutes_start_delta5",
    "z_minutes_start_delta20",
    "z_minutes_start_usual_count",
    "z_minutes_start_pos_change",
]
REPORT = "z_minutes_early_report"  # coverage audit, never a predictor
NY = ZoneInfo("America/New_York")
SYD = ZoneInfo("Australia/Sydney")
MIN_ACTIVE = 9


def reason_kind(reason):
    if pd.isna(reason) or not str(reason).strip():
        return "unknown"
    text = re.sub(r"^DNP\s*[-:]?\s*", "", str(reason).strip().upper())
    if not text:
        return "unknown"
    if "COACH" in text or re.search(r"\bCD\b", text):
        return "coach"
    return "inactive"


def early_reports(path, days):
    """Only dated 05AM official reports. No row for a team does not prove a clean bill of health."""
    reports = {}
    for line in path.open(encoding="utf-8"):
        report = json.loads(line)
        day = report["date"]
        if day not in days or report["slot"] != "05AM":
            continue
        if day in reports:
            raise ValueError(f"duplicate 05AM report: {day}")
        teams = defaultdict(dict)
        reports[day] = teams
        if report["err"] or not report["n"] or report["noteam"]:
            continue
        us_date = datetime.fromisoformat(day).strftime("%m/%d/%Y")
        for row in report["rows"]:
            if row["game_date"] != us_date or not row["team"] or not row["key"]:
                raise ValueError(f"contradictory official report: {day}")
            team = teams[canonical_team_abbr(row["team"])]
            name, status = row["key"], row["status"]
            if status not in {"out", "doubtful", "questionable", "probable", "available"}:
                raise ValueError(f"unknown official status: {status}")
            if team.setdefault(name, list_status(status)) != list_status(status):
                raise ValueError(f"conflicting official statuses: {day} {name}")
    return reports


def early_enough(day, tip):
    published = datetime.combine(datetime.fromisoformat(day).date(), time(5), NY)
    if pd.isna(tip) or tip.tzinfo is None:
        return False
    return (
        published.astimezone(SYD).date().isoformat() == day
        and published.astimezone(SYD).time() <= time(21)
        and published <= tip - timedelta(minutes=30)
    )


def inactive_shares(hist, reg, tot, last, inactive, pos):
    """The same 25 quantities, with binary confirmed-out weights. Unobserved vacancies add no mass."""
    gone = {a: v for a, v in reg.items() if a in inactive}
    before = {a: v for a, v in gone.items() if a not in last}  # unknown today cannot certify a return
    group = absence.GROUP[pos]

    def subset(players, g):
        return {a: v for a, v in players.items() if absence.GROUP[hist.pos(a)] == g}

    def minutes(players):
        return sum(v["MIN"] for v in players.values())

    same = subset(gone, group)
    values = [len(gone), minutes(gone), minutes(subset(gone, "big")), minutes(subset(gone, "sml")), minutes(same)]
    for group_players in (gone, same):
        values.extend(hist.share(group_players, tot, s) for s in absence.SHARE)
    values.extend((minutes(gone) - minutes(before), minutes(same) - minutes(subset(before, group))))
    values.extend(hist.share(gone, tot, s) - hist.share(before, tot, s) for s in absence.DELTA_STATS)
    return dict(zip(A, values))


def lineup(group):
    """Only declarations. Bench presence/absence in the final box cannot change a complete five."""
    if (
        not group.starter.dropna().isin([True, False]).all()
        or not group.did_not_play.dropna().isin([True, False]).all()
    ):
        raise ValueError("invalid declaration flag")
    starters = group.loc[group.starter.eq(True), "athlete_id"]
    five = set(starters.dropna())
    out = set(group.loc[group.did_not_play.eq(True) & group.kind.eq("inactive"), "athlete_id"].dropna())
    if five & out:
        return None, None  # 聲明自相矛盾：整隊當未知
    return (five if len(five) == 5 and starters.notna().all() else None), out


def starter_features(pid, five, previous, roles, positions, start5):
    if five is None:
        return [-1, -2, -2, -1, -1]
    now = int(pid in five)

    def rate(a):
        history = roles.get(a, ())
        return sum(history) / len(history) if history and None not in history else None

    rate20 = rate(pid)
    starters = [rate(a) for a in five]
    usual = sum(x >= 0.5 for x in starters) if None not in starters else -1
    switch = -1
    if previous is not None and pid in positions and (previous | five) <= positions.keys():
        pos = positions[pid]
        switch = int({a for a in previous if positions[a] == pos} != {a for a in five if positions[a] == pos})
    return [now, now - start5, now - rate20 if rate20 is not None else -2, usual, switch]


def source_rows(raw, year):
    raw = raw[raw.season_type.isin([2, 3]) & raw.team_id.between(1, 30) & raw.opponent_team_id.between(1, 30)].copy()
    raw["date"] = raw.game_date.astype(str)
    if not all(opp.us_day_ok(d) and season_of(d) == year for d in raw.date.unique()):
        raise ValueError("non-dev date or wrong season")
    raw = raw.drop_duplicates()
    if (
        raw[raw.athlete_id.notna()].duplicated(["game_id", "athlete_id"]).any()
        or raw[["team_id", "game_id"]].isna().any().any()
    ):
        raise ValueError("duplicate/conflicting player or missing identity")
    raw["kind"] = raw.reason.map(reason_kind)
    return raw


def dnp_counts(raw):
    counts = Counter(
        (r.kind, "<blank>" if pd.isna(r.reason) or not r.reason.strip() else r.reason)
        for r in raw.loc[raw.did_not_play.eq(True), ["kind", "reason"]].itertuples()
    )
    return [dict(kind=k, reason=r, n=n) for (k, r), n in sorted(counts.items())]


def make_features(raw, base, reports, year):
    """Emit today's frozen keys first, then ingest all today's played rows for later days."""
    hist = absence.Builder()
    roles, previous, positions, names = defaultdict(lambda: deque(maxlen=20)), {}, {}, defaultdict(dict)
    result, count = [], Counter()
    low_active_games = set()
    prior_rosters = {}
    raw = source_rows(raw, year).rename(columns=absence.REN)
    if raw.groupby("game_id")[["date", "game_date_time"]].nunique(dropna=False).gt(1).any().any():
        raise ValueError("inconsistent game date or scheduled tip")
    count["anonymous_rows"] = int(raw.athlete_id.isna().sum())
    count["anonymous_played"] = int((raw.athlete_id.isna() & raw.MIN.gt(0)).sum())
    count["inactive_outcome_conflicts"] = int(
        (raw.did_not_play.eq(True) & raw.kind.eq("inactive") & (raw.MIN.gt(0) | raw.PTS.gt(0))).sum()
    )
    raw["season"] = year
    raw["pos"] = raw.athlete_position_abbreviation.map(absence.POS)
    for c in absence.BOX:
        if c != "LOAD":
            raw[c] = raw[c].fillna(0)
    raw["LOAD"] = raw.FGA + 0.44 * raw.FTA + raw.TOV
    base_games = dict(tuple(base.groupby(["date", "game_id", "team_id"])))
    for day, daily in raw.sort_values(["date", "game_id", "team_id", "athlete_id"]).groupby("date", sort=False):
        updates = []
        for (gid, team), g in daily.groupby(["game_id", "team_id"], sort=False):
            if g.team_abbreviation.nunique() != 1:
                raise ValueError("inconsistent team abbreviation")
            five, inactive = lineup(g)
            conflict = inactive is None
            if conflict:
                inactive = set()
                count["contradictory_team_games"] += 1
            # DNP=False and DNP-CD are both on the active roster, irrespective of minutes.
            active = g.did_not_play.eq(False) | (g.did_not_play.eq(True) & g.kind.eq("coach"))
            short = g.loc[active, "athlete_id"].nunique() < MIN_ACTIVE or conflict
            count["low_active_team_games"] += int(short)
            if short:
                low_active_games.add(gid)
            count["team_games"] += 1
            count["complete_five"] += five is not None
            targets = base_games.get((day, gid, team))
            if targets is not None:
                hist_games = hist.team_games.get((team, year), [])
                last = hist_games[-1]["box"] if hist_games else {}
                reg, tot = hist.regulars(team, year, None)
                team_report = reports.get(day, {}).get(canonical_team_abbr(g.team_abbreviation.iloc[0]))
                report_ok = bool(team_report) and early_enough(day, g.game_date_time.iloc[0])
                count["regular_team_games"] += len(reg)
                missing = reg.keys() - set(g.athlete_id.dropna())
                count["regular_absent_from_box"] += len(missing)
                count["missing_previous_absence"] += len(missing - last.keys())
                count["regular_confirmed_inactive"] += len(reg.keys() & inactive)
                if short:
                    inactive = set()  # Whole team unknown, including explicit absences.
                else:
                    tip = g.game_date_time.iloc[0]
                    known = daily.game_id.eq(gid)
                    if pd.notna(tip) and tip.tzinfo is not None:
                        known |= daily.game_date_time.le(tip - timedelta(minutes=30))
                    elsewhere = set(daily.loc[known & daily.team_id.ne(team), "athlete_id"].dropna())
                    elsewhere.update(a for a in reg if prior_rosters[a] != {team})
                    count["missing_known_elsewhere"] += len(missing & elsewhere)
                    # An unidentified roster row could belong to any missing regular.
                    inferred = missing - elsewhere if g.athlete_id.notna().all() else set()
                    inactive = (inactive - elsewhere) | inferred
                    count["regular_inferred_missing"] += len(inferred)
                name_count = Counter(names[team].values())
                statuses = {}
                for a in reg:
                    if report_ok:
                        name = names[team].get(a)
                        statuses[a] = team_report.get(name, "none") if name_count[name] == 1 else "none"
                    else:
                        # No early report: simulate from yesterday’s absence persistence alone.
                        statuses[a] = absence.draw_status(gid, a, a not in last, a not in last)
                count["missing_early_out"] += sum(statuses[a] == "Out" for a in missing) if report_ok else 0
                for r in targets.itertuples():
                    pid = r.player_id
                    others = {a: v for a, v in reg.items() if a != pid}
                    pos = "G" if r.z_usage_posg else ("C" if r.z_usage_posc else "F")
                    l = hist.listed(others, tot, last, statuses, pos)
                    a = inactive_shares(hist, others, tot, last, inactive, pos)
                    s = starter_features(pid, five, previous.get(team), roles, positions, r.z_minutes_start5)
                    result.append(
                        dict(
                            game_id=gid,
                            date=day,
                            team_id=team,
                            player_id=pid,
                            **l,
                            **a,
                            **dict(zip(S, s)),
                            **{REPORT: int(report_ok)},
                        )
                    )
                count["report_rows"] += int(report_ok) * len(targets)
            updates.append((team, five, g))
        played = []
        for team, five, g in updates:
            previous[team] = five
            for row in g.loc[g.MIN.gt(0) & g.athlete_id.notna()].to_dict("records"):
                a = row["athlete_id"]
                roles[a].append(None if five is None else int(a in five))
                if pd.notna(row["pos"]):
                    positions[a] = row["pos"]
                else:
                    positions.pop(a, None)
                    row["pos"] = "F"  # frozen L history uses F for unreported roster position
                names[team][a] = availability_name_key(row["athlete_display_name"])
                played.append(row)
        hist.add_day(played)
        prior_rosters.update(daily.groupby("athlete_id").team_id.agg(frozenset))
    extra = pd.DataFrame(result)
    if len(extra) != len(base) or extra.empty:
        raise ValueError("missing frozen player-game keys")
    joined = base.merge(extra, on=KEY, validate="1:1", how="left")
    if joined.isna().any().any():
        raise ValueError("unmatched rows or missing numeric values")
    audit = dict(
        year=year,
        availability_rule=AVAILABILITY_RULE,
        rows=len(joined),
        low_active_games=len(low_active_games),
        **count,
        reasons=dnp_counts(raw),
    )
    return joined[[*base.columns, *L, *A, *S, REPORT]], audit


def read_box(src, year):
    if not 2017 <= year <= 2026:
        raise ValueError("only completed registered seasons")
    columns = [
        "game_id",
        "team_id",
        "opponent_team_id",
        "athlete_id",
        "athlete_display_name",
        "team_abbreviation",
        "game_date",
        "game_date_time",
        "season_type",
        "athlete_position_abbreviation",
        "starter",
        "did_not_play",
        "reason",
        *(c for c, k in absence.REN.items() if k in absence.BOX),
    ]
    return pd.read_parquet(src / "player" / f"player_box_{year}.parquet", columns=columns)


def validate_base(base, year):
    if hashlib.sha256(",".join(base.columns).encode()).hexdigest() != BASE_HEADER:
        raise ValueError("unexpected EXP-47 input schema")
    if not all(opp.us_day_ok(d) and season_of(d) == year for d in base.date.unique()):
        raise ValueError("base date outside registered season")
    if (
        base.duplicated(["game_id", "player_id"]).any()
        or not base[["z_minutes_start1", "z_usage_posg", "z_usage_posc"]].isin([0, 1]).all().all()
        or (base.z_usage_posg + base.z_usage_posc > 1).any()
        or not base.z_minutes_start5.between(0, 1).all()
    ):
        raise ValueError("duplicate key or inconsistent baseline role/position")


def build_year(src, table, report_path, year):
    if not 2017 <= year <= 2026:
        raise ValueError("only completed registered seasons")
    base = pd.read_csv(table / f"feat.{year}.csv")
    validate_base(base, year)
    raw = read_box(src, year)
    reports = early_reports(report_path, set(base.date))
    f, audit = make_features(raw, base, reports, year)
    if audit["anonymous_played"] or audit["inactive_outcome_conflicts"]:
        raise ValueError(f"{year}: unidentifiable appearance or conflicting inactive declaration")
    lab = pd.read_csv(table / f"label.{year}.csv")
    labels = ["MIN", "PTS", "REB", "AST", "FG3M"]
    if set(lab) != {"game_id", "date", "player_id", "stat", "y"} or set(lab.stat) != set(labels):
        raise ValueError("unexpected label schema")
    keys = ["game_id", "date", "player_id"]
    wide = lab.pivot(index=keys, columns="stat", values="y")[labels]
    if len(wide) != len(f) or not wide.index.isin(pd.MultiIndex.from_frame(f[keys])).all():
        raise ValueError("labels and input keys differ")
    aligned = f[keys].merge(wide.reset_index(), on=keys, validate="1:1", how="left")[labels]
    if (
        not np.isfinite(aligned).all().all()
        or (aligned < 0).any().any()
        or (aligned % 1 != 0).any().any()
        or aligned.MIN.min() < 1
    ):
        raise ValueError("invalid label")
    f["stat"] = "|".join(labels)
    f["y"] = aligned.astype(int).astype(str).agg("|".join, axis=1)
    unavailable = dict(zip(S, [-1, -2, -2, -1, -1]))
    audit["coverage"] = {
        c: int((f[c] != unavailable[c]).sum()) if c in unavailable else int(f[c].notna().sum())
        for c in [*base.columns[4:], *L, *A, *S]
    }
    audit["confirmed_regular_rows"] = int(f[A[0]].gt(0).sum())
    return f, audit


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ("src", "table", "reports", "out"):
        ap.add_argument(arg, type=Path)
    ap.add_argument("year", type=int)
    a = ap.parse_args()
    f, audit = build_year(a.src, a.table, a.reports, a.year)
    a.out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=a.out) as temp:
        table = Path(temp) / f"tip.{a.year}.csv.gz"
        with gzip.GzipFile(table, "wb", mtime=0) as stream:
            f.to_csv(stream, index=False, float_format="%.5g")
        audit["table_sha256"] = hashlib.sha256(table.read_bytes()).hexdigest()
        report = Path(temp) / f"audit.{a.year}.json"
        report.write_text(json.dumps(audit, ensure_ascii=False, indent=1))
        table.replace(a.out / table.name)
        report.replace(a.out / report.name)
    print({k: v for k, v in audit.items() if k not in ("reasons", "coverage")}, flush=True)


if __name__ == "__main__":
    main()
