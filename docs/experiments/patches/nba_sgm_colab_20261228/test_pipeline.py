"""Synthetic multi-season archive used by the isolated CPU integration test."""

import gzip
import csv
import io
import json
import os
import random
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare


def season_rows(year, games, days=53):
    rng = random.Random(year)
    box = []
    for i in range(days):
        day = str(date(year, 1, 1) + timedelta(days=i))
        gid = 100000 + 1000 * (year - 2002) + i
        games[str(gid)] = [day, year]
        yield prepare.line(day, gid, 1, "", year, 2, 2, 1, 0, 0, "G", "")
        for team, opp in [(1, 2), (2, 1)]:
            for n in range(5):
                pid = team * 100 + n
                mins = rng.choice((16, 23, 29, 35, 40))
                threes = rng.randrange(1 + n % 3 + 2)
                fg = rng.randint(3, 9) + threes
                ft = rng.randint(0, 5)
                pts = 2 * fg + threes + ft
                reb, ast = rng.randrange(2, 12), rng.randrange(1, 9)
                values = [
                    mins,
                    pts,
                    reb,
                    ast,
                    threes,
                    fg + 4,
                    threes + 2,
                    ft + 1,
                    fg,
                    ft,
                    2,
                    reb - 2,
                    1,
                    1,
                    0,
                    rng.randrange(1, 6),
                ]
                state = "P"
                if (i + pid) % 51 == 0:
                    state, values = "V", [0] * 16
                box.append(
                    prepare.line(
                        day,
                        gid,
                        team,
                        pid,
                        year,
                        opp,
                        2,
                        int(team == 1),
                        1 + n % 3,
                        int(n < 4),
                        state,
                        "|".join(map(str, values)),
                    )
                )
    yield from box


def synthetic_archive(dest):
    games = {}

    def all_years():
        for y in range(2002, 2027):
            yield from season_rows(y, games, days=53 if y >= 2008 else 1)

    prepare.pack_rows(all_years(), dest)
    inventory = {p.name: prepare.digest(p) for p in dest.glob("*.csv.gz")}
    legacy = dest / "legacy.gz"
    counts = {}
    with gzip.open(legacy, "wt") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "season",
                "date",
                "game_id",
                "player_id",
                "stat",
                "y",
                "l0",
                "l1",
                "l2",
                "p0_avg",
                "p1_avg",
                "p2_avg",
            ]
        )
        for y in range(2022, 2027):
            counts[y] = 0
            for row in season_rows(y, {}):
                day, gid, _, pid, *fields = row.decode().strip().split(",")
                if fields[-2] != "P":
                    continue
                _, pts, reb, ast, threes, *_ = map(int, fields[-1].split("|"))
                counts[y] += 1
                for stat, val, k in zip(
                    ("PTS", "REB", "AST", "FG3M"), (pts, reb, ast, threes), (10, 4, 3, 1)
                ):
                    w.writerow([y, day, gid, pid, stat, val, k, k + 1, k + 2, 0.77, 0.6, 0.5])
    prepare.make_scripts(dest, inventory, games, prepare.digest(legacy), counts)
    return games


def test_source_schema_and_roundtrip():
    import train

    sys.path.insert(0, str(prepare.NBA))
    import nba_new_base_features as F
    from unittest.mock import patch

    games = {}
    raw = prepare.HEADER + "".join(x.decode() for x in season_rows(2020, games, 1))
    with patch.dict(sys.modules, history_model=F):
        sched, labels, played = train.read_season(csv.DictReader(io.StringIO(raw)), 2020)
        assert len(sched) == 1 and len(labels) == 10
        assert len(played["2020-01-01"]) >= 8
        with pytest.raises(ValueError):
            train.read_season(csv.DictReader(io.StringIO(raw + raw.splitlines()[-1] + "\n")), 2020)


