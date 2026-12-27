"""K168 合成資料測試。冇真賠率、冇真賽果、冇網絡。"""
import copy
import hashlib
import json
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np
import pytest

import k168
import power_k168 as simulate
from nba_daily_auto import nba_bonus_sgm

STATS = ("PTS", "REB", "AST", "FG3M")
COEF = {s: [0.0, 0.0, 1.0] for s in STATS}
A, B, F = "current", "new", "formal"
SYDNEY = ZoneInfo("Australia/Sydney")


@pytest.fixture(autouse=True)
def legs_from_the_odds_file(monkeypatch):
    """假賠率檔直接寫低每條腳；其他核對（manifest、hash、時間、名單）全部行真程式。"""
    monkeypatch.setattr(k168, "build_legs", lambda odds, package: ([SimpleNamespace(**x) for x in odds["legs"]], None))
    real_trusted = k168.trusted_game
    monkeypatch.setattr(k168, "trusted_game", lambda game, odds, tag, day: (
        {"start": json.loads(odds)["event_start_time"], "book_start": json.loads(odds)["event_start_time"], "espn_event_id": "1", "event_id": "1", "away": "A", "home": "B"} if tag.startswith("G") else real_trusted(game, odds, tag, day)))


@pytest.fixture
def freeze():
    return {"candidate": "market_new", "coef": {"all": [0, 0, 0, 0, 0.0, 1.0]}, "model_version": "m1", "training_cutoff": "2026-11-30",
            "i240_evidence": "合成", "registered_at": "2027-01-10T10:00:00+11:00", "n_pairs": 6, "min_days": 60, "minimum_effect": .1,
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


def inputs(day="2027-01-12", game="G1", now=(.90, .85, .80, .70, .60), new=(.60, .70, .80, .85, .90)):
    names = [f"P{i}" for i in range(len(now))]
    created = datetime.fromisoformat(f"{day}T21:05:00").replace(tzinfo=SYDNEY) - timedelta(days=1)
    asof = {n: (created - timedelta(minutes=5)).isoformat() for n in k168.INPUTS}
    return dict(day=day, game=game, tip=tip_of(day), created=created, decision=created + timedelta(minutes=5), role="production", target=day,
                legs=[leg(n, team="A" if i % 2 else "B", p_final=p) for i, (n, p) in enumerate(zip(names, now))],
                ids={n: f"10{i}" for i, n in enumerate(names)}, odds_at=created - timedelta(minutes=3), listed=created - timedelta(minutes=4),
                predicted=created + timedelta(minutes=2), history=created - timedelta(hours=5), model_version="m1",
                forecast=[{"player_id": f"10{i}", "player": n, "minutes": 30.0, "distributions": {"PTS": pmf(p)}, "inputs_asof": dict(asof)}
                          for i, (n, p) in enumerate(zip(names, new))])


def write(folder, games):
    """寫一份假 21:00 快照同預測檔（同一晚所有場次）。"""
    folder.mkdir(parents=True)
    kw, files = games[0], []
    for g in games:
        report = f"Game_{g['game']}_Full_Analysis.md"
        players = {}
        for l in g["legs"]:
            players.setdefault(l.team, []).append({"name": l.player, "player_id": g["ids"].get(l.player)})
        for name, value in (
                (f"Sportsbet_Odds_{g['game']}.json", {"extraction_time": f"{g['odds_at']:%Y-%m-%d %H:%M:%S}", "event_start_time": g["tip"].isoformat(),
                                                       "legs": [vars(l) for l in g["legs"]]}),
                (f"nba_game_data_{g['game']}.json", {"players": players, "meta": {"season_phase": None, "availability": {
                    "status": "verified", "captured_at": g["listed"].isoformat()}}}),
                (report, "x"),
                (report + ".market_legs.json", {"report_sha256": hashlib.sha256(b"x").hexdigest(), "game_date": g["tip"].isoformat(), "away": "A", "home": "B", "sportsbet_event_id": "1", "legs": [
                    {"player": l.player, "market": k168.MARKET[l.stat], "line": l.line, "p_final": l.p_final} for l in g["legs"]]})):
            raw = value.encode() if isinstance(value, str) else json.dumps(value).encode()
            (folder / name).write_bytes(raw)
            files.append({"name": name, "sha256": hashlib.sha256(raw).hexdigest()})
    seals = {g["game"]: {"event_id": g["game"], "espn_event_id": "1", "start_utc": g["tip"].isoformat()} for g in games}
    sources = {g["game"]: {n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in (f"nba_game_data_{g['game']}.json", f"Sportsbet_Odds_{g['game']}.json")} for g in games}
    raw = json.dumps({"games": seals, "sources": sources, "no_trusted_start": []}).encode()
    (folder / "Tip_Off_Times.sealed.json").write_bytes(raw)
    files.append({"name": "Tip_Off_Times.sealed.json", "sha256": hashlib.sha256(raw).hexdigest()})
    manifest = json.dumps({"snapshot_role": kw["role"], "target_date": kw["target"], "created_at": kw["created"].isoformat(),
                           "game_tags": [g["game"] for g in games], "blocked_game_tags": [], "files": files}).encode()
    (folder / "manifest.json").write_bytes(manifest)
    (folder / "history.csv").write_text("h")
    (folder / "pred.json").write_text(json.dumps({
        "model_version": kw["model_version"], "training_cutoff": "2026-11-30", "target_date": kw["target"], "created_at": kw["predicted"].isoformat(),
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(), "games": {g["game"]: g["forecast"] for g in games},
        "history": {"path": "history.csv", "sha256": hashlib.sha256(b"h").hexdigest(), "asof": kw["history"].isoformat()}}))
    return folder


def night(freeze, *games, spoil=None):
    with tempfile.TemporaryDirectory() as tmp:
        folder = write(Path(tmp) / "snap", games)
        if spoil:
            spoil(folder)
        return k168.seal_day(freeze, folder, folder / "pred.json", Path(tmp) / "out", lambda: games[0]["decision"])


def seal(freeze, kw=None, **change):
    kw = {**(kw or inputs()), **change}
    game = night(freeze, kw)["games"][kw["game"]]
    if "skipped" in game:
        raise k168.K168Error(game["skipped"])
    return game["seal"]


def keys(ticket):
    return [x["player"] for x in ticket["legs"]]


def quote(seal, role, price, minutes=5):
    at = datetime.fromisoformat(seal["decision_at"]) + timedelta(minutes=minutes)
    return {"seal_sha": seal["sha"], "ticket": seal["tickets"][role]["id"], "received_at": at.isoformat(), "price": price}


def result(seal, missed=(), void=(), minutes=30.0):
    legs = seal["candidates"] + seal["dropped"]
    return {"seal_sha": seal["sha"], "settled_at": (datetime.fromisoformat(seal["tip_at"]) + timedelta(hours=4)).isoformat(),
            "outcomes": {c["key"]: "void" if c["player"] in void else "miss" if c["player"] in missed else "hit" for c in legs},
            "minutes": {c["player_id"]: 0 if c["player"] in void else minutes for c in legs if c["player_id"]}}


# --- 封印 ---
def test_only_the_probability_changes_between_the_arms(freeze):
    s = seal(freeze)
    assert keys(s["tickets"][A]) == keys(s["tickets"][F]) == ["P0", "P1", "P2"]
    assert keys(s["tickets"][B]) == ["P4", "P3", "P2"]
    assert [x["p"] for x in s["tickets"][B]["legs"]] == [.9, .85, .8]
    same = seal(freeze, inputs(new=(.90, .85, .80, .70, .60)))
    assert same["tickets"][A] == same["tickets"][B]


def test_a_missing_probability_never_borrows_the_other_arm(freeze, monkeypatch):
    read = k168.load_snapshot

    def one_short(*args):
        snap = read(*args)
        del snap["frozen"]["P3", "pts", 10.0]     # 正式表缺一條：唔准靜靜用 leg.p_final
        return snap
    monkeypatch.setattr(k168, "load_snapshot", one_short)
    with pytest.raises(k168.K168Error, match="頂上"):
        seal(freeze)


def test_the_live_formula_behind_every_leg_is_kept(freeze):
    rows = season(freeze, 60)
    kw = inputs()
    kw["legs"][1].live_formula = "v2"
    assert {c["player"]: c["a_formula"] for c in seal(freeze, kw)["candidates"]}["P1"] == "v2"
    assert k168.evaluate(freeze, rows)["report_only"]["a_formula_of_chosen_legs"] == {"m3": 180}


def test_ties_and_rounding_are_the_same_for_both(freeze):
    s = seal(freeze, inputs(now=(.8,) * 5, new=(.80001, .80002, .80003, .80004, .79996)))
    assert s["tickets"][A]["id"] == s["tickets"][B]["id"]


def test_missing_new_model_leaves_both_shared_arms_but_not_the_formal_one(freeze):
    kw = inputs()
    kw["forecast"][0] = {"player_id": "100", "player": "P0", "no_prediction_reason": "新球員"}
    kw["ids"]["P1"] = None
    del kw["forecast"][1]
    s = seal(freeze, kw)
    assert keys(s["tickets"][F]) == ["P0", "P1", "P2"] and keys(s["tickets"][A]) == ["P2", "P3", "P4"]
    assert {(d["player"], d["reason"]) for d in s["dropped"]} == {("P0", "冇新模型預測"), ("P1", "冇球員 ID")}


def test_market_new_does_not_need_the_old_model_but_the_others_do(freeze):
    kw = inputs()
    kw["legs"][4].p_s4 = None
    assert "P4" in keys(seal(freeze, kw)["tickets"][B])
    s = seal({**freeze, "candidate": "market_s4_new", "coef": {"all": [0, 0, 0, 0, 0.0, 0.0, 1.0]}}, kw)
    assert [(d["player"], d["reason"]) for d in s["dropped"]] == [("P4", "冇 p_s4")]


def test_a_player_with_odds_cannot_silently_vanish_from_the_forecast(freeze):
    """舊砌檔程式先篩實際有上陣，臨場 DNP 就無聲消失；呢度要成場停。"""
    kw = inputs()
    del kw["forecast"][4]
    with pytest.raises(k168.K168Error, match="漏咗賽前有盤嘅球員：P4"):
        seal(freeze, kw)


def test_production_pool_and_limits_still_apply(freeze):
    kw = inputs()
    kw["legs"][4].cov = .9          # B 最想要嗰隻，但正式波動限制唔准
    assert "P4" not in keys(seal(freeze, kw)["tickets"][B])
    kw = inputs()
    for l in kw["legs"]:
        l.team = "A"
    assert seal(freeze, kw)["tickets"] == {F: None, A: None, B: None}      # 同隊得分最多兩腳


HOUR = timedelta(hours=1)


@pytest.mark.parametrize("change,message", [
    (lambda k: k.update(role="final_refresh"), "正式快照"),
    (lambda k: k.update(created=k["created"] - HOUR), "正式快照"),
    (lambda k: k.update(target="2027-01-13"), "正式快照"),
    (lambda k: k.update(decision=k["created"] - timedelta(minutes=1)), "正式快照"),
    (lambda k: k.update(decision=k["created"] + HOUR), "21:00 時段"),
    (lambda k: k.update(tip=k["decision"] - timedelta(minutes=1)), "開賽時間"),
    (lambda k: k.update(tip=k["tip"] + 24 * HOUR), "悉尼日期"),
    (lambda k: k.update(listed=k["decision"]), "遲過快照"),
    (lambda k: k.update(odds_at=k["decision"]), "遲過快照"),
    (lambda k: k.update(predicted=k["decision"] + HOUR), "預測要喺快照之後"),
    (lambda k: k.update(history=k["tip"]), "歷史檔要再早"),
    (lambda k: k.update(model_version="m2"), "登記嗰個模型"),
    (lambda k: k["forecast"][0]["inputs_asof"].update(injuries=k["tip"].isoformat()), "輸入遲過預測"),
    (lambda k: k["forecast"][0]["inputs_asof"].pop("roster"), "帶時區"),
    (lambda k: k["forecast"][0].update(player_id=100), "字串"),
    (lambda k: k["ids"].update(P1="100"), "同一個 ID"),
    (lambda k: k["forecast"][0]["distributions"].update(PTS=[.5, .6]), "分佈"),
])
def test_late_or_ambiguous_inputs_stop_the_seal(freeze, change, message):
    kw = inputs()
    change(kw)
    with pytest.raises(k168.K168Error, match=message):
        seal(freeze, kw)


@pytest.mark.parametrize("name", ["Sportsbet_Odds_G1.json", "nba_game_data_G1.json", "Game_G1_Full_Analysis.md",
                                  "Game_G1_Full_Analysis.md.market_legs.json"])
def test_every_source_file_must_match_the_manifest(freeze, name):
    with pytest.raises(k168.K168Error, match="manifest"):
        night(freeze, inputs(), spoil=lambda f: (f / name).write_bytes((f / name).read_bytes() + b" "))


def test_forecast_is_bound_to_this_snapshot_and_its_history_file(freeze):
    with pytest.raises(k168.K168Error, match="歷史檔 hash"):
        night(freeze, inputs(), spoil=lambda f: (f / "history.csv").write_text("改過"))

    def other(folder):
        p = json.loads((folder / "pred.json").read_text())
        (folder / "pred.json").write_text(json.dumps({**p, "manifest_sha256": "0" * 64}))
    with pytest.raises(k168.K168Error, match="唔屬於呢份快照"):
        night(freeze, inputs(), spoil=other)


def test_ticket_chosen_before_registration_is_refused_even_if_the_game_is_later(freeze):
    seal(freeze, inputs("2027-01-11"))                                      # 10 日朝早登記，10 日 21:00 先揀
    with pytest.raises(k168.K168Error, match="登記之後先決定"):
        seal({**freeze, "registered_at": "2027-01-10T21:02:00+11:00"}, inputs("2027-01-11"))


def test_one_bad_game_is_listed_not_lost(freeze):
    bad = inputs(game="G2")
    del bad["forecast"][0]
    with pytest.raises(k168.K168Error, match="漏咗"):
        night(freeze, inputs(), bad)


def test_latest_source_time_is_recorded_not_just_the_odds_time(freeze):
    kw = inputs()
    assert seal(freeze, kw)["inputs_asof"] == kw["predicted"].isoformat()


@pytest.mark.parametrize("day", ["2026-12-15", "2026-12-31", "2027-01-10"])
def test_december_and_pre_registration_games_are_refused(freeze, day):
    with pytest.raises(k168.K168Error, match="新賽事"):
        seal(freeze, inputs(day))


@pytest.mark.parametrize("change", [{"n_pairs": None}, {"candidate": "market_s4"}, {"i240_evidence": ""}, {"min_days": 15},
                                    {"registered_at": "2026-12-20T10:00:00+11:00"}, {"registered_at": "2027-01-10"}, {"pilot": True}, {"code_sha": "x"}, {"training_cutoff": "2027-02-01"}])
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


def test_snapshot_legs_must_match_the_published_ones(freeze):
    def change(folder):
        side = folder / "Game_G1_Full_Analysis.md.market_legs.json"
        side.write_text(side.read_text().replace('"p_final": 0.9', '"p_final": 0.91'))
        m = json.loads((folder / "manifest.json").read_text())
        next(x for x in m["files"] if x["name"] == side.name)["sha256"] = hashlib.sha256(side.read_bytes()).hexdigest()
        raw = json.dumps(m).encode()
        (folder / "manifest.json").write_bytes(raw)
        p = json.loads((folder / "pred.json").read_text())
        (folder / "pred.json").write_text(json.dumps({**p, "manifest_sha256": hashlib.sha256(raw).hexdigest()}))
    with pytest.raises(k168.K168Error, match="對唔上"):
        night(freeze, inputs(), spoil=change)


# --- 報價 ---
def test_same_ticket_is_asked_once_and_failures_do_not_block_the_other(freeze, tmp_path):
    s = seal(freeze)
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
    s = seal(freeze)
    t = s["tickets"][A]
    assert k168.first_quote(s, [quote(s, A, 9.0, 20), quote(s, A, 2.1, 5), quote(s, A, None, 1)], t)[:2] == ("ok", 2.1)
    assert k168.first_quote(s, [quote(s, A, 1.99, 5), quote(s, A, 2.4, 20)], t)[0] == "below_2"
    assert k168.first_quote(s, [quote(s, A, 3.0, -1), quote(s, A, 3.0, 91)], t)[0] == "quote_failed"
    assert k168.first_quote(s, [], None)[0] == "no_candidate"
    with pytest.raises(k168.K168Error):
        k168.first_quote(s, [{**quote(s, A, 3.0), "seal_sha": "x"}], t)


def test_no_question_is_asked_after_the_window(freeze, tmp_path):
    s = seal(freeze)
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
    out, start = [], datetime(2027, 1, 11)
    for i in range(days):
        record = night(freeze, *[inputs(f"{start + timedelta(days=i):%Y-%m-%d}", f"G{g}", **kw) for g in range(games)])
        seals = {tag: g["seal"] for tag, g in record["games"].items()}
        out.append(close({"day": record, "quotes": {t: [quote(s, a, price) for a in (A, B)] for t, s in seals.items()},
                          "results": {t: result(s, missed) for t, s in seals.items()}}))
    return out


def close(day):
    """收數：鎖住嗰刻嘅報價。"""
    sealed = {t: g["seal"] for t, g in day["day"]["games"].items() if "seal" in g}
    day["closed"] = {"day_sha": day["day"]["sha"], "quotes": {t: k168._sha(day["quotes"].get(t, [])) for t in sealed},
                     "closed_at": (datetime.fromisoformat(day["day"]["decision_at"]) + timedelta(minutes=91)).isoformat()}
    return day


def seal_of(day, tag="G0"):
    return day["day"]["games"][tag]["seal"]


def test_verdict_needs_both_counts_and_ignores_later_games(freeze):
    rows = season(freeze, 62)
    early = k168.evaluate(freeze, rows[:59])
    assert early["verdict"] is None and set(early) == {"verdict", "why", "progress"} and early["progress"]["pairs"] == 59
    out = k168.evaluate(freeze, rows)
    assert out["judged_to"] == rows[59]["day"]["date"] and out["verdict"] == "支持新揀法"
    assert out["primary_plain_new_minus_current"] == {"mean": 2.5, "ci95": [2.5, 2.5], "days": 60, "n": 60}
    more = {**freeze, "n_pairs": 61}
    rows = season(more, 62)
    assert k168.evaluate(more, rows)["judged_to"] == rows[60]["day"]["date"]
    assert k168.evaluate(freeze, season(freeze, 60, missed=("P4",)))["verdict"] == "支持現行"
    assert k168.evaluate(freeze, season(freeze, 60, missed=()))["verdict"] == "未分到，維持現行"


def test_pending_result_inside_the_sample_blocks_the_verdict(freeze):
    rows = season(freeze, 61)
    rows[60]["results"] = {}                       # 判決日之後：唔理
    assert k168.evaluate(freeze, rows)["verdict"]
    rows[3]["results"] = {}
    out = k168.evaluate(freeze, rows)
    assert out["verdict"] is None and out["why"] == "判決樣本未結算齊" and "report_only" not in out


def test_unclosed_or_missing_day_stops_the_count_there(freeze):
    rows = season(freeze, 61)
    held = rows[59].pop("closed")
    rows[59]["closed"] = None
    out = k168.evaluate(freeze, rows)               # 第 61 日夠數都唔可以跳過第 60 日
    assert out["verdict"] is None and out["why"] == f"{rows[59]['day']['date']} 未收數" and out["progress"]["pairs"] == 59
    rows[59]["closed"] = held
    gone = k168.evaluate(freeze, rows[:30] + rows[31:])
    assert gone["verdict"] is None and "冇封存紀錄" in gone["why"] and gone["progress"]["pairs"] == 30
    with tempfile.TemporaryDirectory() as tmp:
        off = k168.skip_day(freeze, tmp, rows[30]["day"]["date"], "全明星假期",
                            lambda: k168._window(rows[30]["day"]["date"])[0])
    out = k168.evaluate(freeze, rows[:30] + [{"day": off, "closed": None, "quotes": {}, "results": {}}] + rows[31:])
    assert out["verdict"] and out["report_only"]["not_sealed"]["days"] == {"全明星假期": 1}


def test_quote_added_after_closing_stops_the_judge(freeze):
    rows = season(freeze, 60)
    s, kept = seal_of(rows[59]), rows[59]["quotes"]["G0"]
    rows[59]["quotes"] = {}
    assert k168.evaluate(freeze, rows[:59] + [close(rows[59])])["verdict"] is None      # 收數時缺價：少一對
    rows[59]["quotes"] = {"G0": kept}
    with pytest.raises(k168.K168Error, match="收數之後報價改過"):
        k168.evaluate(freeze, rows)
    assert s["game"] == "G0"


def test_formal_leg_outside_the_shared_pool_is_settled_and_never_blocks_the_main_verdict(freeze):
    rows = season(freeze, 60)
    kw = inputs(rows[0]["day"]["date"], "G0")
    kw["ids"]["P0"] = None
    del kw["forecast"][0]
    record = night(freeze, kw)
    s = seal_of({"day": record})
    legs = [c["key"] for c in s["dropped"]]
    assert legs == ["?P0~PTS~10"] and legs[0] in [x["key"] for x in s["tickets"][F]["legs"]]
    rows[0] = close({"day": record, "quotes": {"G0": [quote(s, a, 2.5) for a in (F, A, B)]}, "results": {"G0": result(s, ("P4",))}})
    assert k168.evaluate(freeze, rows)["report_only"]["formal_pool_minus_shared_pool"]["formal_unresolved"] == 0
    rows[0]["results"]["G0"]["outcomes"][legs[0]] = "unresolved"
    out = k168.evaluate(freeze, rows)
    assert out["verdict"] and out["report_only"]["formal_pool_minus_shared_pool"]["formal_unresolved"] == 1


@pytest.mark.parametrize("change,message", [
    (lambda s, r: r.update(settled_at=s["tip_at"]), "早過開賽"),
    (lambda s, r: r["outcomes"].pop(s["candidates"][4]["key"]), "唔齊"),             # DNP 唔可以靜靜剔走
    (lambda s, r: r.update(minutes={int(k): v for k, v in r["minutes"].items()}), "字串"),
    (lambda s, r: r["outcomes"].update({s["candidates"][0]["key"]: "void"}), "有上陣"),
])
def test_bad_results_stop_the_judge(freeze, change, message):
    rows = season(freeze, 1)
    change(seal_of(rows[0]), rows[0]["results"]["G0"])
    with pytest.raises(k168.K168Error, match=message):
        k168.evaluate(freeze, rows)


def test_void_stays_in_the_pair_and_one_sided_games_do_not(freeze):
    rows = season(freeze, 61)
    rows[0]["results"]["G0"] = result(seal_of(rows[0]), missed=("P1",), void=("P0",))   # A 作廢 0；B 冇呢兩腳，全中 +1.5
    rows[1]["quotes"]["G0"] = rows[1]["quotes"]["G0"][:1]
    close(rows[1])
    out = k168.evaluate(freeze, rows)
    assert out["primary_plain_new_minus_current"]["mean"] == pytest.approx((59 * 2.5 + 1.5) / 60)
    r = out["report_only"]
    assert r["one_sided"] == 1 and r["status"][B] == {"ok": 60, "quote_failed": 1} and r["candidate_legs_void"] == 1
    assert r["every_pair"]["arms"][A]["void"] == 1
    assert r["every_game_no_ticket_is_zero"]["plain"]["mean"] == pytest.approx((59 * 2.5 + 1.5 + 1) / 61)   # 得 A 有單而且輸


def test_same_ticket_is_kept_as_zero(freeze):
    same = dict(new=(.90, .85, .80, .70, .60))
    out = k168.evaluate(freeze, season(freeze, 60, **same))
    assert out["primary_plain_new_minus_current"]["mean"] == 0 and out["report_only"]["every_pair"]["same_ticket"] == 60


def test_beating_the_old_way_while_losing_is_not_called_profit(freeze):
    rows = season(freeze, 60, missed=("P0",))
    for i, r in enumerate(rows):
        r["results"]["G0"] = result(seal_of(r), missed=("P0",) if i % 3 == 0 else ("P0", "P4"))
    out = k168.evaluate(freeze, rows)
    assert out["verdict"] == "支持新揀法" and "唔係盈利" in out["note"]


def test_nightly_uses_one_cutoff_and_each_arm_has_its_own_menu(freeze):
    rows = season(freeze, 60, games=2)
    for r in rows:
        r["quotes"]["G0"] = [quote(seal_of(r), A, 9.0)]    # 得 A 有價嘅場，A 照樣揀得
        close(r)
    out = k168.evaluate({**freeze}, rows)["report_only"]["one_a_night_if_always_promo"]
    assert out["nights"] == 60 and out["arms"][A]["price"] == 9.0 and out["arms"][B]["price"] == 2.5
    seals = [g["seal"] for g in rows[0]["day"]["games"].values()]
    games = [dict(date="d", seal={**s}, tickets={a: {"status": "ok", "state": "win", "price": 2.5, "joint": (.4, .4), "ticket": s["tickets"][a]} for a in (A, B)}) for s in seals]
    games[1]["seal"]["tip_at"] = (datetime.fromisoformat(seals[1]["decision_at"]) + timedelta(minutes=80)).isoformat()
    assert k168._nightly(games, None)["skipped"] == {"共同截止之前已有開賽": 1}
    assert k168._nightly(games, set())["skipped"] == {"當日冇退款推廣": 1}


@pytest.mark.parametrize("spoil", ["seal", "game", "freeze", "duplicate", "result"])
def test_tampered_records_stop_the_judge(freeze, spoil):
    rows = season(freeze, 2)
    if spoil == "seal":
        seal_of(rows[0])["tickets"][B]["legs"][0]["p"] = .99
    elif spoil == "game":                          # 由清單剔走一場
        del rows[0]["day"]["games"]["G0"]
    elif spoil == "freeze":
        freeze = {**freeze, "minimum_effect": .2}
    elif spoil == "duplicate":
        rows.append(copy.deepcopy(rows[0]))
    else:
        rows[0]["results"]["G0"]["seal_sha"] = "x"
    with pytest.raises(k168.K168Error):
        k168.evaluate(freeze, rows)


def test_files_round_trip_and_the_verdict_is_written_once(freeze, tmp_path):
    for r in season(freeze, 60):
        day, s = r["day"]["date"], seal_of(r)
        k168.write_once(tmp_path / f"{day}.day.json", r["day"])
        (tmp_path / f"{day}.G0.quotes.jsonl").write_text("\n".join(map(json.dumps, r["quotes"]["G0"])))
        decided = datetime.fromisoformat(s["decision_at"])
        with pytest.raises(k168.K168Error, match="窗未完"):
            k168.close_day(tmp_path, day, lambda: decided + timedelta(minutes=90))
        k168.close_day(tmp_path, day, lambda: decided + timedelta(minutes=91))
        k168.write_once(tmp_path / f"{day}.G0.result.json", r["results"]["G0"])
    first = k168.judge(tmp_path, freeze)
    for path in tmp_path.glob("*.result.json"):
        path.unlink()
    assert k168.judge(tmp_path, freeze) == first and first["verdict"] == "支持新揀法"
    assert k168.write_once(tmp_path / f"{day}.day.json", {"other": 1}) != {"other": 1}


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
@pytest.mark.parametrize("shared", [simulate.ASSUMED["shared_legs"], [0, 0, .3, .7]])
def test_simulated_effect_is_the_effect_that_was_asked_for(shared):
    s = simulate.assumed_structure({**simulate.ASSUMED, "shared_legs": shared, "days": 3000})
    for effect in (0.0, .05, .07):
        m = simulate.prepare(s, effect)
        got = np.mean([simulate.draw(m, np.arange(len(m["oa"])), np.random.default_rng(i)).mean() for i in range(120)])
        assert m["true_diff"] == pytest.approx(effect, abs=.001) and got == pytest.approx(effect, abs=.006)


def test_effect_lost_to_the_probability_cap_is_refused():
    s = simulate.assumed_structure({**simulate.ASSUMED, "shared_legs": [0, 0, .2, .8]})
    with pytest.raises(k168.K168Error, match="截頂後最多"):
        simulate.prepare(s, .10)


def table(*rows, assumed=False, seeds=1000, days=30):
    return {"assumed": assumed, "seeds": seeds, "days_with_pairs": days, "rows": [{"pairs_rule": n, "effect": .1, "says_new": p} for n, p in rows]}


def test_sample_size_rule():
    assert simulate.choose_n(table((200, .3), (400, .81), (800, .95)), .1)["n_pairs"] == 400
    assert simulate.choose_n(table((200, .1), (1600, .49)), .1) == {"n_pairs": None, "advice": "唔好開"}
    assert simulate.choose_n(table((200, .1), (1600, .7)), .1)["n_pairs"] is None


@pytest.mark.parametrize("short", [{"assumed": True}, {"seeds": 999}, {"days": 19}])
def test_trial_runs_never_give_a_sample_size(short):
    out = simulate.choose_n(table((200, .95), **short), .1)
    assert out["n_pairs"] is None and "只供試行" in out["advice"]


def test_structure_keeps_each_night_together_and_reads_no_wins(freeze):
    pilot = {**{k: v for k, v in freeze.items() if k not in ("n_pairs", "min_days", "minimum_effect")}, "pilot": True}
    rows = season(pilot, 4, games=2)
    rows[1]["quotes"]["G1"] = []
    close(rows[1])
    s = simulate.structure(pilot, rows, .9)
    assert [[g is not None for g in day] for day in s["days"]] == [[True, True], [True, False], [True, True], [True, True]] and not s["assumed"]
    for r in rows:
        r["results"] = {t: result(seal_of(r, t), missed=("P1", "P2", "P3")) for t in r["results"]}
    assert s == simulate.structure(pilot, rows, .9) and json.loads(json.dumps(s)) == s
    assert simulate.prepare(s, .05)["true_diff"] == pytest.approx(.05, abs=.001)
    with pytest.raises(k168.K168Error, match="試行"):
        k168.evaluate(pilot, rows)


def test_nothing_in_the_live_system_imports_this_draft():
    root = Path(k168.__file__).resolve().parents[4]
    assert not [p for p in (root / ".agents").rglob("*.py") if "nba_sgm_legs_20261226" in p.read_text(encoding="utf-8", errors="ignore")]

@pytest.mark.parametrize('minutes', [0, -1, float('inf'), True, None])
def test_invalid_hit_minutes_rejected(minutes):
    seal = {'sha': 'x', 'tip_at': '2027-01-01T00:00:00+00:00',
            'candidates': [{'key': 'a', 'player_id': '1'}], 'dropped': []}
    result = {'seal_sha': 'x', 'settled_at': '2027-01-01T03:00:00+00:00',
              'outcomes': {'a': 'hit'}, 'minutes': {'1': minutes}}
    with pytest.raises(k168.K168Error):
        k168.check_result(seal, result)


def test_bad_forecast_does_not_seal_day(freeze, tmp_path):
    g = inputs()
    g['forecast'].pop()
    folder = write(tmp_path / 'snap', [g])
    with pytest.raises(k168.K168Error):
        k168.seal_day(freeze, folder, folder / 'pred.json', tmp_path / 'out', lambda: g['decision'])
    assert not list((tmp_path / 'out').glob('*.day.json'))


def test_market_players_with_short_history_still_require_forecast():
    category = next(iter(k168.CATEGORY))
    odds = {'player_props': {category: {'Short History': {}}}}
    package = {'players': {'A': [{'name': 'Short History', 'player_id': '123'}], 'B': []}}
    ids = k168._market_player_ids(odds, package, [])
    assert ids == {'Short History': '123'}
    with pytest.raises(k168.K168Error, match='漏咗'):
        k168._forecasts([], ids, datetime.now(timezone.utc))
    assert k168._forecasts([{'player_id': '123', 'player': 'Short History',
                             'no_prediction_reason': '歷史不足'}], ids, datetime.now(timezone.utc))


def test_forecast_identity_mismatch_stops_seal(freeze):
    g = inputs()
    g['forecast'][0]['player_id'], g['forecast'][1]['player_id'] = g['forecast'][1]['player_id'], g['forecast'][0]['player_id']
    with pytest.raises(k168.K168Error):
        seal(freeze, g)


@pytest.mark.parametrize('minutes', [-5, True, float('inf')])
def test_invalid_forecast_minutes_stops_seal(freeze, minutes):
    g = inputs()
    g['forecast'][0]['minutes'] = minutes
    with pytest.raises(k168.K168Error):
        seal(freeze, g)


def test_existing_verdict_requires_matching_freeze(freeze, tmp_path):
    (tmp_path / 'verdict.json').write_text(json.dumps({'verdict': 'x', 'freeze_sha': 'wrong'}))
    with pytest.raises(k168.K168Error):
        k168.judge(tmp_path, freeze)


def test_power_structure_rejects_interrupted_history(monkeypatch):
    monkeypatch.setattr(k168, '_expand', lambda *a, **k: ([], 'missing day', []))
    with pytest.raises(k168.K168Error):
        simulate.structure({}, [], .9)


def test_power_rejects_extreme_probabilities():
    arm = {'keys': ['a', 'b', 'c'], 'p': [1., 1., 1.], 'price': 2., 'void': [False]*3}
    s = {'margin': .9, 'same_game_rho': .05, 'days': [[{'current': arm, 'new': arm}]]}
    with pytest.raises(k168.K168Error):
        simulate.prepare(s, 0)


def test_power_structure_rejects_unresolved(monkeypatch):
    leg = {'key': 'a', 'p': .7}
    ticket = {'status': 'ok', 'price': 2, 'ticket': {'legs': [leg]}}
    game = {'date': '2027-01-11', 'tickets': {'current': ticket, 'new': ticket}, 'result': {'outcomes': {'a': 'unresolved'}}}
    monkeypatch.setattr(k168, '_expand', lambda *a, **k: ([game], None, [{'date': game['date'], 'games': {'G': {}}}]))
    with pytest.raises(k168.K168Error):
        simulate.structure({}, [{'day': {'date': game['date'], 'games': {'G': {}}}}], .9)


def test_void_requires_verified_zero_minutes(freeze):
    s = seal(freeze)
    r = result(s, void=('P0',))
    del r['minutes']['100']
    with pytest.raises(k168.K168Error):
        k168.check_result(s, r)


def test_forecast_name_uses_official_identity_normalisation():
    rows = [{'player_id': '1', 'player': 'P.0', 'no_prediction_reason': 'missing'}]
    assert k168._forecasts(rows, {'P0': '1'}, datetime.now(timezone.utc))['1'] == rows[0]


def test_snapshot_rejects_disputed_start(freeze, tmp_path):
    g = inputs(game='A_B')
    folder = write(tmp_path / 'snap', [g])
    odds_path = folder / 'Sportsbet_Odds_A_B.json'
    game_path = folder / 'nba_game_data_A_B.json'
    odds = json.loads(odds_path.read_text())
    odds.update(away_team='A', home_team='B', target_analysis_date=g['day'], sportsbet_event_id='1')
    odds_path.write_text(json.dumps(odds))
    package = json.loads(game_path.read_text())
    package['meta'].update(date=(g['tip'] - timedelta(hours=2)).isoformat(), game_id='1', away={'abbr': 'A'}, home={'abbr': 'B'})
    game_path.write_text(json.dumps(package))
    manifest_path = folder / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for f in manifest['files']:
        f['sha256'] = hashlib.sha256((folder / f['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    m = k168.load_manifest(folder, g['decision'])
    with pytest.raises(k168.K168Error):
        k168.load_snapshot(folder, m, 'A_B')
    package['meta']['date'] = g['tip'].isoformat()
    game_path.write_text(json.dumps(package))
    seal_path = folder / 'Tip_Off_Times.sealed.json'
    seal = json.loads(seal_path.read_text())
    seal['sources']['A_B'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (game_path, odds_path)}
    seal_path.write_text(json.dumps(seal))
    for f in manifest['files']:
        f['sha256'] = hashlib.sha256((folder / f['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    m = k168.load_manifest(folder, g['decision'])
    assert k168.load_snapshot(folder, m, 'A_B')['tip'] == g['tip']


def test_fingerprint_includes_start_and_minutes_dependencies(monkeypatch):
    original = Path.read_bytes
    seen = set()
    def record(path):
        seen.add(path.name)
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', record)
    k168.code_sha()
    assert {'nba_start_time.py', 'nba_minutes.py', 'minutes_m3_coef.json', 'policies.py', 'nba_market_ledger.py', 'nba_schedule.py'} <= seen


def test_power_rejects_different_lines_for_same_player_stat():
    s = {'margin': .9, 'same_game_rho': 0.0, 'days': [[{
        'current': {'keys': ['1~PTS~10', '2~PTS~10', '3~PTS~10'], 'p': [.8]*3, 'price': 2.0, 'void': [False]*3},
        'new': {'keys': ['1~PTS~15', '2~PTS~10', '3~PTS~10'], 'p': [.7, .8, .8], 'price': 2.0, 'void': [False]*3}}]]}
    with pytest.raises(k168.K168Error, match='不同線'):
        simulate.prepare(s, 0)


def test_power_rejects_current_probability_above_cap():
    arm = {'keys': [0, 1, 2], 'p': [.9999, .1, .1], 'price': 2.0, 'void': [False]*3}
    s = {'margin': .9, 'same_game_rho': 0.0, 'days': [[{'current': arm, 'new': arm}]]}
    with pytest.raises(k168.K168Error, match='截頂'):
        simulate.prepare(s, 0)


def test_skip_reason_must_be_real_text(freeze, tmp_path):
    with pytest.raises(k168.K168Error):
        k168.skip_day(freeze, tmp_path, '2027-01-12', None)


def test_skip_cannot_preempt_sealing(freeze, tmp_path):
    day = '2027-01-12'
    start = k168._window(day)[0]
    with pytest.raises(k168.K168Error, match='未到'):
        k168.skip_day(freeze, tmp_path, day, '未有資料', lambda: start - timedelta(seconds=1))
    assert not list(tmp_path.glob('*.day.json'))
    first = k168.skip_day(freeze, tmp_path, day, '冇比賽', lambda: start)
    assert k168.skip_day(freeze, tmp_path, day, '重跑', lambda: start) == first


def test_results_cannot_hit_higher_line_after_missing_lower():
    seal = {'sha': 'x', 'tip_at': '2027-01-01T00:00:00+00:00', 'dropped': [], 'candidates': [
        {'key': 'a', 'player_id': '1', 'stat': 'PTS', 'line': 10},
        {'key': 'b', 'player_id': '1', 'stat': 'PTS', 'line': 15}]}
    result = {'seal_sha': 'x', 'settled_at': '2027-01-01T03:00:00+00:00',
              'outcomes': {'a': 'miss', 'b': 'hit'}, 'minutes': {'1': 30}}
    with pytest.raises(k168.K168Error, match='矛盾'):
        k168.check_result(seal, result)
    result['outcomes'] = {'a': 'hit', 'b': 'miss'}
    k168.check_result(seal, result)


def test_snapshot_requires_formal_tip_seal(freeze, tmp_path):
    g = inputs()
    folder = write(tmp_path / 'snap', [g])
    path = folder / 'manifest.json'
    doc = json.loads(path.read_text())
    doc['files'] = [x for x in doc['files'] if x['name'] != 'Tip_Off_Times.sealed.json']
    path.write_text(json.dumps(doc))
    manifest = k168.load_manifest(folder, g['decision'])
    with pytest.raises((k168.K168Error, KeyError, FileNotFoundError)):
        k168.load_snapshot(folder, manifest, g['game'])


@pytest.mark.parametrize('problem', ['rejected', 'schedule', 'side_id'])
def test_snapshot_rejects_formal_tip_conflicts(tmp_path, problem):
    g = inputs()
    folder = write(tmp_path / 'snap', [g])
    seal_path = folder / 'Tip_Off_Times.sealed.json'
    side_path = folder / f"Game_{g['game']}_Full_Analysis.md.market_legs.json"
    seal, side = json.loads(seal_path.read_text()), json.loads(side_path.read_text())
    if problem == 'rejected':
        seal['no_trusted_start'] = [g['game']]
    elif problem == 'schedule':
        seal['games'][g['game']]['schedule_start_utc'] = (g['tip'] - timedelta(hours=2)).isoformat()
    else:
        side['sportsbet_event_id'] = 'wrong'
    seal_path.write_text(json.dumps(seal))
    side_path.write_text(json.dumps(side))
    path = folder / 'manifest.json'
    manifest = json.loads(path.read_text())
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((folder / entry['name']).read_bytes()).hexdigest()
    path.write_text(json.dumps(manifest))
    with pytest.raises(k168.K168Error):
        k168.load_snapshot(folder, k168.load_manifest(folder, g['decision']), g['game'])


def test_judgment_ignores_corrupt_later_settlement(freeze):
    rows = season(freeze, 61)
    s = seal_of(rows[60])
    rows[60]['results']['G0']['settled_at'] = s['tip_at']
    out = k168.evaluate(freeze, rows)
    assert out['judged_to'] == rows[59]['day']['date']
    assert out['progress']['pairs'] == 60


def test_interrupted_quote_cannot_be_replaced_by_later_price(freeze, tmp_path):
    s = seal(freeze)
    now = datetime.fromisoformat(s['decision_at'])
    path = tmp_path / 'interrupted.jsonl'
    def interrupted(legs):
        raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        k168.quote_open(s, path, interrupted, lambda: now)
    rows = k168.quote_open(s, path, lambda legs: 2.5, lambda: now + timedelta(minutes=3))
    assert k168.first_quote(s, rows, s['tickets'][A])[0] != 'ok'


def test_judge_does_not_read_broken_file_after_judgment(freeze, tmp_path):
    rows = season(freeze, 61)
    for row in rows[:60]:
        day = row['day']['date']
        (tmp_path / f'{day}.day.json').write_text(json.dumps(row['day']))
        (tmp_path / f'{day}.closed.json').write_text(json.dumps(row['closed']))
        for tag, quotes in row['quotes'].items():
            (tmp_path / f'{day}.{tag}.quotes.jsonl').write_text(''.join(json.dumps(q) + '\n' for q in quotes))
        for tag, result in row['results'].items():
            (tmp_path / f'{day}.{tag}.result.json').write_text(json.dumps(result))
    (tmp_path / f"{rows[60]['day']['date']}.day.json").write_text('{')
    assert k168.judge(tmp_path, freeze)['judged_to'] == rows[59]['day']['date']


def test_skip_rejects_invalid_freeze_and_other_registration(freeze, tmp_path):
    day = '2027-01-12'
    start = k168._window(day)[0]
    with pytest.raises(k168.K168Error):
        k168.skip_day({**freeze, 'code_sha': 'old'}, tmp_path, day, '跳過', lambda: start)
    k168.skip_day(freeze, tmp_path, day, '跳過', lambda: start)
    with pytest.raises(k168.K168Error):
        k168.skip_day({**freeze, 'model_version': 'different'}, tmp_path, day, '跳過', lambda: start)


def test_forecast_without_distribution_needs_reason():
    now = datetime.now(timezone.utc)
    rows = [{'player_id': '1', 'player': 'P0', 'inputs_asof': {n: now.isoformat() for n in k168.INPUTS}}]
    with pytest.raises(k168.K168Error):
        k168._forecasts(rows, {'P0': '1'}, now)
