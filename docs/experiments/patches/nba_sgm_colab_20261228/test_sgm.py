"""Synthetic contracts only. No local data roots."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare
import train
import judge
import local_b


def test_public_input_limits(tmp_path):
    assert prepare.pack_rows([b"abc\n"] * 3, tmp_path, b"x\n", cap=10) == 2
    with pytest.raises(ValueError):
        prepare.pack_rows([b"a" * 10], tmp_path, b"x\n", cap=10)


def test_state():
    assert prepare.label(True, 0, [None] * 4, False) == "V"
    assert prepare.label(False, 0, [0, 1, 0, 0], True) == "P"
    assert prepare.label(False, 30, [1, None, 1, 1], True) == "U"
    with pytest.raises(ValueError):
        prepare.label(True, 22, [12, 3, 2, 1], True)


def test_tail():
    from sgm_model import adjust

    tails = adjust(np.array([1.0, 0.84, 0.71, 0.2]), 0.2)
    assert tails[0] == 1 and np.all(np.diff(tails) <= 0)
    assert train.milestone(tails) in (1, 2)
    assert train.milestone([1, 0.64, 0.2]) is None


def test_quote_boundary():
    rows = [(10, 30, "ok", 2.1), (20, 30, "ok", 2.2)]
    assert local_b.before_quote(rows, 20, 30) == 2.1
    assert local_b.before_quote(rows, 10, 30) is None
    with pytest.raises(ValueError):
        local_b.before_quote(rows + [(10, 30, "ok", 2.5)], 20, 30)


def test_judge_sealed_file(tmp_path):
    p = tmp_path / "standalone.py"
    shutil.copy(HERE / "judge.py", p)
    subprocess.run(
        ["/usr/bin/python3", str(p), "--help", "-f", "kernel.json"], check=True, capture_output=True
    )


@pytest.fixture(autouse=True)
def local_modules(monkeypatch):
    from nba_engine import new_base
    from nba_engine.slips import joint
    import forecast

    for k, v in [
        ("history_model", forecast.F),
        ("round_feature", new_base),
        ("candidate_pool", forecast.parity),
        ("joint_base", joint),
    ]:
        monkeypatch.setitem(sys.modules, k, v)


def test_file_count_and_colab_gate(tmp_path, monkeypatch):
    from datetime import date
    import gzip

    sys.path.insert(0, str(prepare.NBA.parents[1] / "scripts"))
    from colab_queue import validate_domain_csv
    from test_pipeline import season_rows

    prepare.pack_rows(season_rows(2022, {}, 2), tmp_path)
    (p,) = list(tmp_path.iterdir())
    validate_domain_csv(str(p), "nba", date(2026, 6, 30), set())
    monkeypatch.setattr(train, "INPUT_HEADER", prepare.HEADER.strip().split(","), raising=False)
    rows = list(train.raw_rows(tmp_path, {p.name: prepare.digest(p)}))
    assert len(rows) == 22
    with pytest.raises(ValueError, match="inventory"):
        list(train.raw_rows(tmp_path, {}))
    for bad in ("price", "z_minutes_market", "actual_minutes", "roster"):
        with gzip.open(p, "wt") as f:
            f.write(prepare.HEADER.strip() + "," + bad + "\n")
        with pytest.raises(ValueError, match="header"):
            list(train.raw_rows(tmp_path, {p.name: prepare.digest(p)}))
    d = tmp_path / "count"
    d.mkdir()
    with pytest.raises(ValueError, match="20 files"):
        prepare.pack_rows([b"ab\n"] * 21, d, b"x\n", cap=5)


def test_pregame_roster_and_labels_independent():
    from test_pipeline import season_rows
    import io, csv

    def read(year, n):
        rows = prepare.HEADER + "".join(b.decode() for b in season_rows(year, {}, n))
        return train.read_season(csv.DictReader(io.StringIO(rows)), year)

    _, _, prev = read(2021, 53)
    games, labels, played = read(2022, 8)
    g = list(games)[-1]
    baseline, audit = train.feature_table(2022, prev, {}, games, labels, played)
    day = games[g]["day"]
    pid = int(baseline[baseline.day == day].player.iloc[0])
    key = (g, pid)
    team = labels[key][0]
    # Absent altogether is unresolved. Confirmed DNP voids a leg including an otherwise winning slip.
    labels.pop(key)
    labels[g, 999] = (team, "P", [50, 60, 20, 10, 6])
    played[day] = []  # all same-day minutes/positions/lineups erased
    changed, other = train.feature_table(2022, prev, {}, games, labels, played)
    columns = [
        "day",
        "game_id",
        "team",
        "player",
        *filter(lambda c: c.startswith("z_"), changed.columns),
        *train.RISK,
    ]
    assert baseline[columns].equals(changed[columns]) and audit == other
    target = changed[(changed.day == day) & (changed.player == pid)].iloc[0]
    assert target.state == "U" and 999 not in set(changed.player)
    labels[key] = (team, "V", [0] * 16)
    again, _ = train.feature_table(2022, prev, {}, games, labels, played)
    assert again[(again.day == day) & (again.player == pid)].iloc[0].state == "V"
    assert again[columns].equals(changed[columns])


def test_checkpoint_interruption_and_corruption(tmp_path):
    with pytest.raises(RuntimeError):
        with train.checkpoint(tmp_path, "season", ["source"]) as p:
            (p / "result").write_text("partial")
            raise RuntimeError
    assert not list(tmp_path.iterdir())
    with train.checkpoint(tmp_path, "season", ["source"]) as p:
        (p / "result").write_text("ok")
    with train.checkpoint(tmp_path, "season", ["source"]) as p:
        assert p is None
    with pytest.raises(ValueError, match="differs"):
        with train.checkpoint(tmp_path, "season", ["different"]):
            pass
    (tmp_path / "season/result").write_text("truncated")
    with pytest.raises(ValueError, match="differs"):
        with train.checkpoint(tmp_path, "season", ["source"]):
            pass


def test_band_risk_joint_and_difficulty():
    import dataclasses
    import sgm_model as M

    games = []
    for i in range(16):
        game = []
        for j in range(8):
            risk = float((j + i) % 4 == 0)
            game.append(
                M.Leg(
                    j,
                    j // 4,
                    M.STATS[j % 4],
                    3,
                    0.765,
                    1 - j / 20,
                    (risk, 0.3, risk, 0.1),
                    28,
                    "M" if risk else "H",
                    (1, 2, 3),
                    (18, 35, 21),
                )
            )
        games.append(game)
    coefs = M.marginal_fit(games)
    factors = M.joint_fit(games)
    assert all(np.isfinite(x) for s in coefs for x in coefs[s][1])
    l = games[0][0]
    assert M.adjusted(l, coefs)[1] < M.adjusted(dataclasses.replace(l, risk=(0, 0.3, 0, 0.1)), coefs)[1]
    assert M.joint(tuple(games[0][:3]), factors) != list(M.independent(tuple(games[0][:3])))
    for size, ref, pick in M.tickets(games[0], factors):
        assert len({x.player for x in pick}) == size
        assert 0 <= M.independent(ref)[0] - M.independent(pick)[0] <= 0.005
        assert np.isclose(sum(M.joint(pick, factors)), 1.0)
    assert M.result([l, dataclasses.replace(l, state="V")]) == "V"
    assert M.result([l, dataclasses.replace(l, state="U")]) == "U"


def test_cold_start_full_distribution():
    import forecast, sgm_model as M

    prior = {s: np.linspace(1, 0.001, M.TOP[s] + 1).tolist() for s in M.STATS}
    d = forecast.forecast([({"player": 123, "team": 4}, "history_lt5")], (None, {"prior": prior}, {}))
    forecast.validate_dist(d)
    assert (
        d["missing"] == {"123": "history_lt5"} and d["players"]["123"]["stats"]["AST"]["risk"] == prior["AST"]
    )
    del d["players"]["123"]["stats"]["AST"]
    with pytest.raises(ValueError):
        forecast.validate_dist(d)


def test_judge_full_scale_and_faults(tmp_path):
    import gzip
    import time
    import datetime
    import sgm_model as M
    from prepare import digest
    import zipfile

    coef = {s: [0.1, [0.1, 0.25, 0.05, 0.1]] for s in M.STATS}
    legs = [
        M.Leg(
            i,
            i // 10,
            s,
            3,
            0.75 + 0.002 * (i % 8),
            0.8,
            (0.1, 0.3, 0.25, 0.2),
            29,
            "H" if (i + j) % 4 else "M",
        )
        for i in range(20)
        for j, s in enumerate(M.STATS)
    ]
    row = train.observations("0", legs, coef, {})
    row.update(audit={"eligible": 20}, outside=0)
    expected = {}
    folders = []
    import csv, io, hashlib

    legacy = tmp_path / "legacy.gz"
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
        for y in judge.SEASONS:
            folder = tmp_path / f"{y}.zip"
            folders.append(folder)
            lines = []
            gids = []
            actual = np.array([[4 if (i + j) % 4 else 0 for j in range(4)] for i in range(20)])
            for i in range(1300):
                day = str(datetime.date(y, 1, 1) + datetime.timedelta(days=i // 7))
                game = f"{y}{i:04}"
                expected[game] = [day, y]
                lines.append(json.dumps(dict(row, game=game, year=y, day=day)))
                gids.extend([int(game)] * 20)
                for player in range(20):
                    for j, stat in enumerate(M.STATS):
                        w.writerow([y, day, game, player, stat, actual[player, j], 2, 3, 4, 0.9, 0.76, 0.58])
            payload = gzip.compress(("\n".join(lines) + "\n").encode())
            buf = io.BytesIO()
            full = {}
            for s, top in M.TOP.items():
                curves = np.tile(np.r_[1.0, 0.96, 0.92, 0.0, np.linspace(0.62, 0.001, top - 3)], (20, 1))
                curves[:, 3] = [l.p for l in legs if l.stat == s]
                full[s] = np.tile(curves, (1300, 1))
            np.savez_compressed(
                buf,
                game=gids,
                player=np.tile(np.arange(20), 1300),
                risk=np.full((26000, 4), np.dot(legs[0].risk, coef["PTS"][1])),
                band=np.full(4, 0.1),
                actual=np.tile(actual, (1300, 1)),
                **full,
            )
            with zipfile.ZipFile(folder, "w") as z:
                data = {"events.gz": payload, "reference.npz": buf.getvalue()}
                for name, bytes_ in data.items():
                    z.writestr(name, bytes_)
                z.writestr(
                    "seal.json",
                    json.dumps([["entry"], {k: hashlib.sha256(v).hexdigest() for k, v in data.items()}]),
                )
    bundle = tmp_path / "frozen.zip"
    with zipfile.ZipFile(bundle, "w") as z:
        names = {"base.json", "sgm.json", "minutes.json"} | {
            s + tail for s in M.STATS for tail in ("_two.json", "_direct.json")
        }
        files = {}
        for name in names:
            payload = b'{"year":2027}' if name == "base.json" else b"{}"
            z.writestr(name, payload)
            files[name] = hashlib.sha256(payload).hexdigest()
        z.writestr("seal.json", json.dumps([["entry"], files]))
    p = tmp_path / "isolated.py"
    p.write_text(
        'TRAIN_SHA="entry"\nEXPECTED='
        + repr(expected)
        + "\nREFERENCE_SHA="
        + repr(digest(legacy))
        + "\nREFERENCE_COUNTS="
        + repr(dict.fromkeys(judge.SEASONS, 26000))
        + "\n"
        + (HERE / "judge.py").read_text()
    )
    cmd = ["/usr/bin/python3", str(p), *map(str, folders), "--bundle", str(bundle), "--legacy47", str(legacy)]
    start = time.monotonic()
    run = subprocess.run(cmd, capture_output=True, text=True, timeout=900, check=True)
    report = json.loads(run.stdout.splitlines()[0])
    assert (
        report["games"] == 6500
        and report["arms"]["band"]["n"] == 520000
        and report["bundle_sha"] == digest(bundle)
    )
    print(f"isolated Python 3.9 judge: 6500 games, 520000 legs, {time.monotonic() - start:.2f}s")
    for change in [
        dict(outside=1),
        dict(legs=row["legs"] + [row["legs"][0]]),
        dict(tickets=[]),
        dict(legs=[[1, "PTS", 2, 0.89, 0.8, 0.8, "V", 1, 0.7]]),
        dict(tickets=[[3, [], [], [], [], []]]),
    ]:
        file = tmp_path / "invalid.gz"
        with gzip.open(file, "wt") as h:
            h.write(json.dumps(dict(row, **change, year=y, game=game, day=day)) + "\n")
        with pytest.raises(ValueError):
            judge.summarize(file, {game: [day, y]})
    with pytest.raises(subprocess.CalledProcessError):
        subprocess.run(cmd[:2] + [str(folders[0])] * 5 + cmd[-4:], capture_output=True, check=True)


def test_artificial_power_has_all_predeclared_gates_and_reproduces():
    a = judge.power(reps=4, draws=128)
    assert a == judge.power(reps=4, draws=128)
    assert set(a) == {"leg", "joint", "joint_003", "hit", "hit_stress", "selection_both"}
    assert all(x["reps"] == 4 and 0 <= x["pass_count"] <= 4 for x in a.values())


def test_judge_independently_rejects_lower_l10_reference_and_false_outcomes(tmp_path):
    import gzip
    import sgm_model as M

    legs = [M.Leg(i, i % 2, "PTS", 3, 0.76, 0.99 - i / 25, (0, 0, 0, 0), 30, "H") for i in range(5)]
    coef = {s: [0, [0] * 4] for s in M.STATS}
    row = train.observations("123", legs, coef, {})
    row.update(audit={"eligible": 5}, outside=15, day="2022-01-08", year=2022)
    t = next(x for x in row["tickets"] if x[0] == 3)
    t[1] = t[2] = [[l.player, l.stat, l.line] for l in legs[-3:]]
    file = tmp_path / "bad.gz"
    with gzip.open(file, "wt") as f:
        f.write(json.dumps(row) + "\n")
    with pytest.raises(ValueError, match="L10"):
        judge.summarize(file, {"123": [row["day"], 2022]})


def test_same_game_lineup_exists_only_in_historical_label_payload():
    import csv
    import io

    assert not {"z_minutes_start", "z_usage_pos"} & set(prepare.HEADER.strip().split(","))
    raw = prepare.line("2025-01-01", 123, 1, 2, 2025, 3, 2, 1, 3, 1, "P", "|".join(["1"] * 16))
    r = next(csv.DictReader(io.StringIO(prepare.HEADER + raw.decode())))
    assert r["y"].split("|")[-2:] == ["3", "1"]


def test_two_prior_games_same_player_same_day_keep_both_minute_ids():
    class History:
        logs = {1: []}

        def add_day(self, day, rows):
            self.logs[1].extend({"MIN": r["MIN"]} for r in rows)

    h = History()
    train.add_history_day(
        h, "2025-01-01", [dict(athlete_id=1, game_id=33, MIN=28), dict(athlete_id=1, game_id=34, MIN=8)]
    )
    assert [(r["gid"], r["MIN"]) for r in h.logs[1]] == [(33, 28), (34, 8)]


def test_local_season_export_uses_prior_pool_and_covers_unseen_market_players(monkeypatch):
    import csv, io
    from datetime import date, timedelta
    import forecast, sgm_model as M
    from test_pipeline import season_rows

    def history(year, n):
        r = csv.DictReader(
            io.StringIO(prepare.HEADER + "".join(b.decode() for b in season_rows(year, {}, n)))
        )
        _, _, days = train.read_season(r, year)
        return [
            {**x, "team_abbreviation": {1: "ATL", 2: "BOS"}[x["team_id"]]}
            for d in sorted(days)
            for x in days[d]
        ]

    prior = (history(2026, 53), {}, {"ATL": 1, "BOS": 2}, {})
    current = history(2025, 10)
    for r in current:
        r.update(season=2027, date=(date(2026, 10, 1) + timedelta(days=int(r["date"][-2:]) - 1)).isoformat())
    source = {"games_without_meta": 0, "games_missing_box": 0}
    monkeypatch.setattr(forecast.F, "espn_records", lambda season, cut, offline: (current, source))
    curves = {s: np.linspace(1, 0.001, M.TOP[s] + 1) for s in M.STATS}
    monkeypatch.setattr(
        forecast,
        "distributions",
        lambda frame, meta, root: {s: np.tile(v, (len(frame), 1)) for s, v in curves.items()},
    )
    model = (
        None,
        dict(prior={s: v.tolist() for s, v in curves.items()}, bundle_sha="synthetic"),
        dict(marginal={s: [0.1, [0.1] * 4] for s in M.STATS}),
    )
    g = dict(
        game="ATL_BOS",
        tip_at="2026-10-25T12:00:00+11:00",
        decision_at="2026-10-24T21:00:00+11:00",
        kind=2,
        required={"999": "BOS"},
    )
    (first,) = forecast.slate("2026-10-25", [g], prior, model)
    assert "101" in first["players"] and "101" not in first["missing"]
    assert first["missing"]["999"] == "not_in_prior_roster"
    assert first["bundle_sha"] == "synthetic" and first["history_through"] == "10/23/2026"
    assert first["players"]["101"]["stats"]["PTS"]["base"] != first["players"]["101"]["stats"]["PTS"]["risk"]
    saved = current[-1]["FGA"]
    current[-1]["FGA"] = None
    (partial,) = forecast.slate("2026-10-25", [g], prior, model)
    assert partial["missing"]["101"] == "incomplete_history"
    current[-1]["FGA"] = saved
    source["games_missing_box"] = 1
    (second,) = forecast.slate("2026-10-25", [g], prior, model)
    assert (
        first["players"].keys() == second["players"].keys()
        and second["missing"]["101"] == "incomplete_history"
    )
