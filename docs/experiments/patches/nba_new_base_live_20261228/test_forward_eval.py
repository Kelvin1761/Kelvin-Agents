import importlib.util
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO / ".agents/skills/nba"), str(REPO / ".agents/skills/nba/nba_daily_auto")]
import nba_forward_tracker as tracker

spec = importlib.util.spec_from_file_location("new_base_forward_eval", Path(__file__).with_name("forward_eval.py"))
forward = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forward)


def rows(day, *, source="new_base", new=.4, old=.6):
    prior = (date.fromisoformat(day) - timedelta(1)).isoformat()
    key = {"target_date": day, "game_tag": "AAA_BBB", "player": "P", "market": "pts", "line": 9.5}
    obs = {**key, "row_type": "ou_model_obs", "snapshot_id": "first", "snapshot_role": "production",
           "snapshot_created_at": f"{prior}T22:00:00+00:00", "recorded_at": f"{prior}T22:01:00+00:00",
           "odds_captured_at": f"{prior}T21:00:00+00:00", "tip_off": f"{day}T01:00:00+00:00",
           "post_tip": False, "late_write": False, "tip_unknown": False,
           "official_source": source, "price_at_model": 1.9}
    return [{**obs, "side": "over", "p_final": old, "p_official": new},
            {**obs, "side": "under", "p_final": 1 - old, "p_official": 1 - new},
            {**key, "row_type": "settlement", "side": "over", "outcome": "hit", "actual": 14, "y": 1,
             "settled_at": f"{day}T05:00:00+00:00", "results_sha256": "a" * 64}]


def test_requires_two_prices_seal_before_tip_and_verified_consistent_outcome(monkeypatch):
    monkeypatch.setattr(forward, "_verified_settlement", lambda row: row.get("results_sha256") == "a" * 64)
    day = forward.START
    a, b, settled = rows(day)
    score, count, unresolved, pending = forward._day(day, [a, b, settled])
    assert unresolved == 0 and not pending
    assert count == 1 and score > 0
    assert forward._day(day, rows(day, source="legacy", new=.6)) == (0.0, 1, 0, False)
    assert forward._day(day, [a, b, settled, a, b]) == (score, count, 0, False)
    assert forward._day(day, [a, b, settled, {**a, "snapshot_id": "later", "p_official": .9}]) == (score, count, 0, False)
    for pending in ([a, b, settled, {**a, "p_official": .9}],
                    [a, b, settled, {**settled, "actual": 2, "outcome": "miss", "y": 0}],
                    [a, b, {**settled, "actual": 3}], [a, b, {**settled, "settled_at": a["odds_captured_at"]}],
                    [a, b, {**settled, "results_sha256": "bad"}], [a, settled],
                    [a, {**b, "price_at_model": None}, settled], [a, {**b, "recorded_at": b["tip_off"]}, settled]):
        with pytest.raises(ValueError):
            forward._day(day, pending)
    assert forward._day(day, [a, b]) == (0, 0, 1, True)
    assert forward._day(day, [a, b, {**settled, "outcome": "void"}]) == (0, 0, 0, False)


ABSENCE_USED = {"official_source": "new_base_absence", "absence_status": "used", "absence_model_id": "EXP-20261231-01:abc"}


def _absence_rows(day, *, l_over=.9, current=.4, status="used"):
    """WC_NBA_ABSENCE_BASE=1 嘅 ledger 行：p_official = L 機率；p_official_new_base = 同一行封存嘅現行新底。"""
    a, b, settled = rows(day, new=current)
    extra = dict(ABSENCE_USED) if status == "used" else {"official_source": "new_base", "absence_status": status,
                                                          "absence_model_id": None}
    over = {**a, **extra, "p_official_new_base": current, "p_new_base_absence": l_over if status == "used" else None,
            "p_official": l_over if status == "used" else current}
    under = {**b, **extra, "p_official_new_base": 1 - current,
             "p_new_base_absence": 1 - l_over if status == "used" else None,
             "p_official": 1 - l_over if status == "used" else 1 - current}
    return [over, under, settled]


