"""NBA 合併盤純記錄腳本 nba_combo_prices：解析、滾球／已開波唔收、預算用盡寫 reason。離線假資料。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_sportsbet_groups import claw  # noqa: E402
import nba_combo_prices as combo  # noqa: E402

DAY = "2030-01-01"
TIP = datetime(2030, 1, 1, 10, tzinfo=claw.AU_TZ)
PRA = {"name": "Jay Tatum - Pts + Reb + Ast", "id": 60, "eventId": 123, "selections": [
    {"name": "Jay Tatum Over", "price": {"winPriceNum": 87, "winPriceDen": 100, "handicap": 30.5}},
    {"name": "Under", "price": {"winPrice": 1.87}, "handicap": {"display": "+30.5"}}]}
SINGLE = {"name": "Jay Tatum - Points", "id": 61, "selections": [{"name": "Over 22.5", "price": {"winPrice": 1.9}}]}
CARD = {"statusCode": "A", "bettingStatus": "PRICED",
        "marketGrouping": [{"name": "Player Points", "id": 911}, {"name": "Player Points + Rebounds + Assists", "id": 950}]}


def extractor(card=CARD, tabs=([PRA, SINGLE],), tip=TIP):
    ex = claw.SportsbetNBAExtractor(target_date=DAY)
    ex.fetch_daily_matches = lambda: [{"tag": "BOS_LAL", "event_id": 123, "event_local_date": DAY,
                                       "event_start_time": tip.isoformat(), "game_name": "x"}]
    ex._group_json = Mock(side_effect=[card, *tabs])
    return ex


def test_parse_market_only_four_full_game_combos():
    assert combo.parse_market("A B - Pts + Reb + Ast") == ("main", "A B", "pra", None)
    assert combo.parse_market("A B - Points + Rebounds") == ("main", "A B", "pr", None)
    assert combo.parse_market("A B - Alt Pts + Ast") == ("alt", "A B", "pa", None)
    assert combo.parse_market("A B - Reb + Ast") == ("main", "A B", "ra", None)
    assert combo.parse_market("To Record 25+ Pts + Reb") == ("milestone", None, "pr", 24.5)
    for name in ("A B - Points", "A B - Pts + Pts", "A B - 1st Quarter Pts + Reb", "To Record 5+ Steals", None):
        assert combo.parse_market(name) is None


@pytest.mark.parametrize("name", ["Player Points, Rebounds and Assists Markets", "Player Points and Rebounds Markets",
                                  "Player Points and Assists Markets", "Player Rebounds and Assists Markets"])
def test_real_tab_names_match(name):  # 2027-01-02 真實 SportCard 分頁名
    assert combo.GROUP.fullmatch(name)


@pytest.mark.parametrize("name", ["Player Points Markets", "Player Steals and Blocks Markets", "Player Performance Double Markets"])
def test_other_tabs_ignored(name):
    assert not combo.GROUP.fullmatch(name)


def test_real_market_shapes_are_collected():  # 2027-01-02 BOS_UTA 真實格式
    price = lambda n: {"winPrice": 1 + n / 1000, "winPriceNum": n, "winPriceDen": 1000, "priceCode": "L"}
    main = {"name": "Jay Tatum - Pts + Reb + Ast", "statusCode": "A", "selections": [
        {"name": "Jay Tatum Over", "statusCode": "A", "unformattedHandicap": "17.5", "displayHandicap": "+17.5", "price": price(890)},
        {"name": "Jay Tatum Under", "statusCode": "A", "unformattedHandicap": "17.5", "price": price(870)}]}
    ladder = {"name": "To Record 10+ Pts + Reb + Ast", "statusCode": "A", "selections": [{"name": "Jay Tatum", "statusCode": "A", "price": price(80)}]}
    rows = combo.collect(DAY, extractor(tabs=([main, ladder],)))
    assert [(r["kind"], r["player"], r["line"], r["side"], r["odds"]) for r in rows] == [
        ("main", "Jay Tatum", 17.5, "over", 1.89), ("main", "Jay Tatum", 17.5, "under", 1.87),
        ("milestone", "Jay Tatum", 9.5, "over", 1.08)]


def test_total_deadline_keeps_rows_already_read(tmp_path, monkeypatch):
    import time
    import nba_market_ledger
    monkeypatch.setattr(nba_market_ledger, "ledger_root", lambda: tmp_path)
    monkeypatch.setattr(combo, "BUDGET_S", 0.2)

    def slow(day, extractor, rows):
        rows.append({"row_type": "combo_price"})
        try:
            time.sleep(5)
        except Exception:  # 逐場嘅 except 唔可以食咗總時限
            pytest.fail("deadline swallowed")
    monkeypatch.setattr(combo, "collect", slow)
    (tmp_path / "combo").mkdir()
    (tmp_path / "combo" / f"{DAY}.jsonl").write_text('{"half')   # 上次中斷留低半行
    started = time.monotonic()
    assert combo.main(["--date", DAY]) == 0 and time.monotonic() - started < 3
    lines = (tmp_path / "combo" / f"{DAY}.jsonl").read_text().splitlines()
    assert lines[0] == '{"half' and [json.loads(x)["row_type"] for x in lines[1:]] == ["combo_price", "combo_reason"]
    assert json.loads(lines[-1])["reason"] == "budget_exhausted"


def test_parse_selection_fraction_decimal_and_bad_data():
    over, under = PRA["selections"]
    assert combo.parse_selection(over, "Jay Tatum") == ("over", 30.5, 1.87)
    assert combo.parse_selection(under, "Jay Tatum") == ("under", 30.5, 1.87)
    for bad in (None, {"name": "Other Guy Over", "price": {"winPrice": 2.0, "handicap": 30.5}},
                {"name": "Over", "price": {"winPrice": "N/A", "handicap": 30.5}},
                {"name": "Over", "price": {"winPrice": 2.0, "handicap": 30}}):
        assert combo.parse_selection(bad, "Jay Tatum") is None


def test_collect_reads_only_combo_tab_with_its_own_read_time():
    ex = extractor()
    rows = combo.collect(DAY, ex)
    prices = [r for r in rows if r["row_type"] == "combo_price"]
    assert [(r["market"], r["line"], r["side"], r["odds"]) for r in prices] == [
        ("pra", 30.5, "over", 1.87), ("pra", 30.5, "under", 1.87)]
    assert all(r["game"] == "BOS_LAL" and r["player"] == "Jay Tatum" and r["read_at"] and r["tip_off"] for r in prices)
    assert ex._group_json.call_args_list[1].args[0].endswith("/Events/123/MarketGroupings/950/Markets")
    assert ex._group_json.call_count == 2


@pytest.mark.parametrize("card,why", [(dict(CARD, isLive=True), "live_or_unpriced"),
                                      (dict(CARD, bettingStatus="SUSPENDED"), "live_or_unpriced"),
                                      (dict(CARD, marketGrouping=[{"name": "Player Points", "id": 911}]), "no_combo_tab")])
def test_live_or_no_tab_writes_reason_only(card, why, capsys):
    ex = extractor(card=card)
    rows = combo.collect(DAY, ex)
    assert [r["reason"] for r in rows] == [why] and ex._group_json.call_count == 1
    assert why in capsys.readouterr().err


def test_started_game_never_requested():
    ex = extractor(tip=datetime.now(timezone.utc) - timedelta(minutes=1))
    rows = combo.collect(DAY, ex)
    assert [r["reason"] for r in rows] == ["started"] and not ex._group_json.called


def test_in_play_rows_and_selections_are_not_kept():
    for market in (dict(PRA, selections=[dict(s, inPlay=True) for s in PRA["selections"]]), dict(PRA, isLive=True)):
        rows = combo.collect(DAY, extractor(tabs=([market],)))
        assert [r["reason"] for r in rows] == ["no_combo_price"]


def test_budget_exhausted_writes_reason_and_warns(capsys):
    clock = iter([0, 0, 88, 88])
    ex = extractor()
    rows = combo.collect(DAY, ex, clock=lambda: next(clock))
    assert [r["reason"] for r in rows] == ["budget_exhausted"] and ex._group_json.call_count == 1
    assert "budget_exhausted" in capsys.readouterr().err


def test_main_failure_appends_reason_to_own_file_and_exits_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_NBA_MARKET_LEDGER_ROOT", str(tmp_path))
    monkeypatch.setattr(claw.SportsbetNBAExtractor, "fetch_daily_matches", Mock(side_effect=RuntimeError("斷網")))
    assert combo.main(["--date", DAY]) == 0
    assert combo.main(["--date", DAY]) == 0
    rows = [json.loads(line) for line in (tmp_path / "combo" / f"{DAY}.jsonl").read_text().splitlines()]
    assert [r["reason"] for r in rows] == ["fetch_failed", "fetch_failed"]
    assert not (tmp_path / "ledger").exists()


@pytest.mark.parametrize("body", [
    {"eventId": 987, "markets": [PRA]}, {"bettingStatus": "SUSPENDED", "markets": [PRA]},
    {"event": {"isLive": True}, "markets": [PRA]},
    {"markets": [{**PRA, "selections": [{**x, "eventId": 987} for x in PRA["selections"]]}]},
    {"markets": [{**PRA, "selections": [{**x, "marketId": 987} for x in PRA["selections"]]}]}])
def test_mismatched_identity_or_suspended_wrapper_is_not_kept(body):
    assert not [r for r in combo.collect(DAY, extractor(tabs=(body,))) if r["row_type"] == "combo_price"]
