"""K168 合成資料測試。冇真賠率、冇真賽果、冇網絡。"""
import copy
import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import k168
import power_k168 as simulate
from nba_daily_auto import nba_bonus_sgm

STATS = ("PTS", "REB", "AST", "FG3M")
COEF = {s: [0.0, 0.0, 1.0] for s in STATS}
A, B, F = "current", "new", "formal"


@pytest.fixture
def freeze():
    return {"candidate": "market_new", "coef": {"all": [0, 0, 0, 0, 0.0, 1.0]}, "model_version": "m1", "training_cutoff": "2026-11-30",
            "i240_evidence": "合成", "registered_on": "2027-01-10", "n_pairs": 6, "min_days": 60, "minimum_effect": .1,
            "code_sha": k168.code_sha()}


def leg(player, stat="PTS", line=10.0, price=1.3, team="A", **kw):
    return SimpleNamespace(**{**dict(player=player, team=team, stat=stat, line=line, price=price, p_c=.8, p_s=.8, p_s4=.8, p_final=.8,
                                     market=1 / price, availability="ok", flags=[], hit_l10=.9, hit_l5=1.0, l3_avg=20.0, avg=20.0,
                                     median=20.0, cov=.3, minutes_l10=30.0, live_formula="m3"), **kw})


def pmf(p, line=10):
    out = np.zeros(line + 1)
    out[line], out[0] = p, 1 - p
    return out.tolist()


def tip_of(day):
    return datetime.fromisoformat(f"{day}T00:00:00+00:00")       # 悉尼當日 11:00


def inputs(day="2027-01-12", game="G1", now=(.90, .85, .80, .70, .60), new=(.60, .70, .80, .85, .90), **kw):
    names = [f"P{i}" for i in range(len(now))]
    legs = [leg(n, team="A" if i % 2 else "B") for i, n in enumerate(names)]
    tip = tip_of(day)
    decision = tip - timedelta(hours=14)
    return {**dict(day=day, game=game, legs=legs, phase=None, frozen={(n, "pts", 10.0): p for n, p in zip(names, now)},
                   player_ids={n: f"id{n}" for n in names}, minutes={f"id{n}": 30 for n in names},
                   distributions={f"id{n}": {"PTS": pmf(p)} for n, p in zip(names, new)}, decision_at=decision.isoformat(), tip_at=tip.isoformat(),
                   sources={s: {"asof": (decision - timedelta(minutes=5)).isoformat(), "sha256": "a" * 64} for s in k168.SOURCES}), **kw}


def keys(ticket):
    return [x["player"] for x in ticket["legs"]]


def quote(seal, role, price, minutes=5):
    at = datetime.fromisoformat(seal["decision_at"]) + timedelta(minutes=minutes)
    return {"seal_sha": seal["sha"], "ticket": seal["tickets"][role]["id"], "received_at": at.isoformat(), "price": price}


def result(seal, missed=(), void=(), minutes=30.0):
    return {"seal_sha": seal["sha"], "settled_at": (datetime.fromisoformat(seal["tip_at"]) + timedelta(hours=4)).isoformat(),
            "outcomes": {c["key"]: "void" if c["player"] in void else "miss" if c["player"] in missed else "hit" for c in seal["candidates"]},
            "minutes": {c["player_id"]: minutes for c in seal["candidates"]}}


# --- 封印 ---
def test_only_the_probability_changes_between_the_arms(freeze):
    s = k168.seal_game(freeze, **inputs())
    assert keys(s["tickets"][A]) == keys(s["tickets"][F]) == ["P0", "P1", "P2"]
    assert keys(s["tickets"][B]) == ["P4", "P3", "P2"]
    assert [x["p"] for x in s["tickets"][B]["legs"]] == [.9, .85, .8]
    same = k168.seal_game(freeze, **inputs(new=(.90, .85, .80, .70, .60)))
    assert same["tickets"][A] == same["tickets"][B]


def test_a_missing_probability_never_borrows_the_other_arm(freeze, monkeypatch):
    kw = inputs()
    del kw["frozen"][("P3", "pts", 10.0)]            # 正式表缺一條：唔准靜靜用 leg.p_final
    with pytest.raises(k168.K168Error, match="頂上"):
        k168.seal_game(freeze, **kw)


