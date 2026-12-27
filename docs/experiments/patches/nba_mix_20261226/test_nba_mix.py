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
    synth.write_legs(path, synth.legs(1, days=3, games=2, players=4, start="2026-10-21"))
    return path


def load(path, **kw):
    return data.load_legs([(path, "dev")], **kw)


# --- 判決：冇信號唔報、有信號捉到 ------------------------------------------------
def test_blend_no_signal_false_positive_rate():
    assert sum(run.verdict(blend.judge(synth.legs(s, **SMALL))[0], "blend")["chosen"] is not None for s in range(30)) <= 2


def test_blend_recalibration_gain_is_not_credited_to_new_model():
    results = [run.verdict(blend.judge(synth.legs(s, shift=.4, **SMALL))[0], "blend") for s in range(12)]
    assert sum(r["chosen"] is not None for r in results) <= 1
    assert sum(r["candidates"]["market_new"]["vs_p_ms4"]["ci_family"][1] < 0 and r["candidates"]["market_new"]["vs_same_without_new"]["ci_family"][1] >= 0 for r in results) >= 6


def test_blend_finds_planted_signal():
    results = [run.verdict(blend.judge(synth.legs(s, signal=1, spread=.6, **SMALL))[0], "blend") for s in range(10)]
    assert sum(r["chosen"] in blend.REFERENCE for r in results) >= 9


def sgm_run(seed, days=36, **kw):
    d = synth.legs(seed, days=days, games=6, players=10, lines=(0.0,), **kw)
    p = blend.walk(d, ["market_s4_new"])[0]["market_s4_new"]
    return d, p, synth.quotes(d, [d["p_ms4"], p])


def test_sgm_no_signal_false_positive_rate():
    results = [run.verdict(sgm.compare(*sgm_run(s)), "sgm") for s in range(20)]
    assert all(r["every_game"]["pairs"] >= sgm.MIN_PAIRS for r in results)
    assert sum(r["verdict"].startswith("有") for r in results) <= 3


def test_sgm_finds_planted_signal():
    results = [run.verdict(sgm.compare(*sgm_run(s, signal=1.0, spread=1.0)), "sgm") for s in range(6)]
    assert sum(r["verdict"].startswith("有") for r in results) >= 5


