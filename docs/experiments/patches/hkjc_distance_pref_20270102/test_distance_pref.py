import copy
import csv
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import distance_pref as dp

DIST = [1000, 1200, 1400, 1650, 1800, 2000]
F2_HEAD = ["date", "race", "n", "pos", "x_dist", "x_rating", "x_draw", "x_l1_pos", "x_l1_ddist",
           "f_distance_score", "raw"]


def synth(seed=0):
    rng = np.random.default_rng(seed)
    ability, ideal = rng.normal(size=50), rng.choice(DIST, 50)
    races, rid = [], 0
    for s in dp.SEASONS:
        for k in range(8):
            day = f"{s}-{9 + k // 2:02d}-{3 + 14 * (k % 2):02d}"
            pool, used = rng.permutation(50), 0
            for number in range(1, 5):
                size = int(rng.integers(6, 10))
                ids, used = pool[used:used + size + 1], used + size + 1   # 最後一匹做退出馬
                dist = int(rng.choice(DIST))
                score = (ability[ids[:size]] + 0.8 * np.exp(-abs(dist - ideal[ids[:size]]) / 400)
                         + rng.normal(scale=.7, size=size))
                pos = np.empty(size, int)
                pos[np.argsort(-score)] = np.arange(1, size + 1)
                status = [str(p) for p in pos]
                if number == 2:   # 最尾嗰匹 PU：實際出賽、冇名次
                    status[int(np.argmax(pos))] = "PU"
                rid += 1
                horses = [dict(n=j + 1, id=f"H{h:03d}", status=status[j], raw=float(ability[h] + rng.normal(scale=.5)),
                               sp=round(1.5 + 8 * np.exp(-ability[h]) * rng.uniform(.5, 1.5), 1),
                               rating=float(ability[h] + rng.normal(scale=.3)))
                          for j, h in enumerate(ids[:size])]
                horses.append(dict(n=size + 1, id=f"H{ids[size]:03d}", status="WV", raw=float(rng.normal()), sp="",
                                   rating=0.0))
                races.append(dict(date=day, meeting=f"{day}_ShaTin", race=number, rid=rid, dist=dist, horses=horses))
    return races


def fpos(h):
    return int(h["status"]) if h["status"].isdigit() else None


def write(tmp, races, f2_extra=(), keys_extra=()):
    formal, keys, f2 = tmp / "x_full.jsonl", tmp / "keys.csv", tmp / "f2.csv"
    with formal.open("w") as out:
        for r in races:
            out.write(json.dumps(dict(date=r["date"], meeting=r["meeting"], race=r["race"],
                                      field=sum(fpos(h) is not None for h in r["horses"]), race_date_mismatch=False,
                                      horses=[dict(n=h["n"], raw=h["raw"], pos=fpos(h)) for h in r["horses"]])) + "\n")
    with keys.open("w", newline="") as out:
        w = csv.writer(out)
        w.writerow(["date", "meeting", "number", "n", "race", "id", "sp", "status"])
        for r in races:
            for h in r["horses"]:
                w.writerow([r["date"], r["meeting"], r["race"], h["n"], r["rid"], h["id"], h["sp"], h["status"]])
        w.writerows(keys_extra)
    with f2.open("w", newline="") as out:
        w = csv.writer(out)
        w.writerow(F2_HEAD)
        for r in races:
            for h in r["horses"]:
                if h["status"] == "WV":   # 退出馬唔喺 F2
                    continue
                f2_pos = "" if r["date"] >= dp.BLIND_FROM else (fpos(h) or dp.UNPLACED)
                w.writerow([r["date"], r["rid"], h["n"], f2_pos, r["dist"], h["rating"], h["n"],
                            "" if h["n"] % 3 == 0 else (h["n"] * 7) % 12 + 1, 0, 50, h["raw"]])
        w.writerows(f2_extra)
    return SimpleNamespace(formal=str(formal), keys=str(keys), features=[str(f2)], distance_column="x_dist",
                           exclude=None)


def full(args, keep_price=True):
    df, info = dp.build(args, keep_price)
    runs, coefs = dp.primary(df)
    return df, info, runs, dp.day_table(runs), coefs


