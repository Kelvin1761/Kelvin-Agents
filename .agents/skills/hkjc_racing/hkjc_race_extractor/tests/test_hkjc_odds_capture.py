"""HKJC 賽前賠率快照：解析、追加、失敗形狀。全部離線，冇一個測試打 HKJC。

fixture `hkjc_pmpools_win_pla_20261014_HV.json` 係 2026-10-14 跑馬地真實回應
（只留 R1/R2 各三匹），所以欄位形狀係真嘅，唔係估出嚟嘅 —— AU 試過用假設
markup 寫 fixture，測試一路綠而 parser 喺真頁面回 0 匹。
"""
from __future__ import annotations

import copy
import gzip
import importlib.util
import json
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "hkjc_odds_capture.py"
_SPEC = importlib.util.spec_from_file_location("hkjc_odds_capture_test", SCRIPT)
oc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(oc)

FIXTURE = HERE / "fixtures" / "hkjc_pmpools_win_pla_20261014_HV.json"
AT = datetime(2026, 10, 14, 1, 0, tzinfo=timezone.utc)


def _payload() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _getter(payload: dict, *, gz: bool = False):
    calls: list[str] = []

    def get(url: str) -> bytes:
        calls.append(url)
        raw = json.dumps(payload).encode()
        return gzip.compress(raw) if gz else raw

    get.calls = calls  # type: ignore[attr-defined]
    return get


def _capture(tmp_path: Path, payload: dict, label: str = "prerace", **kw):
    return oc.capture_meeting(tmp_path, race_date="2026-10-14", venue="HappyValley",
                              venue_code="HV", label=label, getter=_getter(payload),
                              captured_at=kw.get("at", AT))


# ── query 一定要同官方網頁一模一樣（白名單） ─────────────────────────────────

def test_stripped_query_matches_the_whitelisted_form():
    """改一個欄位／次序，server 就回 WHITELIST_ERROR。呢條釘住 token 序列。"""
    got = oc.strip_ignored(oc.PM_POOL_QUERY)
    assert got.startswith(
        "query sp4e_racing_pmPool($date:String$venueCode:String"
        "$oddsTypes:[OddsType]$raceNo:Int){raceMeetings(date:$date venueCode:$venueCode)"
        "{pmPools(oddsTypes:$oddsTypes raceNo:$raceNo){id status sellStatus oddsType "
        "lastUpdateTime oddsLastUpdateTime guarantee minTicketCost name_en name_ch "
        "leg{number races}cWinSelections{composite name_ch name_en starters}"
        "oddsNodes{combString oddsValue hotFavourite oddsDropValue "
        "bankerOdds{combString oddsValue}}}}}")
    assert got.endswith("}}}}}")
    assert "  " not in got and "," not in got


def test_one_get_covers_the_whole_meeting_win_and_place():
    url = oc.build_url("2026-10-14", "hv")
    assert url.startswith("https://info.cld.hkjc.com/graphql/base-get/?")
    variables = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["variables"][0])
    assert variables == {"date": "2026-10-14", "venueCode": "HV", "raceNo": 0,
                         "oddsTypes": ["WIN", "PLA"]}


# ── 解析 ────────────────────────────────────────────────────────────────────

def test_win_and_place_join_per_runner_from_the_real_response():
    races = oc.parse_pools(_payload())
    assert sorted(races) == ["1", "2"]
    assert races["1"]["runners"]["1"] == {"win": 4.9, "place": 2.4}
    assert races["1"]["runners"]["2"] == {"win": 23.0, "place": 6.3}
    assert races["2"]["runners"]["3"] == {"win": 3.2, "place": 1.5}
    assert races["1"]["pre_race"] is True
    assert races["1"]["win_updated"].startswith("2026-10-14T09:")


def test_horse_numbers_drop_the_leading_zero_to_match_logic():
    races = oc.parse_pools(_payload())
    assert "01" not in races["1"]["runners"] and "1" in races["1"]["runners"]


def test_a_non_numeric_price_is_a_scratching_not_a_price():
    payload = _payload()
    for pool in payload["data"]["raceMeetings"][0]["pmPools"]:
        if pool["leg"]["races"] == [1]:
            pool["oddsNodes"][1]["oddsValue"] = "SCR"
    races = oc.parse_pools(payload)
    assert races["1"]["scratched"] == ["2"]
    assert "2" not in races["1"]["runners"], "退出馬唔可以留一邊嘅價"