def test_absence_switch_rows_pair_sealed_current_base_with_old_and_ignore_l(monkeypatch):
    """EXP-20261231-01 開咗：NEW_BASE_60 照計「現行新底 對 舊底」，L 機率唔入樣本、唔報 conflicting。"""
    monkeypatch.setattr(forward, "_verified_settlement", lambda row: True)
    day = forward.START
    want = forward._day(day, rows(day))
    assert want[1] == 1 and want[0] > 0
    for l_over in (.9, .1, .4):                                           # L 點變都唔影響
        assert forward._day(day, _absence_rows(day, l_over=l_over)) == want
    assert forward._day(day, _absence_rows(day, status="absence:list_superseded")) == want
    mixed = _absence_rows(day) + [dict(r, game_tag="CCC_DDD") for r in _absence_rows(day, status="absence:list_stale:AAA")]
    assert forward._day(day, mixed) == (2 * want[0], 2, 0, False)
    over, under, settled = _absence_rows(day)
    for broken in ({k: v for k, v in over.items() if k != "p_official_new_base"}, {**over, "p_official_new_base": None},
                   {**over, "absence_status": "absence:list_stale:AAA"}):
        with pytest.raises(ValueError, match="current-base"):
            forward._day(day, [broken, under, settled])
    fb_over, fb_under, _ = _absence_rows(day, status="absence:list_stale:AAA")
    with pytest.raises(ValueError, match="current-base"):                # 退回行兩個機率唔一致 = 壞資料
        forward._day(day, [{**fb_over, "p_official_new_base": .45}, fb_under, settled])


def test_absence_switch_days_do_not_block_old_or_new_monitor(tmp_path, monkeypatch):
    monkeypatch.setattr(forward, "_verified_settlement", lambda row: True)
    new_spec = importlib.util.spec_from_file_location(
        "absence_forward_eval", REPO / "docs/experiments/patches/nba_absence_share_20261231/forward_eval.py")
    absence = importlib.util.module_from_spec(new_spec)
    new_spec.loader.exec_module(absence)
    monkeypatch.setattr(absence, "_verified_settlement", lambda row: True)
    first = date.fromisoformat(max(forward.START, absence.START))
    for i in range(3):
        day = (first + timedelta(days=i)).isoformat()
        (tmp_path / f"{day}.jsonl").write_text("\n".join(map(json.dumps, _absence_rows(day))))
    old = forward.status(tmp_path)[forward.TEST]
    new = absence.status(tmp_path)[absence.TEST]
    assert "blocked_reason" not in old and "blocked_reason" not in new
    assert old["days"] >= 3 and new["days"] == 3


