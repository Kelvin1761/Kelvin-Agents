"""K221 第二批（NBA）：歷史截止日同悉尼日期只得一個定義，搬完輸出逐項一樣。

每個搬咗嘅位置都同「搬之前嘅原文寫法」逐個輸入對數；只有主機時區唔係悉尼先會改行為，而且要出聲。
"""
from __future__ import annotations

import subprocess
import sys
import time
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

NBA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA))
sys.path.insert(0, str(NBA / "nba_daily_auto"))
sys.path.insert(0, str(NBA / "nba_data_extractor" / "scripts"))
import nba_schedule  # noqa: E402
import nba_opportunities as op  # noqa: E402
import nba_extractor as extractor  # noqa: E402
import nba_daily_schedule as schedule  # noqa: E402

NY = ZoneInfo("America/New_York")
SYDNEY = ZoneInfo("Australia/Sydney")


def _old_history_cutoff_day(date_value):
    """搬之前 nba_extractor.history_cutoff_day 原文（逐字抄）。"""
    text = str(date_value)
    parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo('Australia/Sydney'))
    return parsed.astimezone(ZoneInfo('America/New_York')).date()


# 美東午夜前後、悉尼／美國夏令時轉換、naive（當悉尼）、純日期、微秒、ESPN 冇秒寫法
TIPS = [
    "2026-10-26T00:00:00Z", "2026-10-26T03:59:59Z", "2026-10-26T04:00:00Z",
    "2026-10-26T04:00:01Z", "2026-12-27T00:30Z", "2026-12-27T04:59:59+00:00",
    "2026-12-27T05:00:00+00:00", "2026-12-27T16:00:00+11:00", "2027-03-14T06:59:00Z",
    "2027-03-14T07:00:00Z", "2027-04-04T02:30:00+11:00", "2027-04-04T02:30:00+10:00",
    "2026-11-01T05:30:00.123456Z", "2026-12-27T10:00:00", "2026-12-27",
]


def test_single_definition_is_shared_object():
    assert extractor.history_cutoff_day is nba_schedule.history_cutoff_day
    assert op.history_cutoff_day is nba_schedule.history_cutoff_day


@pytest.mark.parametrize("tip", TIPS)
def test_history_cutoff_day_matches_pre_k221_text(tip):
    assert nba_schedule.history_cutoff_day(tip) == _old_history_cutoff_day(tip)


def test_history_cutoff_day_known_values_and_bad_input_still_raises():
    assert nba_schedule.history_cutoff_day("2026-10-26T03:59:59Z") == date(2026, 10, 25)
    assert nba_schedule.history_cutoff_day("2026-10-26T04:00:00Z") == date(2026, 10, 26)
    # naive 照舊當悉尼時間（悉尼 12-27 10:00 = 美東 12-26 18:00）
    assert nba_schedule.history_cutoff_day("2026-12-27T10:00:00") == date(2026, 12, 26)
    assert extractor.history_date_to("2026-10-26T04:00:00Z") == "10/25/2026"
    for bad in ("", "not-a-date", None):
        with pytest.raises(ValueError):
            nba_schedule.history_cutoff_day(bad)


@pytest.mark.parametrize("tip", TIPS + ["", None, "garbage"])
def test_opportunities_event_day_matches_old_expression(tip):
    """nba_opportunities 兩處：舊寫法 `at(tip).astimezone(NY).date()`，at() 失敗 = None。"""
    start = op.at(tip)
    old = start.astimezone(NY).date() if start else None
    new = op.history_cutoff_day(start) if start else None
    assert new == old
    if tip == "2026-12-27T10:00:00" or tip == "2026-12-27":
        assert start is None  # naive 喺呢度仍然係「冇時區＝無效」，唔會當悉尼


def _bundle(cutoff):
    row = {'PLAYER_ID': 1, 'TEAM_ID': 10, 'TEAM_ABBREVIATION': 'GS', 'GP': 2, 'MIN': 30,
           'FGA': 20, 'FGM': 10, 'FG3A': 6, 'FG3M': 2, 'FTA': 4, 'FTM': 3}
    return {'contract': op.CONTRACT, 'sources': {name: {
        'season': '2026-27', 'history_date_to': cutoff, 'status': 'available',
        'unit': 'Per100Possessions' if name == 'team_base' else 'PerGame',
        'captured_at': '2026-10-24T05:00:00Z', 'rows': [row]} for name in [*op.PLAYER_SOURCES, 'team_base']}}


@pytest.mark.parametrize("tip,cutoff,prior", [
    ("2026-10-26T03:59:59Z", "10/24/2026", True),    # 美東 10-25 晚
    ("2026-10-26T03:59:59Z", "10/25/2026", False),   # 同一個美東日 = 唔係之前
    ("2026-10-26T04:00:00Z", "10/25/2026", True),    # 美東 10-26 零時
    ("2026-10-26T10:00:00", "10/24/2026", False),    # naive tip：照舊當無效
    ("2026-10-26T04:00:00Z", "bad", False),           # 截止日讀壞：照舊 False
])
def test_verified_row_prior_check_unchanged(tip, cutoff, prior):
    record = op.verified_row(_bundle(cutoff), 'player_base', tip=tip, season='2026-27',
                             cutoff=cutoff, player_id=1, team='GSW')
    assert (record['status'] != 'history_not_prior_to_event') is prior


