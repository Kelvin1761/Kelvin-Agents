import csv
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mix_blend as blend  # noqa: E402
import mix_data as data  # noqa: E402
import mix_sgm as sgm  # noqa: E402
import mix_synth as synth  # noqa: E402
import run  # noqa: E402

SMALL = dict(days=30, games=4, players=8, lines=(.8, -.8))


def edit(path, change):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    rows = change(rows) or rows
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)


@pytest.fixture
def small(tmp_path):
    path = tmp_path / "dev.csv"
    synth.write_legs(path, synth.legs(1, days=3, games=2, players=4))
    return path


def load(path, **kw):
    return data.load_legs([(path, "dev")], **kw)


# --- 判決：冇信號唔報、有信號捉到 ------------------------------------------------
def test_blend_no_signal_false_positive_rate():
    assert sum(blend.judge(synth.legs(s, **SMALL))[0]["chosen"] is not None for s in range(30)) <= 2


def test_blend_recalibration_gain_is_not_credited_to_new_model():
    results = [blend.judge(synth.legs(s, shift=.4, **SMALL))[0] for s in range(12)]
    assert sum(r["chosen"] is not None for r in results) <= 1
    assert sum(r["candidates"]["market_new"]["reading"].startswith("好過正式機率，但") for r in results) >= 6


def test_blend_finds_planted_signal():
    results = [blend.judge(synth.legs(s, signal=1, spread=.6, **SMALL))[0] for s in range(10)]
    assert sum(r["chosen"] in blend.REFERENCE for r in results) >= 9


def sgm_run(seed, days=36, **kw):
    d = synth.legs(seed, days=days, games=6, players=10, lines=(0.0,), **kw)
    p = blend.walk(d, ["market_s4_new"])[0]["market_s4_new"]
    return d, p, synth.quotes(d, [d["p_ms4"], p])


def test_sgm_no_signal_false_positive_rate():
    results = [sgm.compare(*sgm_run(s)) for s in range(20)]
    assert all(r["every_game"]["pairs"] >= sgm.MIN_PAIRS for r in results)
    assert sum(r["verdict"].startswith("有") for r in results) <= 3


def test_sgm_finds_planted_signal():
    results = [sgm.compare(*sgm_run(s, signal=1.0, spread=1.0)) for s in range(6)]
    assert sum(r["verdict"].startswith("有") for r in results) >= 5


def test_too_few_days_is_not_judged():
    r, _ = blend.judge(synth.legs(1, days=16, games=4, players=8, lines=(.8, -.8), signal=1, spread=.8))
    assert r["chosen"] is None and "樣本唔夠" in r["verdict"]


# --- 未來資料 -------------------------------------------------------------------
def test_same_day_and_future_results_cannot_change_prediction():
    d = synth.legs(3, days=16, games=3, players=8)
    names = list(blend.CANDIDATES) + ["by_stat_no_new"]
    before, _, _ = blend.walk(d, names)
    cut = sorted(set(d["date"]))[13]
    later = d["date"] >= cut
    after, _, _ = blend.walk(dict(d, y=np.where(later, 1 - d["y"], d["y"])), names)
    for n in names:
        np.testing.assert_array_equal(before[n][d["date"] <= cut], after[n][d["date"] <= cut])
        assert not np.array_equal(before[n][d["date"] > cut], after[n][d["date"] > cut])


def test_late_settled_result_is_not_used_for_fitting():
    d = synth.legs(3, days=14, games=3, players=8)
    days = sorted(set(d["date"]))
    late = (d["date"] == days[5]) & (d["game"] == "G0")
    d["settled_at"] = np.where(late, d["settled_at"].max() + 1, d["settled_at"])
    before, _, count = blend.walk(d, ["market_s4"])
    after, _, _ = blend.walk(dict(d, y=np.where(late, 1 - d["y"], d["y"])), ["market_s4"])
    np.testing.assert_array_equal(before["market_s4"], after["market_s4"])
    assert count == late.sum()


@pytest.mark.parametrize("column,value", [("inputs_asof", "tip_at"), ("decision_at", "tip_at"), ("settled_at", "decision_at")])
def test_bad_time_order_stops_the_run(small, column, value):
    edit(small, lambda rows: rows[4].update({column: rows[4][value]}))
    with pytest.raises(data.InputError, match="時間次序"):
        load(small)