@pytest.mark.parametrize("new,expected", [(.4, "recommend_rollback"), (.6, "keep"), (.8, "keep")])
def test_tracker_freezes_first_60_days_and_uses_board_and_stable_notification(tmp_path, monkeypatch, new, expected):
    monkeypatch.setattr(forward, "_verified_settlement", lambda r: True)
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    report_dir = tmp_path / "reports"
    first = date.fromisoformat(forward.START)

    def write_day(offset, probability=new):
        day = (first + timedelta(days=offset)).isoformat()
        (ledger / f"{day}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows(day, new=probability)))
        return day

    write_day(-1)
    for i in range(59):
        write_day(i)
    test = next(t for t in tracker.FORWARD_TESTS if t.test == forward.TEST)
    calls = {}
    board_rows = []
    fb = tracker._forward_board()
    monkeypatch.setattr(tracker, "_forward_board", lambda: SimpleNamespace(
        row=fb.row, publish=lambda domain, rows, **_: board_rows.extend(rows)))
    kwargs = dict(ledger=ledger, analysis=tmp_path, reports=report_dir,
                  notify=lambda key, message: calls.setdefault(key, message),
                  tests=(test,), loader=lambda _: forward)
    monkeypatch.setenv("WC_NBA_NEW_BASE", "0")
    assert test.key not in tracker.check(**kwargs)
    assert not board_rows
    monkeypatch.setenv("WC_NBA_NEW_BASE", "1")
    assert tracker.check(**kwargs)[test.key]["days"] == 59 and not calls
    assert not report_dir.exists()
    final_day = write_day(59)
    item = tracker.check(**kwargs)[test.key]
    assert item["days"] == 60 and board_rows[-1]["status"] == "decided"
    path = tracker._frozen_file(test, report_dir)
    content = path.read_bytes()
    result = json.loads(content)
    assert result["used_days"][-1] == final_day and result["verdict"] == expected
    assert result["n_legs"] == 60
    assert len(calls) == 1 and "log-loss" in next(iter(calls.values()))
    write_day(60)
    write_day(0, 1 - new)
    assert tracker.check(**kwargs)[test.key] == item
    assert path.read_bytes() == content and len(calls) == 1


def test_summary_respects_switch_and_days(monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.test == forward.TEST)
    monkeypatch.setenv("WC_NBA_NEW_BASE", "0")
    assert test.experiment not in tracker.summary_line({})
    monkeypatch.setenv("WC_NBA_NEW_BASE", "1")
    assert '12/60 日' in tracker.summary_line({test.key: forward._progress(range(12))})


def test_first_two_way_quote_per_line_and_incomplete_trial_day(monkeypatch):
    monkeypatch.setattr(forward, "_verified_settlement", lambda r: True)
    d = forward.START
    a, b, result = rows(d)
    earlier = dict(a, row_type="model_obs", snapshot_id="0")
    assert forward._day(d, [earlier, a, b, result]) == forward._day(d, [a, b, result])
    legacy = [{k: v for k, v in r.items() if k not in ("p_official", "official_source")}
              for r in rows(d)]
    with pytest.raises(ValueError):
        forward._day(d, [a, b, result, *[dict(r, game_tag="CCC_DDD") for r in legacy]])


@pytest.mark.parametrize("bad", ["{", "unsettled", "conflict"])
def test_never_replace_first_pending_day_with_later_day(tmp_path, monkeypatch, bad):
    monkeypatch.setattr(forward, "_verified_settlement", lambda r: True)
    start = date.fromisoformat(forward.START)
    for i in range(61):
        day = (start + timedelta(days=i)).isoformat()
        r = rows(day)
        if not i and bad == "unsettled":
            r.pop()
        if not i and bad == "conflict":
            r.append(dict(r[0], p_final=.2))
        data = "{" if not i and bad == "{" else "\n".join(map(json.dumps, r))
        (tmp_path / f"{day}.jsonl").write_text(data)
    out = tmp_path / "out"
    result = forward.evaluate(tmp_path, None, out)[forward.TEST]
    assert not result.get("ready") and "verdict" not in result and not out.exists()
    assert forward.START in str(result)


def test_io_error_stops_at_first_date_then_same_day_recovers(tmp_path, monkeypatch):
    monkeypatch.setattr(forward, "_verified_settlement", lambda _: True)
    start = date.fromisoformat(forward.START)
    for i in range(61):
        d = (start + timedelta(days=i)).isoformat()
        (tmp_path / f"{d}.jsonl").write_text("\n".join(map(json.dumps, rows(d))))
    original = Path.open
    with monkeypatch.context() as m:
        def broken(path, *args, **kwargs):
            if path.stem == forward.START:
                raise OSError("temporary read failure")
            return original(path, *args, **kwargs)
        m.setattr(Path, "open", broken)
        status = forward.status(tmp_path)[forward.TEST]
        assert status["days"] == 0 and forward.START in status["blocked_reason"]
    dates, details = forward._days(tmp_path)
    assert not details.get("blocked_reason") and len(dates) == 60
    assert min(dates) == forward.START and max(dates) == (start + timedelta(days=59)).isoformat()


def test_retry_can_complete_pair_or_add_another_line(monkeypatch):
    monkeypatch.setattr(forward, "_verified_settlement", lambda _: True)
    d = forward.START
    a, b, result = rows(d)
    early = dict(a, snapshot_id="0")
    later = [dict(r, snapshot_id="retry", line=10.5) for r in (a, b, result)]
    assert forward._day(d, [early, b, a, result, *later])[1] == 2


def test_concurrent_ledger_change_blocks_freeze(tmp_path, monkeypatch):
    import os
    d = forward.START
    (tmp_path / f"{d}.jsonl").write_text("\n".join(map(json.dumps, rows(d))))
    monkeypatch.setattr(forward, "_verified_settlement", lambda _: True)
    monkeypatch.setattr(os.path, "samestat", lambda *_: False)
    state = forward.status(tmp_path)[forward.TEST]
    assert state["days"] == 0 and d in state["blocked_reason"]


def test_conflicting_sides_cannot_supply_one_verified_line(monkeypatch):
    monkeypatch.setattr(forward, "_verified_settlement", lambda _: True)
    day = forward.START
    a, b, result = rows(day)
    with pytest.raises(ValueError):
        forward._day(day, [dict(a, player_id="1"), dict(b, player_id="2"), result])
    with pytest.raises(ValueError):
        forward._day(day, [a, b, result, dict(result, side="under", y=1, outcome="hit")])

    with pytest.raises(ValueError):
        forward._day(day, [a, b, dict(result, side="under", y=1, outcome="hit")])


def test_unsettled_day_uses_tracker_sydney_date_boundary(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Australia/Sydney")).date()
    monkeypatch.setattr(forward, "START", (today - timedelta(1)).isoformat())
    for offset in (1, 0, -1):
        d = (today + timedelta(days=offset)).isoformat()
        (tmp_path / f"{d}.jsonl").write_text("\n".join(map(json.dumps, rows(d)[:2])))
        item = forward.status(tmp_path)[forward.TEST]
        assert item["missing"] == {"date": d, "reason": "pending_settlement"}
        assert "blocked_reason" not in item
        assert bool(tracker._blocked(item)) == (offset < 0)


def test_one_unresolved_player_retries_and_freezes_only_verified_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(forward, "_verified_settlement", lambda _: True)
    first = date.fromisoformat(forward.START)
    d = forward.START
    path = tmp_path / f"{d}.jsonl"
    base = rows(d)
    other = [dict(r, player="unmatched") for r in base]
    def put(records):
        path.write_text("\n".join(map(json.dumps, records)))
    from nba_market_ledger import results_brief_for
    folder = tmp_path / f"{d} NBA Analysis"
    folder.mkdir()
    brief = results_brief_for(folder, d)
    game = {"sydney_date": d, "away": {"team": "AAA"}, "home": {"team": "BBB"}, "status": "Final",
            "players": [{"name": "P", "minutes": 30, "pts": 14}]}
    brief.write_text(json.dumps({"_version": "RESULTS_BRIEF_V1", "date": brief.stem.split("_")[-1], "games": [game]}))
    put(base + other[:2])
    for i in range(1, 59):
        day = (first + timedelta(i)).isoformat()
        (tmp_path / f"{day}.jsonl").write_text("\n".join(map(json.dumps, rows(day))))
    partial = forward.status(tmp_path, tmp_path)[forward.TEST]
    assert partial["days"] == 59 and partial["unsettled_lines"] == {d: 1}
    put(base + other)
    recovered = forward.status(tmp_path, tmp_path)[forward.TEST]
    assert recovered["days"] == 59 and not recovered.get("unsettled_lines")
    # 另一場連一條結算都冇，仍然要等；一場完咗唔等於成日完咗。
    put(base + [dict(r, game_tag="CCC_DDD") for r in other[:2]])
    assert forward.status(tmp_path, tmp_path)[forward.TEST]["missing"]["date"] == d
    put(base + other[:2])
    day = (first + timedelta(59)).isoformat()
    (tmp_path / f"{day}.jsonl").write_text("\n".join(map(json.dumps, rows(day))))
    out = tmp_path / "verdict"
    result = forward.evaluate(tmp_path, tmp_path, out)[forward.TEST]
    assert result["used_days"][0] == d and result["n_legs"] == 60
    assert result["progress"]["unsettled_lines"] == {d: 1}
    put(base + other)
    assert forward.evaluate(tmp_path, tmp_path, out)[forward.TEST] == result


def test_last_player_in_game_needs_final_box_or_a_settlement(tmp_path, monkeypatch):
    from nba_market_ledger import results_brief_for
    monkeypatch.setattr(forward, "_verified_settlement", lambda _: True)
    d = forward.START
    ledger, analysis = tmp_path / "ledger", tmp_path / "analysis"
    ledger.mkdir()
    folder = analysis / f"{d} NBA Analysis"
    folder.mkdir(parents=True)
    brief = results_brief_for(folder, d)
    base = rows(d)
    from functools import partial
    import nba_game_void
    # 半場／完場轉換用同一個賽日時間，避免真時鐘觸發 48 小時作廢。
    monkeypatch.setattr(nba_game_void, "game_void_reason",
                        partial(nba_game_void.game_void_reason, now=forward._time(base[2]["settled_at"])))
    second = [dict(r, game_tag="CCC_DDD", player="No Match") for r in base[:2]]
    (ledger / f"{d}.jsonl").write_text("\n".join(map(json.dumps, base + second)))
    game = {"sydney_date": d, "away": {"team": "CCC"}, "home": {"team": "DDD"}, "status": "Final",
            "original_start_time": base[0]["tip_off"], "players": [{"name": "Other", "pts": 10, "minutes": 22}]}
    for status, partial, n in (("Half", False, 0), ("Final", True, 0), ("Final", False, 1)):
        payload = {"_version": "RESULTS_BRIEF_V1", "date": brief.stem.split("_")[-1],
                   "index_partial": partial, "games": [dict(game, status=status)]}
        brief.write_text(json.dumps(payload))
        assert forward.status(ledger, analysis)[forward.TEST]["days"] == n
    # 賽果已有可計數值但帳本漏寫，仍要等正式結算。
    game["players"][0]["name"] = "No Match"
    payload["games"] = [game]
    brief.write_text(json.dumps(payload))
    assert forward.status(ledger, analysis)[forward.TEST]["missing"]["date"] == d


def test_settler_identity_conflict_and_zero_minutes_deadline_do_not_lock_day(tmp_path, monkeypatch):
    from nba_market_ledger import results_brief_for
    monkeypatch.setattr(forward, "_verified_settlement", lambda _: True)
    d = forward.START
    base = rows(d)
    alias = dict(player="Jabari Smith", roster_name="Jabari Smith Jr.", player_id="4432639", team="AAA")
    over, under = [dict(r, **alias) for r in base[:2]]
    conflict = dict(base[0], row_type="sgm_value_obs", legs=[dict(over, team="BBB")])
    under_result = dict(base[2], **alias, side="under", outcome="miss", y=0)
    no_minutes = [dict(r, player="Waiting") for r in base[:2]]
    ledger = tmp_path / f"{d}.jsonl"
    folder = tmp_path / f"{d} NBA Analysis"
    folder.mkdir()
    brief = results_brief_for(folder, d)
    game = {"sydney_date": d, "away": {"team": "AAA"}, "home": {"team": "BBB"}, "status": "Final",
            "original_start_time": base[0]["tip_off"], "players": [
                {"name": "Jabari Smith Jr.", "team": "AAA", "pts": 15, "minutes": "32:00"},
                {"name": "Waiting", "pts": 0, "minutes": "0:00"}]}
    brief.write_text(json.dumps({"_version": "RESULTS_BRIEF_V1", "date": brief.stem.split("_")[-1], "games": [game]}))
    from nba_reflector.scripts import verify_props_hits
    for expired in (False, True):
        monkeypatch.setattr(verify_props_hits, "_no_stats_deadline_passed", lambda *_: expired)
        ledger.write_text("\n".join(map(json.dumps, base + [over, under, conflict, under_result] + no_minutes)))
        item = forward.status(tmp_path, tmp_path)[forward.TEST]
        assert item["days"] == int(expired) and item["unsettled_lines"] == {d: 2}


def test_repeat_archive_accepts_identical_result_and_rejects_conflict(tmp_path):
    from nba_market_ledger import results_brief_for
    day = forward.START
    for suffix in ("", " (retry)"):
        folder = tmp_path / f"{day} NBA Analysis{suffix}"
        folder.mkdir()
        path = results_brief_for(folder, day)
        payload = {"_version": "RESULTS_BRIEF_V1", "date": path.stem.split("_")[-1], "games": []}
        path.write_text(json.dumps(payload))
    assert forward._result_games(tmp_path, day) == []
    path.write_text(json.dumps(dict(payload, index_partial=True)))
    with pytest.raises(ValueError, match="conflicting"):
        forward._result_games(tmp_path, day)


def test_standalone_evaluator_imports_the_settler(tmp_path):
    import subprocess
    command = ("import runpy, sys; runpy.run_path(sys.argv[1]); "
               "from nba_reflector.scripts.verify_props_hits import verify_legs")
    subprocess.run([sys.executable, "-I", "-B", "-c", command, str(Path(forward.__file__).resolve())],
                   cwd=tmp_path, check=True)


def test_real_ledger_settler_retries_a_missing_player(tmp_path, monkeypatch):
    import nba_market_ledger as ledger
    day = "2025-02-14"
    monkeypatch.setattr(forward, "START", day)
    analysis = tmp_path / "analysis"
    folder = analysis / f"{day} NBA Analysis"
    folder.mkdir(parents=True)
    observations = rows(day)[:2]
    ledger.append_rows(tmp_path, day, observations + [dict(r, player="Other") for r in observations])
    path = ledger.results_brief_for(folder, day)
    game = {"status": "Final", "sydney_date": day, "away": {"team": "AAA"}, "home": {"team": "BBB"},
            "players": [{"name": "P", "pts": 14, "minutes": "22:00"}]}
    brief = {"_version": "RESULTS_BRIEF_V1", "date": path.stem.split("_")[-1], "games": [game]}
    path.write_text(json.dumps(brief))
    assert ledger.settle(day, path, root=tmp_path)["appended"] == 2
    item = forward.status(tmp_path / "ledger", analysis)[forward.TEST]
    assert item["days"] == 1 and item["unsettled_lines"] == {day: 1}
    game["players"].append({"name": "Other", "pts": 3, "minutes": "18:00"})
    path.write_text(json.dumps(brief))
    assert forward.status(tmp_path / "ledger", analysis)[forward.TEST]["missing"]["date"] == day
    assert ledger.settle(day, path, root=tmp_path)["appended"] == 2
    assert ledger.settle(day, path, root=tmp_path)["appended"] == 0
    item = forward.status(tmp_path / "ledger", analysis)[forward.TEST]
    assert item["days"] == 1 and item["unsettled_lines"] == {}


def test_sixtieth_day_waits_until_minutes_grace_expires(tmp_path, monkeypatch):
    from nba_market_ledger import results_brief_for
    from nba_reflector.scripts import verify_props_hits as verify
    monkeypatch.setattr(forward, '_verified_settlement', lambda _: True)
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    for offset in range(forward.NEED):
        day = (date.fromisoformat(forward.START) + timedelta(days=offset)).isoformat()
        records = rows(day)
        if offset == forward.NEED - 1:
            records += [dict(row, player='Waiting') for row in records[:2]]
        (ledger / f'{day}.jsonl').write_text('\n'.join(map(json.dumps, records)))
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    path = results_brief_for(folder, day)
    game = {'sydney_date': day, 'original_start_time': records[0]['tip_off'], 'status': 'Final',
            'away': {'team': 'AAA'}, 'home': {'team': 'BBB'},
            'players': [{'name': 'Waiting', 'minutes': '0:00', 'pts': 0}]}
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': path.stem.split('_')[-1], 'games': [game]}))
    verify_legs = verify.verify_legs
    deadline = forward._time(game['original_start_time']) + verify.NO_STATS_GRACE
    now = deadline - timedelta(microseconds=1)
    monkeypatch.setattr(verify, 'verify_legs', lambda legs, game: verify_legs(legs, game, now=now))
    def evaluate():
        return forward.evaluate(ledger, tmp_path, tmp_path / 'verdict')[forward.TEST]
    for _ in range(2):
        pending = evaluate()
        assert pending['status'] == 'not_ready' and pending['days'] == 59
        assert not list((tmp_path / 'verdict').glob('*result.json'))
    now = deadline
    result = evaluate()
    assert result['n_legs'] == 60 and evaluate() == result


def test_partial_marker_blocks_forward_result_before_parse(tmp_path):
    from nba_market_ledger import results_brief_for
    from nba_results_brief import partial_index_marker
    day = forward.START
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    path = results_brief_for(folder, day)
    path.write_bytes(b'{')
    partial_index_marker(path).touch()
    assert forward._result_games(tmp_path, day) == []


@pytest.mark.parametrize("name", ["NEW_BASE_60", "ABSENCE_BASE_60"])
def test_first_excluded_pair_skips_only_its_line(monkeypatch, name):
    module = forward if name == forward.TEST else tracker._load(next(t.script for t in tracker.FORWARD_TESTS if t.test == name))
    monkeypatch.setattr(module, "_verified_settlement", lambda _: True)
    day = "2027-01-01"
    scored = _absence_rows(day)
    pair = [{**r, "player": "Bench", "player_id": "2", "official_source": "excluded", "official_reason": "below_15_minutes",
             "absence_status": "excluded", "absence_model_id": None, "p_official": None, "p_official_new_base": None,
             "p_new_base_absence": None} for r in scored[:2]]
    later = [dict(r, player="Bench", player_id="2", snapshot_id="second",
                  snapshot_created_at=r["recorded_at"]) for r in scored[:2]]
    expected = module._day(day, scored)
    assert expected[1] == 1
    assert module._day(day, scored + pair + pair + later) == expected
    for changed in ({"official_reason": "missing_feature"}, {"official_reason": "history_lt5"}, {"p_official": .7},
                    {"official_source": "legacy"}, {"team": "wrong"}, {"price_at_model": None}):
        with pytest.raises(ValueError):
            module._day(day, scored + [pair[0], {**pair[1], **changed}])
