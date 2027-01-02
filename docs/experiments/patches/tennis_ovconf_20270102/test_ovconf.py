"""合成資料小測試：python3 -m pytest -q docs/experiments/patches/tennis_ovconf_20270102/test_ovconf.py"""
import csv
import hashlib
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export as ex  # noqa: E402
import ovconf as o  # noqa: E402


def make_rows(k=0.8, n=6000, seed=1, market_share=0.5):
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 1.2, n)
    y = (rng.random(n) < o.expit(k * z)).astype(int)
    rows = []
    for i in range(n):
        day = (date(2023, 1, 1) + timedelta(days=int(rng.integers(0, 365)))).isoformat()
        if rng.random() < market_share:
            p, book = repr(float(o.expit(0.7 * z[i] + rng.normal(0, 0.3)))), day
        else:
            p, book = "", ""
        rows.append(dict(match_id=i + 1, date=day, y=int(y[i]), a=repr(float(z[i])), p_mkt=p, book_day=book))
    return rows


def write(tmp_path, rows, name="rows.csv", columns=o.COLUMNS):
    path = tmp_path / name
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in columns})
    return path


def small(n=40):
    return make_rows(n=n)


@pytest.mark.parametrize("bad", ["2024-01-01", "2021-12-31"])
def test_out_of_window_stops(tmp_path, bad):
    rows = small()
    rows[3]["date"] = bad
    with pytest.raises(SystemExit, match="窗"):
        o.load(write(tmp_path, rows))


def test_out_of_window_book_day_stops(tmp_path):
    rows = small()
    r = next(r for r in rows if r["p_mkt"])
    r["book_day"] = "2024-01-03"
    with pytest.raises(SystemExit, match="窗"):
        o.load(write(tmp_path, rows))


def test_duplicate_stops(tmp_path):
    rows = small()
    rows[5]["match_id"] = rows[4]["match_id"]
    with pytest.raises(SystemExit, match="重複"):
        o.load(write(tmp_path, rows))


@pytest.mark.parametrize("field,value", [("a", ""), ("y", ""), ("y", "2"), ("a", "nan"), ("date", "")])
def test_missing_or_bad_values_stop(tmp_path, field, value):
    rows = small()
    rows[2][field] = value
    with pytest.raises(SystemExit):
        o.load(write(tmp_path, rows))


def test_market_fields_checked(tmp_path):
    rows = small()
    r = next(r for r in rows if r["p_mkt"])
    r["p_mkt"] = "1.0"
    with pytest.raises(SystemExit, match="p_mkt"):
        o.load(write(tmp_path, rows))
    rows = small()
    r = next(r for r in rows if not r["p_mkt"])
    r["book_day"] = r["date"]
    with pytest.raises(SystemExit, match="book_day"):
        o.load(write(tmp_path, rows, "b.csv"))


def test_wrong_columns_stop(tmp_path):
    with pytest.raises(SystemExit, match="欄位"):
        o.load(write(tmp_path, small(), columns=o.COLUMNS[:-1]))


def test_fit_recovers_k():
    rng = np.random.default_rng(3)
    z = rng.normal(0, 1.5, 40000)
    y = (rng.random(len(z)) < o.expit(0.8 * z)).astype(float)
    assert abs(o.fit(z[:, None], y)[0] - 0.8) < 0.03


def test_row_count_must_match_dev_file(tmp_path):
    rows = make_rows()
    o.load(write(tmp_path, rows), expected_rows=6000)
    with pytest.raises(SystemExit, match="行"):
        o.load(write(tmp_path, rows[:4000], "cut.csv"), expected_rows=6000)   # 殘檔
    with pytest.raises(SystemExit, match=str(o.EXPECTED_ROWS)):
        o.load(write(tmp_path, rows, "default.csv"))                            # 預設 8,979
    assert o.EXPECTED_ROWS == 8979


def test_walk_forward_never_sees_future(tmp_path):
    d = o.load(write(tmp_path, make_rows()), expected_rows=6000)
    fs = o.folds(d["day"], 500)
    label, _, test = fs[1]
    zh, coefs = o.walk(o.design("c1", d), d["y"], [fs[1]])   # 只傳目標月份嗰一折
    start = np.datetime64(label + "-01") - np.timedelta64(o.GAP_DAYS, "D")
    late = d["day"] > start
    d2 = dict(d, y=d["y"].copy(), a=d["a"].copy())
    d2["y"][late] = 1 - d2["y"][late]   # 改晒截點之後嘅賽果
    d2["a"][late] *= 3.0                # 同埋截點之後嘅 A logit（唯一協變量）
    zh2, coefs2 = o.walk(o.design("c1", d2), d2["y"], [fs[1]])
    assert late[test].all() and coefs[label] == coefs2[label]     # 嗰月參數完全唔受未來影響


