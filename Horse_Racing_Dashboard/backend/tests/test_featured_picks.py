"""精選三關同場次快照。資料經正式 parser／feed formatter 砌，版本只靠逐匹原始分。

澳洲：評分檔 → 封存（同 au_tabicl_paper 一樣嘅欄位）→ `au_trial_model_feed._format_race`；
      賽卡 → renderer 嘅總分行格式（一位小數）→ `parser_au` 正式解析；版本用 parser 同一條 `race_snapshot.card_scores_version`。
香港：評分檔 bytes → `hkjc_trial_model_feed.rankings`（feed 正式排序）；賽卡版本用 `parser_hkjc` 同一條函數。
"""
import copy
import json
import math
import sys
from decimal import Decimal
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND))
from services.featured_picks import HK_RAW_GAP, WIN_RATIO, _hk_display, attach, clear_unverified
from services.parser_au import _split_au_horse_blocks, parse_au_horse_block
from services.race_snapshot import card_scores_version, score_key

FUTURE = 4070908800      # 2099-01-01；冇開跑時間就唔會判
DAY = "2099-01-01"


def _skill(path):
    path = str(REPO / ".agents/skills" / path)
    if path not in sys.path:
        sys.path.insert(0, path)


# ---------------------------------------------------------------- 香港


HK_ROWS = [(1, 66.0, 67.0, .30, .6), (2, 63.0, 63.5, .20, .5), (3, 58.0, 57.5, .10, .2),
           *((n, 52.0 - n / 10, 51.0 - n / 10, .1, .1) for n in (11, 12, 13, 14))]


def hk_logic(rows=HK_ROWS, applied=True):
    """model_blend.apply 寫出嚟嘅樣：ability_score_raw = 合併後原始分，delta = 合併加減。"""
    return {"python_auto_model_blend": {"applied": applied, "reason": "" if applied else "新模型預測過期"},
            "horses": {str(n): {"horse_name": f"馬{n}", "python_auto": {
                "ability_score_raw": blend, "model_blend_delta": float(Decimal(str(blend)) - Decimal(str(own))),
                "model_blend_p": p}} for n, own, blend, _w, p in rows}}


def hk_feed_race(logic):
    _skill("hkjc_racing/hkjc_daily_auto")
    from hkjc_trial_model_feed import rankings
    ranked = rankings(logic)
    assert ranked is not None
    return {"race": "1", **ranked, "score_key": score_key({h["no"]: h["blend_raw"] for h in ranked["horses"]})}


def hk_card(logic, rows=HK_ROWS):
    """賽卡：顯示分用正式尺；名次跟合併原始分、同分跟馬號（正式 renderer 嘅排法）。"""
    show = _hk_display().to_display_scale
    scored = {int(n): h["python_auto"]["ability_score_raw"] for n, h in logic["horses"].items()}
    order = sorted(rows, key=lambda r: (-r[2], r[0]))
    rank = {r[0]: i for i, r in enumerate(order, 1)}
    horses = [{"horse_number": n, "horse_name": f"馬{n}", "rank": rank[n], "ability_score": round(show(blend), 2),
               "model_probability": {"win": w, "field_n": len(rows)}} for n, _own, blend, w, _p in rows]
    version = card_scores_version([(h["horse_number"], (h["ability_score"], h["ability_score"]), scored[h["horse_number"]]) for h in horses],
                                  "hkjc", blend_applied=logic["python_auto_model_blend"]["applied"])
    return horses, version