def test_a_closed_pool_is_flagged_as_not_pre_race():
    """停售後嘅價係開跑後嘅 —— 回測靠 `pre_race` 過濾，所以一定要標。"""
    payload = _payload()
    for pool in payload["data"]["raceMeetings"][0]["pmPools"]:
        if pool["leg"]["races"] == [2] and pool["oddsType"] == "WIN":
            pool["sellStatus"] = "STOP_SELL"
    races = oc.parse_pools(payload)
    assert races["1"]["pre_race"] is True
    assert races["2"]["pre_race"] is False


# ── 寫檔：追加、唔覆蓋 ────────────────────────────────────────────────────────

def test_snapshots_append_with_timestamp_and_label(tmp_path):
    first = _capture(tmp_path, _payload(), label="prerace")
    second = _capture(tmp_path, _payload(), label="lineup",
                      at=datetime(2026, 10, 14, 2, 0, tzinfo=timezone.utc))
    assert first["status"] == second["status"] == "ok"
    assert first["races"] == 2 and first["runners"] == 6
    doc = json.loads((tmp_path / oc.ODDS_HISTORY).read_text(encoding="utf-8"))
    assert [s["label"] for s in doc["snapshots"]] == ["prerace", "lineup"]
    assert doc["snapshots"][0]["captured_at"] == "2026-10-14T01:00:00.000000+00:00"
    assert doc["scoring_input"] is False
    assert doc["venue_code"] == "HV"


def test_only_one_file_is_written_and_it_is_not_a_scoring_input(tmp_path):
    _capture(tmp_path, _payload())
    written = {p.name for p in tmp_path.iterdir()}
    assert written == {oc.ODDS_HISTORY, ".hkjc-odds-history.lock"}
    assert not oc.ODDS_HISTORY.endswith("Facts.md")
    assert "Logic" not in oc.ODDS_HISTORY


def test_a_corrupt_history_is_kept_aside_not_overwritten(tmp_path):
    (tmp_path / oc.ODDS_HISTORY).write_text("{not json", encoding="utf-8")
    _capture(tmp_path, _payload())
    backups = list(tmp_path.glob(oc.ODDS_HISTORY + ".corrupt-*"))
    assert len(backups) == 1 and backups[0].read_text() == "{not json"
    doc = json.loads((tmp_path / oc.ODDS_HISTORY).read_text(encoding="utf-8"))
    assert len(doc["snapshots"]) == 1


def test_pools_not_open_yet_write_nothing(tmp_path):
    empty = {"data": {"raceMeetings": [{"pmPools": []}]}}
    assert _capture(tmp_path, empty)["status"] == "not_open"
    assert not (tmp_path / oc.ODDS_HISTORY).exists()
    assert _capture(tmp_path, {"data": {"raceMeetings": []}})["status"] == "not_open"


def test_an_all_closed_meeting_writes_nothing(tmp_path):
    payload = _payload()
    for pool in payload["data"]["raceMeetings"][0]["pmPools"]:
        pool["sellStatus"] = "STOP_SELL"
    assert _capture(tmp_path, payload)["status"] == "closed"
    assert not (tmp_path / oc.ODDS_HISTORY).exists()


# ── 失敗一定要係例外，唔可以扮「冇賠率」 ─────────────────────────────────────

def test_whitelist_error_raises_instead_of_looking_empty(tmp_path):
    """官方改咗 query 之後會變呢個形狀：data 係 null，好似「未開盤」—— 唔准咁讀。"""
    payload = {"errors": [{"message": "Internal server error - WHITELIST_ERROR"}],
               "data": {"raceMeetings": None}}
    with pytest.raises(oc.OddsCaptureError, match="WHITELIST_ERROR"):
        _capture(tmp_path, payload)
    assert not (tmp_path / oc.ODDS_HISTORY).exists()


def test_http_failure_raises(tmp_path):
    def boom(url):
        raise TimeoutError("timed out")
    with pytest.raises(oc.OddsCaptureError, match="TimeoutError"):
        oc.fetch_pools("2026-10-14", "HV", getter=boom)


def test_non_json_raises():
    with pytest.raises(oc.OddsCaptureError, match="JSON"):
        oc.fetch_pools("2026-10-14", "HV", getter=lambda url: b"<html>blocked</html>")