def test_fourteen_day_gap():
    # 2 月截點 = 2 月 1 日 − 14 日 = 1 月 18 日（包含）；1 月 19 日唔入訓練
    day = np.array(["2023-01-18", "2023-01-19", "2023-02-05"], dtype="datetime64[D]")
    (label, train, test), = o.folds(day, 1)
    assert label == "2023-02" and train.tolist() == [True, False, False] and test.tolist() == [False, False, True]


def test_band_left_inclusive():
    d = dict(a=np.log(np.array([0.6, 0.6, 0.6]) / 0.4), p=np.array([0.5, 0.5000001, 0.7]), mkt=np.ones(3, bool))
    bets, band = o.sides(d)
    assert band.tolist() == [True, False, True] and bets.tolist() == [True, True, False]


def test_holm_and_verdict():
    adj = o.holm({"c1": 0.01, "c2": 0.04})
    assert adj == {"c1": 0.02, "c2": 0.04}
    st = dict(mean=-1.0, lo=-2.0, hi=-0.1)
    assert o.verdict(st, 0.02).startswith("PASS")
    assert o.verdict(st, 0.06) == "分唔到"
    assert o.verdict(dict(mean=1.0, lo=0.1, hi=2.0), 1.0).startswith("REJECT")


def test_power_uses_no_outcomes(tmp_path):
    rows = make_rows(n=3000)
    d = o.load(write(tmp_path, rows), expected_rows=3000)
    rep = o.power(d, reps=4, min_train=300, check=False)
    rng = np.random.default_rng(9)
    for r in rows:
        r["y"] = int(rng.integers(0, 2))
    rep2 = o.power(o.load(write(tmp_path, rows, "shuffled.csv"), expected_rows=3000), reps=4, min_train=300,
                   check=False)
    assert rep == rep2

    def keys(x):
        if isinstance(x, dict):
            for k, v in x.items():
                yield k
                yield from keys(v)
    banned = {"mean", "lo", "hi", "delta", "k_in_sample_all_rows", "coefs", "verdict"}
    assert not banned & set(keys(rep))


def test_judge_detects_overconfidence_and_keeps_c3_apart(tmp_path):
    d = o.load(write(tmp_path, make_rows(k=0.6, n=8000)), expected_rows=8000)
    r = o.judge(d, min_train=800, min_train_mkt=300, check=False, gate_reps=0)
    assert r["primary"]["c1"]["verdict"].startswith("PASS")
    assert all(0.4 < w[0] < 0.8 for w in r["coefs"]["c1"].values())
    assert "verdict" not in r["c3_diagnostic"]
    assert set(r["primary"]) == {"c1"}
    assert r["band_all_months"]["same_A_band_vs_other"] is not None


def test_exp03_check_stops_on_other_data(tmp_path):
    d = o.load(write(tmp_path, small()), expected_rows=40)
    with pytest.raises(SystemExit, match="EXP-20270101-03"):
        o.exp03_check(d, with_y=False)


def test_gate_stops_judge(tmp_path, monkeypatch):
    d = o.load(write(tmp_path, make_rows(n=1500)), expected_rows=1500)
    monkeypatch.setattr(o, "GATE_POWER", 1.01)
    with pytest.raises(SystemExit, match="停止條件"):
        o.judge(d, min_train=300, check=False, gate_reps=2)


def test_same_a_compare_counterexample():
    # 覆核反例：A 同樣估 80%，分歧組同其他場實中都係 60% → 組間差 0（乙就唔一定係 0）
    n = 100
    day = np.datetime64("2023-05-01") + (np.arange(n) % 10).astype("timedelta64[D]")
    q = np.full(n, 0.8)
    band = np.arange(n) < 50
    other = ~band
    hit = (np.arange(n) % 5 < 3).astype(float)
    r = o.same_a_compare(day, q, hit, band, other)
    assert abs(r["mean"]) < 1e-12 and r["n"] == 50 and r["n_other"] == 50 and r["dropped_band"] == 0
    hit2 = hit.copy()
    hit2[band] = (np.arange(50) % 5 < 2)                      # 分歧組實中 40%
    assert abs(o.same_a_compare(day, q, hit2, band, other)["mean"] + 0.2) < 1e-12
    q3 = q.copy()
    q3[0] = 0.3                                              # 呢格冇其他場 → 剔走
    assert o.same_a_compare(day, q3, hit, band, other)["dropped_band"] == 1


