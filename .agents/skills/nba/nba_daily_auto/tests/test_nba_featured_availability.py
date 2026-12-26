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


def test_message_names_the_bet_and_says_not_counted():
    text = fa.message("2026-11-17", [PICK])
    assert "GSW@NOP｜Herbert Jones - Assists｜Under 1.5" in text and "作廢不計" in text


def test_scheduler_featured_check_skips_started_or_post_tip_capture(tmp_path, monkeypatch):
    import nba_daily_schedule as sched
    import services.nba_tracking as tracking

    odds_file = tmp_path / "Sportsbet_Odds_GSW_NOP.json"
    record = {"day": "2026-11-17", "game_tag": "GSW_NOP", "state": "pending", "legs": [PICK]}
    monkeypatch.setattr(tracking, "export_tracking", lambda _root, *, cards_only, target_date: {"featured_records": [record]})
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
