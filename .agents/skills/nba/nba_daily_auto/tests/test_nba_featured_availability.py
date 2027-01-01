import pytest

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import nba_featured_availability as fa  # noqa: E402

PICK = {"game_tag": "GSW_NOP", "player": "Herbert Jones", "market": "ast", "stat": "AST",
        "ou_line": 1.5, "side": "under", "price": 1.96}
T1 = datetime(2026, 11, 17, 6, 30, tzinfo=timezone.utc)
T2 = datetime(2026, 11, 17, 8, 30, tzinfo=timezone.utc)


def _odds(folder, assists):
    (folder / "Sportsbet_Odds_GSW_NOP.json").write_text(json.dumps({
        "two_way_capture": {"group_api": "ok"}, "player_props_two_way": {"assists": assists}}))


def test_classify_open_line_moved_withdrawn_unknown():
    other = {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}}
    assert fa.classify({"player_props_two_way": {"assists": {**other, "Herbert Jones": {"1.5": {"over": "1.8", "under": "1.96"}}}}}, PICK) == "open"
    assert fa.classify({"player_props_two_way": {"assists": {**other, "Herbert Jones": {"1.5": {"over": "1.8"}}}}}, PICK) == "line_moved"
    assert fa.classify({"player_props_two_way": {"assists": {**other, "Herbert Jones": {"2.5": {"over": "1.8", "under": "2"}}}}}, PICK) == "line_moved"
    missing = {"player_props_two_way": {"assists": other}}
    assert fa.classify(missing, PICK) == "unknown"
    for status in (None, "failed", "partial", "no_tabs", "skipped_live"):
        assert fa.classify(dict(missing, two_way_capture={"group_api": status}), PICK) == "unknown"
    assert fa.classify(dict(missing, two_way_capture={"group_api": "ok"}), PICK) == fa.WITHDRAWN
    # Nobody has an assists O/U: an extraction gap, not evidence the market was pulled.
    assert fa.classify({"player_props_two_way": {"points": other}}, PICK) == "unknown"


def test_withdrawal_is_sticky_and_reported_once(tmp_path):
    _odds(tmp_path, {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}})
    assert [p["player"] for p in fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T1)] == ["Herbert Jones"]
    _odds(tmp_path, {"Herbert Jones": {"1.5": {"over": "1.8", "under": "1.96"}}})  # market reappears
    assert fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T2) == []
    entry = fa.withdrawn([tmp_path])["GSW_NOP"]
    assert entry["withdrawn_at"] == T1.isoformat() and entry["last_status"] == "open"
    assert fa.matches(entry, PICK) and not fa.matches(entry, {**PICK, "side": "over"})


def test_started_games_and_open_markets_are_not_voided(tmp_path):
    _odds(tmp_path, {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}})
    assert fa.check(tmp_path, [PICK], set(), now=T1) == []  # game already started
    _odds(tmp_path, {"Herbert Jones": {"1.5": {"over": "1.8", "under": "1.96"}}})
    assert fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T1) == []
    assert fa.withdrawn([tmp_path]) == {}


def test_message_names_the_bet_and_says_still_counted():
    text = fa.message("2026-11-17", [PICK])
    assert "GSW@NOP｜Herbert Jones - Assists｜Under 1.5" in text and "開賽前已收盤，照計" in text
    assert "作廢不計" not in text and "唔計呢幾注" not in text and "冇上陣先退注" in text


