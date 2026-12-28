"""Local packer. Project public hoopR onto numeric NBA CSVs and seal code."""

import argparse
import ast
from datetime import date
import gzip
import hashlib
import json
import math
from pathlib import Path
import tempfile

HERE = Path(__file__).resolve().parent
NBA = HERE.parents[3] / ".agents/skills/nba"
OLD = HERE.parent / "nba_player_distribution_20261224"
FIRST, LAST = 2002, 2026
PUBLIC_INVENTORY_SHA = "1261c921555ad1bfd23f04dcdfbe7857a0935a16955193b07f8c2ec65d0c0c7a"
HEADER = "date,game_id,team_id,player_id,z_rate_season,z_opp_id,z_rest_phase,z_rest_home,stat,y\n"
TEAMS = set(range(1, 31))


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def label(dnp, minutes, stats, activity):
    if dnp and (activity or (minutes is not None and minutes > 0)):
        raise ValueError("DNP contradicts participation")
    if dnp:
        return "V"
    if (activity or (minutes or 0) > 0) and all(x is not None for x in stats):
        return "P"
    return "U"


def pack_rows(rows, out, header=HEADER.encode(), cap=9_900_000):
    if not len(header) < cap <= 10_000_000:
        raise ValueError("invalid CSV byte limit")
    chunk = bytearray(header)
    count = 0

    def write():
        if count >= 20:
            raise ValueError("more than 20 files")
        p = out / f"hoopr{count:02}.csv.gz"
        with p.open("xb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as f:
            f.write(chunk)
        if p.stat().st_size > 10_000_000:
            raise ValueError("file too large")

    for row in rows:
        if len(header) + len(row) > cap:
            raise ValueError("row too large")
        if len(chunk) + len(row) > cap:
            write()
            count += 1
            chunk = bytearray(header)
        chunk.extend(row)
    if chunk == header:
        raise ValueError("empty upload")
    write()
    return count + 1


def line(day, game, team, player, season, opponent, phase, home, position, starter, state, values):
    # Position and starter are historical responses. Today's features have no access to this payload.
    payload = f"{values}|{position}|{starter}" if state != "G" else ""
    fields = (day, game, team, player, season, opponent, phase, home, state, payload)
    return (",".join(map(str, fields)) + "\n").encode("ascii")


def project(root, games, audit=None, espn_bulls=None):
    import pandas as pd
    import sys

    sys.path.insert(0, str(NBA))
    from nba_new_base_features import HOOPR, POS
    from nba_reflector.scripts.verify_props_hits import participation
    from datetime import datetime, timedelta, timezone

    # hash file provided with the frozen public archive; only approved player files read
    if digest(root / "SHA256SUMS") != PUBLIC_INVENTORY_SHA:
        raise ValueError("unknown public hoopR release inventory")
    sums = {
        name.removeprefix("./"): h
        for h, name in (x.split(None, 1) for x in (root / "SHA256SUMS").read_text().splitlines())
    }
    cols = ["season", "game_date", "game_id", "home_id", "away_id", "season_type", "status_type_completed"]
    schedule = pd.read_parquet(
        root / "schedule/nba_schedule_master.parquet",
        columns=cols,
        filters=[("season", ">=", FIRST), ("season", "<=", LAST), ("game_date", "<", date(2026, 7, 1))],
    )
    if audit is None:
        audit = {}
    scheduled_ids = set()
    for year in range(FIRST, LAST + 1):
        mapped = {}
        for r in schedule[schedule.season == year].itertuples():
            if (
                r.season_type not in (2, 3)
                or not {r.home_id, r.away_id} <= TEAMS
                or not r.status_type_completed
            ):
                continue
            gid, home, away = int(r.game_id), int(r.home_id), int(r.away_id)
            day = str(r.game_date)
            if home == away or gid in mapped:
                raise ValueError("duplicate/conflicting schedule")
            mapped[gid] = (day, home, away, int(r.season_type))
            if gid in scheduled_ids:
                raise ValueError("reused game across seasons")
            scheduled_ids.add(gid)
        if not mapped:
            raise ValueError(f"missing schedule {year}")
        name = f"player/player_box_{year}.parquet"
        if digest(root / name) != sums[name]:
            raise ValueError("public player file changed")
        cols = [
            "game_date",
            "game_id",
            "team_id",
            "opponent_team_id",
            "athlete_id",
            "starter",
            "did_not_play",
            "athlete_position_abbreviation",
            "plus_minus",
            "home_away",
            "season_type",
            *HOOPR,
        ]
        use_repair = year == 2026 and espn_bulls is not None
        if use_repair:
            cols.extend(["game_date_time", "athlete_short_name", "team_score"])
        box = pd.read_parquet(root / name, columns=cols, filters=[("game_date", "<", date(2026, 7, 1))])
        box = box.loc[box.game_id.isin(mapped)].copy()
        # hoopR uses signed strings and "--" for an unreported plus/minus.
        box["plus_minus"] = pd.to_numeric(box["plus_minus"].mask(box["plus_minus"].eq("--")), errors="raise")
        if use_repair:
            from repair_bulls import repair

            box, repair_log = repair(box, mapped, espn_bulls, HOOPR)
        player_rows = []
        seen, sides, missing_id = set(), set(), set()
        for r in box.itertuples():
            gid = int(r.game_id)
            day, home, away, kind = mapped[gid]
            t = int(r.team_id)
            if (
                str(r.game_date) != day
                or {t, int(r.opponent_team_id)} != {home, away}
                or r.home_away != ("home" if t == home else "away")
                or r.season_type != kind
            ):
                raise ValueError("box/schedule identity conflict")
            values = [getattr(r, k) for k in HOOPR]
            values = [None if pd.isna(v) else float(v) for v in values]
            if any(v is not None and (not math.isfinite(v) or v < 0 or int(v) != v) for v in values):
                raise ValueError("invalid count")
            activity = any(v for v in values[1:]) or (pd.notna(r.plus_minus) and r.plus_minus != 0)
            explicit = pd.notna(r.did_not_play) and bool(r.did_not_play)
            state = label(explicit, values[0], values[1:5], activity)
            if pd.isna(r.athlete_id):
                missing_id.add(gid)
                continue
            p = int(r.athlete_id)
            if (gid, p) in seen:
                raise ValueError("box/schedule identity conflict")
            seen.add((gid, p))
            sides.add((gid, t))
            if not explicit and not activity and not values[0]:
                listed = {"minutes": values[0]}
                asof = datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(days=5)
                played, _ = participation(listed, {"sydney_date": day}, now=asof)
                state = "V" if played == "dnp" else "U"
            numbers = "|".join("" if v is None else str(int(v)) for v in values)
            pos = {"G": 1, "F": 2, "C": 3}[POS.get(r.athlete_position_abbreviation, "F")]
            packed = line(
                day,
                gid,
                t,
                p,
                year,
                int(r.opponent_team_id),
                kind,
                int(t == home),
                pos,
                "" if pd.isna(r.starter) else int(r.starter),
                state,
                numbers,
            )
            player_rows.append((gid, packed))
        missing = {g for g, (_, h, a, _) in mapped.items() if (g, h) not in sides or (g, a) not in sides}
        audit[year] = {
            "scheduled": len(mapped),
            "missing_team_box": sorted(missing),
            "missing_player_id": sorted(missing_id),
        }
        if use_repair:
            audit[year]["source_repair"] = repair_log
        print(year, json.dumps(audit[year]), flush=True)
        excluded = missing | missing_id
        if excluded and (year >= 2022 or 100 * len(excluded) > 2 * len(mapped)):
            raise ValueError(f"incomplete game box in {year}: {len(excluded)}/{len(mapped)}, {audit[year]}")
        for gid, (day, home, away, kind) in mapped.items():
            if gid not in excluded:
                games[str(gid)] = [day, year]
                yield line(day, gid, home, "", year, away, kind, 1, 0, 0, "G", "")
        for gid, packed in player_rows:
            if gid not in excluded:
                yield packed


def selected(path, names):
    source = path.read_text()
    found = {}
    for node in ast.parse(source).body:
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
        if name in names:
            found[name] = ast.get_source_segment(source, node)
    return "\n\n".join(found[n] for n in names)


def make_scripts(dest, inventory, games, reference_sha, reference_counts):
    # Queue accepts one entry script. Inline only reviewed pure helpers, all as plain source.
    # Package dependencies into real modules so the identical imports work locally and in Colab.
    model = selected(
        NBA / "nba_engine/model.py", ["STATS", "LOG_FIELDS", "_games", "nb_dispersion", "season_fit"]
    )
    cfg = json.loads((NBA / "nba_engine/config.json").read_text())["season_rate"]
    model = (
        "from __future__ import annotations\nimport math\n"
        + model
        + "\ndef config():\n    return "
        + repr({"season_rate": cfg})
    )
    F = NBA / "nba_new_base_features.py"
    feat = "from __future__ import annotations\nfrom collections import defaultdict, deque\nfrom datetime import date\nimport math\nimport numpy as np\n"
    feat += selected(F, ["HOOPR", "NUM", "RATES", "_missing", "mean", "ew", "_starter", "History"])
    # Numeric ESPN team IDs are canonical in the public archive.
    models = {
        "nba_engine/__init__.py": "",
        "nba_engine/model.py": model,
        "nba_schedule.py": "def canonical_team_abbr(value):\n    return str(value)\n",
        "history_model.py": feat,
        "candidate_pool.py": selected(HERE.parent / "nba_new_base_live_20261228/parity.py", ["candidates"]),
        "round_feature.py": "import math\n"
        + selected(NBA / "nba_engine/new_base.py", ["EXACT_PREFIX", "model_value"]),
        "joint_base.py": (NBA / "nba_engine/slips/joint.py").read_text(),
        "legacy_nb.py": "import numpy as np\nfrom scipy.optimize import minimize\nfrom scipy.stats import nbinom\n"
        + selected(OLD / "train.py", ["nb_pmf", "calibrate", "apply"]),
        "sgm_model.py": (HERE / "sgm_model.py").read_text(),
    }
    prefix = (
        "from pathlib import Path\nimport sys, tempfile\n"
        "_modules = tempfile.TemporaryDirectory()\nlib = Path(_modules.name)\n"
        "for rel, src in " + repr(models) + ".items():\n"
        "    p = lib / rel\n    p.parent.mkdir(exist_ok=True)\n    p.write_text(src)\n"
        "sys.path.insert(0, str(lib))\n"
    )
    (dest / "colab_train.py").write_text(
        prefix
        + "INPUT_HEADER = "
        + repr(HEADER.strip().split(","))
        + "\nINPUT_SHA = "
        + repr(inventory)
        + "\n"
        + (HERE / "train.py").read_text()
    )
    for year in range(2022, 2028):
        (dest / f"colab_{year}.py").write_bytes((dest / "colab_train.py").read_bytes())
    expected = {g: v for g, v in games.items() if 2022 <= v[1] <= 2026}
    frozen = (
        "REFERENCE_SHA = " + repr(reference_sha) + "\nREFERENCE_COUNTS = " + repr(reference_counts) + "\n"
    )
    (dest / "sealed_judge.py").write_text(
        frozen
        + "TRAIN_SHA = "
        + repr(digest(dest / "colab_train.py"))
        + "\nEXPECTED = "
        + repr(expected)
        + "\n"
        + (HERE / "judge.py").read_text()
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("public_archive", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument(
        "--legacy47", type=Path, required=True, help="local frozen -47 OOF pred.csv.gz; never uploaded"
    )
    parser.add_argument("--espn-bulls", type=Path, help="local directory of 33 pinned public summaries")
    args, _ = parser.parse_known_args()
    out = args.destination
    if out.exists():
        raise ValueError("destination must be new")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        staged = Path(tmp) / "package"
        staged.mkdir()
        games, audit = {}, {}
        inputs = staged / "input"
        inputs.mkdir()
        pack_rows(project(args.public_archive, games, audit, args.espn_bulls), inputs)
        (staged / "season_inventory.json").write_text(json.dumps(audit, indent=2) + "\n")
        import sys

        sys.path.insert(0, str(NBA.parents[1] / "scripts"))
        from colab_queue import validate_domain_csv
        from dev_inventory import NBA_HOLDOUT_DAYS

        for p in sorted(inputs.glob("*.csv.gz")):
            validate_domain_csv(
                p, "nba", date(2026, 6, 30), {date.fromisoformat(d) for d in NBA_HOLDOUT_DAYS}
            )

        inventory = {p.name: digest(p) for p in sorted(inputs.glob("*.csv.gz"))}
        counts = ast.literal_eval(selected(OLD / "judge.py", ["ROWS"]).split("=", 1)[1].strip())
        make_scripts(staged, inventory, games, digest(args.legacy47), counts)
        staged.rename(out)


if __name__ == "__main__":
    main()