def hk_race(card_logic=None, feed_logic=None, edit=lambda horses: None, feed=True, **extra):
    card_logic = card_logic or hk_logic()
    horses, version = hk_card(card_logic)
    edit(horses)
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses, "score_version": version, **extra}
    trial = {"meetings": [{"date": DAY, "meeting": f"{DAY}_ShaTin", "races": [hk_feed_race(feed_logic or card_logic)]}]} if feed else None
    race["broken"] = attach({"meetings": [{"date": DAY, "venue": "ShaTin", "region": "hkjc"}],
                             "races": {f"{DAY}|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}, hk_trial=trial, now=1000)
    return race


def edited(rows, number, **change):
    out = []
    for n, own, blend, w, p in rows:
        if n == number:
            own, blend, p = change.get("own", own), change.get("blend", blend), change.get("p", p)
        out.append((n, own, blend, w, p))
    return out


def test_hk_same_logic_file_passes_on_raw_gap_and_shows_display_gap():
    race = hk_race()
    pick = race["featured_pick"]
    assert {k: pick[k] for k in ("status", "leader", "leader_name", "gap", "ratio", "win", "failed", "source")} == \
        {"status": "pass", "leader": 1, "leader_name": "馬1", "gap": 6.8, "ratio": 1.5, "win": .3, "failed": [], "source": "blend"}
    assert pick["own"] == {"win": .3} and pick["judged_at"] == 1000
    assert race["trial_same_version"] is True and race["win_covers_field"] is True


@pytest.mark.parametrize("change", [
    {"blend": 67.0001},              # 原始分郁 0.0001：顯示分同名次都唔變，但已經係另一次評分
])
def test_hk_any_rescore_is_another_version_even_if_display_is_identical(change):
    race = hk_race(feed_logic=hk_logic(edited(HK_ROWS, 1, **change)))
    assert race["featured_pick"] == {"status": "changed"}
    assert "trial_same_version" not in race          # 試驗頁唔並排兩版
    assert race["win_covers_field"] is True          # 賽卡自己嘅機率照樣覆蓋全場


def test_hk_tie_on_merged_score_is_the_same_version():
    """合併原始分同分、原有分唔同：舊做法用另一套排序誤判 changed；而家只睇原始分。"""
    rows = edited(edited(HK_ROWS, 11, own=49.0, blend=50.0), 12, own=51.0, blend=50.0)
    race = hk_race(card_logic=hk_logic(rows))
    assert race["featured_pick"]["status"] == "pass" and race["trial_same_version"] is True


def test_hk_unblended_card_is_never_judged_beside_the_trial_model():
    """混合失敗還原咗原有評分：就算摘要撞啱都唔判、唔並排，來源寫原有模型。"""
    plain = hk_logic(applied=False)
    horses, version = hk_card(plain)
    assert version["blend_applied"] is False
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses, "score_version": version}
    feed_race = {**hk_feed_race(hk_logic()), "score_key": version["key"]}
    attach({"meetings": [{"date": DAY, "venue": "ShaTin", "region": "hkjc"}],
            "races": {f"{DAY}|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}},
           hk_trial={"meetings": [{"date": DAY, "meeting": f"{DAY}_ShaTin", "races": [feed_race]}]}, now=1000)
    assert race["featured_pick"] == {"status": "changed"} and "trial_same_version" not in race


@pytest.mark.parametrize("version", [None, {}, {"key": "x"}, {"key": "A" * 64, "blend_applied": True}])
@pytest.mark.parametrize("now", [1000, FUTURE, FUTURE + 1])
def test_hk_card_without_a_valid_digest_is_changed(version, now):
    race = hk_race(edit=lambda h: None)
    race.pop("featured_pick")
    race["score_version"] = version
    attach({"meetings": [{"date": DAY, "venue": "ShaTin", "region": "hkjc"}],
            "races": {f"{DAY}|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}},
           hk_trial={"meetings": [{"date": DAY, "meeting": f"{DAY}_ShaTin", "races": [hk_feed_race(hk_logic())]}]}, now=now)
    if now < FUTURE:
        assert race["featured_pick"] == {"status": "changed"}
    assert "win_covers_field" not in race


@pytest.mark.parametrize("rows,edit,failed", [
    (edited(HK_ROWS, 2, own=63.2), lambda h: None, ["gap"]),                 # 原始差 2.8 = 顯示 6.4 分，未夠 3.0
    (edited(HK_ROWS, 2, own=63.00000000001), lambda h: None, ["gap"]),       # 嚴格比較
    (edited(HK_ROWS, 2, p=.7), lambda h: None, ["both"]),
    (edited(HK_ROWS, 2, p=.6), lambda h: None, ["both"]),                    # 試驗模型同分 = 冇一致首選
    (HK_ROWS, lambda h: h[1]["model_probability"].update(win=.21), ["ratio"]),
    (HK_ROWS, lambda h: (h[2]["model_probability"].update(win=.21), h[1]["model_probability"].update(win=.09)), ["ratio"]),
])
def test_each_gate_blocks_alone(rows, edit, failed):
    race = hk_race(card_logic=hk_logic(rows), edit=edit)
    assert (race["featured_pick"]["status"], race["featured_pick"]["failed"]) == ("no", failed)


def test_hk_raw_boundary_is_decimal_exact():
    rows = edited(edited(HK_ROWS, 1, own=66.0003, blend=67.0003), 2, own=63.0003)
    assert hk_race(card_logic=hk_logic(rows))["featured_pick"]["status"] == "pass"


def test_withdrawn_runner_is_ignored_even_as_old_trial_favourite():
    rows = [*HK_ROWS, (4, 99.0, 99.0, 0, .9)]
    logic = hk_logic(rows)
    horses, version = hk_card(logic, rows)
    horses[-1].update(scratched=True)            # 賽卡標明退出；試驗資料仲有佢
    horses[-1].pop("model_probability")
    for h in horses[:-1]:
        h["model_probability"]["field_n"] = 7
    race = {"race_number": 1, "start_time": FUTURE, "score_version": version, "horses": horses}
    attach({"meetings": [{"date": DAY, "venue": "ShaTin", "region": "hkjc"}],
            "races": {f"{DAY}|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}},
           hk_trial={"meetings": [{"date": DAY, "meeting": f"{DAY}_ShaTin", "races": [hk_feed_race(logic)]}]}, now=1000)
    assert race["featured_pick"]["leader"] == 1


@pytest.mark.parametrize("edit", [
    lambda h: h[1].update(horse_name="另一匹"), lambda h: h.append(copy.deepcopy(h[0])),
    lambda h: h[0].pop("model_probability"), lambda h: h[0].update(horse_name=""),
    lambda h: h[0]["model_probability"].pop("field_n"),
])
def test_changed_field_fails_closed(edit):
    assert hk_race(edit=edit)["featured_pick"] == {"status": "changed"}


@pytest.mark.parametrize("edit", [
    lambda h: h[1].update(scratched=True),
    lambda h: (h[0]["model_probability"].update(win=.39), h[6]["model_probability"].update(win=.01), h[6].update(scratched=True)),
    lambda h: h.pop(),
])
def test_hk_scratching_before_a_rescore_says_so(edit):
    assert hk_race(edit=edit)["featured_pick"] == {"status": "scratched"}


def test_hk_scratch_without_probabilities_still_waits_for_rescore():
    def edit(horses):
        horses[-1]["scratched"] = True
        for h in horses:
            h.pop("model_probability")
    assert hk_race(edit=edit)["featured_pick"]["status"] == "scratched"


@pytest.mark.parametrize("edit,ok", [
    (lambda h: None, True),
    (lambda h: h[1].update(scratched=True), False),
    (lambda h: (h[0]["model_probability"].update(win=.39), h[6]["model_probability"].update(win=.01), h[6].update(scratched=True)), False),
    (lambda h: h[1]["model_probability"].update(win=.1), False),
    (lambda h: h[1].pop("model_probability"), False),
])
def test_hk_win_flag_follows_the_current_field(edit, ok):
    """排名同試驗頁嘅機率只讀呢個標記；冇試驗資料都要有。"""
    race = hk_race(edit=edit, feed=False, win_covers_field=True, trial_same_version=True)
    assert race.get("win_covers_field", False) is ok
    assert "trial_same_version" not in race


def test_page_wording_matches_the_real_gates():
    """門檻只喺 Python 計；頁面嗰句說明唔可以靜靜走樣。"""
    from leader_gap import classify_gap
    text = (Path(__file__).resolve().parents[2] / "static_template.html").read_text(encoding="utf-8")
    assert f"勝率係次高嗰匹 {WIN_RATIO} 倍或以上" in text and "領先第二名 ${hk ? '約 6.8' : '3'} 分或以上" in text
    assert HK_RAW_GAP == 3.0 and round(HK_RAW_GAP * _hk_display().DISPLAY_SLOPE, 1) == 6.8
    assert all(classify_gap(3.0, 0, r)["category"] == "clear" and classify_gap(2.9, 0, r)["category"] == "close" for r in ("au",))


# ---------------------------------------------------------------- 澳洲

AU_RAW = (78.0234, 73.9623, 66.0321)
MEETING = f"{DAY} Test Race 1-8"


def _softmax(values):
    peak = max(values)
    weights = [math.exp(v - peak) for v in values]
    return [w / sum(weights) for w in weights]


def _au_version(raws):
    return card_scores_version([(i + 1, round(r, 1), r) for i, r in enumerate(raws)], "au")


def _seal(raws, p_win=(.5, .3, .2), mix=(.5, .3, .2)):
    """同 au_tabicl_paper 封存一樣嘅欄位：ability、engine_p 等。"""
    frozen = json.loads((REPO / ".agents/skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json").read_text(encoding="utf-8"))
    engine = _softmax([float(frozen["engine_weight"]) * r / 10 for r in raws])
    return {"schema": "au-tabicl-seal/v1", "race_no": 1, "date": DAY, "meeting": MEETING,
            "start_utc": "2099-01-01T03:00:00+00:00", "sealed_at": "2099-01-01T00:00:00+00:00",
            "horses": {str(i + 1): {"horse_name": f"馬{i + 1}", "ability": round(r, 6), "engine_p": engine[i],
                                    "mix_p": mix[i], "tabicl_p_win": p_win[i], "tabicl_p_top3": .5}
                       for i, r in enumerate(raws)}}


def _parsed_card(raws):
    """renderer 嘅馬匹標題同總分行（`{ability:.1f}`），再經 parser_au 正式解析。"""
    order = sorted(range(len(raws)), key=lambda i: -raws[i])
    text = "\n\n".join(
        f"### 【No.{i + 1}】 馬{i + 1} | 騎師: J | 練馬師: T | 負重: 56kg | 檔位: {i + 1}\n\n"
        f"⭐ 最終評級: **B** | 綜合戰力分: **{float(r):.1f}** | 排名: **{order.index(i) + 1}**\n"
        for i, r in enumerate(raws))
    parsed = [parse_au_horse_block(n, name, block) for n, name, block in _split_au_horse_blocks(text)]
    assert [h.ability_score for h in parsed] == [round(r, 1) for r in raws]
    return [{"horse_number": h.horse_number, "horse_name": h.horse_name, "ability_score": h.ability_score, "rank": h.rank}
            for h in parsed]


def au_race(tmp_path, *, sealed=AU_RAW, card=None, out=(), probs=(.5, .3, .2), edit=lambda h: None, now=1000, race=None, **extra):
    _skill("au_racing/au_daily_auto")
    from au_trial_model_feed import _format_race
    seal = _seal(sealed)                             # `card` = 封存之後重評過
    horses = _parsed_card(card or sealed)
    for h, p in zip(horses, probs):
        h["model_probability"] = {"win": p, "place": min(1, 2 * p), "places_paid": 3, "field_n": len(horses)}
    for h, raw in zip(horses, card or sealed):
        h["score_overlays"] = {"ability_score": raw}
        if extra.get("model_blend"):
            h["engine_rank"] = h["rank"]
    edit(horses)
    if race is None:
        race = {"race_number": 1, "start_time": FUTURE, **extra}
    race.update(horses=horses, score_version=_au_version(card or sealed))
    feed = {"meetings": [{"date": DAY, "meeting": MEETING, "races": [_format_race(seal)]}]}
    attach({"meetings": [{"date": DAY, "venue": "Test", "region": "au"}],
            "races": {f"{DAY}|Test": {"races_by_analyst": {"Kelvin": [race]}}}},
           au_trial=feed, scratched=None if out is None else {(DAY, "Test", "1"): set(out)}, now=now)
    return race


def test_au_same_sealed_logic_passes_after_one_decimal_parsing(tmp_path):
    """封存原始分 78.0234…，賽卡經正式 parser 得 78.0：舊做法反推勝率誤判 changed。"""
    race = au_race(tmp_path)
    pick = race["featured_pick"]
    assert (pick["status"], pick["leader"], pick["gap"], pick["win"]) == ("pass", 1, 4.0, .5)
    assert pick["own"] == {"win": .5, "place": 1, "places_paid": 3} and pick["source"] == "engine"
    assert race["trial_same_version"] is True and race["win_covers_field"] is True     # I214：澳洲試驗頁都有標記


def _expected_mix(raws, p_win=(.5, .3, .2)):
    """同 au_tabicl_paper 封存嗰條公式，獨立計一次。"""
    frozen = json.loads((REPO / ".agents/skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json").read_text(encoding="utf-8"))
    a, b = frozen["blend_weights"]
    return _softmax([a * r / 10 + b * math.log(p / (1 - p)) for r, p in zip(raws, p_win)])


@pytest.mark.parametrize("card", [
    tuple(r + 1 for r in AU_RAW),                  # 全場平移
    (AU_RAW[0], AU_RAW[2], AU_RAW[1]),             # 第二、三名對調
    (AU_RAW[0] + 2.5, *AU_RAW[1:]),
])
def test_au_rescore_after_sealing_is_remixed_with_the_latest_score(tmp_path, card):
    """封存後正式班幾乎必定重評：用最新原有分＋封存試驗機率重新合併，唔再成場「—」。"""
    race = au_race(tmp_path, card=card)
    assert "trial_same_version" not in race and "trial_mix_note" not in race
    want = _expected_mix(card)
    assert [race["trial_mix"][str(i + 1)]["win"] for i in range(3)] == pytest.approx(want, abs=1e-6)
    order = sorted(range(3), key=lambda i: -card[i])
    assert [race["trial_mix"][str(i + 1)]["old"] for i in order] == [1, 2, 3]
    assert race["featured_pick"]["status"] in ("pass", "no") and race["featured_pick"]["win"] == race["trial_mix"][str(race["featured_pick"]["leader"])]["win"]


def test_au_same_version_keeps_the_sealed_mix(tmp_path):
    assert [v["win"] for v in au_race(tmp_path)["trial_mix"].values()] == [.5, .3, .2]


def test_au_remix_drops_withdrawn_runner_and_renormalises(tmp_path):
    card = tuple(r + 1 for r in AU_RAW)
    want = _expected_mix(card[1:], (.3, .2))
    for race in (au_race(tmp_path, card=card, out={"1"}),               # 仲喺賽卡，退出名單有佢
                 au_race(tmp_path, card=card, edit=lambda h: h.pop(0))):  # 重評後已經唔喺賽卡
        assert set(race["trial_mix"]) == {"2", "3"}
        assert [race["trial_mix"][n]["win"] for n in "23"] == pytest.approx(want, abs=1e-6)


def test_au_runner_added_after_sealing_has_no_mix(tmp_path):
    race = au_race(tmp_path, edit=lambda h: h.append({**h[0], "horse_number": 9, "horse_name": "後備"}))
    assert race["trial_mix_note"] == "added" and "trial_mix" not in race
    assert race["featured_pick"] == {"status": "changed"}


def test_au_unreadable_weights_still_withdraw_the_ticket(tmp_path, monkeypatch):
    import blend_receipt
    def boom():
        raise PermissionError("x")
    monkeypatch.setattr(blend_receipt, "frozen", boom)
    race = au_race(tmp_path, card=tuple(r + 1 for r in AU_RAW), out={"2"},
                   ticket_preview={"pools": {"Q": {"rows": [{"numbers": [1, 2]}]}}})
    assert race["late_scratched"] == ["2"] and race["ticket_preview"]["notice"] == "scratched"
    assert race["trial_mix_note"] == "unknown" and race["featured_pick"] == {"status": "changed"}


def test_au_abandoned_race_has_no_mix(tmp_path):
    race = au_race(tmp_path, abandoned=True)
    assert race["trial_mix_note"] == "abandoned" and not {"trial_mix", "featured_pick"} & set(race)


def test_au_receipt_wins_over_remix(tmp_path):
    def ranks(horses):
        for h, rank in zip(horses, (2, 1, 3)):
            h["rank"] = rank
    race = au_race(tmp_path, card=tuple(r + 1 for r in AU_RAW), probs=(.35, .45, .2), edit=ranks, model_blend={"label": "x"})
    assert {n: (v["win"], v["rank"], v["old"]) for n, v in race["trial_mix"].items()} == {
        "1": (.35, 2, 1), "2": (.45, 1, 2), "3": (.2, 3, 3)}


@pytest.mark.parametrize("raw", [None, float("nan"), "x"])
def test_au_rescore_without_a_raw_score_shows_nothing(tmp_path, raw):
    race = au_race(tmp_path, card=tuple(r + 1 for r in AU_RAW), edit=lambda h: h[1]["score_overlays"].update(ability_score=raw))
    assert race["trial_mix_note"] == "unknown" and race["featured_pick"] == {"status": "changed"}


def test_au_blended_card_is_judged_on_the_original_model_gap(tmp_path):
    """混合排名開咗（D11）：頁面分係混合分；三關照用原有模型分，版本照對得返封存。"""
    def blended(horses, engine=(78.0, 74.0, 66.0)):
        for h, own, shown in zip(horses, engine, (76.0, 75.5, 66.5)):
            h.update(engine_ability_score=own, ability_score=shown)
    race = au_race(tmp_path, edit=blended, model_blend={"label": "x"})
    pick = race["featured_pick"]
    assert (pick["status"], pick["gap"], pick["source"]) == ("pass", 4.0, "blend")
    assert race["trial_same_version"] is True


def test_card_mixing_two_files_has_no_version():
    """頁面分同原始分唔夾 = 報告同評分檔唔同版。"""
    assert _au_version(AU_RAW)["key"] and card_scores_version([(1, 78.0, 78.2)], "au") is None
    assert card_scores_version([(1, (80.0, 80.02), 70.0)], "hkjc", blend_applied=True) is None
    assert card_scores_version([(1, 78.0, None)], "au") is None and card_scores_version([], "au") is None
    assert card_scores_version([(1, 78.0, 78.0), (1, 70.0, 70.0)], "au") is None


@pytest.mark.parametrize("borrowed", [True, False])
@pytest.mark.parametrize("out,notice", [((), None), ({"2"}, "scratched"), (None, "scratch_unknown")])
def test_open_ticket_is_withdrawn_when_a_runner_is_out(tmp_path, borrowed, out, notice):
    ticket = {"pools": {"Q": {"rows": [{"numbers": [1, 2]}]}}, **({"borrowed_fit_day": "2098-12-31"} if borrowed else {})}
    got = au_race(tmp_path, out=out, ticket_preview=copy.deepcopy(ticket))["ticket_preview"]
    if notice is None:
        assert got == ticket
    else:
        assert got == {"unavailable": True, "notice": notice}
    started = au_race(tmp_path, out=out, start_time=900, ticket_preview=copy.deepcopy(ticket))
    assert started["ticket_preview"] == {"unavailable": True, "notice": "scratch_unknown"}


def test_au_late_scratching_leaves_the_field_and_reaches_the_page(tmp_path):
    race = au_race(tmp_path, out={"1"})      # 分析仲係退出前版本
    assert race["late_scratched"] == ["1"]
    pick = race["featured_pick"]
    assert pick["leader"] == 2 and pick["win"] == .6
    assert pick["own"] is None                      # 原有機率仲包住退出馬：唔存，頁面寫「—」
    assert "win_covers_field" not in race and race["trial_same_version"] is True
    assert "late_scratched" not in au_race(tmp_path)


def test_au_already_rescored_scratch_does_not_mark_current_field(tmp_path):
    assert "late_scratched" not in au_race(tmp_path, out=["99"])


def test_unknown_scratchings_stop_au_judging_but_not_the_record(tmp_path):
    assert au_race(tmp_path, out=())["featured_pick"]["status"] == "pass"
    race = au_race(tmp_path, out=None)
    assert race["featured_pick"] == {"status": "changed"}
    assert not {"trial_same_version", "win_covers_field"} & set(race)
    old = {"status": "pass", "leader": 3, "leader_name": "馬3", "judged_at": 800}
    assert au_race(tmp_path, out=None, start_time=900, featured_pick=old)["featured_pick"] == old
    assert hk_race()["featured_pick"]["status"] == "pass"       # 香港唔靠呢張名單


def test_au_race_missing_from_scratch_feed_is_not_confirmed_empty(tmp_path):
    _skill("au_racing/au_daily_auto")
    from au_trial_model_feed import _format_race
    seal = _seal(AU_RAW)
    race = {"race_number": 1, "start_time": FUTURE, "horses": _parsed_card(AU_RAW), "score_version": _au_version(AU_RAW)}
    attach({"meetings": [{"date": DAY, "venue": "Test", "region": "au"}], "races": {f"{DAY}|Test": {"races_by_analyst": {"Kelvin": [race]}}}},
           au_trial={"meetings": [{"date": DAY, "meeting": MEETING, "races": [_format_race(seal)]}]}, scratched={}, now=1000)
    assert race["featured_pick"] == {"status": "changed"}


def test_au_renamed_runner_is_changed(tmp_path):
    race = au_race(tmp_path, edit=lambda h: h[1].update(horse_name="改咗名"))
    assert race["featured_pick"]["status"] == "changed" and "trial_mix" not in race


def test_started_race_keeps_the_prestart_display_not_the_new_card(tmp_path):
    """開跑後換咗後補、機率重新計：只沿用判嗰陣保存嘅完整顯示資料，唔同新賽卡拼埋。"""
    race = au_race(tmp_path, start_time=2000)
    saved = copy.deepcopy(race["featured_pick"])
    assert saved["status"] == "pass" and saved["judged_at"] == 1000
    def replaced(horses):
        horses[3 - 1].update(horse_name="後補馬")
        for h, p in zip(horses, (.88, .06, .06)):
            h["model_probability"].update(win=p, place=.95)
    again = au_race(tmp_path, card=(AU_RAW[0] + 2, *AU_RAW[1:]), edit=replaced, now=3000, race=race)
    assert again["featured_pick"] == saved          # 獨贏、入位、名都係賽前嗰份


def test_started_race_is_never_judged_and_keeps_only_a_prestart_result(tmp_path):
    old = {"status": "pass", "leader": 3, "leader_name": "馬3", "judged_at": 800}
    assert au_race(tmp_path, start_time=1001, featured_pick=old)["featured_pick"]["leader"] == 1   # 未開跑照重新判
    assert au_race(tmp_path, start_time=1001)["featured_pick"]["judged_at"] == 1000
    assert au_race(tmp_path, start_time=900, featured_pick=old)["featured_pick"] == old
    for bad in (None, {"status": "pass", "leader": 3}, {**old, "judged_at": 950}, {"status": "waiting", "judged_at": 800}, "x"):
        assert "featured_pick" not in au_race(tmp_path, start_time=900, featured_pick=bad)


def test_started_pick_does_not_bind_same_number_replacement(tmp_path):
    old = {"status": "pass", "leader": 1, "leader_name": "舊馬", "judged_at": 800}
    assert "featured_pick" not in au_race(tmp_path, start_time=900, featured_pick=old)


@pytest.mark.parametrize("start", [None, float("nan"), "x", 0, True])
def test_race_without_a_start_time_is_not_judged_and_keeps_its_record(tmp_path, start):
    """冇時間就證明唔到係賽前：唔判、唔覆寫、唔清舊紀錄。"""
    old = {"status": "pass", "leader": 3, "leader_name": "馬3", "judged_at": 800}
    assert "featured_pick" not in au_race(tmp_path, start_time=start)
    race = au_race(tmp_path, start_time=start, featured_pick=old)
    assert race["featured_pick"] == old
    race["start_time"] = 900                 # 時間返咗，舊紀錄照用
    attach({"meetings": [{"date": DAY, "venue": "Test", "region": "au"}],
            "races": {f"{DAY}|Test": {"races_by_analyst": {"Kelvin": [race]}}}}, now=1000)
    assert race["featured_pick"] == old


def test_tied_leader_does_not_depend_on_the_order_of_the_rows(tmp_path):
    tie = (78.0234, 77.9876, 66.0321)               # 顯示分同為 78.0
    first = au_race(tmp_path, sealed=tie)
    second = au_race(tmp_path, sealed=tie, edit=lambda h: h.reverse())
    assert first["featured_pick"] == second["featured_pick"]
    assert first["featured_pick"]["status"] == "no" and "both" in first["featured_pick"]["failed"]


# ---------------------------------------------------------------- 壞資料


def test_one_broken_race_is_reported_and_the_rest_still_get_judged():
    good = hk_race()
    good.pop("featured_pick")
    bad = {"race_number": 2, "start_time": FUTURE, "horses": [3, None]}
    data = {"meetings": [{"date": DAY, "venue": "ShaTin", "region": "hkjc"}],
            "races": {f"{DAY}|ShaTin": {"races_by_analyst": {"Kelvin": [good, bad]}}}}
    race_feed = hk_feed_race(hk_logic())
    broken = attach(data, now=1000, hk_trial={"meetings": [{"date": DAY, "meeting": f"{DAY}_ShaTin",
                                                            "races": [race_feed, {**race_feed, "race": "2"}]}]})
    assert bad["featured_pick"] == {"status": "changed"} and good["featured_pick"]["status"] == "pass"
    assert len(broken) == 1 and "ShaTin R2" in broken[0]


@pytest.mark.parametrize("groups", [None, [], {"Kelvin": None}, {"Kelvin": [None, 3]}, {"Kelvin": {"a": 1}}])
def test_broken_race_group_does_not_stop_the_build(groups):
    data = {"meetings": [{"date": DAY, "venue": "Test", "region": "au"}], "races": {f"{DAY}|Test": {"races_by_analyst": groups}}}
    attach(data)
    clear_unverified(data)
    assert json.dumps(data)


@pytest.mark.parametrize("feed", [None, [], "x", {"meetings": None}, {"meetings": [None, 3, {"races": None}]},
                                  {"meetings": [{"date": DAY, "meeting": f"{DAY}_ShaTin", "races": [None, {"race": "1", "horses": None}]}]}])
def test_broken_trial_feed_waits_instead_of_stopping_the_build(feed):
    horses, version = hk_card(hk_logic())
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses, "score_version": version}
    attach({"meetings": [{"date": DAY, "venue": "ShaTin", "region": "hkjc"}],
            "races": {f"{DAY}|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}, hk_trial=feed)
    assert race["featured_pick"] == {"status": "waiting"}


def test_broken_trial_runner_is_changed():
    horses, version = hk_card(hk_logic())
    race = {"race_number": 1, "start_time": FUTURE, "horses": horses, "score_version": version}
    feed_race = hk_feed_race(hk_logic())
    feed_race["horses"] = [None, *feed_race["horses"]]
    attach({"meetings": [{"date": DAY, "venue": "ShaTin", "region": "hkjc"}],
            "races": {f"{DAY}|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}},
           hk_trial={"meetings": [{"date": DAY, "meeting": f"{DAY}_ShaTin", "races": [feed_race]}]}, now=1000)
    assert race["featured_pick"] == {"status": "changed"}


def test_hk_unapplied_blend_is_changed_even_when_feed_missing():
    horses, version = hk_card(hk_logic())
    version['blend_applied'] = False
    race = {'race_number': 1, 'start_time': FUTURE, 'horses': horses, 'score_version': version}
    data = {'meetings': [{'date': DAY, 'venue': 'ShaTin', 'region': 'hkjc'}],
            'races': {f'{DAY}|ShaTin': {'races_by_analyst': {'Kelvin': [race]}}}}
    attach(data, hk_trial=None, now=1000)
    assert race['featured_pick'] == {'status': 'changed'}


def test_featured_preserves_full_leader_display_at_judgement():
    race = hk_race()
    horse = race['horses'][0]
    horse['analysis_summary'] = {'good': ['original']}
    horse['silk_url'] = 'before.svg'
    data = {'meetings': [{'date': DAY, 'venue': 'ShaTin', 'region': 'hkjc'}],
            'races': {f'{DAY}|ShaTin': {'races_by_analyst': {'Kelvin': [race]}}}}
    feed = {'meetings': [{'date': DAY, 'meeting': f'{DAY}_ShaTin', 'races': [hk_feed_race(hk_logic())]}]}
    attach(data, hk_trial=feed, now=1000)
    saved = race['featured_pick']['display_horse']
    horse['silk_url'] = 'after.svg'
    horse['analysis_summary']['good'][0] = 'new'
    assert saved['silk_url'] == 'before.svg'
    assert saved['analysis_summary']['good'] == ['original']


def test_clear_unverified_drops_open_verdicts_and_flags_but_keeps_prestart_records():
    """成個精選計唔到：上次發佈嘅 pass 唔可以照舊顯示。"""
    old = {"status": "pass", "leader": 1, "leader_name": "A", "judged_at": 800}
    open_race = {"race_number": 1, "start_time": FUTURE, "horses": [{"horse_number": 1, "horse_name": "A"}],
                 "featured_pick": old, "win_covers_field": True, "trial_same_version": True, "late_scratched": ["2"]}
    started = {**copy.deepcopy(open_race), "race_number": 2, "start_time": 900}
    data = {"meetings": [{"date": DAY, "venue": "Test", "region": "au"}],
            "races": {f"{DAY}|Test": {"races_by_analyst": {"Kelvin": [open_race, started]}}}}
    clear_unverified(data, now=1000)
    assert set(open_race) == {"race_number", "start_time", "horses"}
    assert started["featured_pick"] == old and "win_covers_field" not in started


# ---------------------------------------------------------------- 退出名單（退款共用）


def test_au_missing_odds_is_not_confirmed_empty(tmp_path):
    from services.au_refund_export import _latest_scratched
    with pytest.raises(OSError):
        _latest_scratched(tmp_path, strict=True)


def test_au_malformed_odds_is_not_confirmed_empty(tmp_path):
    from services.au_refund_export import _latest_scratched
    (tmp_path / "Odds.json").write_text(json.dumps({"snapshots": {}}))
    with pytest.raises(OSError):
        _latest_scratched(tmp_path, strict=True)


def _refund_folder(tmp_path):
    folder = tmp_path / "2099-01-01 Test Race 1-8"
    folder.mkdir()
    (folder / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": FUTURE}}))
    (folder / "AU_Refund_Pick.json").write_text(json.dumps({"races": {"1": {"horse_number": 1, "horse_name": "A", "price": 2, "runners": 8,
                                                                          "active_numbers": list(range(1, 9))}}}))
    return folder


def test_refund_pick_does_not_assume_unknown_scratches_are_empty(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from services.au_refund_export import build
    _refund_folder(tmp_path)
    result = build(tmp_path, tmp_path / "status.json", now=datetime(2099, 1, 1, tzinfo=ZoneInfo("Australia/Sydney")))
    row = result["meetings"][0]["races"][0]
    assert row["reason"] == "unverified_scratches" and "number" not in row


def test_refund_uses_the_scratching_list_it_is_given(tmp_path):
    """同一次生成已讀好嘅名單：退款同精選用同一份，唔會再讀一次 Odds.json。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from services.au_refund_export import build
    _refund_folder(tmp_path)
    now = datetime(2099, 1, 1, tzinfo=ZoneInfo("Australia/Sydney"))
    row = build(tmp_path, tmp_path / "status.json", now=now, scratched={(DAY, "Test", "1"): {"1"}})["meetings"][0]["races"][0]
    assert row["scratched"] is True and row["runners"] == 7 and row["third_refund"] is False
    row = build(tmp_path, tmp_path / "status.json", now=now, scratched={(DAY, "Test", "1"): set()})["meetings"][0]["races"][0]
    assert row["scratched"] is False and row["third_refund"] is True


def test_snapshot_rejects_replaced_runner_before_exposing_trial_version():
    from services.race_snapshot import build_race
    race = {"score_version": {"key": "a" * 64},
            "horses": [{"horse_number": 1, "horse_name": "Original"}]}
    trial = {"score_key": "a" * 64, "horses": [{"no": 1, "name": "Original"}]}
    assert build_race(race, trial, "au", [])['same_version'] is True
    trial['horses'][0]['name'] = 'Replacement'
    snap = build_race(race, trial, "au", [])
    assert snap['same_version'] is False and snap['trial'] is None


def test_blended_au_original_probabilities_do_not_use_blended_values(tmp_path):
    def edit(horses):
        for h in horses:
            h["model_probability"].update(place=None, engine_status="ok", engine_win=.25, engine_place=.55)
    pick = au_race(tmp_path, edit=edit, model_blend={"label": "x"})["featured_pick"]
    assert pick["own"] == {"win": .25, "place": .55, "places_paid": 3}


def test_blended_au_missing_original_probabilities_are_not_substituted(tmp_path):
    def edit(horses):
        for h in horses:
            h["model_probability"].update(engine_status="unavailable", engine_win=None, engine_place=None)
    pick = au_race(tmp_path, edit=edit, model_blend={"label": "x"})["featured_pick"]
    assert pick["status"] == "pass" and pick["own"] is None


def test_scratch_verification_uses_last_prestart_list_and_current_ticket():
    from services.featured_picks import _attach_race
    ticket = {'pools': {'Q': {'rows': [{'numbers': [1, 2]}]}}}
    race = {'start_time': 100, 'horses': [{'horse_number': 1}, {'horse_number': 2}], 'ticket_preview': copy.deepcopy(ticket)}
    _attach_race(race, None, 'au', {'2'}, 90)
    assert race['ticket_preview']['notice'] == 'scratched'
    assert race['verified_scratchings'] == ['2']
    race['ticket_preview'] = copy.deepcopy(ticket)
    _attach_race(race, None, 'au', None, 95)
    assert race['ticket_preview']['notice'] == 'scratch_unknown'
    race['ticket_preview'] = copy.deepcopy(ticket)
    _attach_race(race, None, 'au', set(), 100)
    assert race['ticket_preview']['notice'] == 'scratched'
    race['ticket_preview'] = copy.deepcopy(ticket)
    _attach_race(race, None, 'au', set(), 101)
    assert race['ticket_preview']['notice'] == 'scratched'
    race.pop('verified_scratchings')
    race['ticket_preview'] = copy.deepcopy(ticket)
    _attach_race(race, None, 'au', set(), 101)
    assert race['ticket_preview']['notice'] == 'scratch_unknown'


def test_qp_live_usage_documents_output_argument():
    import ast
    from pathlib import Path
    path = Path(__file__).resolve().parents[3] / 'docs/experiments/patches/featured_picks_20261224/qp_live.py'
    tree = ast.parse(path.read_text())
    assert '季 output.csv' in ast.get_docstring(tree).splitlines()[0]
    assert any(isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute)
               and node.value.attr == 'argv' and isinstance(node.slice, ast.Constant)
               and node.slice.value == 5 for node in ast.walk(tree))


@pytest.mark.parametrize("runners,prices,want", [
    ([1, 2, 3], {"1": {"Sportsbet-FixedWin": 2.0}}, {"2"}),                                        # runners 本身包住退出馬，正常
    ([1, 2, 2], {"1": {"Sportsbet-FixedWin": 2.0}}, None),                                         # 兩個 2 號
    ([1, 2, 3], {"2": {"Sportsbet-FixedWin": 9.0}}, None),                                         # 標咗退出但仲有價
])
def test_contradictory_scratching_is_unverified(tmp_path, runners, prices, want):
    from services.au_refund_export import _latest_scratched
    (tmp_path / "Odds.json").write_text(json.dumps({"snapshots": [{
        "captured_at": "2026-12-23T12:00:00+11:00", "races": {"3": prices},
        "field": {"3": {"runners": runners, "scratched": [2]}}}]}), encoding="utf-8")
    assert _latest_scratched(tmp_path)["3"][1] == want
