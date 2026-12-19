import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import leader_payoff_diagnostic as m


def test_settlement_requires_all_expected_winners():
    finish = [1, 2, 3]
    pools = {
        "QPL": [
            {"combination": "1,2", "dividend_hkd_per_10": 20},
            {"combination": "1,3", "dividend_hkd_per_10": 30},
            {"combination": "2,3", "dividend_hkd_per_10": 40},
        ]
    }
    pay = m.payouts(pools, "QPL", finish)
    assert len(pay) == 3
    assert sum(pay.get(x, 0) / 10 for x in m.bets("QPL", [1, 2, 3, 4, 5])["box"]) / 10 == pytest.approx(0.9)
    with pytest.raises(ValueError):
        m.payouts({"QPL": pools["QPL"][:2]}, "QPL", finish)


def test_trifecta_order_is_preserved():
    pools = {"TCE": [{"combination": "1,2,3", "dividend_hkd_per_10": 120}]}
    assert m.payouts(pools, "TCE", [1, 2, 3])[(1, 2, 3)] == 120
    with pytest.raises(ValueError):
        m.payouts(pools, "TCE", [1, 3, 2])
    assert len(m.bets("TCE", [1, 2, 3, 4, 5])["box"]) == 60
    assert len(m.bets("TCE", [1, 2, 3, 4, 5])["banker"]) == 12


def test_invalid_payouts_are_rejected():
    for price in [None, 0, float("nan"), True]:
        with pytest.raises(ValueError):
            m.payouts({"WIN": [{"combination": "1", "dividend_hkd_per_10": price}]}, "WIN", [1, 2, 3])


def test_html_requires_full_runner_position_match():
    race = {"date": "2020-09-06", "venue": "沙田", "race": 1, "positions": {1: 1, 2: 2, 3: 3}}
    html = """2020/09/06 第 1 場
    <div class="raceMeeting_select">賽事日期: 06/09/2020 沙田</div>
    <div class="race_tab">第 1 場</div>
    <div class="performance"><table>
    <tr><td>名次</td><td>馬號</td><td>馬名</td></tr>
    <tr><td>1</td><td>1</td><td>A</td></tr><tr><td>2</td><td>2</td><td>B</td></tr>
    <tr><td>3</td><td>3</td><td>C</td></tr></table></div>
    <div class="dividend_tab"><table><thead><tr><td>勝出組合</td></tr></thead><tbody>
    <tr><td>獨贏</td><td>1</td><td>20</td></tr></tbody></table></div>"""
    assert m.html_result(html, race)["WIN"][0]["dividend_hkd_per_10"] == 20
    with pytest.raises(ValueError):
        m.html_result(html, {**race, "positions": {1: 1, 2: 3, 3: 2}})
    for old, new in [("沙田", "跑馬地"), ("06/09/2020", "07/09/2020"), ("第 1 場</div>", "第 2 場</div>")]:
        with pytest.raises(ValueError):
            m.html_result(html.replace(old, new), race)
    awt = {**race, "venue": "沙田AWT"}
    with pytest.raises(ValueError):
        m.html_result(html, awt)
    awt_html = html.replace("第 1 場</div>", "第 1 場 賽道 : 全天候跑道</div>")
    assert m.html_result(awt_html, awt)["WIN"][0]["dividend_hkd_per_10"] == 20
