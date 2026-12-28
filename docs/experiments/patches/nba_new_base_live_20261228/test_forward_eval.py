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
    score, count = forward._day(day, [a, b, settled])
    assert count == 1 and score > 0
    assert forward._day(day, rows(day, source="legacy", new=.6)) == (0.0, 1)
    assert forward._day(day, [a, b, settled, a, b]) == (score, count)
    assert forward._day(day, [a, b, settled, {**a, "snapshot_id": "later", "p_official": .9}]) == (score, count)
    for pending in ([a, b, settled, {**a, "p_official": .9}],
                    [a, b, settled, {**settled, "actual": 2, "outcome": "miss", "y": 0}],
                    [a, b, {**settled, "actual": 3}], [a, b, {**settled, "settled_at": a["odds_captured_at"]}],
                    [a, b, {**settled, "results_sha256": "bad"}], [a, b], [a, settled],
                    [a, {**b, "price_at_model": None}, settled], [a, {**b, "recorded_at": b["tip_off"]}, settled]):
        with pytest.raises(ValueError):
            forward._day(day, pending)
    assert forward._day(day, [a, b, {**settled, "outcome": "void"}]) is None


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
    dates, blocked = forward._days(tmp_path)
    assert blocked is None and len(dates) == 60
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
