"""Build the price-free 2027 panel and separate local identity/coverage/box files."""

from collections import Counter, defaultdict
from datetime import date, timedelta
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_tipmoney_20270101 import market as M
from nba_tipoff_20270101 import build as B
from nba_absence_share_20261231 import build as absence
from nba_absence_share_20261231 import export_list_2100 as exporter, profit_run as previous
from nba_schedule import canonical_team_abbr, canonical_game_tag
from nba_identity import availability_name_key

LIST_SHA = previous.SOURCES["list"]
LIVE_SHA = "43078990decbd4369998fb29659979d42edbdeb8691256173411b9466451eed6"
Q_COUNTS = {"2022": [378, 890], "2023": [511, 1028], "2024": [900, 1785], "2025": [881, 1691], "2026": [736, 1508]}
STATS = ("PTS", "REB", "AST", "FG3M")
Q = [c.replace("_inactive_", "_official_") for c in B.A]


def reports(path, historical):
    result = {}
    with path.open() as f:
        for line in f:
            r = json.loads(line)
            d = r["date"]
            if r["slot"] != "05PM" or (historical and not 2022 <= B.season_of(d) <= 2026):
                continue
            if not historical and (B.season_of(d) != 2027 or not B.opp.us_day_ok(d)):
                raise ValueError("unexpected current-season report")
            if d in result:
                raise ValueError("duplicate report for day")
            teams = result[d] = defaultdict(dict)
            if r["err"] or not r["n"] or r["noteam"]:
                continue
            for row in r["rows"]:
                if (
                    row["game_date"] != date.fromisoformat(d).strftime("%m/%d/%Y")
                    or not row["team"]
                    or not row["key"]
                ):
                    raise ValueError("report date/team/name mismatch")
                name, st = row["key"], row["status"]
                if st not in ("out", "doubtful", "available", "probable", "questionable"):
                    raise ValueError("unknown status")
                by_name = teams[canonical_team_abbr(row["team"])]
                if by_name.setdefault(name, st) != st:
                    raise ValueError(f"contradictory status {d} {name}")
    return result


def historical_q(src, parsed):
    official = reports(parsed, historical=True)
    counts = {}
    for year in range(2022, 2027):
        # Eligibility and identities only. Count explicit player appearances, no market data.
        cols = [
            "game_date",
            "game_date_time",
            "game_id",
            "team_abbreviation",
            "season_type",
            "athlete_id",
            "athlete_display_name",
            "minutes",
            "did_not_play",
        ]
        raw = pd.read_parquet(src / "player" / f"player_box_{year}.parquet", columns=cols)
        raw = raw[raw.season_type.isin((2, 3))].copy()
        raw["name"] = raw.athlete_display_name.map(availability_name_key)
        absent = total = 0
        for (day, team, gid), g in raw.groupby(["game_date", "team_abbreviation", "game_id"]):
            d = str(day)
            team = canonical_team_abbr(team)
            if d not in official or team not in official[d]:
                continue
            tips = g.game_date_time.drop_duplicates()
            if len(tips) != 1 or tip_exclusion(d, tips.iloc[0]):
                continue
            if g.loc[g.did_not_play.eq(False), "athlete_id"].nunique() < B.MIN_ACTIVE or g.athlete_id.isna().any():
                continue
            for name, st in official[d][team].items():
                if st != "questionable":
                    continue
                match = g[g.name == name]
                if len(match) > 1 or match.minutes.isna().any() and not match.did_not_play.eq(True).all():
                    continue
                absent += int(not match.minutes.gt(0).any())
                total += 1
        if not 0 < absent < total:
            raise ValueError(f"no informative historical Questionable sample: {year}")
        counts[str(year)] = [absent, total]
    return counts


def weighted(hist, others, tot, last, statuses, pos, q):
    # inactive_shares is additive in the missing teammates, including the count and delta.
    sure = {a for a, st in statuses.items() if st in ("out", "doubtful")}
    maybe = {a for a, st in statuses.items() if st == "questionable"}
    fixed = B.inactive_shares(hist, others, tot, last, sure, pos)
    uncertain = B.inactive_shares(hist, others, tot, last, maybe, pos)
    return [fixed[c] + q * uncertain[c] for c in B.A]


def safe_box(src):
    # Predicate at the reader, before projecting or materialising ANY performance field.
    path = src / "player/player_box_2027.parquet"
    days = [date(2026, 10, 20) + timedelta(days=i) for i in range(41)]
    allowed = [d for d in days if B.opp.us_day_ok(d.isoformat())]
    cols = [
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
        "home_away",
        *(k for k, v in absence.REN.items() if v in absence.BOX),
    ]
    return pd.read_parquet(path, columns=cols, filters=[("game_date", "in", allowed)])


def list21(path):
    if M.ref.file_sha(path) != LIST_SHA:
        raise ValueError("wrong sealed 21:00 list")
    return {key: value for key, value in previous.read_list(path).items() if B.opp.us_day_ok(key[0])}