def test_gzip_body_is_decoded():
    """HKJC 回 gzip，就算冇 Accept-Encoding 都會。"""
    got = oc.fetch_pools("2026-10-14", "HV", getter=_getter(_payload(), gz=True))
    assert got["data"]["raceMeetings"][0]["pmPools"]


def test_parse_does_not_mutate_the_payload():
    payload = _payload()
    before = copy.deepcopy(payload)
    oc.parse_pools(payload)
    assert payload == before


@pytest.mark.parametrize("label", ["live_t10_R1", "live_t5_R1", "live_t2_R1", "live_t1_R1"])
@pytest.mark.parametrize("pool_type", ["WIN", "PLA"])
def test_live_closed_target_does_not_append(tmp_path, label, pool_type):
    payload = _payload()
    _capture(tmp_path, payload, label=label)
    path = tmp_path / oc.ODDS_HISTORY
    before = path.read_bytes()
    for pool in payload['data']['raceMeetings'][0]['pmPools']:
        if pool['leg']['races'] == [1] and pool['oddsType'] == pool_type:
            pool['sellStatus'] = 'STOP_SELL'
    with pytest.raises(oc.OddsCaptureError, match='R1'):
        _capture(tmp_path, payload, label=label)
    assert path.read_bytes() == before


def test_live_missing_place_does_not_write(tmp_path):
    payload = _payload()
    pools = payload['data']['raceMeetings'][0]['pmPools']
    pools[:] = [p for p in pools if not (p['leg']['races'] == [1] and p['oddsType'] == 'PLA')]
    with pytest.raises(oc.OddsCaptureError, match='R1'):
        _capture(tmp_path, payload, label='live_t10_R1')
    assert not (tmp_path / oc.ODDS_HISTORY).exists()


@pytest.mark.parametrize("label", ["live_t10_R1", "live_t5_R1", "live_t2_R1", "live_t1_R1"])
def test_live_same_label_is_deduplicated_under_write_lock(tmp_path, label):
    _capture(tmp_path, _payload(), label=label)
    path = tmp_path / oc.ODDS_HISTORY
    before = path.read_bytes()
    _capture(tmp_path, _payload(), label=label)
    assert path.read_bytes() == before


def test_exotic_capture_appends_and_preserves_win_bytes(tmp_path):
    exotic = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())
    urls = []
    def getter(url):
        variables = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["variables"][0])
        urls.append(variables)
        return json.dumps(exotic if variables["oddsTypes"] == ["QIN", "QPL"] else _payload()).encode()
    args = dict(race_date="2026-10-14", venue="HappyValley", venue_code="HV",
                label="prerace", captured_at=AT)
    baseline = tmp_path / "baseline"
    oc._capture_win_meeting(baseline, getter=_getter(_payload()), **args)
    actual = tmp_path / "actual"
    oc.capture_meeting(actual, getter=getter, **args)
    assert (baseline / oc.ODDS_HISTORY).read_bytes() == (actual / oc.ODDS_HISTORY).read_bytes()
    oc.capture_meeting(actual, getter=getter, **args)
    doc = json.loads((actual / oc.EXOTIC_HISTORY).read_text())
    assert len(doc["snapshots"]) == 2
    pools = doc["snapshots"][0]["races"]["1"]
    assert pools["QIN"]["odds"] == {"02,05": 12.5}
    assert pools["QPL"]["odds"] == {"02,05": 3.2}
    assert pools["QIN"]["status"] == "START_SELL"
    assert pools["QIN"]["lastUpdateTime"] == "2026-12-16T10:00:00+08:00"
    assert urls[1]["raceNo"] == 0


def test_exotic_failure_does_not_affect_win_and_vice_versa(tmp_path):
    exotic = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())
    def getter(url):
        types = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["variables"][0])["oddsTypes"]
        if types == ["QIN", "QPL"]:
            raise TimeoutError("exotic")
        return json.dumps(_payload()).encode()
    args = dict(race_date="2026-10-14", venue="HappyValley", venue_code="HV", label="test", captured_at=AT)
    assert oc.capture_meeting(tmp_path, getter=getter, **args)["status"] == "ok"
    assert (tmp_path / oc.ODDS_HISTORY).exists()
    def reverse(url):
        types = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["variables"][0])["oddsTypes"]
        if types == ["WIN", "PLA"]:
            raise TimeoutError("win")
        return json.dumps(exotic).encode()
    with pytest.raises(oc.OddsCaptureError):
        oc.capture_meeting(tmp_path, getter=reverse, **args)
    assert (tmp_path / oc.EXOTIC_HISTORY).exists()