def test_the_live_formula_behind_every_leg_is_kept(freeze):
    rows = season(freeze, 60)
    kw = inputs()
    kw["legs"][1].live_formula = "v2"
    assert {c["player"]: c["a_formula"] for c in k168.seal_game(freeze, **kw)["candidates"]}["P1"] == "v2"
    assert k168.evaluate(freeze, rows)["report_only"]["a_formula_of_chosen_legs"] == {"m3": 180}


def test_ties_and_rounding_are_the_same_for_both(freeze):
    s = k168.seal_game(freeze, **inputs(now=(.8,) * 5, new=(.80001, .80002, .80003, .80004, .79996)))
    assert s["tickets"][A]["id"] == s["tickets"][B]["id"]


def test_missing_new_model_leaves_both_shared_arms_but_not_the_formal_one(freeze):
    kw = inputs()
    del kw["distributions"]["idP0"]
    del kw["player_ids"]["P1"]
    s = k168.seal_game(freeze, **kw)
    assert keys(s["tickets"][F]) == ["P0", "P1", "P2"] and keys(s["tickets"][A]) == ["P2", "P3", "P4"]
    assert {(d["player"], d["reason"]) for d in s["dropped"]} == {("P0", "冇新模型預測"), ("P1", "冇球員 ID")}


def test_production_pool_and_limits_still_apply(freeze):
    kw = inputs()
    kw["legs"][4].cov = .9          # B 最想要嗰隻，但正式波動限制唔准
    assert "P4" not in keys(k168.seal_game(freeze, **kw)["tickets"][B])
    kw = inputs()
    for l in kw["legs"]:
        l.team = "A"
    assert k168.seal_game(freeze, **kw)["tickets"] == {F: None, A: None, B: None}      # 同隊得分最多兩腳


@pytest.mark.parametrize("change", [
    lambda k: k["sources"].pop("roster"),
    lambda k: k["sources"]["injuries"].update(asof=k["tip_at"]),
    lambda k: k["sources"]["injuries"].update(asof="2027-01-11T10:00:00"),
    lambda k: k.update(decision_at=k["tip_at"]),
    lambda k: k.update(day="2027-01-13"),
    lambda k: k["player_ids"].update(P1="idP0"),
    lambda k: k["distributions"]["idP0"].update(PTS=[.5, .6]),
])
def test_late_or_ambiguous_inputs_stop_the_seal(freeze, change):
    kw = inputs()
    change(kw)
    with pytest.raises(k168.K168Error):
        k168.seal_game(freeze, **kw)


def test_latest_source_time_is_recorded_not_just_the_odds_time(freeze):
    kw = inputs()
    late = datetime.fromisoformat(kw["decision_at"]) - timedelta(minutes=1)
    kw["sources"]["new_model_history"]["asof"] = late.isoformat()
    assert k168.seal_game(freeze, **kw)["inputs_asof"] == late.isoformat()


@pytest.mark.parametrize("day", ["2026-12-15", "2026-12-31", "2027-01-10"])
def test_december_and_pre_registration_games_are_refused(freeze, day):
    with pytest.raises(k168.K168Error, match="新賽事"):
        k168.seal_game(freeze, **inputs(day))


@pytest.mark.parametrize("change", [{"n_pairs": None}, {"candidate": "market_s4"}, {"i240_evidence": ""}, {"min_days": 15},
                                    {"registered_on": "2026-12-20"}, {"code_sha": "x"}, {"training_cutoff": "2027-02-01"}])
def test_unfinished_or_changed_registration_cannot_run(freeze, change):
    with pytest.raises(k168.K168Error):
        k168.check_freeze({**freeze, **change})