def test_too_few_days_is_not_judged():
    r, _ = blend.judge(synth.legs(1, days=16, games=4, players=8, lines=(.8, -.8), signal=1, spread=.8))
    run.verdict(r, "blend")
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
    assert empty["counts"]["new：冇報價"] == empty["counts"]["場次"] and "探索統計" in empty["verdict"]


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
    synth.write_legs(dev, synth.legs(1, days=27, start="2026-11-04", **kw))
    synth.write_legs(dec, synth.legs(2, days=16, start="2026-12-01", **kw))
    monkeypatch.setattr(run, "REGISTERED", {**run.REGISTERED, "dev_legs_sha256": data.sha(dev), "columns": {}, "eval_from": "2026-11-14"})
    assert run.main(["blend", "--legs", str(dev), "--out", str(out)]) == 0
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
    synth.write_legs(dev, synth.legs(1, days=27, start="2026-11-04", games=4, players=8, lines=(.8, -.8)))
    synth.write_legs(dec, synth.legs(2, days=16, games=4, players=8, lines=(.8, -.8), start="2026-12-01"))
    monkeypatch.setattr(run, "REGISTERED", {**run.REGISTERED, "dev_legs_sha256": data.sha(dev), "columns": {}, "eval_from": "2026-11-14"})
    assert run.main(["blend", "--legs", str(dev), "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert r["chosen"] is None
    out.write_text(json.dumps({**r, "chosen": "market_new"}))
    assert run.main(["confirm", "--dev-result", str(out), "--legs", str(dev), "--legs-dec", str(dec),
                     "--open-december-once", "--approval", "測試"]) == 2
    assert not (control / "learning").exists()


def test_the_repo_copy_is_not_registered():
    assert run.REGISTERED["dev_legs_sha256"] is None and run.REGISTERED["eval_from"] == "2026-11-11"


def test_sgm_command_end_to_end(tmp_path):
    d, _, book = sgm_run(4, days=24, start="2026-11-04")
    synth.write_legs(tmp_path / "d.csv", d)
    synth.write_quotes(tmp_path / "q.csv", book)
    out = tmp_path / "o.json"
    assert run.main(["sgm", "--legs", str(tmp_path / "d.csv"), "--quotes", str(tmp_path / "q.csv"),
                     "--candidate", "market_s4_new", "--eval-from", "2026-11-21", "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert r["counts"]["場次"] == 7 * 6 == r["every_game"]["pairs"] and r["one_a_night"]["days"] == 7
    assert set(r["every_game"]["arms"]["new"]["roi"]) == {"plain", "refund", "bonus_bet"} == set(r["formulas"])


def test_synthetic_draw_preserves_voids():
    import mix_synth
    d = mix_synth.legs(1, days=1, games=1, players=2)
    d['outcome'][:] = 'void'
    out = mix_synth.draw(d, 0, np.random.default_rng(1))
    assert (out['outcome'] == 'void').all()


@pytest.mark.parametrize('outcome,minutes', [('void', ''), ('void', '30'), ('void', '-1'), ('hit', 'inf')])
def test_invalid_actual_minutes_rejected(small, outcome, minutes):
    edit(small, lambda rows: rows[0].update(outcome=outcome, minutes_actual=minutes))
    with pytest.raises(data.InputError):
        load(small, sgm=True)


def test_dev_start_and_21_hour_window(small):
    with pytest.raises(data.InputError):
        data._gate('2026-09-15', '2026-09-15T11:00:00+10:00', 'dev', 'test')
    assert len(load(small)[0]['date']) > 0
    edit(small, lambda rows: rows[0].update(decision_at=rows[0]['tip_at']))
    # A decision one minute before tip is still outside the registered preceding-evening window.
    from datetime import datetime, timedelta
    edit(small, lambda rows: rows[0].update(decision_at=(datetime.fromisoformat(rows[0]['tip_at']) - timedelta(minutes=1)).isoformat(),
                                            inputs_asof=(datetime.fromisoformat(rows[0]['tip_at']) - timedelta(minutes=2)).isoformat()))
    with pytest.raises(data.InputError):
        load(small)


def test_fingerprint_covers_sgm_dependencies(monkeypatch):
    original = Path.read_bytes
    seen = set()
    def record(path):
        seen.add(path.name)
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', record)
    data.code_sha()
    assert {'nba_bonus_sgm.py', 'books.py', 'joint.py', 'legs.py'} <= seen


def test_synthetic_void_has_zero_minutes():
    d = synth.legs(1, days=1, games=1, players=2)
    d['outcome'][0] = 'void'
    out = synth.draw(d, 0, np.random.default_rng(2))
    assert out['minutes_actual'][0] == 0


def test_reject_unregistered_tolerance_and_quote_window(small):
    with pytest.raises(data.InputError):
        load(small, tolerance=float('nan'))
    with pytest.raises(data.InputError):
        load(small, tolerance=.1)
    with pytest.raises(data.InputError):
        sgm.compare({}, [], {}, within_minutes=120)


def test_four_leg_sgm_cannot_produce_registered_verdict(tmp_path):
    d, _, book = sgm_run(4, days=24, start="2026-11-04")
    synth.write_legs(tmp_path / "d.csv", d)
    synth.write_quotes(tmp_path / "q.csv", book)
    out = tmp_path / "out.json"
    assert run.main(["sgm", "--legs", str(tmp_path / "d.csv"), "--quotes", str(tmp_path / "q.csv"),
                     "--candidate", "market_s4_new", "--eval-from", "2026-11-21",
                     "--legs-per-ticket", "4", "--out", str(out)]) == 2
    assert not out.exists()


def test_registered_sgm_rejects_four_legs_at_core():
    with pytest.raises(data.InputError):
        sgm.compare({}, None, {}, legs=4)


def test_confirmation_keeps_primary_when_side_report_fails(passed, monkeypatch, tmp_path):
    quotes = tmp_path / 'quotes.csv'
    quotes.write_text(','.join(data.QUOTES) + '\n')
    output = tmp_path / 'confirmation.json'
    monkeypatch.setattr(sgm, 'load_quotes', lambda *a, **kw: (_ for _ in ()).throw(data.InputError('冇報價')))
    args = passed['base'] + ['--open-december-once', '--approval', '測試', '--quotes-dec', str(quotes), '--out', str(output)]
    assert run.main(args) == 0
    result = json.loads(output.read_text())
    assert result['verdict'] == '過關' and '冇報價' in result['sgm_error']


def test_default_development_start_is_registered(monkeypatch, tmp_path):
    source = tmp_path / 'dev.csv'
    synth.write_legs(source, synth.legs(7, days=15, start='2026-11-04'))
    output = tmp_path / 'out.json'
    assert run.main(['blend', '--legs', str(source), '--out', str(output)]) == 0
    assert json.loads(output.read_text())['eval_from_arg'] == run.REGISTERED['eval_from']


@pytest.mark.parametrize('start,minutes,formal', [('2026-11-11', 90, True), ('2026-11-04', 90, False),
                                                  ('2026-11-11', 20, False)])
def test_unregistered_settings_never_issue_formal_verdict(monkeypatch, tmp_path, start, minutes, formal):
    source = tmp_path / 'input.csv'
    source.write_text('synthetic')
    monkeypatch.setitem(run.REGISTERED, 'dev_legs_sha256', data.sha(source))
    monkeypatch.setitem(run.REGISTERED, 'columns', {})
    monkeypatch.setattr(data, 'load_legs', lambda *a, **k: ({}, {}))
    monkeypatch.setattr(data, 'code_sha', lambda: 'code')
    row = {'vs_p_ms4': {'ci_family': [-2, -1], 'delta': -1},
           'vs_same_without_new': {'ci_family': [-2, -1]}}
    monkeypatch.setattr(blend, 'judge', lambda *a: ({'eval_from': '2026-11-11', 'days': 20,
                                                     'candidates': {'market_new': dict(row)}}, None))
    monkeypatch.setattr(sgm, 'load_quotes', lambda *a: {})
    monkeypatch.setattr(run, 'run_sgm', lambda *a: {'every_game': {'pairs': 1000, 'days': 30,
                     'new_minus_current': {'plain': {'ci95': [1, 2]}}}, 'eval_from': '2026-11-11'})
    for command in ('blend', 'sgm'):
        out = tmp_path / (command + '.json')
        args = [command, '--legs', str(source), '--eval-from', start, '--out', str(out)]
        if command == 'sgm':
            args += ['--quotes', str(source), '--candidate', 'market_new', '--quote-within-minutes', str(minutes)]
        assert run.main(args) == 0
        result = json.loads(out.read_text())
        expected_formal = formal or (command == 'blend' and start == '2026-11-11')
        assert ('探索統計' not in result['verdict']) == expected_formal
        if not expected_formal and command == 'blend':
            assert 'chosen' not in result and 'passes' not in result['candidates']['market_new']


def test_synthetic_power_default_command(capsys):
    assert run.main(['power', '--seeds', '1', '--signal', '0']) == 0
    assert json.loads(capsys.readouterr().out)['source'] == '全合成'


def test_confirmation_uses_single_verified_dev_copy(passed, monkeypatch):
    original = data.load_legs
    paths = []
    def load_and_replace(files, **kwargs):
        paths.append(files[0][0])
        loaded = original(files, **kwargs)
        if len(paths) == 1:
            passed['dev'].write_text('replaced')
        return loaded
    monkeypatch.setattr(data, 'load_legs', load_and_replace)
    assert run.main(passed['base'] + ['--open-december-once', '--approval', '測試']) == 0
    assert len(paths) >= 2 and len(set(map(str, paths))) == 1 and str(paths[0]) != str(passed['dev'])


def test_csv_error_in_side_report_is_recorded(passed, monkeypatch, tmp_path):
    import csv
    monkeypatch.setattr(sgm, 'load_quotes', lambda *a: (_ for _ in ()).throw(csv.Error('截斷')))
    output = tmp_path / 'out.json'
    quotes = tmp_path / 'quotes.csv'
    quotes.write_text('synthetic')
    assert run.main(passed['base'] + ['--open-december-once', '--approval', '測試',
                                     '--quotes-dec', str(quotes), '--out', str(output)]) == 0
    assert '截斷' in json.loads(output.read_text())['sgm_error']
    primary = passed['record'].with_suffix('.primary.json')
    assert primary.exists() and primary.with_suffix('.sgm-error.json').exists()


def test_unregistered_development_file_has_no_formal_verdict(monkeypatch, tmp_path):
    source = tmp_path / 'dev.csv'
    synth.write_legs(source, synth.legs(7, days=15, start='2026-11-04'))
    out = tmp_path / 'out.json'
    monkeypatch.setitem(run.REGISTERED, 'dev_legs_sha256', 'different')
    monkeypatch.setitem(run.REGISTERED, 'columns', {})
    assert run.main(['blend', '--legs', str(source), '--out', str(out)]) == 0
    result = json.loads(out.read_text())
    assert '探索統計' in result['verdict'] and 'chosen' not in result


def test_core_unregistered_parameters_have_no_formal_verdict():
    d = synth.legs(7, days=15, start='2026-11-04')
    result, _ = blend.judge(d, start='2026-11-04')
    assert '探索統計' in result['verdict'] and 'chosen' not in result
    assert all('passes' not in c for c in result['candidates'].values())
    d, pred, quotes = sgm_run(7)
    result = sgm.compare(d, pred, quotes, within_minutes=20)
    assert '探索統計' in result['verdict']


def test_default_core_results_are_exploratory():
    d = synth.legs(1, days=27, start='2026-11-04', games=4, players=10, lines=(.8, -.8), signal=1, spread=.7)
    for only in (None, 'market_new'):
        result, _ = blend.judge(d, only=only)
        assert '探索' in result['verdict'] and 'chosen' not in result
        assert all('passes' not in row and 'reading' not in row for row in result['candidates'].values())
    d, pred, quotes = sgm_run(1)
    assert '探索' in sgm.compare(d, pred, quotes)['verdict']


def test_late_actual_start_is_exploratory(tmp_path, monkeypatch):
    source = tmp_path / 'dev.csv'
    synth.write_legs(source, synth.legs(1, days=27, start='2026-11-04', games=4, players=10, lines=(.8, -.8), signal=1, spread=.7))
    monkeypatch.setattr(run, 'REGISTERED', {**run.REGISTERED, 'dev_legs_sha256': data.sha(source), 'columns': {}})
    output = tmp_path / 'out.json'
    assert run.main(['blend', '--legs', str(source), '--out', str(output)]) == 0
    result = json.loads(output.read_text())
    assert result['eval_from'] == '2026-11-14' and '探索' in result['verdict'] and 'chosen' not in result


def test_development_snapshot_survives_source_replacement(tmp_path, monkeypatch):
    source = tmp_path / 'dev.csv'
    synth.write_legs(source, synth.legs(1, days=27, start='2026-11-04', games=4, players=10, lines=(.8, -.8), signal=1, spread=.7))
    original_hash = data.sha(source)
    monkeypatch.setattr(run, 'REGISTERED', {**run.REGISTERED, 'dev_legs_sha256': original_hash, 'columns': {}, 'eval_from': '2026-11-14'})
    load_original = data.load_legs
    def replace_after_load(*args, **kwargs):
        loaded = load_original(*args, **kwargs)
        source.write_text('replaced')
        return loaded
    monkeypatch.setattr(data, 'load_legs', replace_after_load)
    output = tmp_path / 'out.json'
    assert run.main(['blend', '--legs', str(source), '--out', str(output)]) == 0
    result = json.loads(output.read_text())
    assert result['legs_sha'] == original_hash and result['verdict'] == '過關'


def test_power_with_dev_file_and_nonregistered_start(small, capsys):
    # Need enough training days for a power draw.
    synth.write_legs(small, synth.legs(1, days=27, start='2026-11-04', games=4, players=8, lines=(.8, -.8)))
    assert run.main(['power', '--legs', str(small), '--eval-from', '2026-11-12', '--seeds', '1', '--signal', '0']) == 0
    assert json.loads(capsys.readouterr().out)['seeds'] == 1


def test_simulation_uses_numeric_thresholds():
    import simulate
    assert isinstance(simulate.one_blend((0, {}))[0], bool)
    assert simulate.one_sgm((0, {"signal": 1.0, "spread": 1.0}))[0]


def test_sgm_actual_start_after_warmup():
    d, pred, book = sgm_run(0, days=20, start="2026-11-04", signal=1, spread=1)
    result = sgm.compare(d, pred, book, start="2026-11-11")
    assert result["eval_from"] > "2026-11-11"


def test_confirmation_snapshot_bytes_match_record(tmp_path, monkeypatch):
    control = tmp_path / "control"
    control.mkdir()
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(control))
    source = tmp_path / "synthetic.csv"
    source.write_text("original")
    target = tmp_path / "snapshot.csv"
    record = data.open_december("synthetic", [source], snapshots={source: target})
    source.write_text("replacement")
    assert target.read_text() == "original"
    assert json.loads(record.read_text())["files"][str(source)] == data.sha(target)


def test_sgm_delayed_actual_start_is_exploratory(tmp_path, monkeypatch):
    source = tmp_path / "input.csv"
    source.write_text("synthetic")
    monkeypatch.setattr(run, "REGISTERED", {**run.REGISTERED, "dev_legs_sha256": data.sha(source), "columns": {}})
    monkeypatch.setattr(data, "load_legs", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(data, "code_sha", lambda: "code")
    row = {"vs_p_ms4": {"ci_family": [-2, -1], "delta": -1}, "vs_same_without_new": {"ci_family": [-2, -1]}}
    monkeypatch.setattr(blend, "judge", lambda *a: ({"eval_from": "2026-11-11", "days": 20, "candidates": {"market_new": row}}, None))
    monkeypatch.setattr(sgm, "load_quotes", lambda *a: {})
    monkeypatch.setattr(run, "run_sgm", lambda *a: {"eval_from": "2026-11-13", "every_game": {"pairs": 1000, "days": 30, "new_minus_current": {"plain": {"ci95": [1, 2]}}}})
    output = tmp_path / "result.json"
    assert run.main(["sgm", "--legs", str(source), "--quotes", str(source), "--candidate", "market_new", "--out", str(output)]) == 0
    assert "探索" in json.loads(output.read_text())["verdict"]


def test_confirmation_uses_snapshot_after_source_replaced(passed, monkeypatch):
    original = data.open_december
    before = data.sha(passed['dec'])
    def open_and_replace(*args, **kwargs):
        record = original(*args, **kwargs)
        passed['dec'].write_text('replaced')
        return record
    monkeypatch.setattr(data, 'open_december', open_and_replace)
    assert run.main(passed['base'] + ['--open-december-once', '--approval', '測試']) == 0
    assert json.loads(passed['record'].read_text())['files'][str(passed['dec'])] == before


def test_confirmation_late_start_primary_is_exploratory(passed, monkeypatch, tmp_path):
    edit(passed['dec'], lambda rows: rows.__setitem__(slice(None), [r for r in rows if r['date'] != '2026-12-01']))
    output = tmp_path / 'late.json'
    assert run.main(passed['base'] + ['--open-december-once', '--approval', '測試', '--out', str(output)]) == 0
    for path in (output, passed['record'].with_suffix('.primary.json')):
        result = json.loads(path.read_text())
        assert result['eval_from'] == '2026-12-02' and '探索' in result['verdict'] and 'chosen' not in result


def test_confirmation_quotes_frozen_at_open(passed, monkeypatch, tmp_path):
    quotes = tmp_path / 'quotes.csv'
    quotes.write_text('original')
    before = data.sha(quotes)
    original = data.open_december
    def replace_after_open(*args, **kwargs):
        record = original(*args, **kwargs)
        quotes.write_text('replacement')
        return record
    monkeypatch.setattr(data, 'open_december', replace_after_open)
    monkeypatch.setattr(sgm, 'load_quotes', lambda files: {'contents': Path(files[0][0]).read_text()})
    def side(d, book, *args):
        assert book['contents'] == 'original'
        return {'eval_from': '2026-12-02'}
    monkeypatch.setattr(run, 'run_sgm', side)
    output = tmp_path / 'out.json'
    assert run.main(passed['base'] + ['--open-december-once', '--approval', '測試', '--quotes-dec', str(quotes), '--out', str(output)]) == 0
    assert json.loads(passed['record'].read_text())['files'][str(quotes)] == before
    assert json.loads(output.read_text())['sgm_quotes_sha'] == before


def test_confirmation_missing_quotes_keeps_primary(passed, tmp_path):
    quotes = tmp_path / 'missing.csv'
    output = tmp_path / 'out.json'
    assert run.main(passed['base'] + ['--open-december-once', '--approval', '測試', '--quotes-dec', str(quotes), '--out', str(output)]) == 0
    assert 'sgm_error' in json.loads(output.read_text())
    assert json.loads(passed['record'].read_text())['file_errors'][str(quotes)]
    assert passed['record'].with_suffix('.primary.json').exists()