def test_scheduler_featured_check_skips_started_or_post_tip_capture(tmp_path, monkeypatch):
    import nba_daily_schedule as sched
    import services.nba_tracking as tracking

    odds_file = tmp_path / "Sportsbet_Odds_GSW_NOP.json"
    record = {"day": "2026-11-17", "game_tag": "GSW_NOP", "state": "pending", "legs": [PICK]}
    monkeypatch.setattr(tracking, "export_tracking", lambda _root, *, cards_only, target_date, official_featured, settle_withdrawn: {"featured_records": [record]} if official_featured and settle_withdrawn else {})
    deploys = []
    monkeypatch.setattr(sched, "_deploy", lambda *a: deploys.append(a) or "ok")
    monkeypatch.setattr(sched, "notify_once", lambda *a, **kw: {"ok": True, "status": "sent"})

    # 1) Market captured after tipoff -> skipped, never voided.
    odds_file.write_text(json.dumps({
        "two_way_capture": {"group_api": "ok"},
        "captured_at_utc": T2.isoformat(),
        "player_props_two_way": {"assists": {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}}},
    }))
    sched._check_featured_availability(
        "2026-11-17", tmp_path, {"GSW_NOP"}, type("L", (), {"step": lambda *a, **k: None})(),
        event_starts={"GSW_NOP": T2}, now=T1,
    )
    assert fa.withdrawn([tmp_path]) == {} and not deploys

    # 2) Check clock already at/past tipoff -> skipped, never voided.
    odds_file.write_text(json.dumps({
        "two_way_capture": {"group_api": "ok"},
        "captured_at_utc": T1.isoformat(),
        "player_props_two_way": {"assists": {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}}},
    }))
    sched._check_featured_availability(
        "2026-11-17", tmp_path, {"GSW_NOP"}, type("L", (), {"step": lambda *a, **k: None})(),
        event_starts={"GSW_NOP": T2}, now=T2,
    )
    assert fa.withdrawn([tmp_path]) == {} and not deploys

    # 3) Before tipoff AND captured before tipoff -> voided normally.
    sched._check_featured_availability(
        "2026-11-17", tmp_path, {"GSW_NOP"}, type("L", (), {"step": lambda *a, **k: None})(),
        event_starts={"GSW_NOP": T2}, now=T1,
    )
    assert "GSW_NOP" in fa.withdrawn([tmp_path]) and len(deploys) == 1


def test_audit_name_variant_can_make_withdrawal_sticky(tmp_path):
    _odds(tmp_path, {"HERBERT JONES": {"1.5": {"over": "1.8", "under": "1.96"}}})
    assert fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T1)
    _odds(tmp_path, {"Herbert Jones": {"1.5": {"over": "1.8", "under": "1.96"}}})
    assert not fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T2)
    assert fa.withdrawn([tmp_path])["GSW_NOP"]["withdrawn_at"] == T1.isoformat()