@pytest.mark.parametrize("comb", ["02,05", "2,5", "05,02"])
def test_exotic_combination_normalized(comb):
    payload = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())
    pool = payload["data"]["raceMeetings"][0]["pmPools"][0]
    pool["oddsNodes"] = [{"combString": comb, "oddsValue": "12.5"}]
    assert oc.parse_exotic_pools(payload)["1"]["QIN"]["odds"] == {"02,05": 12.5}


@pytest.mark.parametrize("comb", ["02,02", "00,03", "x,03"])
def test_exotic_invalid_combination_rejected(comb):
    payload = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())
    pool = payload["data"]["raceMeetings"][0]["pmPools"][0]
    pool["oddsNodes"] = [{"combString": comb, "oddsValue": "12.5"}]
    assert oc.parse_exotic_pools(payload)["1"]["QIN"]["odds"] == {}


def test_exotic_concurrent_appends(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    exotic = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())
    barrier = Barrier(2)

    def capture(label):
        def getter(url):
            barrier.wait(timeout=5)
            return json.dumps(exotic).encode()
        oc.capture_exotic_meeting(tmp_path, race_date="2026-10-14", venue="HappyValley",
                                  venue_code="HV", label=label, getter=getter)

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(capture, ["first", "second"]))
    doc = json.loads((tmp_path / oc.EXOTIC_HISTORY).read_text())
    assert {snapshot["label"] for snapshot in doc["snapshots"]} == {"first", "second"}


def test_exotic_timeout_after_win_write(tmp_path, monkeypatch):
    calls = []

    def http_get(url, timeout=20.0):
        types = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["variables"][0])["oddsTypes"]
        calls.append((types, timeout))
        if types == ["QIN", "QPL"]:
            assert (tmp_path / oc.ODDS_HISTORY).exists()
            raise TimeoutError("exotic")
        return json.dumps(_payload()).encode()

    monkeypatch.setattr(oc, "_http_get", http_get)
    result = oc.capture_meeting(tmp_path, race_date="2026-10-14", venue="HappyValley",
                                venue_code="HV", label="test")
    assert result["status"] == "ok"
    assert calls == [(["WIN", "PLA"], 20.0), (["QIN", "QPL"], 10.0)]


@pytest.mark.parametrize("label", ["live_t10_R1", "live_t30_R1"])
def test_live_capture_writes_win_and_exotic(tmp_path, label):
    exotic = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())

    def getter(url):
        types = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["variables"][0])["oddsTypes"]
        return json.dumps(exotic if types == ["QIN", "QPL"] else _payload()).encode()

    result = oc.capture_meeting(tmp_path, race_date="2026-10-14", venue="HappyValley",
                                venue_code="HV", label=label, getter=getter, captured_at=AT)
    assert result["status"] == "ok"
    win = json.loads((tmp_path / oc.ODDS_HISTORY).read_text())["snapshots"][-1]
    combinations = json.loads((tmp_path / oc.EXOTIC_HISTORY).read_text())["snapshots"][-1]
    assert win["label"] == combinations["label"] == label
    assert win["races"]["1"]["runners"]["1"]["win"] == 4.9
    assert combinations["races"]["1"]["QIN"]["odds"]["02,05"] == 12.5
    assert combinations["races"]["1"]["QPL"]["odds"]["02,05"] == 3.2


def test_live_exotic_snapshot_not_duplicated_on_retry(tmp_path):
    import json as _json
    from unittest import mock
    cap = oc
    payload = {"data": {"raceMeetings": [{"pmPools": [{"oddsType": "QIN", "leg": {"races": [1]},
              "sellStatus": "START_SELL", "oddsNodes": [{"combString": "1,2", "oddsValue": "8.5"}]}]}]}}
    with mock.patch.object(cap, "fetch_pools", return_value=payload):
        for _ in range(2):
            cap.capture_exotic_meeting(tmp_path, race_date="2026-12-16", venue="HappyValley",
                                       venue_code="HV", label="live_t10_R1")
        cap.capture_exotic_meeting(tmp_path, race_date="2026-12-16", venue="HappyValley",
                                   venue_code="HV", label="manual")
        cap.capture_exotic_meeting(tmp_path, race_date="2026-12-16", venue="HappyValley",
                                   venue_code="HV", label="manual")
    doc = _json.loads((tmp_path / cap.EXOTIC_HISTORY).read_text(encoding="utf-8"))
    labels = [s["label"] for s in doc["snapshots"]]
    assert labels.count("live_t10_R1") == 1
    assert labels.count("manual") == 2