def named_out(statuses):
    players = {}
    for name, status in statuses.items():
        key = availability_name_key(name)
        out = str(status).strip().lower().startswith("out")
        if not key or players.setdefault(key, out) != out:
            raise ValueError("ambiguous early statuses for one name")
    return {key for key, out in players.items() if out}


def new_teammate_out(report, early_out, own_name):
    return any(st == "out" and name != own_name and name not in early_out for name, st in report.items())


def raw_2100(root, days):
    """Use the same first 21:xx source as the frozen list, verifying both team sides."""
    result, sources = {}, {}
    for us in sorted(days):
        if not B.opp.us_day_ok(us):
            raise ValueError("blocked snapshot date")
        d = (date.fromisoformat(us) + timedelta(days=1)).isoformat()
        folder = root / f"{d} NBA Analysis/_prediction_snapshots"
        pattern = f"{us.replace('-', '')}-21*/nba_game_data_*.json"
        for f in map(Path, exporter.files(str(folder / pattern))):
            m = json.loads((f.parent / "manifest.json").read_text())
            stamp = M._aware(m["created_at"])
            if (
                m["target_date"] != d
                or m["snapshot_role"] != "production"
                or stamp is None
                or stamp.astimezone(M.SYD).date().isoformat() != us
                or stamp.astimezone(M.SYD).hour != 21
            ):
                continue
            digest = M.ref.file_sha(f)
            if not any(x["name"] == f.name and x["sha256"] == digest for x in m["files"]):
                raise ValueError(f"snapshot manifest disagrees: {f}")
            snap = json.loads(f.read_text())
            meta = snap["meta"]
            tip = M._aware(meta["date"])
            if tip is None or stamp >= tip or tip.astimezone(M.NY).date().isoformat() != us:
                continue
            tag = canonical_game_tag(meta["away"]["abbr"] + "_" + meta["home"]["abbr"])
            if canonical_game_tag(f.stem.removeprefix("nba_game_data_")) != tag:
                raise ValueError("snapshot game tag disagrees")
            for team, statuses in (snap.get("injuries") or {}).items():
                team = canonical_team_abbr(team)
                if team not in tag.split("_") or not isinstance(statuses, dict):
                    continue
                key = (us, tag, team)
                if key in result:
                    raise ValueError("duplicate production team snapshot")
                result[key] = named_out(statuses)
            sources[str(f.relative_to(root))] = digest
    return result, sources


def tip_exclusion(day, tip):
    tip = M._aware(tip)
    if tip is None:
        return "unknown_box_tip"
    if tip <= M.release(day) + M.BUFFER:
        return "tip_before_cutoff"
    return None


def classify(day, tip, report, early, duplicates):
    timing = tip_exclusion(day, tip)
    if timing:
        return timing
    if not report:
        return "no_official_team_report"
    if early is None:
        return "no_2100_roster"
    if duplicates:
        return "ambiguous_regular_name"
    return "ok"


