import copy
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.featured_picks import HK_RAW_GAP, WIN_RATIO, _au_engine_weight, _hk_display, attach, judge


FUTURE = 4070908800      # 2099-01-01；冇開跑時間就唔會判


def show(raw):
    return round(_hk_display().to_display_scale(raw), 2)


def hk():
    """賽卡用顯示分、試驗資料用原始分，同真嘅一樣：合併分 = 原有原始分 + 模型調整。"""
    rows = [(1, 66.0, 67.0, .30, .6), (2, 63.0, 63.5, .20, .5), (3, 58.0, 57.5, .10, .2),
            *((n, 52.0 - n / 10, 51.0 - n / 10, .1, .1) for n in (11, 12, 13, 14))]
    horses = [{"horse_number": n, "horse_name": f"馬{n}", "rank": i, "ability_score": show(blend), "model_probability": {"win": w, "field_n": 7}}
              for i, (n, _, blend, w, _p) in enumerate(rows, 1)]
    trial = [{"no": str(n), "name": f"馬{n}", "current_raw": own, "blend_raw": blend, "p": p} for n, own, blend, _, p in rows]
    return horses, trial


def hk_attach(horses, trial=None, **extra):
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses, **extra}
    feed = {"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin", "races": [{"race": "1", "horses": trial}]}]} if trial is not None else None
    broken = attach({"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
                     "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}, hk_trial=feed, now=1000)
    race["broken"] = broken
    return race


def test_hk_gate_is_three_raw_points_but_the_page_gets_display_points():
    got = judge(*hk(), "hkjc")
    assert got == {"status": "pass", "leader": 1, "gap": 6.8, "ratio": 1.5, "win": .3, "failed": []}
    horses, trial = hk()
    trial[1].update(current_raw=63.2)        # 原始差 2.8 = 顯示 6.4 分：遠過 3 分，但未夠歷史嗰條線
    got = judge(horses, trial, "hkjc")
    assert (got["status"], got["failed"], got["gap"]) == ("no", ["gap"], 6.4)


@pytest.mark.parametrize("edit", [
    lambda h, t: t[0].update(blend_raw=67.2),                                        # 試驗資料重評過，賽卡未
    lambda h, t: h[1].update(ability_score=show(64.4)),                              # 賽卡重評過
    lambda h, t: (h[0].update(rank=2), h[1].update(rank=1)),                         # 名次唔夾
    lambda h, t: t.pop(), lambda h, t: t.append({**t[-1], "no": "15", "name": "馬15"}),
    lambda h, t: t[0].pop("blend_raw"), lambda h, t: h[0].pop("rank"),
])
def test_hk_card_and_trial_from_different_runs_are_not_judged(edit):
    horses, trial = hk()
    edit(horses, trial)
    race = hk_attach(horses, trial)
    assert race["featured_pick"] == {"status": "changed"}
    assert "win_covers_field" not in race          # 試驗頁都唔好將兩版資料並排
    assert hk_attach(*hk())["featured_pick"]["status"] == "pass"


@pytest.mark.parametrize("edit,failed", [
    (lambda h, t: t[1].update(current_raw=63.2), ["gap"]),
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


def test_hk_display_tie_ranked_by_raw_score_is_still_the_same_run():
    """正式名次用兩位小數顯示分排、同分跟馬號；原始分差少少唔算另一版。"""
    horses, trial = hk()
    for row in (3, 4):
        trial[row].update(blend_raw=50.0 + row / 1000)
        horses[row].update(ability_score=show(50.0035))
    assert show(50.003) == show(50.004)
    horses[3]["rank"], horses[4]["rank"] = horses[4]["rank"], horses[3]["rank"]
    assert hk_attach(horses, trial)["featured_pick"]["status"] == "pass"


def test_withdrawn_runner_is_ignored_even_as_old_trial_favourite():
    horses, trial = hk()
    horses.append({"horse_number": 4, "horse_name": "馬4", "scratched": True})
    trial.append({"no": "4", "name": "馬4", "current_raw": 99, "blend_raw": 99, "p": .9})
    assert judge(horses, trial, "hkjc")["leader"] == 1


@pytest.mark.parametrize("edit", [
    lambda h, t: t.pop(1), lambda h, t: t[1].update(name="另一匹"), lambda h, t: t.append(dict(t[0])),
    lambda h, t: h.append(copy.deepcopy(h[0])), lambda h, t: t[0].update(p=float("nan")),
    lambda h, t: h[0].pop("model_probability"), lambda h, t: h[0].update(horse_name=""),
    lambda h, t: h[0]["model_probability"].pop("field_n"),
])
def test_changed_field_fails_closed(edit):
    horses, trial = hk()
    edit(horses, trial)
    assert hk_attach(horses, trial)["featured_pick"] == {"status": "changed"}


@pytest.mark.parametrize("edit", [
    lambda h: h[1].update(scratched=True),
    lambda h: (h[0]["model_probability"].update(win=.39), h[6]["model_probability"].update(win=.01), h[6].update(scratched=True)),   # 退出嗰匹得 1%，總和睇唔出
    lambda h: h.pop(),
])
def test_hk_scratching_before_a_rescore_says_so(edit):
    """有馬退出、機率仲係舊名單：講明等重評，唔好叫「資料未對得上」。"""
    horses, trial = hk()
    edit(horses)
    assert hk_attach(horses, trial)["featured_pick"] == {"status": "scratched"}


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
    race = hk_attach(horses, win_covers_field=True)
    assert race.get("win_covers_field", False) is ok


def test_page_wording_matches_the_real_gates():
    """門檻只喺 Python 計；頁面嗰句說明唔可以靜靜走樣。"""
    from leader_gap import classify_gap
    text = (Path(__file__).resolve().parents[2] / "static_template.html").read_text(encoding="utf-8")
    assert f"勝率係次高嗰匹 {WIN_RATIO} 倍或以上" in text and "領先第二名 ${hk ? '約 6.8' : '3'} 分或以上" in text
    assert HK_RAW_GAP == 3.0 and round(HK_RAW_GAP * _hk_display().DISPLAY_SLOPE, 1) == 6.8
    assert all(classify_gap(3.0, 0, r)["category"] == "clear" and classify_gap(2.9, 0, r)["category"] == "close" for r in ("au",))


def sealed(scores):
    """封存時嘅原有模型勝率：同封存 code 一樣嘅公式。"""
    raw = [math.exp(_au_engine_weight() * s / 10) for s in scores]
    return [x / sum(raw) for x in raw]


def test_attach_binds_au_meeting_and_waits_without_trial():
    horses = [{"horse_number": 1, "horse_name": "O'Hara", "ability_score": 70}, {"horse_number": 2, "horse_name": "B", "ability_score": 66}]
    one, two = sealed((70, 66))
    trial = [{"no": "1", "name": "OHara", "p_win": .4, "mix_p": .5, "engine_p": one}, {"no": "2", "name": "B", "p_win": .3, "mix_p": .3, "engine_p": two}]
    race = lambda n, **x: {"race_number": n, "start_time": FUTURE, "horses": copy.deepcopy(horses), "featured_pick": {"status": "pass"}, **x}
    data = {"meetings": [{"date": "2099-01-01", "venue": "MooneeValley", "region": "au"}],
            "races": {"2099-01-01|MooneeValley": {"races_by_analyst": {"Kelvin": [race(1), race(2), race(3, abandoned=True)]}}}}
    attach(data, au_trial={"meetings": [
        {"date": "2099-01-01", "meeting": "2099-01-01 Moonee Valley Race 1-8", "races": [{"race": "1", "horses": trial}]},
        {"date": "2099-01-02", "meeting": "2099-01-02 Moonee Valley Race 1-8", "races": [{"race": "2", "horses": trial}]}]})
    one, two, three = data["races"]["2099-01-01|MooneeValley"]["races_by_analyst"]["Kelvin"]
    assert one["featured_pick"]["status"] == "pass" and one["featured_pick"]["gap"] == 4.0
    assert two["featured_pick"] == {"status": "waiting"}
    assert "featured_pick" not in three


def au_race(edit=lambda h, t: None, out=(), was=(78, 74, 66), **extra):
    horses = [{"horse_number": n, "horse_name": f"馬{n}", "ability_score": s} for n, s in ((1, 78), (2, 74), (3, 66))]
    trial = [{"no": str(n), "name": f"馬{n}", "p_win": p, "mix_p": p, "engine_p": e} for (n, p), e in zip(((1, .5), (2, .3), (3, .2)), sealed(was))]
    edit(horses, trial)
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses, **extra}
    data = {"meetings": [{"date": "2099-01-01", "venue": "Test", "region": "au"}],
            "races": {"2099-01-01|Test": {"races_by_analyst": {"Kelvin": [race]}}}}
    attach(data, au_trial={"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01 Test Race 1-8", "races": [{"race": "1", "horses": trial}]}]},
           scratched=None if out is None else {("2099-01-01", "Test", "1"): out}, now=1000)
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
    assert au_race(was=(78, 76, 66))["featured_pick"]["status"] == "changed"       # 封存時得 2 分，重評後先夠
    assert au_race(lambda h, t: h[1].update(ability_score=76))["featured_pick"]["status"] == "changed"


def test_started_race_is_never_judged_and_keeps_only_a_prestart_result():
    old = {"status": "pass", "leader": 3, "leader_name": "馬3", "judged_at": 800}
    assert au_race(start_time=1001, featured_pick=old)["featured_pick"]["leader"] == 1   # 未開跑照重新判
    assert au_race(start_time=1001)["featured_pick"]["judged_at"] == 1000
    assert au_race(start_time=900, featured_pick=old)["featured_pick"] == old
    for bad in (None, {"status": "pass", "leader": 3}, {**old, "judged_at": 950}, {"status": "waiting", "judged_at": 800}, "x"):
        assert "featured_pick" not in au_race(start_time=900, featured_pick=bad)


@pytest.mark.parametrize("start", [None, float("nan"), "x", 0, True])
def test_race_without_a_start_time_is_not_judged_and_keeps_its_record(start):
    """冇時間就證明唔到係賽前：唔判、唔覆寫、唔清舊紀錄。"""
    old = {"status": "pass", "leader": 3, "leader_name": "馬3", "judged_at": 800}
    assert "featured_pick" not in au_race(start_time=start)
    race = au_race(start_time=start, featured_pick=old)
    assert race["featured_pick"] == old
    race["start_time"] = 900                 # 時間返咗，舊紀錄照用
    attach({"meetings": [{"date": "2099-01-01", "venue": "Test", "region": "au"}],
            "races": {"2099-01-01|Test": {"races_by_analyst": {"Kelvin": [race]}}}}, now=1000)
    assert race["featured_pick"] == old


def test_unknown_scratchings_stop_au_judging_but_not_the_record():
    assert au_race(out=())["featured_pick"]["status"] == "pass"
    assert au_race(out=None)["featured_pick"] == {"status": "changed"}
    old = {"status": "pass", "leader": 3, "leader_name": "馬3", "judged_at": 800}
    assert au_race(out=None, start_time=900, featured_pick=old)["featured_pick"] == old
    assert hk_attach(*hk())["featured_pick"]["status"] == "pass"       # 香港唔靠呢張名單


def test_tied_leader_does_not_depend_on_the_order_of_the_rows():
    def tie(h, t):
        h[1].update(ability_score=78)
    def swapped(h, t):
        tie(h, t); h.reverse(); t.reverse()
    first, second = au_race(tie, was=(78, 74, 66)), au_race(swapped, was=(78, 74, 66))
    assert first["featured_pick"] == second["featured_pick"]
    assert first["featured_pick"]["status"] == "changed"


def test_one_broken_race_is_reported_and_the_rest_still_get_judged(monkeypatch):
    horses, trial = hk()
    bad = {"race_number": 1, "start_time": FUTURE, "horses": [3, None]}
    good = {"race_number": 2, "start_time": FUTURE, "horses": horses}
    data = {"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
            "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [bad, good]}}}}
    broken = attach(data, now=1000, hk_trial={"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin",
                    "races": [{"race": n, "horses": trial} for n in ("1", "2")]}]})
    assert bad["featured_pick"] == {"status": "changed"} and good["featured_pick"]["status"] == "pass"
    assert len(broken) == 1 and "ShaTin R1" in broken[0]