def test_sgm_correlation_uses_only_earlier_settled_days():
    d, p, book = sgm_run(2, days=24)
    days = sorted(set(d["date"]))
    cut, slow = days[20], d["date"] == days[12]      # 第 12 日嘅結果好遲先有
    d["settled_at"] = np.where(slow, d["settled_at"].max() + 1, d["settled_at"])
    later = (d["date"] >= cut) | slow
    changed = dict(d, minutes_actual=np.where(later, 5.0, d["minutes_actual"]))
    a, b = (sgm.compare(x, p, {k: v for k, v in book.items() if k[0] <= cut}) for x in (d, changed))
    assert a["every_game"] == b["every_game"]


# --- 壞輸入要出聲 -----------------------------------------------------------------
@pytest.mark.parametrize("change,message", [
    (lambda r: r[0].update(p_new=""), "缺 p_new 1 行"),
    (lambda r: r[0].update(price=""), "缺 price 1 行"),
    (lambda r: r[0].update(p_new="nan"), "超出範圍"),
    (lambda r: r + [r[0]], "重複行 1 行"),
    (lambda r: r[0].update(p_ms4="0.5"), "p_ms4 同現行正式公式對唔上"),
    (lambda r: r[0].update(outcome="pending"), "唔認得"),
    (lambda r: r[0].update(tip_at="2026-10-01T00:00:00"), "帶時區"),
    (lambda r: r[0].update(date="1/10/2026"), "YYYY-MM-DD"),
])
def test_bad_rows_stop_the_run(small, change, message):
    edit(small, change)
    with pytest.raises(data.InputError, match=message):
        load(small)


def test_pregame_exclusions_are_counted_by_reason(small):
    edit(small, lambda r: r[0].update(exclude_reason="冇 M3 輸入", p_s4="", p_ms4=""))
    d, counts = load(small)
    assert counts["賽前剔走"] == {"冇 M3 輸入": 1} and counts["可用"] == counts["讀入"] - 1 == len(d["y"])


def test_columns_come_from_arguments(small, tmp_path):
    text = small.read_text(encoding="utf-8").replace("p_new", "m", 1)
    small.write_text(text, encoding="utf-8")
    with pytest.raises(data.InputError, match="缺欄"):
        load(small)
    assert len(load(small, columns={"p_new": "m"})[0]["y"])


# --- SGM 報價同計數 --------------------------------------------------------------
def test_no_quote_is_excluded_and_counted_never_priced():
    d, p, book = sgm_run(1, days=24)
    full = sgm.compare(d, p, book)["every_game"]["pairs"]
    key = sorted(k for k in book if k[0] > sorted(set(d["date"]))[18])[0]
    r = sgm.compare(d, p, {k: v for k, v in book.items() if k != key})
    assert r["every_game"]["pairs"] == full - 1 and {u["legs"] for u in r["unquoted"]} == {key[2]}
    empty = sgm.compare(d, p, {})
    assert empty["every_game"] == {"pairs": 0, "days": 0, "same_ticket": 0, "arms": {}, "new_minus_current": {}}
    assert empty["counts"]["new：冇報價"] == empty["counts"]["場次"] and empty["verdict"] == "樣本唔夠，唔判"


def test_quote_must_be_after_decision_before_tip_and_unambiguous():
    k, find = ("d", "g", "t"), lambda rows: sgm.find_quote({k: rows}, k, 1000, 9000, 90)
    assert find([(1200, 9000, "ok", 3.0), (1100, 9000, "ok", 2.5), (900, 9000, "ok", 9.0)]) == (2.5, None)
    for bad in ((900, 9000, "ok", 2.0), (9000, 9000, "ok", 2.0), (6500, 9000, "ok", 2.0), (1100, 9000, "error", np.nan)):
        assert find([bad])[0] is None
    # 第一個有效價低過 2 倍就定案：唔入配對，亦唔等之後嘅靚價
    assert find([(1100, 9000, "ok", 1.8), (1200, 9000, "ok", 2.4)]) == (None, "報價低過 2 倍")
    with pytest.raises(data.InputError, match="兩個唔同報價"):
        find([(1100, 9000, "ok", 2.5), (1100, 9000, "ok", 2.6)])


def test_nightly_pick_is_not_limited_to_games_both_arms_priced():
    d, p, book = sgm_run(1, days=24)
    day = sorted(set(d["date"]))[20]
    full = sgm.compare(d, p, book)
    only_new = [u for u in sgm.compare(d, p, {})["unquoted"] if u["date"] == day and u["arm"] == "current"][:-1]
    cut = {k: v for k, v in book.items() if (k[0], k[2]) not in {(u["date"], u["legs"]) for u in only_new}}
    r = sgm.compare(d, p, cut)          # 現行嗰邊當晚得返一場有價，新揀法照樣可以揀其他場
    assert r["one_a_night"]["days"] == full["one_a_night"]["days"] and r["every_game"]["pairs"] < full["every_game"]["pairs"]
    early = dict(d, tip_at=np.where((d["date"] == day) & (d["game"] == "G0"), d["decision_at"] + 3600, d["tip_at"]))
    moved = {k: [(q, q + 3000, s, x) for q, _, s, x in v] if k[:2] == (day, "G0") else v for k, v in book.items()}
    r = sgm.compare(early, p, moved)
    assert r["counts"]["每晚一張：冇共同截止"] == 1 and r["one_a_night"]["days"] == full["one_a_night"]["days"] - 1