def test_check_preserves_state_when_read_fails(tmp_path, monkeypatch):
    import pytest
    path = tmp_path / fa.FILE
    original = json.dumps({'OLD_GAME': {'withdrawn_at': T1.isoformat()}})
    path.write_text(original)
    _odds(tmp_path, {'Herbert Jones': {'1.5': {'under': '1.9'}}})
    read_text = Path.read_text
    def fail_once(self, *args, **kwargs):
        if self == path:
            raise OSError('temporary failure')
        return read_text(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', fail_once)
    with pytest.raises(OSError):
        fa.check(tmp_path, [PICK], {'GSW_NOP'}, now=T2)
    assert path.read_bytes().decode() == original


def test_scheduler_rejects_unavailable_tracking_state(tmp_path, monkeypatch):
    import nba_daily_schedule as sched
    import services.nba_tracking as tracking
    events = []
    class Log:
        def step(self, name, status, **kw):
            events.append((name, status))
    monkeypatch.setattr(sched.featured_shadow_record, 'check_availability', lambda *a: 0)
    monkeypatch.setattr(tracking, 'export_tracking', lambda *a, **kw: {
        'featured_records': [], 'warnings': ['publication_read_warning:2026-11-17:availability']})
    calls = []
    monkeypatch.setattr(fa, 'check', lambda *a, **kw: calls.append(True) or [])
    sched._check_featured_availability('2026-11-17', tmp_path, {'GSW_NOP'}, Log(), now=T1)
    assert ('featured_availability', 'failed') in events
    assert not calls


@pytest.mark.parametrize('failure', ['exception', 'warning'])
def test_shadow_check_runs_when_formal_tracking_unavailable(tmp_path, monkeypatch, failure):
    import nba_daily_schedule as sched
    import services.nba_tracking as tracking
    calls = []
    class Log:
        def step(self, name, status, **kw):
            calls.append((name, status))
    def export(*a, **kw):
        if failure == 'exception':
            raise OSError('unavailable')
        return {'warnings': ['publication_read_warning:2026-11-17:availability']}
    monkeypatch.setattr(tracking, 'export_tracking', export)
    monkeypatch.setattr(sched.featured_shadow_record, 'check_availability', lambda *a: calls.append(('shadow', 'checked')) or 1)
    sched._check_featured_availability('2026-11-17', tmp_path, {'GSW_NOP'}, Log(), now=T1)
    assert ('shadow', 'checked') in calls
    assert ('featured_availability', 'failed') in calls


def test_legacy_runs_when_formal_tracking_warns(tmp_path, monkeypatch):
    import nba_daily_schedule as sched
    import services.nba_tracking as tracking
    import importlib.util
    from types import SimpleNamespace
    calls = []
    class Log:
        def step(self, name, status, **kw):
            calls.append((name, status))
    monkeypatch.setattr(sched.featured_shadow_record, 'check_availability', lambda *a: 0)
    monkeypatch.setattr(tracking, 'export_tracking', lambda *a, **kw: {'warnings': ['publication_read_warning:day:availability']})
    module = SimpleNamespace(day_folders=lambda *a: {}, snapshot=lambda *a: tmp_path)
    monkeypatch.setattr(importlib.util, 'spec_from_file_location', lambda *a: SimpleNamespace(loader=SimpleNamespace(exec_module=lambda m: None)))
    monkeypatch.setattr(importlib.util, 'module_from_spec', lambda *a: module)
    monkeypatch.setattr(fa, 'check', lambda *a, **kw: calls.append(kw.get('filename')) or [])
    sched._check_featured_availability('2026-11-17', tmp_path, {'GSW_NOP'}, Log(), now=T1)
    assert 'Featured_Availability_Legacy.json' in calls
    assert ('featured_availability', 'failed') in calls


def test_malformed_entry_reports_unavailable_and_does_not_overwrite(tmp_path):
    path = tmp_path / fa.FILE
    path.write_text(json.dumps({'GSW_NOP': 'corrupt'}))
    failures = []
    fa.withdrawn([tmp_path], on_unavailable=lambda: failures.append(True))
    assert failures == [True]
    with pytest.raises(OSError, match='availability_unavailable'):
        fa.check(tmp_path, [PICK], {'GSW_NOP'}, now=T1)
    assert json.loads(path.read_text()) == {'GSW_NOP': 'corrupt'}


def test_never_checked_day_is_normal_not_missing(tmp_path):
    """從來未對過盤（冇正本、冇副本）= 正常，唔准誤報。"""
    failures = []
    assert fa.read(tmp_path, on_unavailable=lambda: failures.append(True)) == {}
    assert fa.withdrawn([tmp_path], strict=True) == {}
    assert not failures
    assert fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T1) == []       # 冇 odds 檔：唔寫任何嘢
    assert not (tmp_path / fa.FILE).exists() and not fa.last_copy(tmp_path).exists()


@pytest.mark.parametrize("filename", [fa.FILE, "Featured_Availability_Legacy.json",
                                      "Featured_Shadow_Availability_v2_card.json"])
def test_lost_file_after_check_is_flagged_and_keeps_last_result(tmp_path, filename):
    _odds(tmp_path, {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}})
    assert fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T1, filename=filename)
    copy = fa.last_copy(tmp_path, filename)
    assert copy.read_bytes() == (tmp_path / filename).read_bytes()
    (tmp_path / filename).unlink()                                        # 正本唔見咗，副本證明應該有
    failures = []
    kept = fa.withdrawn([tmp_path], filename=filename, on_unavailable=lambda: failures.append(True))
    assert failures == [True]
    assert kept["GSW_NOP"]["withdrawn_at"] == T1.isoformat()               # 上次結果照用，唔變返計數
    with pytest.raises(OSError, match="availability_missing"):
        fa.withdrawn([tmp_path], filename=filename, strict=True)          # 影子結算：停低，唔寫新結果
    with pytest.raises(OSError, match="availability_unavailable"):
        fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T2, filename=filename)  # 唔准由零重寫，抹走作廢
    assert not (tmp_path / filename).exists()
    assert json.loads(copy.read_text())["GSW_NOP"]["withdrawn_at"] == T1.isoformat()