@pytest.mark.parametrize("groups", [None, [], {"Kelvin": None}, {"Kelvin": [None, 3]}, {"Kelvin": {"a": 1}}])
def test_broken_race_group_does_not_stop_the_build(groups):
    data = {"meetings": [{"date": "2099-01-01", "venue": "Test", "region": "au"}], "races": {"2099-01-01|Test": {"races_by_analyst": groups}}}
    attach(data)
    assert json.dumps(data)


@pytest.mark.parametrize("feed", [None, [], "x", {"meetings": None}, {"meetings": [None, 3, {"races": None}]},
                                  {"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin", "races": [None, {"race": "1", "horses": None}]}]}])
def test_broken_trial_feed_waits_instead_of_stopping_the_build(feed):
    horses, _ = hk()
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses}
    data = {"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
            "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}
    attach(data, hk_trial=feed)
    assert race["featured_pick"] == {"status": "waiting"}


def test_broken_trial_runner_is_changed():
    horses, trial = hk()
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses}
    data = {"meetings": [{"date": "2099-01-01", "venue": "ShaTin", "region": "hkjc"}],
            "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}
    attach(data, hk_trial={"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin", "races": [{"race": "1", "horses": [None, *trial]}]}]})
    assert race["featured_pick"] == {"status": "changed"}