def test_check_day_bounds():
    assert dp.check_day("2020-09-01", "t") == "2020-09-01"
    assert dp.check_day("2024-07-31", "t") == "2024-07-31"
    for bad in ["2020-08-31", "2024-08-01", "2025-01-01", "2024-02-30", "20240101", None]:
        with pytest.raises(dp.StopError):
            dp.check_day(bad, "t")


def test_formal_stops_at_first_out_of_window_line(tmp_path):
    ok = dict(date="2021-01-01", meeting="2021-01-01_ShaTin", race=1, field=1, horses=[dict(n=1, raw=1.0, pos=1)])
    path = tmp_path / "f.jsonl"
    path.write_text(json.dumps(ok) + "\n" + json.dumps(dict(ok, date="2024-08-01")) + "\n{not json\n")
    with pytest.raises(dp.StopError, match="窗外"):
        dp.read_formal(path)


def test_formal_missing_raw_and_field_mismatch(tmp_path):
    base = dict(date="2021-01-01", meeting="2021-01-01_ShaTin", race=1, field=2,
                horses=[dict(n=1, raw=1.0, pos=1), dict(n=2, raw=None, pos=2)])
    path = tmp_path / "f.jsonl"
    path.write_text(json.dumps(base) + "\n")
    with pytest.raises(dp.StopError, match="缺值"):
        dp.read_formal(path)
    base["horses"][1]["raw"] = 0.5
    base["field"] = 3
    path.write_text(json.dumps(base) + "\n")
    with pytest.raises(dp.StopError, match="field"):
        dp.read_formal(path)


def test_keys_duplicates_and_missing_identity(tmp_path):
    args = write(tmp_path, synth())
    rows = list(csv.reader(open(args.keys)))
    for mutate in (lambda r: r.append(r[1]), lambda r: r[1].__setitem__(5, "")):
        changed = copy.deepcopy(rows)
        mutate(changed)
        with open(args.keys, "w", newline="") as out:
            csv.writer(out).writerows(changed)
        with pytest.raises(dp.StopError):
            dp.read_keys(args.keys, keep_price=True)


def test_feature_columns_drop_distance_and_engine_scores():
    used, dropped = dp.feature_columns(F2_HEAD, "x_dist", set())
    assert used == ["x_rating", "x_draw", "x_l1_pos"]
    assert {"x_dist", "x_l1_ddist", "f_distance_score", "raw"} <= set(dropped)
    with pytest.raises(dp.StopError):
        dp.feature_columns(F2_HEAD, "x_dist", {"x_typo"})
    with pytest.raises(dp.StopError):
        dp.feature_columns(F2_HEAD, "x_distance_missing", set())


def test_out_of_window_feature_row_stops(tmp_path):
    args = write(tmp_path, synth(), f2_extra=[["2024-08-02", 99999, 1, "", 1200, 0, 1, 1, 0, 50, 0]])
    with pytest.raises(dp.StopError, match="窗外"):
        dp.build(args, keep_price=False)


def test_whole_race_missing_dropped_partial_stops(tmp_path):
    races = synth()
    args = write(tmp_path, races)
    rows = list(csv.reader(open(args.features[0])))
    first = str(races[0]["rid"])
    with open(args.features[0], "w", newline="") as out:
        csv.writer(out).writerows([r for r in rows if r[1] != first])
    df, info = dp.build(args, keep_price=False)
    assert info["races_without_F2"] == [[races[0]["date"], races[0]["meeting"], str(races[0]["race"])]]
    with open(args.features[0], "w", newline="") as out:
        csv.writer(out).writerows([r for r in rows if not (r[1] == first and r[2] == "1")])
    with pytest.raises(dp.StopError, match="部分"):
        dp.build(args, keep_price=False)


def test_same_horse_twice_same_day_stops(tmp_path):
    races = synth()
    races[1]["horses"][0]["id"] = races[0]["horses"][0]["id"]
    with pytest.raises(dp.StopError, match="同日"):
        dp.build(write(tmp_path, races), keep_price=False)