def test_power_cli_prints_only_se_and_power(tmp_path, monkeypatch, capsys):
    path = write(tmp_path, make_rows(n=3000))
    monkeypatch.setattr(o, "EXPECTED_ROWS", 3000)
    monkeypatch.setattr(o, "EXP03", o.wiring(o.load(path), with_y=True))   # 令真核對通過
    monkeypatch.setattr(o, "REPS", 3)
    monkeypatch.setattr(o, "MIN_TRAIN", 300)
    o.main(["power", "--rows", str(path)])
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(lines) == len(o.SCENARIOS) + 1
    assert all("功效" in l for l in lines) and all("SE" in l for l in lines[:-1])
    assert "接線" not in "\n".join(lines) and "行" not in "\n".join(lines)


# ---------- export.py ----------
def write_csv(path, header, rows):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def walk_rows():
    return [[1, "2023-05-01", 1, "0.5"], [2, "2023-06-01", 0, "-0.2"], [3, "2023-07-01", 1, "1.1"]]


def mask_rows():
    return [[1, "2023-05-01", 1, "1", 10, 11], [2, "2023-06-01", 0, "0", 12, 13],
            [3, "2023-07-01", 1, "1", 14, 15], [9, "2022-03-01", 0, "1", 1, 2]]


@pytest.mark.parametrize("bad", ["2021-12-31", "2024-01-01", "", "2023/05/01"])
def test_export_walk_window_or_blank_date_stops(tmp_path, bad):
    rows = walk_rows()
    rows[1][1] = bad
    with pytest.raises(SystemExit, match="日期"):
        ex.read_walk(write_csv(tmp_path / "w.csv", ex.WALK_COLUMNS, rows))


def test_export_mask_reads(tmp_path):
    walk = ex.read_walk(write_csv(tmp_path / "w.csv", ex.WALK_COLUMNS, walk_rows()))
    m = ex.read_mask(write_csv(tmp_path / "m.csv", ex.MASK_COLUMNS, mask_rows()), walk)
    assert set(m) == {1, 2, 3} and m[1] == dict(v2=True, sides=(10, 11)) and m[2]["v2"] is False


@pytest.mark.parametrize("i,col,val,msg", [(3, 1, "2024-02-01", "日期"), (3, 1, "", "日期"),
                                           (0, 2, 0, "唔一致"), (0, 1, "2023-05-02", "唔一致"), (1, 3, "", "has_v2")])
def test_export_mask_stops(tmp_path, i, col, val, msg):
    walk = ex.read_walk(write_csv(tmp_path / "w.csv", ex.WALK_COLUMNS, walk_rows()))
    rows = mask_rows()
    rows[i][col] = val
    with pytest.raises(SystemExit, match=msg):
        ex.read_mask(write_csv(tmp_path / "m.csv", ex.MASK_COLUMNS, rows), walk)


def test_export_mask_must_cover_walk(tmp_path):
    walk = ex.read_walk(write_csv(tmp_path / "w.csv", ex.WALK_COLUMNS, walk_rows()))
    with pytest.raises(SystemExit, match="缺"):
        ex.read_mask(write_csv(tmp_path / "m.csv", ex.MASK_COLUMNS, mask_rows()[1:]), walk)


def test_export_book_day():
    assert ex.book_day({"Date": None, "Winner": None, "Comment": " "}, "x") is None
    assert ex.book_day({"Date": datetime(2023, 5, 1), "Winner": "A"}, "x") == date(2023, 5, 1)
    for bad in (None, "2023-05-01", datetime(2024, 1, 2), date(2021, 12, 31)):
        with pytest.raises(SystemExit, match="日期"):
            ex.book_day({"Date": bad, "Winner": "A"}, "x")


def export_argv(tmp_path, monkeypatch, seen):
    wp = write_csv(tmp_path / "w.csv", ex.WALK_COLUMNS, walk_rows())
    mp = write_csv(tmp_path / "m.csv", ex.MASK_COLUMNS, mask_rows())
    db = tmp_path / "db"
    db.write_bytes(b"fake db")

    def fake_market(walk, mask, db, books):
        seen.update(walk=walk, mask=mask, db=db, books=books)
        return {2: (0.4, "2023-06-01")}, dict(identity_unmatched=0, books={})

    monkeypatch.setattr(ex, "market", fake_market)
    out = tmp_path / "rows.csv"
    return out, ["--walk", str(wp), "--mask", str(mp), "--db", str(db), "--books", "bk", "--out", str(out)]