def test_cpu_entry_and_resume(tmp_path):
    """Set SGM_TRAIN_PYTHON to an interpreter with pyarrow and working XGBoost >=2."""
    exe = os.environ.get("SGM_TRAIN_PYTHON")
    if not exe:
        pytest.skip("full CPU integration needs SGM_TRAIN_PYTHON with xgboost and pyarrow")
    synthetic_archive(tmp_path)
    work = tmp_path / "work"
    cmd = [
        exe,
        "-I",
        str(tmp_path / "colab_train.py"),
        "--input",
        str(tmp_path),
        "--work",
        str(work),
        "-f",
        "kernel.json",
    ]
    env = dict(
        os.environ,
        TMPDIR=str(tmp_path.resolve()),
        OMP_NUM_THREADS="2",
        OPENBLAS_NUM_THREADS="1",
        VECLIB_MAXIMUM_THREADS="1",
    )
    subprocess.run(cmd, check=True, env=env, timeout=2400)
    saved = [(p, p.stat().st_mtime_ns, prepare.digest(p)) for p in work.glob("fold*/seal.json")]
    assert len(saved) == 6
    subprocess.run(cmd, check=True, env=env, timeout=300)
    assert all(p.stat().st_mtime_ns == mtime and prepare.digest(p) == h for p, mtime, h in saved)
    command = [
        "/usr/bin/python3",
        str(tmp_path / "sealed_judge.py"),
        *map(str, sorted(work.glob("season*.zip"))),
        "--bundle",
        str(work / "frozen.zip"),
        "--legacy47",
        str(tmp_path / "legacy.gz"),
        "-f",
        "kernel.json",
    ]
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=900)
    report = json.loads(result.stdout.splitlines()[0])
    assert report["games"] == 265 and set(report["arms"]) == {"risk", "band", "joint", "selection"}
    assert report["coverage"]["leg/V"] > 0
    # Research runner passes only machine-readable assertions to pytest, no candidate metrics printed.
    # Load the frozen cloud output locally. Hit/miss labels and actual minutes are inert at inference.
    adapter = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import pandas as pd
import forecast
import local_b as B
work=Path(sys.argv[2])
f=pd.read_parquet(work/'features2026/features.parquet')
slate=f[f.game_id==f.game_id.iloc[-1]].to_dict('records')
cold=({'player':9999,'team':1},'rookie')
with forecast.load_bundle(work/'frozen.zip') as model:
    import xgboost as xgb
    names=['minutes']+[s+t for s in forecast.STATS for t in ('_two','_direct')]
    assert all(xgb.Booster(model_file=str(model[0]/(n+'.json'))).num_features()==len(model[1]['columns']) for n in names)

    rows=[(r,None) for r in slate]+[cold]
    original=forecast.forecast(rows,model)
    forecast.validate_dist(original)
    for r in slate:
        r.update(MIN=0,PTS=90,REB=40,AST=32,FG3M=18,state='V')
    assert original==forecast.forecast(rows,model)
    assert len(original['players'])==len(slate)+1 and original['missing']=={'9999':'rookie'}
    r=slate[0]
    pid=str(r['player'])
    line=dict(player_id=pid,stat='PTS',line=9,old=.7,team='AAA')
    game=dict(day='2026-11-10',game='AAA_BBB',decision_at='2026-11-09T21:00:00+11:00',
              rows=[line],required={pid:'AAA'})
    dist=dict(original,**{k:game[k] for k in ('day','game','decision_at')})
    B.overlay(game,dist,{'AAA':r['team']},False)
    assert not line['fallback'] and line['model']['risk']==original['players'][pid]['stats']['PTS']['risk'][9]