@pytest.mark.parametrize("patch", [
    {"venue": "ShaTin"}, {"date": "2026-10-15"}, {"venue_code": "ST"},
    {"scoring_input": 0}, {"platform": "other"}, {"schema_version": True},
    {"source": None}, {"snapshots": {}}, "duplicate", "unbound"
])
def test_append_rejects_foreign_or_legacy_history_without_mutation(tmp_path, patch):
    identity = oc.exotic_identity("2026-10-14", "HappyValley", "HV")
    raw = json.dumps({**identity, "snapshots": []})
    if patch == "duplicate":
        raw = '{"date":"2025-01-01",' + raw[1:]
    elif patch == "unbound":
        raw = json.dumps({"date": identity["date"], "snapshots": []})
    else:
        raw = json.dumps({**json.loads(raw), **patch})
    path = tmp_path / oc.EXOTIC_HISTORY
    path.write_text(raw)
    with pytest.raises(ValueError):
        oc.append_exotic_snapshot(tmp_path, identity, {"label": "manual"})
    assert raw == path.read_text()


@pytest.mark.parametrize("bad", ["meeting", "pool", "pair", "leg"])
def test_dont_overwrite_ambiguous_exotic_payload(tmp_path, bad):
    data = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())
    meetings = data["data"]["raceMeetings"]
    pools = meetings[0]["pmPools"]
    if bad == "meeting":
        meetings.append(copy.deepcopy(meetings[0]))
    elif bad == "pool":
        pools.append(copy.deepcopy(pools[0]))
    elif bad == "pair":
        pools[0]["oddsNodes"] = [{"combString": "01,02", "oddsValue": "7.1"},
                                 {"combString": "2,1", "oddsValue": "8.2"}]
    elif bad == "leg":
        pools[0]["leg"]["races"] = [True]
    for label in ("live_t10_R1", None):
        with pytest.raises(ValueError):
            oc.capture_exotic_meeting(tmp_path, race_date="2026-10-14", venue="HappyValley",
                                      venue_code="HV", label=label,
                                      getter=lambda url: json.dumps(data).encode())
    assert not (tmp_path / oc.EXOTIC_HISTORY).exists()


@pytest.mark.parametrize("unpadded", [False, True])
@pytest.mark.parametrize("price", ["NaN", "Inf", "1", "0.8", True])
def test_exotic_price_always_finite_above_one(unpadded, price):
    pools = [{"oddsType": "QIN", "leg": {"races": [1]}, "sellStatus": "START_SELL",
              "oddsNodes": [{"combString": "1,2", "oddsValue": price}]}]
    payload = {"data": {"raceMeetings": [{"pmPools": pools}]}}
    assert oc.parse_exotic_pools(payload, unpadded=unpadded)["1"]["QIN"]["odds"] == {}


def test_captures_keep_subsecond_cutoff_for_live_quotes(tmp_path):
    exotic = json.loads((HERE / "fixtures" / "hkjc_pmpools_qin_qpl.json").read_text())
    def getter(url):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        is_combo = json.loads(query["variables"][0])["oddsTypes"] == ["QIN", "QPL"]
        return json.dumps(exotic if is_combo else _payload()).encode()
    for us, label in [(0, "live_t10_R1"), (1, "live_t5_R1"), (2, "manual")]:
        at = AT.replace(microsecond=us)
        assert oc.capture_meeting(tmp_path, race_date="2026-10-14", venue="HappyValley",
                                  venue_code="HV", label=label, getter=getter, captured_at=at)["status"] == "ok"
    for name in (oc.ODDS_HISTORY, oc.EXOTIC_HISTORY):
        rows = json.loads((tmp_path / name).read_bytes())["snapshots"]
        assert [s["captured_at"] for s in rows] == [
            AT.replace(microsecond=i).isoformat(timespec="microseconds") for i in (0, 1, 2)]