def test_export_main_writes_every_walk_row(tmp_path, monkeypatch, capsys):
    seen = {}
    out, argv = export_argv(tmp_path, monkeypatch, seen)
    ex.main(argv)
    assert seen["db"] == str(tmp_path / "db") and seen["books"] == "bk"
    assert set(seen["walk"]) == set(seen["mask"]) == {1, 2, 3}
    assert ex.COLUMNS == o.COLUMNS
    d = o.load(out, expected_rows=3)
    assert d["mid"].tolist() == [1, 2, 3] and d["mkt"].tolist() == [False, True, False]
    assert not out.with_name(out.name + ".tmp").exists()
    printed = capsys.readouterr().out
    assert f"DB {tmp_path / 'db'} sha256 {ex.sha(tmp_path / 'db')}" in printed
    assert ex.sha(tmp_path / "db") == hashlib.sha256(b"fake db").hexdigest()
    with pytest.raises(SystemExit, match="唔覆寫"):
        ex.main(argv)


def test_export_interrupted_write_leaves_no_output(tmp_path, monkeypatch):
    out, argv = export_argv(tmp_path, monkeypatch, {})
    real = ex.csv.writer

    class Dies:
        def __init__(self, f):
            self.w, self.n = real(f), 0

        def writerow(self, row):
            self.n += 1
            if self.n == 3:                       # 標題＋第一場寫咗先斷
                raise KeyboardInterrupt
            self.w.writerow(row)

    monkeypatch.setattr(ex.csv, "writer", Dies)
    with pytest.raises(KeyboardInterrupt):
        ex.main(argv)
    assert not out.exists() and not out.with_name(out.name + ".tmp").exists()
    monkeypatch.setattr(ex.csv, "writer", real)
    out.with_name(out.name + ".tmp").write_text("上次殘檔")
    with pytest.raises(FileExistsError):
        ex.main(argv)                              # 殘 .tmp 唔會被靜靜覆寫或者刪走
    assert out.with_name(out.name + ".tmp").read_text() == "上次殘檔" and not out.exists()


# ---------- export.market：真配對函數（sources.py），合成 DB＋書價 ----------
PLAYERS = {1: "Holger Rune", 2: "Andrey Rublev", 3: "Casper Ruud", 4: "Taylor Fritz", 5: "Jannik Sinner",
           6: "Daniil Medvedev", 7: "Karen Khachanov", 8: "Tommy Paul", 9: "Hubert Hurkacz", 10: "Borna Coric"}
BOOK_HEADER = ("Winner", "Loser", "Tournament", "Location", "Date", "Surface", "Comment", "Round",
               "PSW", "PSL", "AvgW", "AvgL", "B365W", "B365L", "MaxW", "MaxL", "W1", "L1", "W2", "L2")


def _sources():
    pytest.importorskip("openpyxl")
    sys.path.insert(0, str(ex.ROOT / "tennis-wong-choi/src"))
    sys.path.insert(0, str(ex.HERE.parent / "tennis_market_20270101"))
    try:
        import sources
        from tennis_wc.model.market import devig  # noqa: F401
    except ImportError as exc:                    # 要喺 export.py 嘅環境跑先覆蓋到
        pytest.skip(f"export 環境唔齊：{exc}")
    return sources


def _abbr(pid):
    first, last = PLAYERS[pid].split()
    return f"{last} {first[0]}."


