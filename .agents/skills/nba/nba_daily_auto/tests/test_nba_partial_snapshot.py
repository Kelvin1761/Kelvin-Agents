"""One blocked game must not erase the whole day's prediction snapshot.

2026-10-10/11/12: the per-game firewall blocked one game a day (partly a
decimal-point false positive in FW-04), the orchestrator exited 1, the
scheduler froze nothing, and every postgame raised
``live_analysis_has_no_prediction_snapshot``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

AUTO_DIR = Path(__file__).resolve().parents[1]
NBA_SKILL = AUTO_DIR.parent
sys.path.insert(0, str(AUTO_DIR))
import nba_daily_schedule as schedule  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
DATE = "2026-10-21"


class _Log:
    def __init__(self) -> None:
        self.steps = []
        self.payload = {"warnings": [], "errors": []}

    def step(self, name, status, **detail):
        self.steps.append((name, status, detail))


def _game(folder: Path, tag: str) -> None:
    (folder / f"Sportsbet_Odds_{tag}.json").write_text(
        json.dumps({"target_analysis_date": DATE}), encoding="utf-8"
    )
    (folder / f"nba_game_data_{tag}.json").write_text("{}\n", encoding="utf-8")
    (folder / f"Game_{tag}_Full_Analysis.md").write_text(tag * 1000, encoding="utf-8")


def _aggregates(folder: Path) -> None:
    (folder / "NBA_All_SGM_Report.txt").write_text("SGM\n", encoding="utf-8")
    (folder / "NBA_Banker_Report.txt").write_text("BANKER\n", encoding="utf-8")


@pytest.mark.parametrize("entry", ["startup", "pregame"])
def test_official_entry_checks_with_time_after_scrape_crosses_tip(entry, tmp_path, monkeypatch):
    import nba_espn_snapshots
    before = datetime(2026, 10, 21, 8, 59, 50, tzinfo=SYDNEY)
    tip = before + timedelta(seconds=10)
    after = tip + timedelta(seconds=30)
    folder = tmp_path / "live"
    folder.mkdir()
    odds = folder / "Sportsbet_Odds_BOS_LAL.json"
    clock = [before]
    monkeypatch.setattr(schedule, "now_sydney", lambda: clock[0])
    monkeypatch.setattr(schedule, "live_dir", lambda *_: folder)
    monkeypatch.setattr(schedule, "is_live", lambda *_: False)
    monkeypatch.setattr(schedule, "load_espn_events", lambda *_: (
        {"BOS_LAL": tip, "NYK_MIA": before - timedelta(minutes=1)}, True))
    monkeypatch.setattr(schedule, "latest_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(schedule, "nba_pregame_role", lambda *_: schedule.FreshnessRole.PRODUCTION)
    monkeypatch.setattr(schedule, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(schedule, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(nba_espn_snapshots, "take_daily", lambda: {"status": "ok"})
    seen = []
    def scrape(*args, **kwargs):
        assert kwargs["required_tags"] == {"BOS_LAL"}
        assert kwargs["protected_tags"] == {"NYK_MIA"}
        odds.write_text(json.dumps({"captured_at_utc": before.isoformat()}))
        clock[0] = after
    def check(_day, _folder, tags, _log, *, event_starts, now):
        seen.append((now, {t for t in tags if schedule._captured_before_tipoff(odds, event_starts[t], now)}))
        raise KeyboardInterrupt  # stop before orchestration, publishing or notifications
    monkeypatch.setattr(schedule, "refresh_sportsbet_odds", scrape)
    monkeypatch.setattr(schedule, "_check_featured_availability", check)
    with pytest.raises(KeyboardInterrupt):
        if entry == "startup":
            schedule.run_startup(_Log())
        else:
            monkeypatch.setattr(sys, "argv", ["scheduler", "--mode", "pregame", "--date", DATE])
            schedule.main()
    assert seen == [(after, set())]


def _payload(**body) -> str:
    return "noise\nNBA_PIPELINE_RESULT: " + json.dumps(body) + "\n"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    monkeypatch.setenv("WC_REQUIRE_EVIDENCE", "0")


def test_blocked_games_payload_is_parsed_only_for_exit_one() -> None:
    body = _payload(status="games_blocked", passed_games=["A_B"],
                    blocked_games=["C_D"], waiting_games=[], sgm_ok=True)
    ok = subprocess.CompletedProcess([], 1, body, "")
    assert schedule.blocked_games_result(ok) == {
        "blocked": ["C_D"], "passed": ["A_B"], "sgm_ok": True,
    }
    assert schedule.blocked_games_result(subprocess.CompletedProcess([], 0, body, "")) is None
    bad = _payload(status="games_blocked", passed_games=["A_B"], blocked_games=[])
    assert schedule.blocked_games_result(subprocess.CompletedProcess([], 1, bad, "")) is None


def _run_pregame(folder: Path, orchestrate) -> tuple[_Log, Exception | None]:
    log = _Log()
    now = datetime(2026, 10, 21, 0, 30, tzinfo=SYDNEY)
    events = {"BOS_LAL": now + timedelta(hours=9), "NYK_MIA": now + timedelta(hours=10)}
    error = None
    with mock.patch.object(schedule, "live_dir", return_value=folder), \
            mock.patch.object(schedule, "refresh_sportsbet_odds"), \
            mock.patch.object(schedule, "_run", side_effect=orchestrate), \
            mock.patch.object(schedule, "_deploy") as deploy, \
            mock.patch.object(schedule, "notify_once") as notify:
        try:
            schedule.run_pregame(
                DATE, log, freshness_role=schedule.FreshnessRole.PRODUCTION,
                at=now, schedule_events=(events, True),
            )
        except schedule.TemporaryFailure as exc:
            error = exc
        deploy.assert_not_called()
        notify.assert_not_called()
    return log, error


def _orchestrator_blocks_nyk(command, timeout=3600):
    if command[:2] == ["git", "rev-parse"]:
        return subprocess.CompletedProcess(command, 0, "abc123\n", "")
    folder = schedule.live_dir(DATE)
    _game(folder, "BOS_LAL")
    _game(folder, "NYK_MIA")
    _aggregates(folder)
    return subprocess.CompletedProcess(
        command, 1,
        _payload(status="games_blocked", passed_games=["BOS_LAL"],
                 blocked_games=["NYK_MIA"], waiting_games=[], sgm_ok=True),
        "",
    )


def test_blocked_game_freezes_partial_snapshot_and_still_fails(tmp_path) -> None:
    folder = tmp_path / "live"
    folder.mkdir()
    log, error = _run_pregame(folder, _orchestrator_blocks_nyk)

    assert error is not None
    assert str(error) == "games_blocked:NYK_MIA:partial_snapshot_frozen"
    snapshots = [p for p in (folder / "_prediction_snapshots").iterdir() if not p.name.startswith(".")]
    assert len(snapshots) == 1
    manifest = json.loads((snapshots[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["completeness"] == "partial"
    assert manifest["game_tags"] == ["BOS_LAL"]
    assert manifest["blocked_game_tags"] == ["NYK_MIA"]
    names = {entry["name"] for entry in manifest["files"]}
    assert "Game_BOS_LAL_Full_Analysis.md" in names
    assert not any("NYK_MIA" in name for name in names)
    assert ("prediction_snapshot", "partial") in [(n, s) for n, s, _ in log.steps]

    # A partial snapshot is a real prediction for postgame and health ...
    assert schedule.latest_snapshot(folder) == snapshots[0]
    # ... but never "already snapshotted" for the pregame retry.
    assert schedule.latest_snapshot(folder, role=schedule.FreshnessRole.PRODUCTION) is None


def test_retry_with_identical_artifacts_does_not_duplicate_partial(tmp_path) -> None:
    folder = tmp_path / "live"
    folder.mkdir()
    _run_pregame(folder, _orchestrator_blocks_nyk)
    log, error = _run_pregame(folder, _orchestrator_blocks_nyk)
    assert error is not None
    snapshots = [p for p in (folder / "_prediction_snapshots").iterdir() if not p.name.startswith(".")]
    assert len(snapshots) == 1
    assert ("prediction_snapshot", "partial_unchanged") in [(n, s) for n, s, _ in log.steps]


def test_unparseable_exit_one_still_freezes_nothing(tmp_path) -> None:
    folder = tmp_path / "live"
    folder.mkdir()

    def broken(command, timeout=3600):
        _game(folder, "BOS_LAL")
        return subprocess.CompletedProcess(command, 1, "crash\n", "")

    _, error = _run_pregame(folder, broken)
    assert str(error) == "orchestrator_exit_1:all"
    assert not (folder / "_prediction_snapshots").exists()


def test_postgame_reviews_a_partial_snapshot(tmp_path) -> None:
    folder = tmp_path / "live"
    folder.mkdir()
    _run_pregame(folder, _orchestrator_blocks_nyk)
    review = subprocess.CompletedProcess([], 0, '{"status":"archive_skipped","message":"results not ready"}\n', "")
    with mock.patch.object(schedule, "live_dir", return_value=folder), \
            mock.patch.object(schedule, "_run", return_value=review) as run:
        with pytest.raises(schedule.TemporaryFailure, match="results not ready"):
            schedule.run_postgame(DATE, _Log())
    run.assert_called_once()


def test_health_reports_partial_prediction(tmp_path) -> None:
    folder = tmp_path / "live"
    folder.mkdir()
    _run_pregame(folder, _orchestrator_blocks_nyk)
    with mock.patch.object(schedule, "live_dir", return_value=folder), \
            mock.patch.object(schedule, "archived_dirs", return_value=[]), \
            mock.patch.object(schedule, "load_espn_schedule", return_value=({"BOS_LAL", "NYK_MIA"}, True)):
        payload, code = schedule.health_payload(DATE)
    assert code == 1
    assert payload["status"] == "partial_prediction"
    assert payload["reason"] == "blocked_games:NYK_MIA"


def test_orchestrator_emits_machine_readable_blocked_result() -> None:
    source = (NBA_SKILL / "nba_orchestrator.py").read_text(encoding="utf-8")
    assert '"status": "games_blocked"' in source
    assert '"blocked_games": sorted(results["failed"])' in source


def test_opportunity_raw_sources_are_hash_bound_in_prediction_snapshot(tmp_path):
    folder = tmp_path / (DATE + ' NBA Analysis'); folder.mkdir()
    _game(folder, 'BOS_LAL'); _aggregates(folder)
    raw = b'{"contract":"nba-opportunities/v1","sources":{}}'
    (folder / 'NBA_Opportunity_Sources.json').write_bytes(raw)
    with mock.patch.object(schedule, 'validate_analysis', return_value=[]):
        snapshot = schedule.create_prediction_snapshot(folder, DATE, ['BOS_LAL'])
    assert (snapshot / 'NBA_Opportunity_Sources.json').read_bytes() == raw
    manifest = schedule.snapshot_manifest(snapshot)
    files = {row['name']: row for row in manifest['files']}
    import hashlib
    assert files['NBA_Opportunity_Sources.json']['sha256'] == hashlib.sha256(raw).hexdigest()


def test_waiting_game_freezes_others_and_retry_preserves_snapshot(tmp_path):
    folder = tmp_path / 'live'
    folder.mkdir()
    tags = [f'T{i:02d}_X' for i in range(12)]
    waiting = tags[-1]
    now = datetime(2026, 10, 21, 0, 30, tzinfo=SYDNEY)
    events = {tag: now + timedelta(hours=9) for tag in tags}
    events[waiting] = now + timedelta(hours=12)
    for tag in tags:
        _game(folder, tag)
    _aggregates(folder)
    opened = False

    def run(command, timeout=3600):
        if command[:2] == ['git', 'rev-parse']:
            return subprocess.CompletedProcess(command, 0, 'abc123\n', '')
        if '--compile-only' in command:
            return subprocess.CompletedProcess(command, 0, '', '')
        if '--game' not in command and not opened:
            return subprocess.CompletedProcess(command, 75, _payload(
                status='waiting_player_markets', reason='player_markets_not_open',
                waiting_games=[waiting]), '')
        if '--game' in command:
            tag = command[-1]
            _game(folder, tag)
        return subprocess.CompletedProcess(command, 0, '', '')

    with mock.patch.object(schedule, 'live_dir', return_value=folder), \
         mock.patch.object(schedule, 'refresh_sportsbet_odds'), \
         mock.patch.object(schedule, '_check_featured_availability'), \
         mock.patch.object(schedule, '_run', side_effect=run), \
         mock.patch.object(schedule, 'send_partial_betting_card') as card, \
         mock.patch.object(schedule, '_deploy'), \
         mock.patch.object(schedule, 'notify_once', return_value={}), \
         mock.patch.object(schedule, 'export_nba_snapshot', return_value={}), \
         mock.patch.object(schedule, '_send_featured_card'):
        with pytest.raises(schedule.TemporaryFailure, match='partial_snapshot_frozen'):
            schedule.run_pregame(DATE, _Log(), at=now, schedule_events=(events, True))
        snapshot = schedule.latest_snapshot(folder)
        manifest = schedule.snapshot_manifest(snapshot)
        assert manifest['game_tags'] == tags[:-1]
        assert manifest['blocked_game_tags'] == [waiting]
        card.assert_called_once()
        assert card.call_args.args[1:3] == (snapshot, [waiting])
        before = {p.name: p.read_bytes() for p in snapshot.iterdir() if p.is_file()}
        opened = True
        # The eleven early games have started; only the late game may refresh.
        with mock.patch.object(schedule, 'record_prediction_decision_if_configured', return_value={}):
            schedule.run_pregame(DATE, _Log(), at=now + timedelta(hours=10), schedule_events=(events, True))
        assert before == {p.name: p.read_bytes() for p in snapshot.iterdir() if p.is_file()}
        assert schedule.snapshot_manifest(schedule.latest_snapshot(folder, role=schedule.FreshnessRole.PRODUCTION))['game_tags'] == tags


def _unopened_odds(**override) -> dict:
    """抓到賽事（獨贏＋讓分）、Sportsbet 冇球員盤 tab（group_api no_tabs）、兩個方向都空嘅檔。"""
    body = {"target_analysis_date": DATE, "matchup": "NYK @ MIA",
            "game_lines": {"ml_away": "2.10", "ml_home": "1.75", "spread_away": "+2.5"},
            "player_props": {"points": {}, "rebounds": {}, "assists": {}, "threes_made": {}},
            "player_props_available_sides": {},
            "player_props_two_way": {"points": {}, "rebounds": {}, "assists": {}, "threes_made": {}},
            "two_way_capture": {"version": 1, "ou_pairs": 0, "group_api": "no_tabs"}}
    body.update(override)
    return body


def test_player_markets_unopened_rule():
    assert schedule.player_markets_unopened(_unopened_odds(), DATE)
    assert schedule.player_markets_unopened(                                       # tab 正常讀到但係空
        _unopened_odds(two_way_capture={"group_api": "ok"}), DATE)
    assert schedule.player_markets_unopened({k: v for k, v in _unopened_odds().items()
                                              if k != "player_props_two_way"}, DATE)   # 舊檔冇 two_way
    broken = [
        # group_api 唔係「真正冇盤」= 抓取故障／已開波，唔准標未開盤
        _unopened_odds(two_way_capture={"group_api": "failed"}),
        _unopened_odds(two_way_capture={"group_api": "partial"}),
        _unopened_odds(two_way_capture={"group_api": "skipped_live"}),
        _unopened_odds(two_way_capture={"version": 1}),                            # 欄位缺失
        _unopened_odds(two_way_capture=None),
        {k: v for k, v in _unopened_odds().items() if k != "two_way_capture"},
        _unopened_odds(player_props_available_sides={"points": {"A": {"10.5": {"under": "1.9"}}}}),  # 細嗰邊有盤
        _unopened_odds(target_analysis_date="2026-10-20"),                         # 第二日嘅檔
        _unopened_odds(game_lines={"ml_away": "2.10"}),                            # 冇齊獨贏 = 抓取唔完整
        _unopened_odds(game_lines={"ml_away": "abc", "ml_home": "1.75"}),
        _unopened_odds(player_props={"points": {"Jalen Brunson": {"lines": {"x": "y"}}}}),  # 有球員但解析唔到
        _unopened_odds(player_props={"points": []}),                               # 欄位形狀壞
        _unopened_odds(player_props=None),
        _unopened_odds(player_props_two_way={"points": {"A": {}}}),
        {k: v for k, v in _unopened_odds().items() if k != "player_props"},
        None, [],
    ]
    for odds in broken:
        assert not schedule.player_markets_unopened(odds, DATE), odds


def test_split_unopened_needs_another_frozen_game(tmp_path):
    (tmp_path / "Sportsbet_Odds_NYK_MIA.json").write_text(json.dumps(_unopened_odds()))
    assert schedule.split_unopened_games(tmp_path, DATE, ["NYK_MIA"], ["BOS_LAL"]) == ([], ["NYK_MIA"])
    # 冇其他場凍結（全部場次都冇球員盤）→ 照舊真問題
    assert schedule.split_unopened_games(tmp_path, DATE, ["NYK_MIA"], []) == (["NYK_MIA"], [])
    assert schedule.split_unopened_games(tmp_path, DATE, ["NYK_MIA"], ["NYK_MIA"]) == (["NYK_MIA"], [])
    # 讀唔到檔 = 抓取問題
    assert schedule.split_unopened_games(tmp_path, DATE, ["NYK_MIA", "C_D"], ["BOS_LAL"]) == (["C_D"], ["NYK_MIA"])


def _run_waiting_nyk(folder: Path, nyk_odds: dict):
    """BOS_LAL 正常；NYK_MIA 由 orchestrator 報 player_markets_not_open。"""
    log = _Log()
    now = datetime(2026, 10, 21, 0, 30, tzinfo=SYDNEY)
    events = {"BOS_LAL": now + timedelta(hours=9), "NYK_MIA": now + timedelta(hours=10)}

    def run(command, timeout=3600):
        if command[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(command, 0, "abc123\n", "")
        if "--compile-only" in command:
            return subprocess.CompletedProcess(command, 0, "", "")
        _game(folder, "BOS_LAL")
        _aggregates(folder)
        (folder / "Sportsbet_Odds_NYK_MIA.json").write_text(json.dumps(nyk_odds), encoding="utf-8")
        if "--game" not in command:
            return subprocess.CompletedProcess(command, 75, _payload(
                status="waiting_player_markets", reason="player_markets_not_open",
                waiting_games=["NYK_MIA"]), "")
        return subprocess.CompletedProcess(command, 0, "", "")

    with mock.patch.object(schedule, "live_dir", return_value=folder), \
            mock.patch.object(schedule, "refresh_sportsbet_odds"), \
            mock.patch.object(schedule, "_check_featured_availability"), \
            mock.patch.object(schedule, "_run", side_effect=run), \
            mock.patch.object(schedule, "_ladbrokes_step"), \
            mock.patch.object(schedule, "send_partial_betting_card"), \
            mock.patch.object(schedule, "_record_featured_shadow"), \
            mock.patch.object(schedule, "_deploy") as deploy, \
            mock.patch.object(schedule, "notify_once") as notify:
        try:
            result = schedule.run_pregame(DATE, log, freshness_role=schedule.FreshnessRole.PRODUCTION,
                                          at=now, schedule_events=(events, True))
        except schedule.TemporaryFailure as exc:
            result = exc
        deploy.assert_not_called()
        notify.assert_not_called()
    return log, result


def _health(folder: Path):
    with mock.patch.object(schedule, "live_dir", return_value=folder), \
            mock.patch.object(schedule, "archived_dirs", return_value=[]), \
            mock.patch.object(schedule, "load_espn_schedule", return_value=({"BOS_LAL", "NYK_MIA"}, True)):
        return schedule.health_payload(DATE)


@pytest.mark.parametrize("group_api", ["no_tabs", "ok"])
def test_unopened_game_keeps_partial_state_and_only_adds_text(tmp_path, group_api):
    """部分場次未開盤：狀態同改動之前一樣（temporary_failure／partial），淨係原因多咗字句。"""
    folder = tmp_path / "live"
    folder.mkdir()
    log, result = _run_waiting_nyk(folder, _unopened_odds(two_way_capture={"group_api": group_api}))
    # 照舊拋 TemporaryFailure（main → exit 75，control_plane 記 PARTIAL），唔係 return "ok"；21:45 會補跑
    assert type(result) is schedule.TemporaryFailure
    assert str(result) == ("games_blocked:NYK_MIA:partial_snapshot_frozen"
                           "；1 場 Sportsbet 未開球員盤：NYK_MIA")
    assert not {"markets_not_open", "unopened_games"} & log.payload.keys()
    assert ("player_markets", "not_open") not in [(n, s) for n, s, _ in log.steps]
    snapshot = schedule.latest_snapshot(folder)
    manifest = schedule.snapshot_manifest(snapshot)
    assert manifest["completeness"] == "partial"
    assert manifest["game_tags"] == ["BOS_LAL"] and manifest["blocked_game_tags"] == ["NYK_MIA"]
    assert schedule.latest_snapshot(folder, role=schedule.FreshnessRole.PRODUCTION) is None
    payload, code = _health(folder)
    assert (payload["status"], code) == ("partial_prediction", 1)
    assert payload["reason"] == "blocked_games:NYK_MIA"
    assert not {"markets_not_open", "unopened_games"} & payload.keys()


@pytest.mark.parametrize("nyk_odds", [
    _unopened_odds(player_props={"points": {"Jalen Brunson": {"lines": {"abc": "x"}}}}),  # 欄位解析壞
    _unopened_odds(game_lines={}),                                                         # 冇獨贏 = 抓取唔完整
    _unopened_odds(two_way_capture={"group_api": "failed"}),                              # 球員盤 API 故障
    _unopened_odds(two_way_capture={"group_api": "partial"}),
    _unopened_odds(two_way_capture={"group_api": "skipped_live"}),
    {k: v for k, v in _unopened_odds().items() if k != "two_way_capture"},
])
def test_broken_waiting_game_still_fails(tmp_path, nyk_odds):
    """group_api failed 等：唔標未開盤，訊息同改動之前一字不改。"""
    folder = tmp_path / "live"
    folder.mkdir()
    log, result = _run_waiting_nyk(folder, nyk_odds)
    assert type(result) is schedule.TemporaryFailure
    assert str(result) == "games_blocked:NYK_MIA:partial_snapshot_frozen"
    assert "未開" not in str(result)
    assert "markets_not_open" not in log.payload
    payload, code = _health(folder)
    assert (payload["status"], code) == ("partial_prediction", 1)
    assert payload["reason"] == "blocked_games:NYK_MIA"


def test_firewall_blocked_game_with_empty_props_file_is_not_called_unopened(tmp_path):
    """orchestrator 冇講 waiting（防火牆擋）就唔當未開盤，就算檔案似未開盤。"""
    folder = tmp_path / "live"
    folder.mkdir()

    def blocks(command, timeout=3600):
        result = _orchestrator_blocks_nyk(command, timeout)
        (folder / "Sportsbet_Odds_NYK_MIA.json").write_text(json.dumps(_unopened_odds()), encoding="utf-8")
        return result

    _, error = _run_pregame(folder, blocks)
    assert str(error) == "games_blocked:NYK_MIA:partial_snapshot_frozen"


def test_all_player_markets_waiting_and_game_markets_waiting():
    tags = {'A_B', 'C_D'}
    for status, reason, exception in [
        ('waiting_player_markets', 'player_markets_not_open', schedule.PlayerMarketsWaiting),
        ('waiting_game_markets', 'sportsbet_game_data_missing', schedule.GameMarketsWaiting),
    ]:
        waiting = sorted(tags) if exception is schedule.PlayerMarketsWaiting else ['A_B']
        result = subprocess.CompletedProcess([], 75, _payload(status=status, reason=reason, waiting_games=waiting), '')
        with mock.patch.object(schedule, '_run', return_value=result) as run:
            with pytest.raises(exception) as raised:
                schedule._run_orchestrator_refresh(DATE, Path('/unused'), refreshable_tags=tags, schedule_tags=tags, log=_Log())
            assert type(raised.value) is exception
            assert run.call_count == 1


def test_shadow_withdrawal_uses_partial_snapshot_across_roots(tmp_path, monkeypatch):
    from services import nba_tracking
    runtime, archive = tmp_path / 'runtime', tmp_path / 'archive'
    folder = archive / f'{DATE} NBA Analysis'
    folder.mkdir(parents=True)
    snap = runtime / f'{DATE} NBA Analysis suffix' / '_prediction_snapshots' / 'partial'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'target_date': DATE, 'snapshot_role': 'production', 'completeness': 'partial', 'created_at': DATE + 'T00:00:00+00:00'}))
    pick = {'player': 'A', 'market': 'pts', 'side': 'over', 'edge': .2, 'price': 2}
    (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'featured_legacy': [pick]}))
    monkeypatch.setattr(nba_tracking, '_tracking_roots', lambda repo: [runtime, archive])
    monkeypatch.setattr(nba_tracking, 'export_tracking', lambda repo, *, cards_only, official_featured, target_date, settle_withdrawn: {'featured_records': []})
    calls = []
    monkeypatch.setattr(schedule.featured_availability, 'check', lambda *a, **kw: calls.append((a, kw)) or [])
    monkeypatch.setattr(schedule, '_deploy', lambda *a: pytest.fail('shadow must not deploy'))
    monkeypatch.setattr(schedule, 'notify_once', lambda *a, **kw: pytest.fail('shadow must not notify'))
    schedule._check_featured_availability(DATE, folder, {'X'}, _Log())
    assert len(calls) == 2
    legacy = [c for c in calls if c[1].get('filename') == 'Featured_Availability_Legacy.json']
    assert len(legacy) == 1
    assert legacy[0][0][1][0]['player'] == 'A'


def test_latest_snapshot_ignores_incomplete_temporary_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'prediction_snapshot_dir', lambda _: tmp_path)
    good = tmp_path / '20261226-210205-269551'
    good.mkdir()
    (good / 'manifest.json').write_text('{"snapshot_role":"production"}')
    temp = tmp_path / '.20261227.tmp'
    temp.mkdir()
    (temp / 'manifest.json').write_text('{')
    assert schedule.latest_snapshot(tmp_path, role=schedule.FreshnessRole.PRODUCTION) == good
    (good / 'manifest.json').write_text('{')
    with pytest.raises(schedule.StateFileUnreadable):
        schedule.latest_snapshot(tmp_path, role=schedule.FreshnessRole.PRODUCTION)
