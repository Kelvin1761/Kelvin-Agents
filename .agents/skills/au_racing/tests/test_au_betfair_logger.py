"""EXP-20261106-02 Betfair 記錄器：唔連網，用假 rpc。鎖住：只讀、harness 剔走、窗口揀快照、密碼唔外洩。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / "au_betfair"
sys.path.insert(0, str(HERE))

import au_betfair_logger as lg  # noqa: E402
import betfair_client as bf  # noqa: E402

NOW = datetime(2026, 11, 7, 4, 0, tzinfo=timezone.utc)          # 悉尼 15:00
START = "2026-11-07T05:00:00.000Z"


def fake_rpc(method, params):
    if method == "listMarketCatalogue":
        return [{"marketId": "1.1", "marketName": "R3 1200m Mdn", "marketStartTime": START,
                 "description": {"marketType": "WIN", "marketBaseRate": 10.0},
                 "event": {"id": "E1", "name": "Randwick (AUS) 7th Nov", "venue": "Randwick"},
                 "runners": [{"selectionId": 11, "runnerName": "1. A"}, {"selectionId": 12, "runnerName": "2. B"}]},
                {"marketId": "1.3", "marketName": "To Be Placed", "marketStartTime": START,
                 "description": {"marketType": "PLACE"}, "event": {"id": "E1", "venue": "Randwick"}, "runners": []},
                {"marketId": "1.2", "marketName": "R4 2138m Pace M", "marketStartTime": START,
                 "description": {"marketType": "WIN"}, "event": {"id": "E2"}, "runners": []},
                {"marketId": "1.4", "marketName": "To Be Placed", "marketStartTime": START,
                 "description": {"marketType": "PLACE"}, "event": {"id": "E2"}, "runners": []}]
    if method == "listMarketBook":
        data = params["priceProjection"]["priceData"]
        if "SP_TRADED" in data or "SP_AVAILABLE" in data:
            # 同真 API 一樣：淨係 SP_AVAILABLE 先有 `sp` 欄（11-24 實測；以前個假 rpc 遮住咗呢個 bug）
            sp = (lambda v: {"sp": {"actualSP": v}}) if "SP_AVAILABLE" in data else (lambda v: {})
            return [{"marketId": "1.1", "status": "CLOSED", "runners": [
                {"selectionId": 11, "status": "WINNER", **sp(3.4)},
                {"selectionId": 12, "status": "LOSER", **sp(1.6)},
                {"selectionId": 13, "status": "REMOVED", **sp("NaN")}]}]
        return [{"marketId": m, "status": "OPEN", "inplay": False, "isMarketDataDelayed": True, "runners": [
            {"selectionId": 11, "status": "ACTIVE", "lastPriceTraded": 3.5,
             "ex": {"availableToBack": [{"price": 3.45, "size": 120}], "availableToLay": [{"price": 3.6, "size": 80}]}}]}
            for m in params["marketIds"]]
    raise AssertionError(method)


class LoggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._root = lg.LOG_ROOT
        lg.LOG_ROOT = Path(self.tmp.name)

    def tearDown(self) -> None:
        lg.LOG_ROOT = self._root
        self.tmp.cleanup()

    def test_snapshot_skips_harness_and_writes_best_prices(self) -> None:
        self.assertEqual(lg.cmd_snapshot(NOW, fake_rpc), 2)
        folder = lg.LOG_ROOT / "2026-11-07"
        cat = lg.read(folder / "catalogue.jsonl")
        # 純種馬 WIN + 佢嘅 PLACE；harness 嘅 WIN 同 PLACE（名冇 Pace 字眼）都剔走
        self.assertEqual([(c["market"], c["type"]) for c in cat], [("1.1", "WIN"), ("1.3", "PLACE")])
        self.assertEqual(cat[0]["mbr"], 10.0)                              # 佣金率記低
        snap = lg.read(folder / "snapshots.jsonl")[0]
        self.assertEqual(snap["runners"][0]["back"], 3.45)
        self.assertTrue(snap["delayed"])
        lg.cmd_snapshot(NOW, fake_rpc)
        self.assertEqual(len(lg.read(folder / "catalogue.jsonl")), 2)     # 目錄唔重覆寫

    def test_quiet_hours_do_not_call_api(self) -> None:
        night = datetime(2026, 11, 6, 17, 0, tzinfo=timezone.utc)       # 悉尼 04:00
        self.assertEqual(lg.cmd_snapshot(night, lambda *a: (_ for _ in ()).throw(AssertionError("called"))), 0)

    def test_settle_and_usable_window(self) -> None:
        lg.cmd_snapshot(NOW, fake_rpc)
        self.assertEqual(lg.cmd_settle("2026-11-07", fake_rpc), 1)
        row = lg.latest_settle(lg.LOG_ROOT / "2026-11-07")["1.1"]
        self.assertEqual([r["bsp"] for r in row["runners"]], [3.4, 1.6, None])       # 退出馬 "NaN" → None
        asked = []
        lg.cmd_settle("2026-11-07", lambda m, p: asked.extend(p["marketIds"]) or [])
        self.assertNotIn("1.1", asked)                                                # 有 BSP 就唔再問
        self.assertEqual(lg.market_type({}), "WIN")                                       # 舊目錄冇 type
        t0 = datetime(2026, 11, 7, 5, 0, tzinfo=timezone.utc).timestamp() * 1000
        snaps = [{"ts": t0 - m * 60000, "status": "OPEN", "inplay": False} for m in (65, 16, 6)]
        self.assertIsNotNone(lg.usable_race(snaps, START))
        self.assertIsNone(lg.usable_race(snaps[:2], START))                               # 冇 T−5
        self.assertIsNone(lg.usable_race(snaps[:2] + [{"ts": t0 - 6 * 60000, "status": "OPEN", "inplay": True}], START))


class SettleWeightTests(unittest.TestCase):
    """Betfair 每次 listMarketBook 權重上限 200：SP_TRADED = 7。用 40 個市場一批 → TOO_MUCH_DATA。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._root = lg.LOG_ROOT
        lg.LOG_ROOT = Path(self.tmp.name)

    def tearDown(self) -> None:
        lg.LOG_ROOT = self._root
        self.tmp.cleanup()

    def test_settle_batches_stay_under_weight_limit(self) -> None:
        folder = lg.LOG_ROOT / "2026-11-14"
        folder.mkdir()
        lg.append(folder / "catalogue.jsonl", [{"market": f"1.{i}", "type": "WIN"} for i in range(102)])
        sizes = []

        def rpc(method, params):
            if len(params["marketIds"]) * 7 > 200:
                raise bf.BetfairError("listMarketBook: TOO_MUCH_DATA")
            sizes.append(len(params["marketIds"]))
            return [{"marketId": m, "status": "CLOSED", "runners": []} for m in params["marketIds"]]

        self.assertEqual(lg.cmd_settle("2026-11-14", rpc), 102)
        self.assertLessEqual(max(sizes) * 7, 200)
        self.assertEqual(lg.cmd_settle("2026-11-14", rpc), 102)               # 冇名單要重試