"""
    subprocess.run([exe, "-I", "-c", adapter, str(HERE), str(work)], check=True, env=env, timeout=300)


@pytest.fixture
def public_source(tmp_path, monkeypatch):
    import pandas as pd

    sys.path.insert(0, str(prepare.NBA))
    from nba_new_base_features import HOOPR

    archive = tmp_path / "source"
    (archive / "player").mkdir(parents=True)
    (archive / "player/player_box_2020.parquet").write_bytes(b"synthetic")
    inv = archive / "SHA256SUMS"
    inv.write_text(
        prepare.digest(archive / "player/player_box_2020.parquet") + "  ./player/player_box_2020.parquet\n"
    )
    monkeypatch.setattr(prepare, "PUBLIC_INVENTORY_SHA", prepare.digest(inv), raising=False)
    monkeypatch.setattr(prepare, "FIRST", 2020)
    monkeypatch.setattr(prepare, "LAST", 2020)
    day = date(2020, 1, 2)
    schedule = pd.DataFrame(
        [
            dict(
                season=2020,
                game_date=day,
                game_id=123,
                home_id=1,
                away_id=2,
                season_type=2,
                status_type_completed=True,
            )
        ]
    )
    boxes = []
    for i, (team, opp, playing) in enumerate(((1, 2, True), (2, 1, True), (1, 2, False))):
        boxes.append(dict.fromkeys(HOOPR, 0))
        boxes[-1].update(
            game_date=day,
            game_id=123,
            team_id=team,
            opponent_team_id=opp,
            athlete_id=i + 1,
            starter=False,
            season_type=2,
            home_away="home" if team == 1 else "away",
            plus_minus=0,
            athlete_position_abbreviation="G",
            did_not_play=not playing,
            minutes=20 if playing else 0,
            points=8 if playing else 0,
        )

    def parquet(path, columns, filters=None):
        assert ("game_date", "<", date(2026, 7, 1)) in filters
        if path.parent.name == "schedule":
            assert ("season", "<=", prepare.LAST) in filters
            return schedule[columns]
        assert path.name == f"player_box_{prepare.LAST}.parquet"
        return pd.DataFrame(boxes)[columns]

    monkeypatch.setattr(pd, "read_parquet", parquet)
    return archive, schedule, boxes


def test_public_projection_rejects_swapped_home_away_and_raw_dnp(public_source):
    archive, _, boxes = public_source
    rows = list(prepare.project(archive, {}))
    assert [r.decode().split(",")[-2] for r in rows] == ["G", "P", "P", "V"]
    boxes[0]["home_away"] = "away"
    with pytest.raises(ValueError, match="identity conflict"):
        list(prepare.project(archive, {}, {}))
    boxes[0]["home_away"] = "home"
    boxes[-1]["points"] = 1
    with pytest.raises(ValueError, match="DNP"):
        list(prepare.project(archive, {}, {}))


@pytest.mark.parametrize("pm, expected", [("--", "V"), ("0", "V"), ("+0", "V"), ("-1", "P")])
def test_text_plus_minus_is_numeric_participation(public_source, pm, expected):
    archive, _, boxes = public_source
    boxes[-1].update(did_not_play=False, plus_minus=pm)
    row = list(prepare.project(archive, {}, {}))[-1]
    assert row.decode().split(",")[-2] == expected


@pytest.mark.parametrize(
    "year, game_count, last_game_teams, missing_id_offset, accepted",
    [
        (2021, 50, 1, None, True), (2021, 50, 0, None, True), (2021, 49, 1, None, False),
        (2022, 50, 1, None, False), (2026, 50, 0, None, False), (2022, 50, 2, None, True),
        (2021, 50, 2, 0, True), (2026, 50, 2, 0, False), (2021, 49, 2, 0, False),
        (2021, 99, 1, 1, False), (2021, 100, 1, 1, True), (2021, 50, 1, 0, True),
    ],
)
def test_missing_entire_game_policy(public_source, monkeypatch, year, game_count, last_game_teams,
                                    missing_id_offset, accepted):
    archive, schedule, boxes = public_source
    monkeypatch.setattr(prepare, "FIRST", year)
    monkeypatch.setattr(prepare, "LAST", year)
    path = archive / f"player/player_box_{year}.parquet"
    (archive / "player/player_box_2020.parquet").rename(path)
    inv = archive / "SHA256SUMS"
    inv.write_text(prepare.digest(path) + f"  ./player/{path.name}\n")
    monkeypatch.setattr(prepare, "PUBLIC_INVENTORY_SHA", prepare.digest(inv))

    first = 123
    last = first + game_count - 1
    missing_side = [last] if last_game_teams < 2 else []
    missing_id = [] if missing_id_offset is None else [last - missing_id_offset]
    dropped = set(missing_side + missing_id)
    complete = boxes.copy()
    boxes.clear()
    for gid in range(first, last + 1):
        day = date(year, 1, 2) + timedelta(days=gid - first)
        schedule.loc[gid - first] = dict(schedule.iloc[0], season=year, game_date=day, game_id=gid)
        for row in complete:
            if gid == last and row["team_id"] > last_game_teams:
                continue
            copy = dict(row, game_id=gid, game_date=day)
            if gid in missing_id and row["did_not_play"]:
                copy["athlete_id"] = None
            boxes.append(copy)

    if not accepted:
        games, audit = {}, {}
        with pytest.raises(ValueError, match=f"incomplete game box in {year}"):
            next(prepare.project(archive, games, audit))
        assert not games
        assert audit[year]["missing_player_id"] == missing_id
        return
    for _ in range(2):
        games, audit = {}, {}
        payload = b"".join(prepare.project(archive, games, audit))
        rows = list(csv.DictReader(io.StringIO(prepare.HEADER + payload.decode())))
        assert audit[year] == {
            "scheduled": game_count, "missing_team_box": missing_side, "missing_player_id": missing_id,
        }
        kept = {str(gid) for gid in range(first, last + 1) if gid not in dropped}
        assert games.keys() == kept
        assert {r["game_id"] for r in rows if r["stat"] == "G"} == kept
        assert {r["game_id"] for r in rows if r["stat"] != "G"} == kept
        assert len(rows) == 4 * len(kept)


def test_prepare_cli_stages_only_registered_public_csv_and_single_judge(tmp_path, monkeypatch):
    import gzip

    src, out, legacy = tmp_path / "mock-public", tmp_path / "deliverable", tmp_path / "legacy.gz"
    legacy.write_bytes(b"synthetic archived reference")

    def projection(root, expected, audit, espn_bulls):
        assert root == src
        audit[2022] = {"scheduled": 2, "missing_team_box": [], "missing_player_id": []}
        yield from season_rows(2022, expected, 2)

    monkeypatch.setattr(prepare, "project", projection)
    monkeypatch.setattr(
        sys, "argv", ["prepare.py", str(src), str(out), "--legacy47", str(legacy), "-f", "kernel.json"]
    )
    prepare.main()
    assert json.loads((out / "season_inventory.json").read_text())["2022"]["scheduled"] == 2
    inputs = list((out / "input").iterdir())
    assert inputs and all(f.name.startswith("hoopr") and f.name.endswith(".csv.gz") for f in inputs)
    assert len(list(out.glob("*judge*"))) == 1
    assert all(
        (out / f"colab_{y}.py").read_bytes() == (out / "colab_train.py").read_bytes()
        for y in range(2022, 2028)
    )
    for f in inputs:
        with gzip.open(f, "rt") as h:
            assert h.readline() == prepare.HEADER
    text = (out / "colab_train.py").read_text().lower()
    assert not any(word in text for word in ("odds", "price", "sportsbet", "betfair", "賠率", "價格", "盤口"))
    with pytest.raises(ValueError, match="destination"):
        prepare.main()


def test_failed_pack_can_restart_after_source_is_repaired(public_source, tmp_path, monkeypatch):
    archive, _, boxes = public_source
    out = tmp_path / "new-package"
    legacy = tmp_path / "reference"
    legacy.write_bytes(b"synthetic")
    monkeypatch.setattr(sys, "argv", ["prepare.py", str(archive), str(out), "--legacy47", str(legacy)])
    boxes[0]["athlete_id"] = None
    with pytest.raises(ValueError, match="missing_player_id"):
        prepare.main()
    assert not out.exists()
    boxes[0]["athlete_id"] = 1
    prepare.main()
    assert json.loads((out / "season_inventory.json").read_text()) == {
        "2020": {"scheduled": 1, "missing_team_box": [], "missing_player_id": []}
    }


def test_missing_plus_minus_after_nonzero_does_not_imply_play(public_source, monkeypatch):
    import pandas as pd

    # Exercise the older pandas pad semantics even on the newer build used to train.
    original = pd.Series.replace

    def legacy_replace(series, *args, **kwargs):
        if series.name == "plus_minus" and args == ("--", None):
            return series.mask(series.eq("--")).ffill()
        return original(series, *args, **kwargs)

    monkeypatch.setattr(pd.Series, "replace", legacy_replace)
    archive, _, boxes = public_source
    boxes[-2]["plus_minus"] = "+7"
    boxes[-1].update(did_not_play=False, plus_minus="--")
    rows = list(prepare.project(archive, {}))
    assert [r.decode().split(",")[-2] for r in rows[-2:]] == ["P", "V"]


def test_unselected_game_fields_do_not_invalidate_the_selected_box(public_source):
    archive, _, boxes = public_source
    boxes.append(dict(boxes[0], game_id=999, plus_minus="no box"))
    assert len(list(prepare.project(archive, {}, {}))) == 4
    boxes[0]["plus_minus"] = "no box"
    with pytest.raises(ValueError):
        list(prepare.project(archive, {}, {}))


def test_missing_identity_does_not_mask_dnp_activity_conflict(public_source):
    archive, _, boxes = public_source
    boxes[-1].update(athlete_id=None, points=1)
    with pytest.raises(ValueError, match="DNP contradicts"):
        list(prepare.project(archive, {}))


@pytest.fixture
def bulls_source(public_source, tmp_path, monkeypatch):
    import hashlib
    import pandas as pd
    import repair_bulls as repair
    from nba_new_base_features import HOOPR

    archive, schedule, boxes = public_source
    monkeypatch.setattr(prepare, "FIRST", 2026)
    monkeypatch.setattr(prepare, "LAST", 2026)
    player_file = archive / "player/player_box_2026.parquet"
    (archive / "player/player_box_2020.parquet").rename(player_file)
    inv = archive / "SHA256SUMS"
    inv.write_text(prepare.digest(player_file) + "  ./player/player_box_2026.parquet\n")
    monkeypatch.setattr(prepare, "PUBLIC_INVENTORY_SHA", prepare.digest(inv))
    folder = tmp_path / "summaries"
    folder.mkdir()
    manifest = tmp_path / "manifest.json"
    monkeypatch.setattr(repair, "MANIFEST", manifest)
    boxes.clear()
    names = ["MIN", "PTS", "FG", "3PT", "FT", "REB", "AST", "TO", "STL", "BLK", "OREB", "DREB", "PF", "+/-"]
    stats = ["12", "6", "2-4", "1-2", "1-1", "3", "2", "1", "1", "0", "1", "2", "2", "+3"]
    sums = {}
    for i in range(33):
        gid = 1000 + i
        day = date(2026, 6, 30) - timedelta(days=32 - i)
        start = pd.Timestamp(str(day) + "T20:00", tz="America/New_York")
        score = 12 if i % 2 == 0 else 6
        schedule.loc[i] = dict(game_id=gid, season=2026, game_date=day, season_type=2,
                               home_id=4, away_id=2, status_type_completed=True)
        comp = dict(id=str(gid), date=start.tz_convert("UTC").isoformat(), status={"type": {"completed": True}},
                    competitors=[dict(homeAway=side, team={"id": str(t)}, score=str(score if t == 4 else 6))
                                 for side, t in [("home", 4), ("away", 2)]])
        blocks = []
        for team, ids in [(4, [1, 5107156]), (2, [2])]:
            athletes = []
            for pid in ids:
                dnp = pid == 5107156 and i % 2 == 1
                athletes.append(dict(athlete=dict(id=str(pid), position={"abbreviation": "C"}),
                                     starter=False, didNotPlay=dnp, stats=[] if dnp else stats.copy()))
                values = [12, 6, 3, 2, 1, 4, 2, 1, 2, 1, 1, 2, 1, 1, 0, 2]
                boxes.append(dict(zip(HOOPR, values if pid != 5107156 else [None] * len(values)),
                                  athlete_id=None if pid == 5107156 else pid, game_id=gid, team_id=team,
                                  opponent_team_id=2 if team == 4 else 4, team_score=score if team == 4 else 6,
                                  game_date=day, game_date_time=start, home_away="home" if team == 4 else "away",
                                  season_type=2, starter=False, did_not_play=dnp,
                                  athlete_position_abbreviation=None if pid == 5107156 else "C",
                                  athlete_short_name="Olbrich" if pid == 5107156 else "Teammate",
                                  plus_minus=None if pid == 5107156 else "+3"))
            blocks.append(dict(team={"id": str(team)}, statistics=[dict(names=names, athletes=athletes)]))
        doc = dict(header=dict(id=str(gid), competitions=[comp]), boxscore={"players": blocks})
        raw = json.dumps(doc).encode()
        (folder / f"{gid}.json").write_bytes(raw)
        sums[str(gid)] = hashlib.sha256(raw).hexdigest()
    manifest.write_text(json.dumps(sums))
    return archive, boxes, folder, manifest


def test_registered_source_repair_and_atomic_retry(bulls_source, tmp_path, monkeypatch):
    archive, boxes, folder, _ = bulls_source
    ref = tmp_path / "legacy.gz"
    ref.write_bytes(b"synthetic reference")
    out = tmp_path / "pack"
    monkeypatch.setattr(sys, "argv", ["prepare.py", str(archive), str(out), "--legacy47", str(ref),
                                      "--espn-bulls", str(folder), "-f", "kernel.json"])
    # Final game fails after 32 checks. No partial package or mutation of the upstream records.
    boxes[0]["athlete_position_abbreviation"] = "F"
    boxes[-3]["athlete_position_abbreviation"] = "G"
    boxes[-3]["minutes"] += 1
    before = [dict(r) for r in boxes]
    with pytest.raises(ValueError, match="1032.*minutes"):
        prepare.main()
    assert not out.exists() and boxes == before
    boxes[-3]["minutes"] -= 1
    prepare.main()
    audit = json.loads((out / "season_inventory.json").read_text())["2026"]
    assert audit["missing_player_id"] == [] and len(audit["source_repair"]) == 33
    repairs = audit["source_repair"]
    assert [diff for game in repairs.values() for diff in game["teammate_position_differences"]] == [
        {"game_id": 1000, "player_id": 1, "hoopr": "F", "espn": "C"},
        {"game_id": 1032, "player_id": 1, "hoopr": "G", "espn": "C"},
    ]
    assert all(r["olbrich_position"] == "C" for r in repairs.values())
    assert [repairs["1032"][k] for k in ("named_points", "player_points", "team_points")] == [6, 6, 12]
    f, = (out / "input").iterdir()
    with gzip.open(f, "rt") as h:
        rows = list(csv.DictReader(h))
    fixed = [r for r in rows if r["player_id"] == "5107156"]
    mates = [r for r in rows if r["player_id"] == "1"]
    assert [mates[i]["y"].split("|")[-2] for i in (0, -1)] == ["2", "1"]
    assert all(r["y"].split("|")[-2] == "3" for r in fixed)
    assert len(rows) == 33 * 4 and len(fixed) == 33
    assert [r["stat"] for r in fixed] == ["P", "V"] * 16 + ["P"]
    assert fixed[-1]["date"] == "2026-06-30" and fixed[-1]["y"].startswith("12|6|3|2|1|")
    assert fixed[1]["y"].startswith("||||")
    assert sum(r["athlete_id"] is None for r in boxes) == 33
    assert b"".join(prepare.project(archive, {}, {}, folder)) == b"".join(
        prepare.project(archive, {}, {}, folder))


@pytest.mark.parametrize("fault, match", [
    ("hash", "SHA mismatch"), ("missing_file", "file inventory"), ("extra_file", "file inventory"),
    ("extra_hole", "33 registered"), ("wrong_team", "repair slot"), ("wrong_name", "repair slot"),
    ("event", "event/date"), ("date", "event/date"), ("teams", "home/away"),
    ("duplicate", "duplicate ESPN"), ("extra_player", "player set"), ("wrong_id", "player set"),
    ("stat", "teammate.*assists"), ("position", "Olbrich position"), ("no_position", "Olbrich position"), ("pm", "teammate.*plus_minus"),
    ("bad_dnp", "DNP with a stat line"), ("raw_dnp", "slot did_not_play"),
    ("dnp_activity", "DNP contradicts original"), ("score", "team score"), ("missing_stat", "incomplete"),
])
def test_source_repair_fails_closed(bulls_source, fault, match):
    archive, boxes, folder, manifest = bulls_source
    path = folder / "1032.json"
    s = json.loads(path.read_text())
    comp = s["header"]["competitions"][0]
    players = s["boxscore"]["players"][0]["statistics"][0]["athletes"]
    if fault == "hash":
        path.write_bytes(path.read_bytes() + b" ")
    elif fault == "missing_file":
        path.unlink()
    elif fault == "extra_file":
        (folder / "1033.json").write_bytes(b"{}")
    elif fault == "extra_hole":
        boxes[-1]["athlete_id"] = None
    elif fault == "wrong_team":
        boxes[-2]["team_id"] = 2
    elif fault == "raw_dnp":
        boxes[-2]["did_not_play"] = True
    elif fault == "dnp_activity":
        boxes[-5]["points"] = 1  # registered explicit DNP in the previous game
    elif fault == "wrong_name":
        boxes[-2]["athlete_short_name"] = "Other"
    else:
        if fault == "event":
            s["header"]["id"] = "1000"
        elif fault == "date":
            comp["date"] = "2026-07-02T00:00Z"
        elif fault == "teams":
            comp["competitors"].reverse()
            comp["competitors"][0]["homeAway"] = "home"
        elif fault == "duplicate":
            players.append(players[-1])
        elif fault == "extra_player":
            players.append(dict(players[-1], athlete=dict(players[-1]["athlete"], id="998")))
        elif fault == "wrong_id":
            players[-1]["athlete"]["id"] = "999"
        elif fault == "stat":
            players[0]["stats"][6] = "1"
        elif fault == "position":
            players[-1]["athlete"]["position"]["abbreviation"] = "G"
        elif fault == "no_position":
            players[-1]["athlete"]["position"]["abbreviation"] = None
        elif fault == "pm":
            players[0]["stats"][-1] = "0"
        elif fault == "bad_dnp":
            players[-1]["didNotPlay"] = True
        elif fault == "score":
            comp["competitors"][0]["score"] = "13"
        elif fault == "missing_stat":
            players[-1]["stats"].pop()
        path.write_text(json.dumps(s))
        manifest.write_text(json.dumps(dict(json.loads(manifest.read_text()), **{"1032": prepare.digest(path)})))
    with pytest.raises(ValueError, match=match):
        next(prepare.project(archive, {}, {}, folder))