def test_raw_gap_below_three_does_not_pass():
    horses, trial = hk()
    trial[1]['current_raw'] = 63.04
    assert judge(horses, trial, 'hkjc')['status'] == 'no'


def test_hk_one_cent_display_difference_is_changed():
    horses, trial = hk()
    horses[0]['ability_score'] += .01
    assert hk_attach(horses, trial)['featured_pick']['status'] == 'changed'


def test_hk_renamed_runner_does_not_validate_trial_win():
    horses, trial = hk()
    trial[0]['name'] = '另一匹'
    assert 'win_covers_field' not in hk_attach(horses, trial)


def test_au_missing_unscratched_runner_is_changed():
    assert au_race(lambda h, t: h.pop(1))['featured_pick']['status'] == 'changed'


def test_au_changed_nonleader_scores_are_changed():
    assert au_race(lambda h, t: h[1].update(ability_score=73))['featured_pick']['status'] == 'changed'


def test_hk_equal_display_scores_still_check_raw_order():
    horses, trial = hk()
    for i in (3, 4):
        trial[i]['blend_raw'] = 50.003 + (i - 3) * .001
        horses[i]['ability_score'] = show(trial[i]['blend_raw'])
    assert hk_attach(horses, trial)['featured_pick']['status'] == 'changed'