def test_slope_score():
    assert dp.slope_score([1200, 1400], [0.1, -0.1], 1200) == 0.0
    assert dp.slope_score([1200, 1200, 1200], [0.1, -0.1, 0.3], 1400) == 0.0
    d, r = np.array([1000, 1200, 1400, 1650, 2000]), np.array([0.2, 0.1, -0.05, 0.0, -0.3])
    s = np.exp(-abs(d - 1200) / 400)
    X = np.column_stack([np.ones(5), s])
    b, res = np.linalg.lstsq(X, r, rcond=None)[:2]
    se = np.sqrt(res[0] / 3 * np.linalg.inv(X.T @ X)[1, 1])
    assert dp.slope_score(d, r, 1200) == pytest.approx(np.clip(b[1] / se * 5 / 10, -3, 3))
    assert dp.slope_score([1000, 1200, 1400, 1200], [0, 1, 0, 1 + 1e-9], 1200) == pytest.approx(3.0)


def test_preference_uses_strictly_earlier_dates():
    df = pd.DataFrame(dict(
        id=["A"] * 5,
        date=["2022-01-01", "2022-01-08", "2022-01-15", "2022-01-22", "2022-01-22"],
        dist=[1000, 1400, 1800, 1200, 1200.0],
        resid=[0.3, -0.1, 0.2, 9.0, np.nan]))
    pref, npast = dp.preference(df)
    assert list(npast) == [0, 1, 2, 3, 3]
    assert pref[3] == pref[4] == dp.slope_score([1000, 1400, 1800], [0.3, -0.1, 0.2], 1200)


RESULT_KEYS = {"estimate", "ci95", "coefficients", "by_season", "primary", "delta_r2"}


def all_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from all_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from all_keys(v)


def test_power_prints_no_direction(tmp_path):
    rep, code = dp.run(write(tmp_path, synth()), "power")
    assert code == 0 and rep["stage"] == "power"
    assert not (RESULT_KEYS | {"verdict"}) & set(all_keys(rep))
    assert set(rep["power_two_sided_05"]) == {"0.0005", "0.0010"}
    assert rep["se_per_runner"] > 0
    assert rep["effective_eval_seasons"] == ["2022/23", "2023/24"]
    assert set(rep["eval_days_by_season"]) == {"2022", "2023"}


def test_power_never_reads_price(tmp_path):
    races = synth()
    df, _ = dp.build(write(tmp_path, races), keep_price=False)   # 有正常價
    assert df.sp.isna().all()
    for r in races:
        for h in r["horses"]:
            if h["status"] != "WV":
                h["sp"] = "唔係價"
    args = write(tmp_path, races)
    df, _ = dp.build(args, keep_price=False)                      # 解析唔到嘅價都唔掂
    assert df.sp.isna().all()
    with pytest.raises(dp.StopError, match="sp"):
        dp.build(args, keep_price=True)                           # 對照：讀價就會撞
    rep, code = dp.run(args, "power")
    assert code == 0


def test_roster_keeps_unplaced_starters_drops_withdrawn(tmp_path):
    races = synth()
    df, info = dp.build(write(tmp_path, races), keep_price=False)
    starters = sum(h["status"] != "WV" for r in races for h in r["horses"])
    assert len(df) == starters and info["withdrawn_rows"] == len(races)
    assert info["unplaced_starters"] == sum(r["race"] == 2 for r in races)
    r = races[1]
    one = df[(df.date == r["date"]) & (df.number == r["race"])]
    assert r["race"] == 2 and one.N.iloc[0] == len(r["horses"]) - 1 and one.Np.iloc[0] == one.N.iloc[0] - 1
    pu = one[one.pos.eq(dp.UNPLACED)]
    assert len(pu) == 1 and pu.y.iloc[0] == 0 and pu.resid.isna().all()
    assert abs(one.rawc.mean()) < 1e-12 and abs(one.pref_c.mean()) < 1e-12
    assert np.allclose(one.lnN, np.log(3 / (one.N - 3)))