def test_three_money_views_are_separate():
    assert sgm._money("win", 3.0) == {"plain": 2.0, "refund": 2.0, "bonus_bet": 2.0}
    assert sgm._money("one_miss", 3.0) == {"plain": -1, "refund": pytest.approx(-.3), "bonus_bet": 0.0}
    assert sgm._money("loss", 3.0) == {"plain": -1, "refund": -1, "bonus_bet": 0.0}
    assert set(sgm._money("void", 3.0).values()) == {0.0}


def test_void_leg_stays_in_the_pool_and_refunds_the_ticket():
    d, p, book = sgm_run(1, days=24)
    d = dict(d, outcome=np.where(d["date"] == sorted(set(d["date"]))[20], "void", d["outcome"]))
    r = sgm.compare(d, p, book)["every_game"]
    assert r["arms"]["new"]["void"] == r["arms"]["current"]["void"] == 6


def test_joint_probability_counts_shared_player_and_minutes():
    d = synth.legs(5, days=40, games=6, players=10, lines=(0.0,))
    m = [sgm._day_moments(d, d["truth"], np.flatnonzero(d["date"] == x)) for x in sorted(set(d["date"]))]
    c = sgm.correlation({k: sum(x[k] for x in m) for k in m[0]})
    assert np.allclose(np.abs(c["load"]), np.sqrt(.2), atol=.12)      # 合成設定：上陣時間佔兩成
    leg = lambda player, stat, team="A": type("L", (), dict(player=player, stat=stat, team=team, p_final=.6))()  # noqa: E731
    same = sgm.joint([leg("a", "PTS"), leg("a", "REB")], c)[0]
    apart = sgm.joint([leg("a", "PTS"), leg("b", "REB", "B")], c)[0]
    assert same > apart + .015 and apart == pytest.approx(.36, abs=.025)


# --- 12 月 ---------------------------------------------------------------------
def test_december_is_refused_before_other_columns_are_read(small):
    edit(small, lambda r: r[0].update(date="2026-12-05", tip_at="2026-12-05T00:00:00+00:00", price="唔係數字", outcome="秘密"))
    with pytest.raises(data.DecemberLocked) as e:
        load(small)
    assert "秘密" not in str(e.value)


def test_december_game_labelled_november_is_refused(small):
    edit(small, lambda r: r[0].update(date="2026-11-30", tip_at="2026-12-05T00:00:00+00:00"))
    with pytest.raises(data.DecemberLocked):
        load(small)


def test_december_quotes_and_old_holdout_are_refused(tmp_path, small):
    book = {("2026-12-05", "G", "a~PTS~1|b~REB~2|c~AST~3"): [(1796428800, 1796432400, "ok", 3.0)]}
    synth.write_quotes(tmp_path / "q.csv", book)
    with pytest.raises(data.DecemberLocked):
        sgm.load_quotes([(tmp_path / "q.csv", "dev")])
    edit(small, lambda r: r[0].update(date="2026-11-02", tip_at="2026-11-02T00:00:00+00:00"))
    with pytest.raises(data.InputError, match="留底日"):
        load(small)


@pytest.fixture
def passed(tmp_path, monkeypatch, capsys):
    control = tmp_path / "control"
    control.mkdir()
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(control))
    kw = dict(games=4, players=10, lines=(.8, -.8), signal=1, spread=.7)
    dev, dec, out = tmp_path / "dev.csv", tmp_path / "dec.csv", tmp_path / "dev.json"
    synth.write_legs(dev, synth.legs(1, days=28, **kw))
    synth.write_legs(dec, synth.legs(2, days=16, start="2026-12-01", **kw))
    assert run.main(["blend", "--legs", str(dev), "--eval-from", "2026-10-12", "--out", str(out)]) == 0
    monkeypatch.setattr(run, "REGISTERED", {**run.REGISTERED, "eval_from": "2026-10-12", "dev_legs_sha256": data.sha(dev), "columns": {}})
    assert json.loads(out.read_text())["chosen"]
    base = ["confirm", "--dev-result", str(out), "--legs", str(dev), "--legs-dec", str(dec)]
    return dict(dev=dev, dec=dec, out=out, base=base, record=control / "learning/holdout_opens/nba-2026-12.json")