def test_hk_raw_boundary_decimal_exact():
    horses, trial = hk()
    trial[0]['current_raw'], trial[1]['current_raw'] = 66.0003, 63.0003
    assert judge(horses, trial, 'hkjc')['status'] == 'pass'


def test_au_missing_odds_is_not_confirmed_empty(tmp_path):
    from services.au_refund_export import _latest_scratched
    with pytest.raises(OSError):
        _latest_scratched(tmp_path, strict=True)


def test_au_missing_race_from_scratch_feed_is_not_confirmed_empty():
    horses = [{"horse_number": n, "horse_name": f"馬{n}", "ability_score": s} for n, s in ((1, 78), (2, 74))]
    trial = [{"no": str(n), "name": f"馬{n}", "p_win": p, "mix_p": p, "engine_p": e} for (n, p), e in zip(((1, .6), (2, .4)), sealed((78, 74)))]
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses}
    data = {"meetings": [{"date": "2099-01-01", "venue": "Test", "region": "au"}], "races": {"2099-01-01|Test": {"races_by_analyst": {"Kelvin": [race]}}}}
    feed = {"meetings": [{"date": "2099-01-01", "meeting": "Test", "races": [{"race": "1", "horses": trial}]}]}
    attach(data, au_trial=feed, scratched={}, now=1000)
    assert race['featured_pick']['status'] == 'changed'


def test_refund_pick_does_not_assume_unknown_scratches_are_empty(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from services.au_refund_export import build
    folder = tmp_path / '2099-01-01 Test Race 1-8'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': FUTURE}}))
    (folder / 'AU_Refund_Pick.json').write_text(json.dumps({'races': {'1': {'horse_number': 1, 'horse_name': 'A', 'price': 2, 'runners': 8, 'active_numbers': list(range(1, 9))}}}))
    result = build(tmp_path, tmp_path / 'status.json', now=datetime(2099, 1, 1, tzinfo=ZoneInfo('Australia/Sydney')))
    row = result['meetings'][0]['races'][0]
    assert row['reason'] == 'unverified_scratches' and 'number' not in row


def test_au_malformed_odds_is_not_confirmed_empty(tmp_path):
    from services.au_refund_export import _latest_scratched
    (tmp_path / 'Odds.json').write_text(json.dumps({'snapshots': {}}))
    with pytest.raises(OSError):
        _latest_scratched(tmp_path, strict=True)


def test_started_pick_does_not_bind_same_number_replacement():
    old = {'status': 'pass', 'leader': 1, 'leader_name': '舊馬', 'judged_at': 800}
    race = au_race(lambda h, t: h[0].update(horse_name='後補馬'), start_time=900, featured_pick=old)
    assert 'featured_pick' not in race