class BspBackfillTests(unittest.TestCase):
    """11-06 → 11-24 嘅舊結算行 bsp 全 null：要重新結算，而且讀嘅時候攞最後一行。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._root = lg.LOG_ROOT
        lg.LOG_ROOT = Path(self.tmp.name)
        self.folder = lg.LOG_ROOT / "2026-11-07"
        self.folder.mkdir()
        lg.append(self.folder / "catalogue.jsonl", [{"market": "1.1", "type": "WIN"}])
        lg.append(self.folder / "settle.jsonl", [{"market": "1.1", "status": "CLOSED", "runners": [
            {"id": 11, "status": "WINNER", "bsp": None}, {"id": 12, "status": "LOSER", "bsp": None}]}])

    def tearDown(self) -> None:
        lg.LOG_ROOT = self._root
        self.tmp.cleanup()

    def test_null_bsp_rows_are_resettled(self) -> None:
        self.assertEqual(lg.cmd_settle("2026-11-07", fake_rpc), 1)
        self.assertEqual(len(lg.read(self.folder / "settle.jsonl")), 2)
        self.assertEqual(lg.latest_settle(self.folder)["1.1"]["runners"][0]["bsp"], 3.4)
        self.assertEqual(lg.collect_counts(lg.LOG_ROOT)["settled_markets_with_bsp"], 1)

    def test_alert_when_no_bsp_at_all(self) -> None:
        pushed = []
        fake = type(sys)("au_notify")
        fake.push = lambda msg, **kw: pushed.append((msg, kw))
        sys.modules["au_notify"] = fake
        try:
            self.assertFalse(lg.check_bsp_present("2026-11-07"))
            self.assertEqual(pushed[0][1]["audience"], "primary")
            lg.cmd_settle("2026-11-07", fake_rpc)
            self.assertTrue(lg.check_bsp_present("2026-11-07"))
            self.assertEqual(len(pushed), 1)
        finally:
            sys.modules.pop("au_notify", None)


class ExternalDiskTests(unittest.TestCase):
    def test_unmounted_volume_stops_without_creating_local_folder(self) -> None:
        fake = Path("/Volumes/__wongchoi_test_not_mounted__/betfair-market-log")
        with self.assertRaises(lg.DiskOffline):
            lg.ensure_log_root(fake)
        self.assertFalse(Path("/Volumes/__wongchoi_test_not_mounted__").exists())

    def test_default_root_is_external_disk(self) -> None:
        self.assertTrue(str(lg.LOG_ROOT).startswith("/Volumes/Kelvin Hardisk 1/") or "WONGCHOI_BETFAIR_LOG_ROOT" in __import__("os").environ)


class ClientTests(unittest.TestCase):
    def test_write_methods_refused(self) -> None:
        with self.assertRaises(bf.BetfairError):
            bf.rpc("placeOrders", {})

    def test_login_error_never_contains_password(self) -> None:
        import os
        old = dict(os.environ)
        os.environ.update(BETFAIR_APP_KEY="k", BETFAIR_USERNAME="u", BETFAIR_PASSWORD="s3cr3t-pw")
        os.environ.pop("BETFAIR_CERT_FILE", None)
        orig = bf._post
        bf._post = lambda *a, **k: {"status": "FAIL", "error": "INVALID_USERNAME_OR_PASSWORD"}
        try:
            with self.assertRaises(bf.BetfairError) as ctx:
                bf.login()
            self.assertNotIn("s3cr3t-pw", str(ctx.exception))
        finally:
            bf._post = orig
            os.environ.clear(); os.environ.update(old)


if __name__ == "__main__":
    unittest.main()


def test_removed_only_is_not_bsp_and_does_not_hide_missing_bsp(tmp_path):
    folder = tmp_path / '2026-11-07'
    folder.mkdir()
    removed = {'market': 'cancelled', 'status': 'CLOSED', 'runners': [
        {'id': 1, 'status': 'REMOVED', 'bsp': None}]}
    missing = {'market': 'normal', 'status': 'CLOSED', 'runners': [
        {'id': 2, 'status': 'WINNER', 'bsp': None}]}
    lg.append(folder / 'settle.jsonl', [removed, missing])
    assert lg.collect_counts(tmp_path)['settled_markets_with_bsp'] == 0
    assert lg.market_settlement_evidence(removed)['cancelled'] is True
    valid = {'status': 'CLOSED', 'runners': [
        {'id': 1, 'status': 'REMOVED', 'bsp': None}, {'id': 2, 'status': 'WINNER', 'bsp': 3.0}]}
    assert lg.market_settlement_evidence(valid) == {'cancelled': False, 'has_bsp': True}


def test_vacant_removed_does_not_cause_bsp_retry():
    assert not lg.bsp_missing({'runners': [
        {'status': 'REMOVED_VACANT', 'bsp': None}]})


def test_invalid_bsp_retries():
    no_bsp = {'status': 'CLOSED', 'runners': [
        {'status': 'LOSER', 'bsp': 'NaN'}, {'status': 'LOSER', 'bsp': None}]}
    assert lg.bsp_missing(no_bsp)
    winner = {'status': 'CLOSED', 'runners': [
        {'id': 1, 'status': 'WINNER', 'bsp': 2.5}, {'id': 2, 'status': 'REMOVED', 'bsp': None}]}
    assert not lg.bsp_missing(winner)


def test_read_distinguishes_missing_from_truncated_and_unreadable(tmp_path):
    assert lg.read(tmp_path / 'absent.jsonl') == []
    broken = tmp_path / 'broken.jsonl'
    broken.write_text('{"market":"1"}\n{"market":', encoding='utf-8')
    with __import__('pytest').raises(ValueError):
        lg.read(broken)
    with __import__('pytest').raises(OSError):
        lg.read(tmp_path)


# ── AU-1／A7：舊日壞檔唔准阻住其他日期結算 ──────────────────────────────────
def _days(root, names):
    for name in names:
        (root / name).mkdir()
        lg.append(root / name / 'catalogue.jsonl', [{'market': '1.1', 'type': 'WIN'}])


def test_bad_old_day_does_not_block_later_days(tmp_path, monkeypatch):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    _days(tmp_path, ['2026-12-19', '2026-12-20', '2026-12-26'])
    (tmp_path / '2026-12-19' / 'settle.jsonl').write_text('{"market":\n', encoding='utf-8')   # 完整行損壞，唔係未寫完嘅尾行
    failed = lg.settle_days(['2026-12-19', '2026-12-20', '2026-12-26'], fake_rpc)
    assert failed == ['2026-12-19 JSONDecodeError']
    for good in ('2026-12-20', '2026-12-26'):
        assert lg.latest_settle(tmp_path / good)['1.1']['runners'][0]['bsp'] == 3.4
    counts = lg.collect_counts(tmp_path)          # status 照計其他日，壞日列出嚟
    assert counts['unreadable_days'] == ['2026-12-19: JSONDecodeError'] and counts['settled_markets'] == 2


def test_main_settle_reports_bad_day_after_finishing_others(tmp_path, monkeypatch):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    _days(tmp_path, ['2026-12-25', '2026-12-26'])
    (tmp_path / '2026-12-25' / 'snapshots.jsonl').write_text('', encoding='utf-8')
    (tmp_path / '2026-12-25' / 'catalogue.jsonl').write_text('{"market":"1.1"', encoding='utf-8')
    pushed = []
    monkeypatch.setattr(lg, 'notify_settle_failed', pushed.append)
    monkeypatch.setattr(lg, 'check_bsp_present', lambda d: True)
    monkeypatch.setattr(lg, 'cmd_settle', lambda d, rpc=None: lg.read(tmp_path / d / 'catalogue.jsonl') and 1)
    monkeypatch.setattr(sys, 'argv', ['x', 'settle', '--date', '2026-12-25'])
    assert lg.main() == 4 and '2026-12-25' in pushed[0]
    monkeypatch.setattr(sys, 'argv', ['x', 'settle', '--date', '2026-12-26'])
    assert lg.main() == 0


def test_append_after_torn_write_keeps_lines_apart(tmp_path):
    path = tmp_path / 'snapshots.jsonl'
    path.write_text('{"market": "1.1", "ts": 1}', encoding='utf-8')  # 完整 JSON 但欠換行
    lg.append(path, [{'market': '1.2', 'ts': 2}])
    assert [r['market'] for r in lg.read(path)] == ['1.1', '1.2']


def test_open_all_removed_is_not_cancelled():
    assert not lg.market_settlement_evidence({'status': 'OPEN', 'runners': [
        {'id': 1, 'status': 'REMOVED'}]})['cancelled']


def test_check_bsp_present_mixed_cancelled_and_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    folder = tmp_path / '2026-12-26'
    folder.mkdir()
    lg.append(folder / 'settle.jsonl', [
        {'market': 'c', 'status': 'CLOSED', 'runners': [{'id': 1, 'status': 'REMOVED', 'bsp': None}]},
        {'market': 'n', 'status': 'CLOSED', 'runners': [{'id': 2, 'status': 'WINNER', 'bsp': None}]}])
    fake = type(sys)('au_notify')
    fake.push = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, 'au_notify', fake)
    assert lg.check_bsp_present('2026-12-26') is False       # 有一場取消唔可以遮住另一場冇 BSP


def test_bad_structure_day_isolated_and_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    days = ['2026-12-19', '2026-12-20']
    _days(tmp_path, days)
    bad = tmp_path / days[0] / 'settle.jsonl'
    for content in ('null\n', '{"status":"CLOSED"}\n'):
        bad.write_text(content, encoding='utf-8')
        assert lg.settle_days(days, fake_rpc)
        assert lg.latest_settle(tmp_path / days[1])['1.1']['status'] == 'CLOSED'
    bad.write_text('', encoding='utf-8')
    assert lg.settle_days(days, fake_rpc) == []


def test_nested_bad_day_does_not_stop_next_day(tmp_path, monkeypatch):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    days = ['2026-12-19', '2026-12-20']
    _days(tmp_path, days)
    bad = tmp_path / days[0]
    (bad / 'settle.jsonl').write_text('{"market":"1.1","status":"CLOSED","runners":[null]}\n')
    assert lg.settle_days(days, fake_rpc)
    assert lg.latest_settle(tmp_path / days[1])['1.1']['status'] == 'CLOSED'
    (bad / 'settle.jsonl').write_text('')
    (bad / 'catalogue.jsonl').write_text('{}\n')
    assert lg.settle_days(days, fake_rpc)
    assert lg.latest_settle(tmp_path / days[1])['1.1']['status'] == 'CLOSED'


def test_status_isolates_missing_snapshot_time(tmp_path):
    _days(tmp_path, ['2026-12-19', '2026-12-20'])
    bad = tmp_path / '2026-12-19'
    lg.append(bad / 'catalogue.jsonl', [{'market': '1.1', 'start': START}])
    lg.append(bad / 'settle.jsonl', [{'market': '1.1', 'status': 'CLOSED', 'runners': []}])
    lg.append(bad / 'snapshots.jsonl', [{'market': '1.1', 'status': 'OPEN'}])
    assert lg.collect_counts(tmp_path)['unreadable_days']


def test_invalid_runner_status_does_not_abort_other_days(tmp_path, monkeypatch):
    calls = []
    def settle(day, rpc):
        calls.append(day)
        if day == 'bad':
            lg.bsp_missing({'runners': [{'status': []}]})
        return 0
    monkeypatch.setattr(lg, 'cmd_settle', settle)
    assert len(lg.settle_days(['bad', 'good'])) == 1
    assert calls == ['bad', 'good']


def test_bad_runner_status_isolated_in_counts(tmp_path):
    folder = tmp_path / '2026-12-26'
    folder.mkdir()
    (folder / 'settle.jsonl').write_text(json.dumps({'market': '1', 'status': 'CLOSED', 'runners': [{'id': [], 'status': []}]}) + '\n')
    result = lg.collect_counts(tmp_path)
    assert result['unreadable_days']


def test_bad_bsp_classification_does_not_remove_formal_count(tmp_path):
    folder = tmp_path / '2026-12-26'
    folder.mkdir()
    lg.append(folder / 'catalogue.jsonl', [{'market': '1', 'start': START}])
    lg.append(folder / 'settle.jsonl', [{'market': '1', 'status': 'CLOSED', 'runners': [{'id': 1, 'status': []}]}])
    t0 = datetime(2026, 11, 7, 5, 0, tzinfo=timezone.utc).timestamp() * 1000      # = START
    lg.append(folder / 'snapshots.jsonl', [{'market': '1', 'ts': t0 - m * 60000, 'status': 'OPEN'}
                                          for m in (65, 16, 6)])
    result = lg.collect_counts(tmp_path)
    assert result['races'] == 1
    assert result['unreadable_days']


def test_snapshot_preserves_truncated_catalogue_and_continues(tmp_path, monkeypatch):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    folder = tmp_path / '2026-11-07'
    folder.mkdir()
    damaged = b'{"market":'
    (folder / 'catalogue.jsonl').write_bytes(damaged)
    assert lg.cmd_snapshot(NOW, fake_rpc) == 2
    assert len(lg.read(folder / 'catalogue.jsonl')) == 2
    assert len(lg.read(folder / 'snapshots.jsonl')) == 2
    assert [p.read_bytes() for p in folder.glob('catalogue.jsonl.corrupt.*')] == [damaged]
    assert lg.cmd_snapshot(NOW, fake_rpc) == 2
    assert len(lg.read(folder / 'catalogue.jsonl')) == 2


def test_snapshot_quarantines_only_incomplete_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    folder = tmp_path / '2026-11-07'
    folder.mkdir()
    path = folder / 'snapshots.jsonl'
    path.write_bytes(b'{"market":"old","ts":1}\n{"market":')
    assert lg.cmd_snapshot(NOW, fake_rpc) == 2
    assert len(lg.read(path)) == 3
    assert [p.read_bytes() for p in folder.glob('snapshots.jsonl.corrupt.*')] == [b'{"market":']
    assert lg.cmd_snapshot(NOW, fake_rpc) == 2
    assert len(lg.read(path)) == 5


def test_settle_days_keeps_all_failures_with_api_error(monkeypatch):
    def settle(day, rpc):
        if day == 'bad':
            raise ValueError('壞檔')
        if day == 'api':
            raise bf.BetfairError('HTTP 503')
        return 1
    monkeypatch.setattr(lg, 'cmd_settle', settle)
    failures = lg.settle_days(['bad', 'good', 'api'])
    assert len(failures) == 2
    assert 'bad' in failures[0] and 'api' in failures[1]


def test_mixed_incomplete_read_does_not_hide_other_days(monkeypatch):
    from http.client import IncompleteRead
    calls = []
    def settle(day, rpc):
        calls.append(day)
        if day == 'api':
            raise bf.BetfairError('HTTP 503')
        if day == 'broken':
            raise IncompleteRead(b'partial')
        return 1
    monkeypatch.setattr(lg, 'cmd_settle', settle)
    failures = lg.settle_days(['api', 'broken', 'good'])
    assert calls == ['api', 'broken', 'good']
    assert len(failures) == 2


def test_snapshot_continues_after_corrupt_middle_catalogue_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    folder = tmp_path / '2026-11-07'
    folder.mkdir()
    path = folder / 'catalogue.jsonl'
    path.write_bytes(b'{"market":"old"}\n{broken}\n{"market":"older"}\n')
    assert lg.cmd_snapshot(NOW, fake_rpc) == 2
    assert '第 2 行損壞' in capsys.readouterr().err
    assert b'{broken}\n' in path.read_bytes()
    assert lg.cmd_snapshot(NOW, fake_rpc) == 2
    assert len(lg.read(folder / 'snapshots.jsonl')) == 4
    import pytest
    with pytest.raises(ValueError):
        lg.read(path)


def test_settle_recovers_truncated_tail_and_retries(tmp_path, monkeypatch, capsys):
    import pytest
    sys.path.insert(0, str(HERE.parent / 'au_wong_choi_auto' / 'scripts'))
    import au_bsp

    monkeypatch.setattr(lg, 'LOG_ROOT', tmp_path)
    folder = tmp_path / '2026-11-07'
    folder.mkdir()
    cat = {'market': '1.1', 'type': 'WIN', 'name': 'R3 1200m',
           'event_id': 'E1', 'start': START, 'venue': 'Randwick',
           'runners': [{'id': 11, 'name': 'A'}]}
    lg.append(folder / 'catalogue.jsonl', [cat, {'market': '1.2'}])
    path = folder / 'settle.jsonl'
    good = {'market': '1.2', 'status': 'CLOSED', 'runners': [{'id': 22, 'status': 'WINNER', 'bsp': 4.0}]}
    lg.append(path, [good])
    tail = b'{"market":"1.1","status":"CLO'
    with path.open('ab') as f:
        f.write(tail)
    with pytest.raises(ValueError):
        lg.latest_settle(folder)
    asked = []

    def rpc(method, params):
        asked.extend(params['marketIds'])
        return fake_rpc(method, params)

    assert lg.cmd_settle('2026-11-07', rpc) == 1
    assert asked == ['1.1']
    assert '尾行不完整' in capsys.readouterr().err
    assert [p.read_bytes() for p in folder.glob('settle.jsonl.corrupt.*')] == [tail]
    assert lg.latest_settle(folder)['1.2'] == good
    assert lg.latest_settle(folder)['1.1']['runners'][0]['bsp'] == 3.4
    assert au_bsp.load_logger(tmp_path)[('2026-11-07', au_bsp.norm('Randwick'), 3, au_bsp.norm('A'))]['win'] == 3.4
    assert lg.cmd_settle('2026-11-07', lambda *a: pytest.fail('已完成嘅市場唔應再抓')) == 0
    with path.open('ab') as f:
        f.write(b'{broken}\n')
    with pytest.raises(ValueError):
        lg.cmd_settle('2026-11-07', lambda *a: pytest.fail('中間壞行唔應略過'))
