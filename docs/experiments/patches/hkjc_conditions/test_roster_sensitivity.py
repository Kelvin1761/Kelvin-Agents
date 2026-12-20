import gzip
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import roster_sensitivity as subject
from test_dead_heat_audit import inputs, page, row


DAY = '2023-01-01'


def model_inputs():
    cards = [{"date": DAY, "race": number, "venue":"沙田", "picks": list(range(1, 6)),
              "horses": [{"n":n, "raw": 50 - n} for n in range(1, 6)]} for number in range(1, 5)]
    rosters = {(DAY, number): {n: f"HK_2020_A{n:03d}" for n in range(1,6)} for number in range(1,5)}
    return cards, rosters, {DAY: {1, 2, 3, 4}}


def test_rank_projection_does_not_require_result_field_or_position():
    cards, rosters, calendar = model_inputs()
    base = subject.project(cards, rosters, calendar)
    assert [x[1] for x in base[1][DAY]] == [1, 2, 3]
    for race in cards:
        race["field"] = 4
        race["horses"][0].update(pos=None, odds=1.01)
    assert subject.project(cards, rosters, calendar) == base
    assert subject.triple.select_days(cards, calendar=calendar)[0][DAY] is None
    assert all("pos" not in h for race in base[0] for h in race["horses"])


@pytest.mark.parametrize("case", ["duplicate","different","missing","additional"])
def test_identity_conflicts_are_not_silently_repaired(case):
    cards, rosters, calendar = model_inputs()
    if case == "duplicate":
        rosters[DAY, 1][1] = rosters[DAY, 1][4]
    elif case == "missing":
        del rosters[DAY, 2]
    elif case == "additional":
        rosters[DAY, 5] = rosters[DAY, 4]
    else:
        rosters[DAY, 3][7] = rosters[DAY, 3].pop(5)
    with pytest.raises(ValueError):
        subject.project(cards, rosters, calendar)


def unplaced(tmp_path, monkeypatch, code, *, wrong=False):
    race, card, rows = inputs()
    race.update(field=4, picks=[5, 1, 2, 3, 4])
    race["horses"].append({"n":5, "pos":None})
    roster = {n:h["HKJC馬匹ID"] for n,h in card.items()}
    roster[5] = "HK_2020_A005"
    html = page(rows+[row(code, 5, "A005")]).replace(
        '<div class="raceMeeting_select">', '<div class="raceMeeting_select"><div class="race_tab">track</div>')
    with gzip.open(tmp_path / (DAY+"_1.html.gz"), "wt", encoding="utf-8") as stream:
        stream.write(html)
    historic = subject.dead_heat_place.audit.historic
    monkeypatch.setattr(historic, "_page_identity", lambda *_: True)
    monkeypatch.setattr(historic, "race_conditions", lambda *_: ("", "草地"))
    monkeypatch.setattr(historic, "parse_html", lambda _: {
        "WIN": [{"combination":"1", "dividend_hkd_per_10": 13.0}],
        "PLA": [{"combination":str(n), "dividend_hkd_per_10": 12.0} for n in ([1,2] if wrong else [1,2,3])]})
    return subject.verify_nonfinish(race, 5, roster, tmp_path, tmp_path)


@pytest.mark.parametrize("code", ["WXNR","TNP","WV","UNKNOWN"])
def test_uncertain_or_withdrawn_never_booked_as_a_loss(tmp_path, monkeypatch, code):
    with pytest.raises(ValueError):
        unplaced(tmp_path, monkeypatch, code)


def test_losing_nonfinisher_requires_all_dividends_for_each_market(tmp_path, monkeypatch):
    record, amounts, issues = unplaced(tmp_path,monkeypatch,"PU")
    assert record["horse"] == 5 and not record["WIN"]["hit"]
    assert amounts == {"WIN":0.0,"PLA":0.0} and not issues
    record, amounts, issues = unplaced(tmp_path,monkeypatch,"FE",wrong=True)
    assert "PLA" not in record and amounts == {"WIN":0.0}
    assert issues == {"PLA":"dividend_result_mismatch"}


def test_joint_scope_and_no_imputed_return():
    cards, rosters, calendar = model_inputs()
    _, chosen, _, _ = subject.project(cards, rosters, calendar)
    item = {"result_verified": True, "payout_verified": True, "hit": True}
    evidence = {(DAY, number): {"horse": 1, "WIN": item, "PLA": item} for number in (1,2,3)}
    returns = {key: {"WIN": 3.0, "PLA": 2.0} for key in evidence}
    result, seasons = subject.summarize(chosen, {DAY: None}, evidence, returns)
    assert result["combined"]["WIN"]["triple"]["return"] == 27.0
    assert result["old"]["WIN"]["triple"]["days"] == 0 and seasons["2022"] == result["extra"]
    del returns[DAY,1]["PLA"]
    with pytest.raises(ValueError,match="price evidence mismatch"):
        subject.summarize(chosen, chosen, evidence, returns)
    del evidence[DAY,1]["PLA"]
    result, seasons = subject.summarize(chosen, chosen, evidence, returns)
    assert result["combined"]["WIN"]["triple"]["days"] == 0 and not seasons