def build(src, basepath, pm, early_path, historical, snapshots, live_features, out):
    if out.exists():
        raise FileExistsError(out)
    if M.ref.file_sha(pm) != "7271bc895ebbeea72882cddfa732651a1e121d63f628d3e2d0d797649415b32e":
        raise ValueError("official 05PM PDF extract differs from registered corpus")
    if M.ref.file_sha(basepath) != "f758dc9cd4b5ab68b2337ec8ccee38b0959d63eaa175c498bc4b7d7431b99243":
        raise ValueError("EXP-47 base differs from registered corpus")
    counts = json.loads(historical.read_text())
    if counts != Q_COUNTS:
        raise ValueError("historical Q calibration incomplete")
    q = sum(a for a, n in counts.values()) / sum(n for a, n in counts.values())
    early = list21(early_path)
    official = reports(pm, historical=False)
    base = pd.read_csv(basepath)
    base = base[base.date.map(B.opp.us_day_ok)].copy()
    B.validate_base(base, 2027)
    raw_early, snapshot_files = raw_2100(snapshots, base.date.unique())
    raw = safe_box(src)
    # Reuse the EXP-01 upper-bound block wholesale. It never feeds the A5 model.
    upper, audit = B.make_features(raw, base, {}, 2027)
    if audit["anonymous_played"] or audit["inactive_outcome_conflicts"]:
        raise ValueError("conflicting box declarations")
    raw = B.source_rows(raw, 2027).rename(columns=absence.REN)
    raw["pos"] = raw.athlete_position_abbreviation.map(absence.POS).fillna("F")
    raw["season"] = 2027
    raw["LOAD"] = raw.FGA + 0.44 * raw.FTA + raw.TOV
    games = dict(tuple(upper.groupby(["date", "game_id", "team_id"])))
    hist, names = absence.Builder(), defaultdict(dict)
    eligible, index, labels = [], [], []
    for day, daily in raw.sort_values(["date", "game_id", "team_id", "athlete_id"]).groupby("date"):
        for gid, game in daily.groupby("game_id"):
            sides = game[["team_id", "team_abbreviation", "home_away"]].drop_duplicates()
            if len(sides) != 2 or set(sides.home_away) != {"away", "home"}:
                raise ValueError("ambiguous team/game")
            tag = "_".join(sides.sort_values("home_away").team_abbreviation.map(canonical_team_abbr))
            tip = game.game_date_time.iloc[0]
            for tid, g in game.groupby("team_id"):
                team = canonical_team_abbr(g.team_abbreviation.iloc[0])
                reg, tot = hist.regulars(tid, 2027, None)
                past = hist.team_games.get((tid, 2027), [])
                last = past[-1]["box"] if past else {}
                report = official.get(day, {}).get(team, {})
                first = early.get((day, tid))
                keys = [names[tid][a] for a in reg]
                duplicates = len(keys) != len(set(keys))
                early_out = raw_early.get((day, tag, team))
                reason = classify(day, tip, report, first if early_out is not None else None, duplicates)
                statuses = {a: report.get(names[tid][a], "available") for a in reg}
                # Subgroup includes any identifiable teammate, including non-regulars.
                targets = games.get((day, gid, tid))
                rows = {} if targets is None else {r.player_id: r for r in targets.itertuples()}
                for r in g[g.athlete_id.notna()].itertuples():
                    pid = int(r.athlete_id)
                    why = reason if pid in rows else "no_base_feature"
                    sub = new_teammate_out(
                        report, early_out or set(), availability_name_key(r.athlete_display_name)
                    )
                    index.append(
                        dict(
                            us=day,
                            game=tag,
                            name=availability_name_key(r.athlete_display_name),
                            game_id=int(gid),
                            player_id=pid,
                            tip=tip.isoformat() if pd.notna(tip) else "",
                            reason=why,
                            new_out=sub,
                        )
                    )
                    if why != "ok":
                        continue
                    feature = rows[pid]
                    others = {a: v for a, v in reg.items() if a != pid}
                    pos = "G" if feature.z_usage_posg else ("C" if feature.z_usage_posc else "F")
                    eligible.append(
                        dict(
                            game_id=gid,
                            player_id=pid,
                            **dict(zip(Q, weighted(hist, others, tot, last, statuses, pos, q))),
                        )
                    )
                    if not r.MIN > 0 or any(
                        pd.isna(getattr(r, s)) or getattr(r, s) < 0 or int(getattr(r, s)) != getattr(r, s)
                        for s in STATS
                    ):
                        raise ValueError("eligible player missing valid box")
                    labels.append(dict(game_id=int(gid), player_id=pid, **{s: int(getattr(r, s)) for s in STATS}))
        played = daily[daily.MIN.gt(0) & daily.athlete_id.notna()].copy()
        played[list(absence.BOX)] = played[list(absence.BOX)].fillna(0)
        for r in played.itertuples():
            names[r.team_id][r.athlete_id] = availability_name_key(r.athlete_display_name)
        hist.add_day(played.to_dict("records"))
    f = upper.drop(columns=[*B.L, B.REPORT]).merge(
        pd.DataFrame(eligible), on=["game_id", "player_id"], validate="1:1"
    )
    # Matched-decade L sensitivity uses the same real early features as the deployed comparator.
    if M.ref.file_sha(live_features) != previous.SOURCES["feat"]:
        raise ValueError("wrong live 21:00 feature table")
    live = pd.read_csv(live_features, usecols=[*B.KEY, *B.L])
    f = f.merge(live, on=B.KEY, how="left", validate="1:1")
    if not len(f) or f.isna().any().any() or not np.isfinite(f.drop(columns="date")).all().all():
        raise ValueError("invalid 2027 panel")
    if {(r.game_id, r.player_id) for r in base.itertuples()} - {(r["game_id"], r["player_id"]) for r in index}:
        raise ValueError("missing base identities")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as td:
        stage = Path(td) / "build"
        stage.mkdir()
        f.to_csv(stage / "panel.csv", index=False, float_format="%.5g")
        pd.DataFrame(index).to_csv(stage / "index.csv", index=False)
        pd.DataFrame(labels).to_csv(stage / "box.csv", index=False)
        receipt = dict(
            q_counts=counts,
            eligible=len(f),
            reasons=dict(Counter(r["reason"] for r in index)),
            snapshots=snapshot_files,
            sources={
                k: M.ref.file_sha(p)
                for k, p in dict(base=basepath, pm=pm, early=early_path, q=historical, live=live_features).items()
            },
            files={p.name: M.ref.file_sha(p) for p in stage.iterdir()},
        )
        (stage / "receipt.json").write_text(json.dumps(receipt, sort_keys=True))
        stage.rename(out)
    print("eligible player-games", len(f), "days", f.date.nunique(), "historical Q absence weight", q)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="mode", required=True)
    for name, args in [
        ("calibrate", ["src", "parsed", "out"]),
        ("build", ["src", "base", "pm", "early", "calibration", "snapshots", "live", "out"]),
    ]:
        sp = sub.add_parser(name)
        for arg in args:
            sp.add_argument(arg, type=Path)
    a = ap.parse_args()
    if a.mode == "calibrate":
        counts = historical_q(a.src, a.parsed)
        a.out.write_text(json.dumps(counts, sort_keys=True))
        print(counts)
    else:
        build(a.src, a.base, a.pm, a.early, a.calibration, a.snapshots, a.live, a.out)