def test_december_opens_once_only(passed, capsys):
    opened = passed["base"] + ["--open-december-once", "--approval", "測試"]
    assert run.main(passed["base"]) == 2 and run.main(opened[:-1] + [" "]) == 2
    assert not passed["record"].exists()
    assert run.main(opened + ["--out", str(passed["out"]) + ".dec"]) == 0
    result = json.loads(Path(str(passed["out"]) + ".dec").read_text())
    assert result["eval_from"] == "2026-12-01" and len(result["candidates"]) == 1 and result["verdict"] == "過關"
    assert json.loads(passed["record"].read_text())["approval"] == "測試"
    capsys.readouterr()
    assert run.main(opened) == 2
    said = capsys.readouterr()
    assert "已經開過" in said.err and not said.out


def test_crash_after_opening_still_counts_as_opened(passed):
    edit(passed["dec"], lambda r: r[0].update(price=""))
    opened = passed["base"] + ["--open-december-once", "--approval", "測試"]
    assert run.main(opened) == 2 and passed["record"].exists()


@pytest.mark.parametrize("spoil", ["dev_failed", "dev_changed", "code_changed", "other_winner", "other_start", "other_tolerance", "not_registered"])
def test_december_stays_shut_unless_the_frozen_dev_run_passed(passed, spoil, monkeypatch):
    r = json.loads(passed["out"].read_text())
    if spoil == "dev_changed":
        with passed["dev"].open("a") as f:
            f.write("\n")
    r.update({"dev_failed": {"chosen": None}, "code_changed": {"code_sha": "x"},
              "other_winner": {"chosen": next(n for n in blend.REFERENCE if n != r["chosen"])},
              "other_start": {"eval_from_arg": "2026-10-15"}, "other_tolerance": {"tolerance": .5}}.get(spoil, {}))
    if spoil == "not_registered":
        monkeypatch.setattr(run, "REGISTERED", {**run.REGISTERED, "dev_legs_sha256": None})
    passed["out"].write_text(json.dumps(r))
    assert run.main(passed["base"] + ["--open-december-once", "--approval", "測試"]) == 2
    assert not passed["record"].exists()


def test_a_failed_dev_run_cannot_be_edited_into_a_pass(tmp_path, monkeypatch, capsys):
    """開發段本身唔過，淨係改結果檔嘅 chosen：要由登記設定重算先擋得到。"""
    control = tmp_path / "control"
    control.mkdir()
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(control))
    dev, dec, out = tmp_path / "dev.csv", tmp_path / "dec.csv", tmp_path / "dev.json"
    synth.write_legs(dev, synth.legs(1, days=28, games=4, players=8, lines=(.8, -.8)))
    synth.write_legs(dec, synth.legs(2, days=16, games=4, players=8, lines=(.8, -.8), start="2026-12-01"))
    assert run.main(["blend", "--legs", str(dev), "--eval-from", "2026-10-12", "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert r["chosen"] is None
    out.write_text(json.dumps({**r, "chosen": "market_new"}))
    monkeypatch.setattr(run, "REGISTERED", {"eval_from": "2026-10-12", "tolerance": 1e-3, "legs_per_ticket": 3, "quote_within_minutes": 90,
                                            "dev_legs_sha256": data.sha(dev), "columns": {}}, raising=False)
    assert run.main(["confirm", "--dev-result", str(out), "--legs", str(dev), "--legs-dec", str(dec),
                     "--open-december-once", "--approval", "測試"]) == 2
    assert not (control / "learning").exists()


def test_the_repo_copy_is_not_registered():
    assert run.REGISTERED["dev_legs_sha256"] is None and run.REGISTERED["eval_from"] == "2026-11-11"


def test_sgm_command_end_to_end(tmp_path):
    d, _, book = sgm_run(4, days=24)
    synth.write_legs(tmp_path / "d.csv", d)
    synth.write_quotes(tmp_path / "q.csv", book)
    out = tmp_path / "o.json"
    assert run.main(["sgm", "--legs", str(tmp_path / "d.csv"), "--quotes", str(tmp_path / "q.csv"),
                     "--candidate", "market_s4_new", "--eval-from", "2026-10-18", "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert r["counts"]["場次"] == 7 * 6 == r["every_game"]["pairs"] and r["one_a_night"]["days"] == 7
    assert set(r["every_game"]["arms"]["new"]["roi"]) == {"plain", "refund", "bonus_bet"} == set(r["formulas"])