def test_status_cross_checks_stop(tmp_path):
    races = synth()
    args = write(tmp_path, races)
    rows = list(csv.reader(open(args.keys)))
    rows[1][7] = "PU" if rows[1][7] != "PU" else "1"          # 官方 status 同正式名次唔夾
    with open(args.keys, "w", newline="") as out:
        csv.writer(out).writerows(rows)
    with pytest.raises(dp.StopError, match="正式回放名次"):
        dp.build(args, keep_price=False)
    args = write(tmp_path, races)
    rows = list(csv.reader(open(args.features[0])))
    rows[1][3] = str(int(rows[1][3]) % 5 + 1) if rows[1][3] != "5" else "6"   # 已揭盲 F2 名次唔夾
    with open(args.features[0], "w", newline="") as out:
        csv.writer(out).writerows(rows)
    with pytest.raises(dp.StopError, match="F2 已揭盲"):
        dp.build(args, keep_price=False)
    args = write(tmp_path, races)
    with open(args.features[0], "a", newline="") as out:        # 退出馬出現喺 F2
        r = races[0]
        csv.writer(out).writerow([r["date"], r["rid"], r["horses"][-1]["n"], 99, r["dist"], 0, 1, 1, 0, 50, 0])
    with pytest.raises(dp.StopError, match="F2 場內匹數"):
        dp.build(args, keep_price=False)


def test_judge_report_deterministic(tmp_path):
    args = write(tmp_path, synth())
    reps = [dp.judge_report(*full(args)) for _ in range(2)]
    assert reps[0] == reps[1]
    lo, hi = reps[0]["primary"]["ci95"]
    assert lo <= hi
    assert reps[0]["verdict"] in {"REJECT（明顯變差）", "樣本分唔到"} or reps[0]["verdict"].startswith("值得再驗")
    assert set(reps[0]["primary"]["by_season"]) == {"2022", "2023"}
    assert reps[0]["delta_r2"]["races"] > 0
    assert reps[0]["limitation"] == dp.BLEND_CAVEAT


def test_judge_gate_low_power_exit3_no_result(tmp_path, monkeypatch, capsys):
    args = write(tmp_path, synth())
    argv = ["judge", "--formal", args.formal, "--keys", args.keys, "--features", *args.features]
    monkeypatch.setattr(dp, "GATE_GAIN", 1e-12)                  # 功效 ≈ 2.5% < 50%
    assert dp.main(argv) == 3
    rep = json.loads(capsys.readouterr().out)
    assert rep["stage"] == "judge" and rep["gate"]["passed"] is False and rep["verdict"].startswith("停單")
    assert not RESULT_KEYS & set(all_keys(rep))
    monkeypatch.setattr(dp, "GATE_GAIN", 1.0)                    # 對照：過閘先有結果
    assert dp.main(argv) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["gate"]["passed"] is True and "primary" in rep and rep["limitation"] == dp.BLEND_CAVEAT


def test_stop_when_eval_season_has_no_days():
    with pytest.raises(dp.StopError, match="兩個賽日"):
        dp.ratio_se(np.array([1.0, -1.0, 0.5]), np.ones(3), np.array([2022, 2022, 2022]))


def test_stop_when_all_prices_missing(tmp_path):
    races = synth()
    for r in races:
        for h in r["horses"]:
            h["sp"] = ""
    with pytest.raises(dp.StopError, match="市場副報"):
        dp.judge_report(*full(write(tmp_path, races)))


def test_later_labels_do_not_move_earlier_folds(tmp_path):
    races = synth()
    df0, _, _, _, c0 = full(write(tmp_path, races))
    rng = np.random.default_rng(1)
    for r in races:
        if r["date"] >= "2023-09-01":
            placed = [h for h in r["horses"] if fpos(h) is not None]
            p = rng.permutation([h["status"] for h in placed])
            for h, q in zip(placed, p):
                h["status"] = str(q)
    df1, _, _, _, c1 = full(write(tmp_path, races))
    assert c0["2022/base"] == c1["2022/base"] and c0["2022/cand"] == c1["2022/cand"]
    early = df0.season.le(2022)
    np.testing.assert_array_equal(df0.pref[early], df1.pref[early])
    assert not np.array_equal(df0.pref[~early], df1.pref[~early])