@pytest.mark.parametrize("tip,status", [
    ("2026-10-26T03:59:59Z", "unverified"),          # 美東 10-25 = 最新一場同日
    ("2026-10-26T04:00:00Z", "dated_prior_history"),
    ("2026-10-26T04:00:00", "unverified"),           # naive：冇開波時間 = 唔核實
])
def test_build_features_history_reference_unchanged(tip, status):
    player = {'player_id': 1, 'gamelog': {'l10_dates': ['2026-10-25', '2026-10-23'], 'MIN': [30, 30],
              'FGA': [20, 20], 'FGM': [10, 10], 'FG3A': [6, 6], 'FG3M': [2, 2], 'FTA': [4, 4], 'FTM': [3, 3]}}
    out = op.build_features(player, 'GSW', 20, _bundle('10/24/2026'), tip=tip,
                            season='2026-27', cutoff='10/24/2026')
    assert out['history_reference']['status'] == status


# ---------- nba_daily_schedule：主機時區 → 明確悉尼 ----------

class _Log:
    def __init__(self):
        self.steps = []

    def step(self, name, status, **detail):
        self.steps.append((name, status, detail))


def _clock(instant):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz is not None else instant.astimezone().replace(tzinfo=None)
    return Clock


@pytest.fixture
def host_tz(monkeypatch):
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield use
    monkeypatch.undo()
    time.tzset()


def _fake_roi(monkeypatch):
    calls = []
    module = types.ModuleType("wongchoi_roi")
    module.render = lambda **kw: calls.append(kw) or "BOARD"
    monkeypatch.setitem(sys.modules, "wongchoi_roi", module)
    return calls


# 悉尼 12-28 00:30（AEDT），美東仲係 12-27
INSTANT = datetime(2026, 12, 27, 13, 30, tzinfo=timezone.utc)


def test_roi_board_sydney_host_identical_and_silent(monkeypatch, host_tz):
    host_tz("Australia/Sydney")
    monkeypatch.setattr(schedule, "datetime", _clock(INSTANT))
    calls, log = _fake_roi(monkeypatch), _Log()
    assert schedule._roi_board_text(log) == "BOARD"
    # 悉尼主機：舊 date.today() 同新悉尼日期一樣（都係 12-28），唔出聲
    assert calls == [{"updated": "nba", "today": "2026-12-28"}]
    assert log.steps == []


def test_roi_board_non_sydney_host_uses_sydney_and_is_loud(monkeypatch, host_tz):
    host_tz("America/New_York")
    monkeypatch.setattr(schedule, "datetime", _clock(INSTANT))
    calls, log = _fake_roi(monkeypatch), _Log()
    schedule._roi_board_text(log)
    assert calls == [{"updated": "nba", "today": "2026-12-28"}]   # 舊寫法會係主機嘅 12-27
    assert log.steps == [("telegram_roi_board", "host_timezone_mismatch",
                          {"host_date": "2026-12-27", "sydney_date": "2026-12-28"})]


def _refresh(monkeypatch, clock, tmp_path):
    ticks = iter(clock)
    # 耗時用單調鐘；只換 schedule 自己個 _time，唔郁全局 time 模組
    monkeypatch.setattr(schedule, "_time", types.SimpleNamespace(monotonic=lambda: next(ticks)))
    monkeypatch.setattr(schedule, "_run", lambda command, **kw: subprocess.CompletedProcess(command, 0, "", ""))
    log = _Log()
    schedule._run_orchestrator_refresh("2026-12-28", tmp_path, refreshable_tags={"BOS_LAL"},
                                       schedule_tags={"BOS_LAL"}, log=log)
    return [s for s in log.steps if s[0] == "orchestrator_slow"]


def test_orchestrator_slow_warning_uses_sydney_clock(monkeypatch, tmp_path):
    start = 1000.0
    budget = schedule.ORCHESTRATOR_BUDGET_WARN * schedule.RUN_TIMEOUT
    assert _refresh(monkeypatch, [start, start + budget], tmp_path) == []
    slow = _refresh(monkeypatch, [start, start + budget + 1], tmp_path)
    assert slow == [("orchestrator_slow", "warning", {"game": "all", "elapsed_seconds": round(budget + 1),
                                                      "budget_seconds": schedule.RUN_TIMEOUT})]


def test_orchestrator_elapsed_is_not_affected_by_dst_change(monkeypatch, tmp_path):
    """夏令時轉換嗰晚：牆鐘相減會差 0 秒或者一個鐘；單調鐘照實量到真正行咗幾耐。"""
    first = datetime(2027, 4, 4, 2, 30, tzinfo=SYDNEY)            # AEDT
    second = datetime(2027, 4, 4, 2, 30, fold=1, tzinfo=SYDNEY)   # AEST，實際過咗 1 個鐘
    assert (second - first).total_seconds() == 0                  # 牆鐘錯：話冇行過
    budget = schedule.ORCHESTRATOR_BUDGET_WARN * schedule.RUN_TIMEOUT
    assert _refresh(monkeypatch, [1000.0, 1000.0 + budget], tmp_path) == []
    assert len(_refresh(monkeypatch, [1000.0, 1000.0 + budget + 1], tmp_path)) == 1


def test_new_base_seconds_survive_orchestrator_log_truncation(monkeypatch, tmp_path):
    timing = 'NBA_NEW_BASE_REFRESH MEM_CHI 12.34s / 45s 程序完成=True'
    output = timing + '\n' + 'x' * 2500
    monkeypatch.setattr(schedule, '_run', lambda command: subprocess.CompletedProcess(command, 0, output, ''))
    log = _Log()
    schedule._run_orchestrator_refresh('2026-12-29', tmp_path, refreshable_tags={'MEM_CHI'},
                                       schedule_tags={'MEM_CHI'}, log=log)
    entry, = [details for step, _, details in log.steps if step == 'orchestrator']
    assert timing not in entry['stdout_tail']
    assert entry['new_base_refresh'] == [timing]
