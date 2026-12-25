import copy
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.featured_picks import WIN_RATIO, _au_engine_weight, attach, judge


def hk():
    horses = [{"horse_number": n, "horse_name": f"馬{n}", "ability_score": s, "model_probability": {"win": w, "field_n": 7}}
              for n, s, w in [(1, 80, .30), (2, 70, .20), (3, 60, .10)]]
    horses += [{"horse_number": n, "horse_name": f"馬{n}", "ability_score": 50, "model_probability": {"win": .1, "field_n": 7}}
               for n in (11, 12, 13, 14)]
    trial = [{"no": str(n), "name": f"馬{n}", "current_raw": r, "p": p}
             for n, r, p in [(1, 70.0, .6), (2, 67.0, .5), (3, 60.0, .2), *((n, 50.0, .1) for n in (11, 12, 13, 14))]]
    return horses, trial


def test_hk_uses_unblended_raw_scores_and_page_win():
    got = judge(*hk(), "hkjc")
    assert got == {"status": "pass", "leader": 1, "gap": 3.0, "ratio": 1.5, "win": .3, "failed": []}


@pytest.mark.parametrize("edit,failed", [
    (lambda h, t: t[1].update(current_raw=67.2), ["gap"]),
    (lambda h, t: t[1].update(p=.7), ["both"]),
    (lambda h, t: t[1].update(p=.6), ["both"]),                              # 試驗模型同分 = 冇一致首選
    (lambda h, t: h[1]["model_probability"].update(win=.21), ["ratio"]),
    (lambda h, t: (h[2]["model_probability"].update(win=.21), h[1]["model_probability"].update(win=.09)), ["ratio"]),     # 對手係勝率最高嗰匹，唔一定係第二選
])
def test_each_gate_blocks_alone(edit, failed):
    horses, trial = hk()
    edit(horses, trial)
    got = judge(horses, trial, "hkjc")
    assert (got["status"], got["failed"]) == ("no", failed)


def test_withdrawn_runner_is_ignored_even_as_old_trial_favourite():
    horses, trial = hk()
    horses.append({"horse_number": 4, "horse_name": "馬4", "scratched": True})
    trial.append({"no": "4", "name": "馬4", "current_raw": 99, "p": .9})
    assert judge(horses, trial, "hkjc")["leader"] == 1
    assert judge(horses[:-1], trial, "hkjc")["leader"] == 1      # 賽卡已經冇佢都一樣


@pytest.mark.parametrize("edit", [
    lambda h, t: t.pop(1), lambda h, t: t[1].update(name="另一匹"), lambda h, t: t.append(dict(t[0])),
    lambda h, t: h.append(copy.deepcopy(h[0])), lambda h, t: t[0].update(p=float("nan")),
    lambda h, t: h[0].pop("model_probability"), lambda h, t: h[0].update(horse_name=""),
    lambda h, t: h[1].update(scratched=True),      # 正式機率仲包住退出馬
    lambda h, t: (h[0]["model_probability"].update(win=.39), h[6]["model_probability"].update(win=.01), h[6].update(scratched=True)),   # 退出嗰匹得 1%，總和睇唔出
    lambda h, t: h[0]["model_probability"].pop("field_n"),
])
def test_changed_field_fails_closed(edit):
    horses, trial = hk()
    edit(horses, trial)
    data = {"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
            "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [{"race_number": 1, "horses": horses}]}}}}
    attach(data, hk_trial={"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin",
                                         "races": [{"race": "1", "horses": trial}]}]})
    assert data["races"]["2099-01-01|ShaTin"]["races_by_analyst"]["Kelvin"][0]["featured_pick"] == {"status": "changed"}