def test_live_worker_can_import_optional_hook_from_a_cold_path(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    import sys
    folder = str(SCRIPT.resolve().parents[2] / "hkjc_daily_auto")
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != folder])
    # Leave the real hook unimported and provide only an offline WIN / PLA capture.
    monkeypatch.delitem(sys.modules, "hkjc_exotic_shadow", raising=False)
    monkeypatch.setitem(sys.modules, "scipy", None)
    monkeypatch.setitem(sys.modules, "scipy.optimize", None)
    monkeypatch.setitem(sys.modules, "hkjc_daily_schedule", SimpleNamespace(
        capture_prerace_odds=lambda *a, **kw: {"status": "ok"}, notify=None, log=None))
    meeting = tmp_path / "2026-12-16_ShaTin"
    meeting.mkdir()
    (meeting / "HKJC_Exotic_Shadow.json").write_text('{"schema_version": 0}')
    args = SimpleNamespace(live_state=tmp_path / "state.json", meeting_dir=meeting,
                           missing_race=None, date="2026-12-16", venue_code="ST", label="live_t5_R1")
    assert oc.live_worker(args) == 0
    assert "live_t5_R1 invalid" in capsys.readouterr().err
    assert "live_t5_R1" in json.loads(args.live_state.read_bytes())["live_odds_done"]


def test_exotic_retry_keeps_target_and_changed_prices(tmp_path):
    identity = oc.exotic_identity("2026-12-16", "HappyValley", "HV")
    def append(races):
        oc.append_exotic_snapshot(tmp_path, identity, {"label": "live_t10_R1", "races": races})
    append({"2": {"QIN": {"odds": {"1,2": 4}}}})
    append({"1": {"QIN": {"odds": {"1,2": 5}}}})
    append({"1": {"QIN": {"odds": {"1,2": 5}}}})
    append({"1": {"QIN": {"odds": {"1,2": 6}}}})
    doc = json.loads((tmp_path / oc.EXOTIC_HISTORY).read_text())
    assert len(doc["snapshots"]) == 3
    assert [s["races"]["1"]["QIN"]["odds"]["1,2"] for s in doc["snapshots"][1:]] == [5, 6]


def test_exotic_live_dedupe_keeps_a_b_a(tmp_path):
    # 同標籤同場：A→B→A 時最後嗰張 A 要記低（只同最近一張比較），連續兩張 A 先去重
    identity = oc.exotic_identity("2026-10-14", "HappyValley", "HV")
    def snap(odds):
        return {"label": "live_t10_R1", "races": {"1": {"QIN": {"odds": {"01,02": odds}}}}}
    for odds in (5.0, 6.0, 5.0, 5.0):
        oc.append_exotic_snapshot(tmp_path, identity, snap(odds))
    doc = json.loads((tmp_path / oc.EXOTIC_HISTORY).read_text())
    assert [s["races"]["1"]["QIN"]["odds"]["01,02"] for s in doc["snapshots"]] == [5.0, 6.0, 5.0]


def test_invalid_gzip_has_standard_error():
    with pytest.raises(oc.OddsCaptureError):
        oc.fetch_pools('2026-10-14', 'HV', getter=lambda url: b'\x1f\x8b\x00')