def market_fixture(tmp_path, s, db_dates=None):
    """回傳 walk、mask、db、books、預期。每場用唔同球員對，互不干擾。"""
    import sqlite3
    from openpyxl import Workbook

    def mid_for(p, q, subject, start):
        # 揀一個 match_id，令 gate.match_sides 嘅主體係 subject（方向由 match_id 指紋定）
        return next(m for m in range(start, start + 200) if s.gate.match_sides(m, p, q)[0] == subject)

    # (DB 主場 player_id, opponent_id, 主體, 贏家, 贏家價 PS/Avg/B365, 輸家價, has_v2, mask 雙方反轉)
    specs = [
        ("rev", 1, 2, 1, 1, (2.3, 2.1, 2.2), (1.8, 1.7, 1.8), "1", False),   # 主體 Rune：書價要反轉
        ("dir", 4, 3, 4, 3, (None, 1.5, 1.6), (None, 2.6, 2.4), "1", False),  # 主體 Fritz（書價第一位）；缺 PS 用 Avg
        ("nov2", 5, 6, 5, 5, (1.9, 1.9, 1.9), (2.0, 2.0, 2.0), "0", False),   # 缺 v2 → 唔配
        ("side", 7, 8, 7, 8, (1.9, 1.9, 1.9), (2.0, 2.0, 2.0), "1", True),    # mask 雙方同 DB 唔啱 → 身份唔配
        ("nopx", 9, 10, 9, 9, (None, None, 1.5), (None, None, 2.6), "1", False),  # 冇 PS／Avg → 缺價
    ]
    db = tmp_path / "copy.db"
    c = sqlite3.connect(str(db))
    c.executescript("""
      CREATE TABLE player_match_history(id,match_date,player_id,opponent_id,tour,surface,
        provider_match_id,raw_response_id,tournament_external_id,source_provider,round);
      CREATE TABLE players(id,name);
      CREATE TABLE tournaments(source_provider,external_id,name);
      INSERT INTO tournaments VALUES('src','e1','Monte Carlo');""")
    c.executemany("INSERT INTO players VALUES(?,?)", PLAYERS.items())
    walk, mask, ids, books = {}, {}, {}, []
    for n, (tag, p, q, subj, win, wpx, lpx, v2, flip) in enumerate(specs):
        mid = mid_for(p, q, subj, 1000 * (n + 1))
        ids[tag] = mid
        day = (db_dates or {}).get(tag, "2023-04-10")
        c.execute("INSERT INTO player_match_history VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (mid, day, p, q, "ATP", "clay", f"r{mid}", 1, "e1", "src", "F"))
        sides = s.gate.match_sides(mid, p, q)
        walk[mid] = dict(date="2023-04-10", y=int(sides[0] == win), a=0.0)
        mask[mid] = dict(v2=v2 == "1", sides=sides[::-1] if flip else sides)
        lose = q if win == p else p
        books.append((_abbr(win), _abbr(lose), "Monte Carlo Masters", "Monaco", datetime(2023, 4, 16), "Clay",
                      "Completed", "The Final", wpx[0], lpx[0], wpx[1], lpx[1], wpx[2], lpx[2],
                      wpx[2], lpx[2], 6, 3, 6, 2))
    c.commit()
    c.close()
    root = tmp_path / "books"
    (root / "books-2020-2025").mkdir(parents=True)
    for tour, rows in (("ATP", books), ("WTA", [])):
        wb = Workbook()
        wb.active.append(BOOK_HEADER)
        for r in rows:
            wb.active.append(r)
        wb.save(root / "books-2020-2025" / f"tennisdata_{tour.lower()}_2023.xlsx")
    return walk, mask, db, root, ids


def test_export_market_real_linkage(tmp_path):
    s = _sources()
    walk, mask, db, root, ids = market_fixture(tmp_path, s)
    out, info = ex.market(walk, mask, db, root)
    assert set(out) == {ids["rev"], ids["dir"]}                 # 缺 v2、身份唔啱、缺價都冇市場價
    assert info["identity_unmatched"] == 1                      # 只係 mask 雙方反轉嗰場
    fair = lambda mine, theirs: (1 / mine) / (1 / mine + 1 / theirs)
    # 主體 Rune（贏，PS 2.3 對 1.8）：書價要由 (Rublev, Rune) 反轉做主體方向
    assert walk[ids["rev"]]["y"] == 1 and abs(out[ids["rev"]][0] - fair(2.3, 1.8)) < 1e-12
    # 主體 Fritz（輸，缺 PS → Avg 2.6 對 1.5），方向唔使反轉
    assert walk[ids["dir"]]["y"] == 0 and abs(out[ids["dir"]][0] - fair(2.6, 1.5)) < 1e-12
    assert out[ids["rev"]][1] == out[ids["dir"]][1] == "2023-04-16"
    assert len(info["books"]) == 2


def test_export_market_settlement_conflict_stops(tmp_path):
    s = _sources()
    walk, mask, db, root, ids = market_fixture(tmp_path, s)
    walk[ids["rev"]]["y"] = 0
    with pytest.raises(SystemExit, match="賽果"):
        ex.market(walk, mask, db, root)


@pytest.mark.parametrize("bad", ["2024-02-01", "", "2023/04/10"])
def test_export_market_db_date_stops(tmp_path, bad):
    s = _sources()
    walk, mask, db, root, _ = market_fixture(tmp_path, s, db_dates={"nov2": bad})
    with pytest.raises(SystemExit, match="DB"):
        ex.market(walk, mask, db, root)


def test_export_never_calls_mixed_year_collect():
    text = Path(ex.__file__).read_text()
    assert ".collect(" not in text and ".sealed(" not in text