@pytest.mark.parametrize("fail_on", ["main", "last"])
def test_interrupted_write_self_heals_next_check(tmp_path, monkeypatch, fail_on):
    """先寫正本、後寫副本：任何一步中斷，下次 check 都照常寫返，唔會鎖死。"""
    _odds(tmp_path, {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}})
    main, copy = tmp_path / fa.FILE, fa.last_copy(tmp_path)
    target = main if fail_on == "main" else copy
    replace = Path.replace
    def interrupted(self, dest):
        if Path(dest) == target:
            raise OSError("killed mid-write")
        return replace(self, dest)
    monkeypatch.setattr(Path, "replace", interrupted)
    with pytest.raises(OSError, match="killed"):
        fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T1)
    monkeypatch.setattr(Path, "replace", replace)
    assert not copy.exists()                                              # 副本永遠唔會早過正本
    assert main.exists() == (fail_on == "last")
    failures = []
    assert fa.read(tmp_path, on_unavailable=lambda: failures.append(True)) is not None and not failures
    fa.check(tmp_path, [PICK], {"GSW_NOP"}, now=T2)                       # 下次照常，唔拋 availability_unavailable
    assert main.read_bytes() == copy.read_bytes()
    assert fa.withdrawn([tmp_path], strict=True)["GSW_NOP"]["withdrawn_at"] == (
        T1 if fail_on == "last" else T2).isoformat()


def test_lost_file_keeps_void_in_tracking_settlement(tmp_path, monkeypatch):
    sys.path.insert(0, str(HERE.parents[3] / 'Horse_Racing_Dashboard' / 'backend'))
    from services import nba_tracking
    _odds(tmp_path, {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}})
    pick = {**PICK, 'edge': 0.1}
    assert fa.check(tmp_path, [pick], {"GSW_NOP"}, now=T1)
    (tmp_path / fa.FILE).unlink()
    monkeypatch.setattr(nba_tracking, '_daily_top', lambda picks: picks)
    warnings = []
    rows = nba_tracking._featured_records(
        '2026-12-26', [(pick, 'GSW_NOP', tmp_path / 'report', {}, '')],
        {('GSW_NOP', 'Herbert Jones', 'ast'): {'actual': 0}}, [tmp_path],
        on_unavailable=lambda: warnings.append(True))
    assert warnings == [True]
    assert rows[0]['state'] == 'void' and rows[0]['void_reason'] == 'market_withdrawn'


def test_missing_availability_blocks_roi_and_review_gate():
    import nba_combo_roi
    nba_combo_roi.require_featured_availability({'warnings': ['settlement_file_missing:2026-12-26']})
    with pytest.raises(OSError, match='featured availability'):
        nba_combo_roi.require_featured_availability(
            {'warnings': ['publication_read_warning:2026-12-26:availability']})
    old = {'warnings': ['publication_read_warning:2026-11-02:availability']}
    nba_combo_roi.require_featured_availability(old, '2026-12-26')        # 單日：舊日異常唔拖冧
    with pytest.raises(OSError, match='featured availability'):
        nba_combo_roi.require_featured_availability(old)                  # 全歷史（累計板）


def test_mixed_corrupt_entries_preserve_confirmed_void_in_settlement(tmp_path, monkeypatch):
    sys.path.insert(0, str(HERE.parents[3] / 'Horse_Racing_Dashboard' / 'backend'))
    from services import nba_tracking

    pick = {'game_tag': 'MIA_BOS', 'player': 'Baylor Scheierman', 'market': 'reb',
            'ou_line': 3.5, 'side': 'over', 'price': 1.78, 'edge': 0.1}
    valid = {'pick': ['Baylor Scheierman', 'reb', 3.5, 'over'],
             'withdrawn_at': '2026-12-26T02:41:34.557335+11:00'}
    path = tmp_path / fa.FILE
    path.write_text(json.dumps({'DEN_GSW': 'corrupt', 'MIA_BOS': valid}))
    monkeypatch.setattr(nba_tracking, '_daily_top', lambda picks: picks)
    warnings = []
    rows = nba_tracking._featured_records(
        '2026-12-26', [(pick, 'MIA_BOS', tmp_path / 'report', {}, '')],
        {('MIA_BOS', 'Baylor Scheierman', 'reb'): {'actual': 5}}, [tmp_path],
        on_unavailable=lambda: warnings.append(True))
    assert warnings == [True]
    assert rows[0]['state'] == 'void'
    assert rows[0]['void_reason'] == 'market_withdrawn'
    with pytest.raises(OSError, match='availability_unavailable'):
        fa.check(tmp_path, [pick], {'MIA_BOS'}, now=T2)
    assert json.loads(path.read_text()) == {'DEN_GSW': 'corrupt', 'MIA_BOS': valid}