@pytest.mark.parametrize("edit,ok", [
    (lambda h: None, True),
    (lambda h: h[1].update(scratched=True), False),
    (lambda h: (h[0]["model_probability"].update(win=.39), h[6]["model_probability"].update(win=.01), h[6].update(scratched=True)), False),
    (lambda h: h[1]["model_probability"].update(win=.1), False),
    (lambda h: h[1].pop("model_probability"), False),
])
def test_hk_win_flag_follows_the_current_field(edit, ok):
    """試驗頁嘅「合併獨贏」只讀呢個標記；冇試驗資料都要有。"""
    horses, _ = hk()
    edit(horses)
    race = {"race_number": 1, "horses": horses, "win_covers_field": True}
    attach({"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
            "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}})
    assert race.get("win_covers_field", False) is ok


def test_page_wording_matches_the_real_gates():
    """門檻只喺 Python 計；頁面嗰句說明唔可以靜靜走樣。"""
    from leader_gap import classify_gap
    text = (Path(__file__).resolve().parents[2] / "static_template.html").read_text(encoding="utf-8")
    assert f"勝率係次高嗰匹 {WIN_RATIO} 倍或以上" in text and "領先第二名 3 分或以上" in text
    assert all(classify_gap(3.0, 0, r)["category"] == "clear" and classify_gap(2.9, 0, r)["category"] == "close" for r in ("hkjc", "au"))


def sealed(scores):
    """封存時嘅原有模型勝率：同封存 code 一樣嘅公式。"""
    raw = [math.exp(_au_engine_weight() * s / 10) for s in scores]
    return [x / sum(raw) for x in raw]


def test_attach_binds_au_meeting_and_waits_without_trial():
    horses = [{"horse_number": 1, "horse_name": "O'Hara", "ability_score": 70}, {"horse_number": 2, "horse_name": "B", "ability_score": 66}]
    one, two = sealed((70, 66))
    trial = [{"no": "1", "name": "OHara", "p_win": .4, "mix_p": .5, "engine_p": one}, {"no": "2", "name": "B", "p_win": .3, "mix_p": .3, "engine_p": two}]
    race = lambda n, **x: {"race_number": n, "horses": copy.deepcopy(horses), "featured_pick": {"status": "pass"}, **x}
    data = {"meetings": [{"date": "2099-01-01", "venue": "MooneeValley", "region": "au"}],
            "races": {"2099-01-01|MooneeValley": {"races_by_analyst": {"Kelvin": [race(1), race(2), race(3, abandoned=True)]}}}}
    attach(data, au_trial={"meetings": [
        {"date": "2099-01-01", "meeting": "2099-01-01 Moonee Valley Race 1-8", "races": [{"race": "1", "horses": trial}]},
        {"date": "2099-01-02", "meeting": "2099-01-02 Moonee Valley Race 1-8", "races": [{"race": "2", "horses": trial}]}]})
    one, two, three = data["races"]["2099-01-01|MooneeValley"]["races_by_analyst"]["Kelvin"]
    assert one["featured_pick"]["status"] == "pass" and one["featured_pick"]["gap"] == 4.0
    assert two["featured_pick"] == {"status": "waiting"}
    assert "featured_pick" not in three


def au_race(edit=lambda h, t: None, out=None, was=(78, 74, 66), **extra):
    horses = [{"horse_number": n, "horse_name": f"馬{n}", "ability_score": s} for n, s in ((1, 78), (2, 74), (3, 66))]
    trial = [{"no": str(n), "name": f"馬{n}", "p_win": p, "mix_p": p, "engine_p": e} for (n, p), e in zip(((1, .5), (2, .3), (3, .2)), sealed(was))]
    edit(horses, trial)
    race = {"race_number": 1, "horses": horses, **extra}
    data = {"meetings": [{"date": "2099-01-01", "venue": "Test", "region": "au"}],
            "races": {"2099-01-01|Test": {"races_by_analyst": {"Kelvin": [race]}}}}
    attach(data, au_trial={"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01 Test Race 1-8", "races": [{"race": "1", "horses": trial}]}]},
           scratched={("2099-01-01", "Test", "1"): out} if out else None, now=1000)
    return race


def test_au_late_scratching_leaves_the_field_and_reaches_the_page():
    assert au_race()["featured_pick"]["leader"] == 1
    race = au_race(out={"1"})      # 分析仲係退出前版本
    assert race["late_scratched"] == ["1"]
    assert race["featured_pick"]["leader"] == 2 and race["featured_pick"]["win"] == .6
    assert "late_scratched" not in au_race()


def test_au_leader_changed_after_sealing_is_not_judged():
    assert au_race(lambda h, t: h[1].update(ability_score=84))["featured_pick"] == {"status": "changed"}


def test_au_gap_must_hold_in_both_the_sealed_and_current_scores():
    assert au_race()["featured_pick"]["status"] == "pass"
    assert au_race(was=(78, 76, 66))["featured_pick"]["failed"] == ["gap"]       # 封存時得 2 分，重評後先夠
    assert au_race(lambda h, t: h[1].update(ability_score=76))["featured_pick"]["failed"] == ["gap"]


def test_started_race_is_never_judged_and_keeps_only_a_prestart_result():
    old = {"status": "pass", "leader": 3, "judged_at": 800}
    assert au_race(start_time=1001, featured_pick=old)["featured_pick"]["leader"] == 1   # 未開跑照重新判
    assert au_race(start_time=1001)["featured_pick"]["judged_at"] == 1000
    assert au_race(start_time=900, featured_pick=old)["featured_pick"] == old
    for bad in (None, {"status": "pass", "leader": 3}, {**old, "judged_at": 950}, {"status": "waiting", "judged_at": 800}, "x"):
        assert "featured_pick" not in au_race(start_time=900, featured_pick=bad)


@pytest.mark.parametrize("groups", [None, [], {"Kelvin": None}, {"Kelvin": [None, 3]}, {"Kelvin": {"a": 1}}])
def test_broken_race_group_does_not_stop_the_build(groups):
    data = {"meetings": [{"date": "2099-01-01", "venue": "Test", "region": "au"}], "races": {"2099-01-01|Test": {"races_by_analyst": groups}}}
    attach(data)
    assert json.dumps(data)


@pytest.mark.parametrize("feed", [None, [], "x", {"meetings": None}, {"meetings": [None, 3, {"races": None}]},
                                  {"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin", "races": [None, {"race": "1", "horses": None}]}]}])
def test_broken_trial_feed_waits_instead_of_stopping_the_build(feed):
    horses, _ = hk()
    race = {"race_number": 1, "horses": horses}
    data = {"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
            "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}
    attach(data, hk_trial=feed)
    assert race["featured_pick"] == {"status": "waiting"}


def test_broken_trial_runner_is_changed():
    horses, trial = hk()
    race = {"race_number": 1, "horses": horses}
    data = {"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
            "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}
    attach(data, hk_trial={"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin", "races": [{"race": "1", "horses": [None, *trial]}]}]})
    assert race["featured_pick"] == {"status": "changed"}