@pytest.mark.parametrize("name", ["market_new", "market_s4_new", "by_stat"])
def test_frozen_blend_is_the_same_formula_as_i240(freeze, name):
    rng, n = np.random.default_rng(1), 800
    d = {"stat": np.array(STATS * (n // 4)), "price": rng.uniform(1.1, 3, n), "p_s4": rng.uniform(.2, .9, n), "p_new": rng.uniform(.2, .9, n)}
    d["y"] = (rng.random(n) < .5).astype(float)
    expected, coef = k168.mix_blend.predict(d, d, name)
    got = [k168.blend({"candidate": name, "coef": coef}, *(d[c][i] for c in ("stat", "price", "p_s4", "p_new"))) for i in range(n)]
    assert np.allclose(got, expected, atol=2e-4)       # I240 印出嚟嘅係四位小數係數


def test_tail_counts_the_line_itself():
    assert k168.tail([.1, .2, .3, .4], 2) == pytest.approx(.7)


def test_snapshot_reader_matches_the_production_checks(tmp_path, monkeypatch):
    legs = [leg("P0")]
    monkeypatch.setattr(k168, "build_legs", lambda *a: (legs, None))
    report = tmp_path / "Game_G_Full_Analysis.md"
    report.write_text("x")
    side = {"report_sha256": hashlib.sha256(b"x").hexdigest(), "legs": [{"player": "P0", "market": "pts", "line": 10.0, "p_final": .8}]}
    for name, value in (("manifest.json", {"snapshot_role": "production"}), ("Sportsbet_Odds_G.json", {}),
                        ("nba_game_data_G.json", {"meta": {"season_phase": "REG"}}), (report.name + ".market_legs.json", side)):
        (tmp_path / name).write_text(json.dumps(value))
    assert k168.load_snapshot(tmp_path, "G") == (legs, {("P0", "pts", 10.0): .8}, "REG")
    legs[0].p_final = .7
    with pytest.raises(k168.K168Error, match="對唔上"):
        k168.load_snapshot(tmp_path, "G")


# --- 報價 ---
def test_same_ticket_is_asked_once_and_failures_do_not_block_the_other(freeze, tmp_path):
    s = k168.seal_game(freeze, **inputs())
    now, asked = datetime.fromisoformat(s["decision_at"]), []
    both = threading.Barrier(2, timeout=10)          # 唔係同時問就會等到爆

    def ask(legs):
        players = [x["player"] for x in legs]
        asked.append(players)
        if len(asked) <= 2:
            both.wait()
            if "P4" in players:
                raise TimeoutError
        return 2.5
    path = tmp_path / "q.jsonl"
    k168.quote_open(s, path, ask, lambda: now)
    assert sorted(asked) == [["P0", "P1", "P2"], ["P4", "P3", "P2"]]            # formal 同 current 係同一張
    before = path.read_text()
    quotes = k168.quote_open(s, path, ask, lambda: now + timedelta(minutes=30))
    assert len(asked) == 3 and path.read_text().startswith(before)
    assert k168.first_quote(s, quotes, s["tickets"][B])[:2] == ("ok", 2.5)
    k168.quote_open(s, path, ask, lambda: now + timedelta(minutes=40))
    assert len(asked) == 3


def test_first_valid_price_counts_even_when_a_better_one_comes_later(freeze):
    s = k168.seal_game(freeze, **inputs())
    t = s["tickets"][A]
    assert k168.first_quote(s, [quote(s, A, 9.0, 20), quote(s, A, 2.1, 5), quote(s, A, None, 1)], t)[:2] == ("ok", 2.1)
    assert k168.first_quote(s, [quote(s, A, 1.99, 5), quote(s, A, 2.4, 20)], t)[0] == "below_2"
    assert k168.first_quote(s, [quote(s, A, 3.0, -1), quote(s, A, 3.0, 91)], t)[0] == "quote_failed"
    assert k168.first_quote(s, [], None)[0] == "no_candidate"
    with pytest.raises(k168.K168Error):
        k168.first_quote(s, [{**quote(s, A, 3.0), "seal_sha": "x"}], t)


def test_no_question_is_asked_after_the_window(freeze, tmp_path):
    s = k168.seal_game(freeze, **inputs())
    late = datetime.fromisoformat(s["decision_at"]) + timedelta(minutes=91)
    assert k168.quote_open(s, tmp_path / "q", lambda legs: pytest.fail("過時"), lambda: late) == []


# --- 回報 ---
def test_three_payouts_stay_separate():
    assert k168.money("win", 3.0) == {"plain": 2.0, "refund": 2.0, "bonus_bet": 2.0}
    assert k168.money("one_miss", 3.0) == {"plain": -1, "refund": pytest.approx(-.3), "bonus_bet": 0.0}
    assert k168.money("loss", 3.0) == {"plain": -1, "refund": -1, "bonus_bet": 0.0}
    assert set(k168.money("void", 3.0).values()) == {0.0}
    v = k168.values(.4, .4, 3.0)
    assert (v["plain"], v["refund"], v["bonus_bet"]) == pytest.approx((.2, .48, .8))


@pytest.mark.parametrize("outcomes", [("hit",) * 3, ("hit", "miss", "hit"), ("miss", "miss", "hit"), ("void", "miss", "hit"), ("hit", "hit", None), ("void", None, "hit")])
def test_state_matches_the_production_settlement(outcomes, monkeypatch):
    monkeypatch.setattr(nba_bonus_sgm.nba_market_ledger, "_leg_key", lambda r: r["key"])
    ticket = {"legs": [{"key": str(i)} for i in range(3)]}
    rows = [{"row_type": "settlement", "key": str(i), "outcome": o} for i, o in enumerate(outcomes) if o]
    official = nba_bonus_sgm.settle_pick({**ticket, "game_tag": "", "target_date": ""}, rows)
    ours = k168.state(ticket, {"outcomes": {str(i): o for i, o in enumerate(outcomes) if o}})
    assert ours == {"won": "win", "one_miss": "one_miss", "lost": "loss", "void_refund": "void", "pending": "pending"}[official]


# --- 判決 ---
def season(freeze, days, missed=("P0",), price=2.5, games=1, **kw):
    rows, start = [], datetime(2027, 1, 11)
    for i in range(days):
        for g in range(games):
            s = k168.seal_game(freeze, **inputs(f"{start + timedelta(days=i):%Y-%m-%d}", f"G{g}", **kw))
            rows.append({"seal": s, "quotes": [quote(s, a, price) for a in (A, B)], "result": result(s, missed)})
    return rows


def test_verdict_needs_both_counts_and_ignores_later_games(freeze):
    rows = season(freeze, 62)
    early = k168.evaluate(freeze, rows[:59])
    assert early["verdict"] is None and set(early) == {"verdict", "why", "progress"} and early["progress"]["pairs"] == 59
    out = k168.evaluate(freeze, rows)
    assert out["judged_to"] == rows[59]["seal"]["date"] and out["verdict"] == "支持新揀法"
    assert out["primary_plain_new_minus_current"] == {"mean": 2.5, "ci95": [2.5, 2.5], "days": 60, "n": 60}
    assert k168.evaluate({**freeze, "n_pairs": 61}, [{**r, "seal": reseal(r["seal"], {**freeze, "n_pairs": 61})} | rebind(r, {**freeze, "n_pairs": 61}) for r in rows])["judged_to"] == rows[60]["seal"]["date"]
    assert k168.evaluate(freeze, season(freeze, 60, missed=("P4",)))["verdict"] == "支持現行"
    assert k168.evaluate(freeze, season(freeze, 60, missed=()))["verdict"] == "未分到，維持現行"


def reseal(seal, freeze):
    body = {**{k: v for k, v in seal.items() if k != "sha"}, "freeze_sha": k168._sha(freeze)}
    return {**body, "sha": k168._sha(body)}


def rebind(row, freeze):
    sha = reseal(row["seal"], freeze)["sha"]
    return {"quotes": [{**q, "seal_sha": sha} for q in row["quotes"]], "result": {**row["result"], "seal_sha": sha}}


def test_pending_result_inside_the_sample_blocks_the_verdict(freeze):
    rows = season(freeze, 61)
    rows[60]["result"] = None                       # 判決日之後：唔理
    assert k168.evaluate(freeze, rows)["verdict"]
    rows[3]["result"] = None
    out = k168.evaluate(freeze, rows)
    assert out["verdict"] is None and out["why"] == "判決樣本未結算齊" and "report_only" not in out


def test_void_stays_in_the_pair_and_one_sided_games_do_not(freeze):
    rows = season(freeze, 61)
    rows[0]["result"] = result(rows[0]["seal"], missed=("P1",), void=("P0",))   # A 作廢 0；B 冇呢兩腳，全中 +1.5
    rows[1]["quotes"] = rows[1]["quotes"][:1]
    out = k168.evaluate(freeze, rows)
    assert out["primary_plain_new_minus_current"]["mean"] == pytest.approx((59 * 2.5 + 1.5) / 60)
    r = out["report_only"]
    assert r["one_sided"] == 1 and r["status"][B] == {"ok": 60, "quote_failed": 1}
    assert r["every_pair"]["arms"][A]["void"] == 1
    assert r["every_game_no_ticket_is_zero"]["plain"]["mean"] == pytest.approx((59 * 2.5 + 1.5 + 1) / 61)   # 得 A 有單而且輸


def test_same_ticket_is_kept_as_zero(freeze):
    same = dict(new=(.90, .85, .80, .70, .60))
    out = k168.evaluate(freeze, season(freeze, 60, **same))
    assert out["primary_plain_new_minus_current"]["mean"] == 0 and out["report_only"]["every_pair"]["same_ticket"] == 60


def test_beating_the_old_way_while_losing_is_not_called_profit(freeze):
    rows = season(freeze, 60, missed=("P0",))
    for i, r in enumerate(rows):
        r["result"] = result(r["seal"], missed=("P0",) if i % 3 == 0 else ("P0", "P4"))
    out = k168.evaluate(freeze, rows)
    assert out["verdict"] == "支持新揀法" and "唔係盈利" in out["note"]


def test_nightly_uses_one_cutoff_and_each_arm_has_its_own_menu(freeze):
    rows = season(freeze, 60, games=2)
    for r in rows[::2]:
        r["quotes"] = [quote(r["seal"], A, 9.0)]           # 得 A 有價嘅場，A 照樣揀得
    out = k168.evaluate({**freeze}, rows)["report_only"]["one_a_night_if_always_promo"]
    assert out["nights"] == 60 and out["arms"][A]["price"] == 9.0 and out["arms"][B]["price"] == 2.5
    late = season(freeze, 60, games=2)
    kw = inputs(late[1]["seal"]["date"], "G1")
    kw["tip_at"] = (datetime.fromisoformat(kw["decision_at"]) + timedelta(minutes=80)).isoformat()
    kw["decision_at"], kw["tip_at"] = kw["decision_at"], kw["tip_at"]
    games = [dict(date="d", seal={**r["seal"]}, tickets={a: {"status": "ok", "state": "win", "price": 2.5, "joint": (.4, .4), "ticket": r["seal"]["tickets"][a]} for a in (A, B)}) for r in late[:2]]
    games[1]["seal"]["tip_at"] = kw["tip_at"]
    assert k168._nightly(games, None)["skipped"] == {"共同截止之前已有開賽": 1}
    assert k168._nightly(games, set())["skipped"] == {"當日冇退款推廣": 1}


@pytest.mark.parametrize("spoil", ["seal", "freeze", "duplicate", "result"])
def test_tampered_records_stop_the_judge(freeze, spoil):
    rows = season(freeze, 2)
    if spoil == "seal":
        rows[0]["seal"]["tickets"][B]["legs"][0]["p"] = .99
    elif spoil == "freeze":
        freeze = {**freeze, "minimum_effect": .2}
    elif spoil == "duplicate":
        rows.append(copy.deepcopy(rows[0]))
    else:
        rows[0]["result"]["seal_sha"] = "x"
    with pytest.raises(k168.K168Error):
        k168.evaluate(freeze, rows)


def test_verdict_is_written_once_and_seals_are_never_overwritten(freeze, tmp_path):
    for i, r in enumerate(season(freeze, 60)):
        k168.write_once(tmp_path / f"{i:03}.seal.json", r["seal"])
        (tmp_path / f"{i:03}.quotes.jsonl").write_text("\n".join(map(json.dumps, r["quotes"])))
        k168.write_once(tmp_path / f"{i:03}.result.json", r["result"])
    first = k168.judge(tmp_path, freeze)
    for path in tmp_path.glob("*.result.json"):
        path.unlink()
    assert k168.judge(tmp_path, freeze) == first and first["verdict"] == "支持新揀法"
    assert k168.write_once(tmp_path / "000.seal.json", {"other": 1}) != {"other": 1}


# --- 相關 ---
def history(freeze, days, rho, seed=3, games=5):
    """同場有共同因素嘅假歷史；四項都有，兩隊各四人。"""
    rng, rows = np.random.default_rng(seed), []
    for i in range(days):
        day = f"{datetime(2027, 1, 11) + timedelta(days=i):%Y-%m-%d}"
        for g in range(games):
            common = rng.standard_normal()
            cands, out, mins = [], {}, {}
            for n in range(8):
                shock = rng.standard_normal()
                mins[f"i{n}"] = float(30 * np.exp(.1 * shock))
                for s in STATS:
                    key = f"i{n}~{s}~1"
                    z = np.sqrt(rho) * common + np.sqrt(.2) * shock + np.sqrt(.8 - rho) * rng.standard_normal()
                    cands.append({"key": key, "player_id": f"i{n}", "team": "AB"[n // 4], "stat": s, "p_current": .5, "minutes_pred": 30.0})
                    out[key] = "hit" if z < 0 else "miss"
            tip = tip_of(day)
            rows.append({"seal": {"date": day, "game": f"G{g}", "candidates": cands},
                         "result": {"settled_at": (tip + timedelta(hours=4)).isoformat(), "outcomes": out, "minutes": mins}})
    return rows


def test_correlation_uses_only_settled_past_and_falls_back_when_thin(freeze):
    rows, end = history(freeze, 40, .3), datetime(2027, 6, 1, tzinfo=timezone.utc)
    assert k168.history_correlation(rows[:9 * 5], end) is None
    assert k168.history_correlation(rows, tip_of("2027-01-20")) is None        # 之後先結算嘅唔准用
    ticket = {"legs": [{"player": str(i), "team": "A", "stat": "PTS", "p": .8} for i in range(3)]}
    p3, p2 = k168.joint(ticket, k168.history_correlation(rows, end))
    alone = k168.joint(ticket, None)
    assert alone == pytest.approx((.512, .384)) and p3 > alone[0] + .02 and p2 < alone[1]
    none = k168.joint(ticket, k168.history_correlation(history(freeze, 40, 0.0), end))
    assert none[0] == pytest.approx(alone[0], abs=.02)


# --- 功效 ---
def test_simulated_effect_is_the_effect_that_was_asked_for():
    for effect in (0.0, .05, .10):
        d = simulate.pairs(simulate.ASSUMED, effect, 1_500_000, np.random.default_rng(5))
        assert d.mean() == pytest.approx(effect, abs=.006)


def test_sample_size_rule():
    row = lambda n, p: {"pairs_rule": n, "effect": .1, "says_new": p}  # noqa: E731
    assert simulate.choose_n([row(200, .3), row(400, .81), row(800, .95)], .1)["n_pairs"] == 400
    assert simulate.choose_n([row(200, .1), row(1600, .49)], .1) == {"n_pairs": None, "advice": "唔好開"}
    assert simulate.choose_n([row(200, .1), row(1600, .7)], .1)["n_pairs"] is None


def test_structure_reports_shape_only(freeze):
    rows = season(freeze, 5, games=2)
    s = simulate.structure(freeze, rows, .9)
    flipped = [{**r, "result": result(r["seal"], missed=("P1", "P2", "P3"))} for r in rows]
    assert s == simulate.structure(freeze, flipped, .9)
    assert s["games_per_day"] == 2 and s["pair_rate"] == 1 and s["shared_legs"] == [0, 1, 0, 0]


def test_nothing_in_the_live_system_imports_this_draft():
    root = Path(k168.__file__).resolve().parents[4]
    assert not [p for p in (root / ".agents").rglob("*.py") if "nba_sgm_legs_20261226" in p.read_text(encoding="utf-8", errors="ignore")]