def test_corrupt_backup_uses_hong_kong_time(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = datetime(2026, 12, 16, 14, 30, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    monkeypatch.setattr(oc, 'datetime', Clock)
    (tmp_path / oc.ODDS_HISTORY).write_text('{')
    oc._write_snapshot_unlocked(tmp_path, race_date='2026-12-16', venue='HappyValley',
                                venue_code='HV', races={}, label='manual', captured_at=AT)
    assert (tmp_path / (oc.ODDS_HISTORY + '.corrupt-20261216T223000')).exists()


def test_conflicting_meetings_and_duplicate_pools_are_rejected():
    payload = _payload()
    meeting = payload['data']['raceMeetings'][0]
    payload['data']['raceMeetings'].append(copy.deepcopy(meeting))
    with pytest.raises(oc.OddsCaptureError):
        oc.parse_pools(payload)
    payload['data']['raceMeetings'].pop()
    meeting['pmPools'].append(copy.deepcopy(meeting['pmPools'][0]))
    with pytest.raises(oc.OddsCaptureError):
        oc.parse_pools(payload)
    meeting['pmPools'].pop()
    assert oc.parse_pools(payload)['1']['runners']['1']['win'] == 4.9
    assert oc.parse_pools(payload) == oc.parse_pools(payload)


# ── 歷史檔場次核對：date／venue_code 唔同就唔准追加 ───────────────────────────

def _append_win(folder: Path):
    return oc.write_snapshot(folder, race_date="2026-10-14", venue="HappyValley",
                             venue_code="HV", races={"1": {"runners": {}}},
                             label="manual", captured_at=AT)


def _append_exotic(folder: Path):
    identity = oc.exotic_identity("2026-10-14", "HappyValley", "HV")
    return oc.append_exotic_snapshot(folder, identity, {"label": "manual", "races": {}})


def _seed(folder: Path, kind: str, **fields) -> bytes:
    name = oc.ODDS_HISTORY if kind == "win" else oc.EXOTIC_HISTORY
    base = {"schema_version": 1, "platform": "hkjc", "venue": "HappyValley",
            "source": oc.SOURCE if kind == "win" else oc.EXOTIC_SOURCE,
            "scoring_input": False, "snapshots": []}
    doc = {**base, "date": "2026-10-14", "venue_code": "HV", **fields}
    doc = {k: v for k, v in doc.items() if v is not None}
    (folder / name).write_text(json.dumps(doc), encoding="utf-8")
    return (folder / name).read_bytes()


@pytest.mark.parametrize("kind", ["win", "exotic"])
@pytest.mark.parametrize("fields, shown", [
    ({"date": "2026-10-11"}, "2026-10-11"),
    ({"venue_code": "ST"}, "'ST'"),
])
def test_history_of_another_meeting_is_refused_untouched(tmp_path, kind, fields, shown):
    before = _seed(tmp_path, kind, **fields)
    name = oc.ODDS_HISTORY if kind == "win" else oc.EXOTIC_HISTORY
    with pytest.raises(oc.HistoryMeetingMismatch) as caught:
        (_append_win if kind == "win" else _append_exotic)(tmp_path)
    message = str(caught.value)
    assert name in message and shown in message
    assert "2026-10-14" in message and "'HV'" in message
    assert isinstance(caught.value, oc.OddsCaptureError) and isinstance(caught.value, ValueError)
    assert (tmp_path / name).read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir() if p.name != oc.WIN_HISTORY_LOCK
                  and p.name != oc.EXOTIC_HISTORY_LOCK) == [name]


def test_win_history_without_identity_fields_keeps_old_behaviour(tmp_path):
    _seed(tmp_path, "win", date=None, venue_code=None)
    _append_win(tmp_path)
    doc = json.loads((tmp_path / oc.ODDS_HISTORY).read_text())
    assert len(doc["snapshots"]) == 1 and "date" not in doc


def test_exotic_history_without_identity_fields_keeps_old_rejection(tmp_path):
    before = _seed(tmp_path, "exotic", date=None, venue_code=None)
    with pytest.raises(ValueError) as caught:
        _append_exotic(tmp_path)
    assert not isinstance(caught.value, oc.HistoryMeetingMismatch)
    assert (tmp_path / oc.EXOTIC_HISTORY).read_bytes() == before


@pytest.mark.parametrize("kind", ["win", "exotic"])
def test_matching_history_still_appends(tmp_path, kind):
    name = oc.ODDS_HISTORY if kind == "win" else oc.EXOTIC_HISTORY
    _seed(tmp_path, kind)
    (_append_win if kind == "win" else _append_exotic)(tmp_path)
    assert len(json.loads((tmp_path / name).read_text())["snapshots"]) == 1


def test_mismatch_fails_only_that_meeting_and_warns(tmp_path, capsys):
    bad, good = tmp_path / "2026-10-11_HappyValley", tmp_path / "2026-10-14_HappyValley"
    bad.mkdir()
    before = _seed(bad, "win", date="2026-10-11")
    with pytest.raises(oc.OddsCaptureError):
        _capture(bad, _payload())
    assert (bad / oc.ODDS_HISTORY).read_bytes() == before
    capsys.readouterr()  # 組合池照常嘗試（冇 fixture 會另外警告），唔影響結果
    assert _capture(good, _payload())["status"] == "ok"
    assert len(json.loads((good / oc.ODDS_HISTORY).read_text())["snapshots"]) == 1
