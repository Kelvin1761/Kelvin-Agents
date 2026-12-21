"""EXP-20261221-07: NBA featured morning supplement tests."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(REPO / "Horse_Racing_Dashboard" / "backend"))

import nba_daily_schedule as schedule  # noqa: E402
import nba_featured_card as fc  # noqa: E402
import nba_featured_morning as fm  # noqa: E402
from services import nba_tracking  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
DAY = "2026-12-22"
PROD_AT = "2026-12-21T10:00:00+00:00"       # 21:00 AEDT
MORNING_AT = datetime(2026, 12, 22, 8, 30, tzinfo=SYDNEY)  # 2026-12-21T21:30:00+00:00
SUP_AT = "2026-12-21T21:30:00+00:00"        # 08:30 AEDT (target-day morning window start)
TIP_LATER = "2026-12-21T23:00:00+00:00"     # 10:00 AEDT (+90m)
TIP_SOON = "2026-12-21T21:50:00+00:00"      # 08:50 AEDT (+20m)
TIP_STARTED = "2026-12-21T21:00:00+00:00"   # 08:00 AEDT (started)


def _ok_firewall(*_args, **_kwargs):
    return True, "ok"


def _pick(
    player: str,
    edge: float = 0.08,
    *,
    price: float = 1.9,
    other_price: float = 1.9,
    p_fair: float = 0.5,
    team: str = "BOS",
    side: str = "under",
    ou_line: float = 24.5,
    market: str = "pts",
    stat: str = "PTS",
    rule: str = "nba-featured-ou-v1",
):
    return {
        "rule": rule,
        "player": player,
        "team": team,
        "market": market,
        "stat": stat,
        "ou_line": ou_line,
        "side": side,
        "price": price,
        "other_price": other_price,
        "p_model": round(p_fair + edge, 4),
        "p_fair": p_fair,
        "edge": round(edge, 4),
        "milestone_line": float(int(ou_line) + 1),
    }


def _leg_row(player: str, *, market: str = "pts", line: float = 25.0, mu: float = 20.0):
    return {
        "player": player,
        "market": market,
        "line": line,
        "probability_model_id": "nba_engine:ms2m3:v1",
        "minutes_ratio_m3": 1.0,
        "explain": {"expect": {"mu": mu}},
    }


def _odds_with_ou(
    tip: str,
    player: str = "P1",
    line: str = "24.5",
    over: str = "1.9",
    under: str = "1.9",
    *,
    captured_at_utc: str | None = None,
    event_id: int = 123456,
    market: str = "points",
):
    return {
        "source": "Sportsbet_Extractor",
        "event_start_time": tip,
        "sportsbet_event_id": event_id,
        "player_props_two_way": {market: {player: {line: {"over": over, "under": under}}}},
        "two_way_capture": {"version": 1, "ou_pairs": 1},
        **({"captured_at_utc": captured_at_utc} if captured_at_utc is not None else {}),
    }


def _odds_empty(
    tip: str,
    *,
    captured_at_utc: str | None = None,
    event_id: int = 123456,
):
    return {
        "source": "Sportsbet_Extractor",
        "event_start_time": tip,
        "sportsbet_event_id": event_id,
        "player_props_two_way": {},
        "two_way_capture": {"version": 1, "ou_pairs": 0},
        **({"captured_at_utc": captured_at_utc} if captured_at_utc is not None else {}),
    }


def _write_snapshot(
    folder: Path,
    name: str,
    role: str,
    created_at: str,
    games: dict[str, dict],
    *,
    completeness: str = "complete",
    blocked_game_tags: list[str] | None = None,
    fill_odds_defaults: bool = True,
) -> Path:
    snap = folder / "_prediction_snapshots" / name
    snap.mkdir(parents=True, exist_ok=True)
    file_entries = []
    for tag, spec in games.items():
        report_text = f"# {name} {tag}\n"
        report_sha = hashlib.sha256(report_text.encode("utf-8")).hexdigest()
        sidecar = {
            "report_sha256": report_sha,
            "combos": [],
            **spec["sidecar"],
        }
        odds = dict(spec["odds"])
        if fill_odds_defaults:
            away, home = tag.split("_", 1)
            odds.setdefault("target_analysis_date", DAY)
            odds.setdefault("away_team", away)
            odds.setdefault("home_team", home)
            odds.setdefault("captured_at_utc", created_at)
        files = {
            f"Game_{tag}_Full_Analysis.md": report_text,
            f"Sportsbet_Odds_{tag}.json": json.dumps(odds),
            f"Game_{tag}_Full_Analysis.md.market_legs.json": json.dumps(sidecar),
            f"nba_game_data_{tag}.json": "{}",
        }
        for fname, content in files.items():
            raw = content.encode("utf-8")
            (snap / fname).write_bytes(raw)
            file_entries.append({
                "name": fname,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
    manifest = {
        "sport": "nba",
        "target_date": DAY,
        "append_only": True,
        "snapshot_role": role,
        "completeness": completeness,
        "blocked_game_tags": sorted(blocked_game_tags or []),
        "created_at": created_at,
        "game_tags": sorted(games),
        "files": file_entries,
    }
    (snap / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return snap


def test_a_game_with_ou_at_production_excluded_by_v2_is_never_supplemented(tmp_path):
    """(a) 21:00 有盤但被 v2 剔走（signed_buffer_below_0.5）嘅場次唔補。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    v1_pick = _pick("P1", edge=0.09)
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "AAA_BBB": {
            "odds": _odds_with_ou(TIP_LATER, "P1"),
            "sidecar": {
                "featured": [],
                "featured_v1_shadow": [v1_pick],
                "featured_v2_exclusions": [{"pick": v1_pick, "reason": "signed_buffer_below_0.5"}],
                "two_way_legs": [{"player": "P1", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("P1", mu=24.2)],
            },
        },
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "AAA_BBB": {
            "odds": _odds_with_ou(TIP_LATER, "P1"),
            "sidecar": {
                "featured": [_pick("P1", edge=0.09, rule="nba-featured-ou-v2")],
                "featured_v1_shadow": [v1_pick],
                "two_way_legs": [{"player": "P1", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("P1", mu=20.0)],
            },
        },
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented_empty" and picks == []
    saved = json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))
    assert saved["picks"] == [] and saved["decision_snapshot"] == "02-sup"


def test_b_game_unopened_at_production_opened_in_morning_is_supplemented_and_frozen(tmp_path):
    """(b) 21:00 冇盤、朝早有盤嘅場次補，並凍結首次見到嗰個價錢。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    p_fair = round((1 / 1.95) / (1 / 1.85 + 1 / 1.95), 4)
    v1_pick = _pick("P2", edge=0.10, price=1.95, other_price=1.85, p_fair=p_fair, team="CCC")
    v2_pick = _pick("P2", edge=0.10, price=1.95, other_price=1.85, p_fair=p_fair, team="CCC", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {
            "odds": _odds_empty(TIP_LATER),
            "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": [], "legs": [_leg_row("P2", mu=20.0)]},
        },
    })
    sup1 = _write_snapshot(folder, "02-sup-0830", "final_refresh", SUP_AT, {
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "P2", over="1.85", under="1.95"),
            "sidecar": {
                "featured": [v2_pick],
                "featured_v1_shadow": [v1_pick],
                "two_way_legs": [{"player": "P2", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("P2", mu=20.0)],
            },
        },
    })
    sup2 = _write_snapshot(folder, "03-sup-1000", "final_refresh", "2026-12-21T22:55:00+00:00", {
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "P2", over="1.75", under="2.10"),
            "sidecar": {
                "featured": [_pick("P2", edge=0.12, price=2.10, other_price=1.75, team="CCC", rule="nba-featured-ou-v2")],
                "featured_v1_shadow": [_pick("P2", edge=0.12, price=2.10, other_price=1.75, team="CCC")],
                "two_way_legs": [{"player": "P2", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("P2", mu=20.0)],
            },
        },
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup1, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented" and len(picks) == 1
    assert picks[0]["rule"] == "nba-featured-ou-v2-morning"
    assert picks[0]["slot"] == "morning_supplement"
    assert picks[0]["price"] == 1.95 and picks[0]["game_tag"] == "CCC_DDD"

    # Second run at 10:00 must NOT re-pick or overwrite price.
    status2, picks2 = fm.run_supplement(
        DAY, folder, prod, sup2, _ok_firewall, now=MORNING_AT + timedelta(hours=1, minutes=30)
    )
    assert status2 == "already_supplemented" and picks2 == []
    saved = json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))
    assert saved["picks"][0]["price"] == 1.95
    assert saved["supplement_snapshot"] == "02-sup-0830"


def test_c_tracking_preserves_2100_picks_and_adds_morning_supplement(tmp_path, monkeypatch):
    """(c) 21:00 已出注唔變；補揀注一併寫入 featured_records（標 slot）並可結算。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    p_ev_v1 = _pick("EvPlayer", edge=0.09, price=1.9, team="AAA")
    p_ev_v2 = _pick("EvPlayer", edge=0.09, price=1.9, team="AAA", rule="nba-featured-ou-v2")
    am_fair = round((1 / 2.0) / (1 / 1.9 + 1 / 2.0), 4)
    p_am_v1 = _pick("AmPlayer", edge=0.08, price=2.0, other_price=1.9, p_fair=am_fair, team="CCC")
    p_am_v2 = _pick("AmPlayer", edge=0.08, price=2.0, other_price=1.9, p_fair=am_fair, team="CCC", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "AAA_BBB": {
            "odds": _odds_with_ou(TIP_LATER, "EvPlayer"),
            "sidecar": {
                "featured": [p_ev_v2],
                "featured_v1_shadow": [p_ev_v1],
                "two_way_legs": [{"player": "EvPlayer", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("EvPlayer", mu=20.0)],
            },
        },
        "CCC_DDD": {
            "odds": _odds_empty(TIP_LATER),
            "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": [], "legs": [_leg_row("AmPlayer", mu=20.0)]},
        },
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "AAA_BBB": {
            "odds": _odds_with_ou(TIP_LATER, "EvPlayer", under="2.30"),
            "sidecar": {
                "featured": [_pick("EvPlayer", edge=0.15, price=2.30, team="AAA", rule="nba-featured-ou-v2")],
                "featured_v1_shadow": [_pick("EvPlayer", edge=0.15, price=2.30, team="AAA")],
                "two_way_legs": [{"player": "EvPlayer", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("EvPlayer", mu=20.0)],
            },
        },
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "AmPlayer", over="1.9", under="2.0"),
            "sidecar": {
                "featured": [p_am_v2],
                "featured_v1_shadow": [p_am_v1],
                "two_way_legs": [{"player": "AmPlayer", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("AmPlayer", mu=20.0)],
            },
        },
    })
    status, _ = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented"

    # Pretend wall clock is after settlement so future-dated 2026-12-22 test timestamps verify cleanly.
    fake_now = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)
    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now if tz is not None else fake_now.replace(tzinfo=None)

    from services import nba_published_analysis
    monkeypatch.setattr(fm, "datetime", FakeDT)
    monkeypatch.setattr(nba_published_analysis, "datetime", FakeDT)
    monkeypatch.setattr(nba_tracking, "datetime", FakeDT)

    ledger = tmp_path / "ledger"
    ledger.mkdir()
    settlements = [
        {"row_type": "settlement", "target_date": DAY, "game_tag": "AAA_BBB", "player": "EvPlayer",
         "market": "pts", "line": 25, "outcome": "hit", "actual": 20, "results_sha256": "a" * 64,
         "settled_at": "2026-12-22T05:00:00+00:00"},
        {"row_type": "settlement", "target_date": DAY, "game_tag": "CCC_DDD", "player": "AmPlayer",
         "market": "pts", "line": 25, "outcome": "miss", "actual": 28, "results_sha256": "b" * 64,
         "settled_at": "2026-12-22T05:00:00+00:00"},
    ]
    (ledger / f"{DAY}.jsonl").write_text("\n".join(json.dumps(r) for r in settlements) + "\n", encoding="utf-8")

    out = nba_tracking.build_tracking([tmp_path], tmp_path, _ok_firewall, target_date=DAY, cards_only=True)
    by_tag = {r["game_tag"]: r for r in out["featured_records"]}
    assert set(by_tag) == {"AAA_BBB", "CCC_DDD"}
    assert by_tag["AAA_BBB"]["rule"] == "nba-featured-ou-v2"
    assert by_tag["AAA_BBB"]["odds"] == 1.9 and by_tag["AAA_BBB"]["state"] == "won"
    assert "slot" not in by_tag["AAA_BBB"]
    assert by_tag["CCC_DDD"]["rule"] == "nba-featured-ou-v2-morning"
    assert by_tag["CCC_DDD"]["slot"] == "morning_supplement"
    assert by_tag["CCC_DDD"]["odds"] == 2.0 and by_tag["CCC_DDD"]["state"] == "lost"

    post = fc.postgame_lines(DAY, out["featured_records"])
    assert "朝早補揀" in post and "AmPlayer - Points｜Under 24.5 @2" in post


def test_d_telegram_skips_zero_picks_and_dedupes_via_notify_once(tmp_path):
    """(d) 0 注唔發 Telegram；有注發 content card 並經 notify_once 防重發。"""
    class _Log:
        def __init__(self):
            self.steps = []
        def step(self, name, status, **kw):
            self.steps.append((name, status, kw))

    snap = tmp_path / "02-sup"
    snap.mkdir()
    log = _Log()
    with mock.patch.object(schedule, "notify_once", return_value={"status": "sent"}) as notify:
        schedule._send_featured_morning_card(DAY, snap, [], log)
        assert notify.call_count == 0
        picks = [{**_pick("P2", edge=0.08, rule="nba-featured-ou-v2-morning"), "game_tag": "CCC_DDD"}]
        schedule._send_featured_morning_card(DAY, snap, picks, log)
        assert notify.call_count == 1
        assert notify.call_args.kwargs == {"audience": "content"}
        assert notify.call_args.args[0] == f"featured-morning-card:{DAY}:02-sup"
        assert "⭐ 大細盤精選・朝早補揀" in notify.call_args.args[1]


def test_e_started_or_under_30min_games_are_skipped(tmp_path):
    """(e) 已開波或距離開波 <30 分鐘唔補。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    p1 = _pick("P1", edge=0.08)
    p2 = _pick("P2", edge=0.08)
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "AAA_BBB": {"odds": _odds_empty(TIP_STARTED), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
        "CCC_DDD": {"odds": _odds_empty(TIP_SOON), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "AAA_BBB": {"odds": _odds_with_ou(TIP_STARTED, "P1"), "sidecar": {"featured": [p1], "featured_v1_shadow": [p1], "legs": [_leg_row("P1")]}},
        "CCC_DDD": {"odds": _odds_with_ou(TIP_SOON, "P2"), "sidecar": {"featured": [p2], "featured_v1_shadow": [p2], "legs": [_leg_row("P2")]}},
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented_empty" and picks == []
    saved = json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))
    assert saved["picks"] == [] and saved["decision_snapshot"] == "02-sup"


def test_f_daily_limit_counts_2100_emitted_picks(tmp_path):
    """(f) DAILY_LIMIT 計埋 21:00 已出注數。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    prod_games = {}
    sup_games = {}
    # 9 games already emitted at 21:00 → remaining budget = 1
    for i in range(9):
        tag = f"G{i:02d}_H"
        away = f"G{i:02d}"
        p = _pick(f"Ev{i}", edge=0.06 + i * 0.001, team=away, rule="nba-featured-ou-v2")
        prod_games[tag] = {
            "odds": _odds_with_ou(TIP_LATER, f"Ev{i}"),
            "sidecar": {
                "featured": [p],
                "featured_v1_shadow": [_pick(f"Ev{i}", edge=0.06 + i * 0.001, team=away)],
                "two_way_legs": [{"player": f"Ev{i}", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row(f"Ev{i}")],
            },
        }
        sup_games[tag] = prod_games[tag]
    # 3 newly opened games in the morning; only highest edge (edge 0.12) fits in remaining=1
    for tag, player, edge in [("N01_H", "Low", 0.07), ("N02_H", "Mid", 0.09), ("N03_H", "Top", 0.12)]:
        away = tag.split("_", 1)[0]
        prod_games[tag] = {"odds": _odds_empty(TIP_LATER), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}}
        v1 = _pick(player, edge=edge, team=away)
        v2 = _pick(player, edge=edge, team=away, rule="nba-featured-ou-v2")
        sup_games[tag] = {
            "odds": _odds_with_ou(TIP_LATER, player),
            "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row(player)]},
        }
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, prod_games)
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, sup_games)
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented" and len(picks) == 1
    assert picks[0]["game_tag"] == "N03_H" and picks[0]["player"] == "Top"


def test_waits_for_0830_sydney_and_locks_on_empty_v2_result(tmp_path):
    folder = tmp_path / f"{DAY} NBA Analysis"
    v1 = _pick("P1", edge=0.09, team="CCC")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": _odds_empty(TIP_LATER), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "P1"),
            "sidecar": {"featured": [], "featured_v1_shadow": [v1], "legs": [_leg_row("P1", mu=24.2)]},
        },
    })
    early_status, early_picks = fm.run_supplement(
        DAY, folder, prod, sup, _ok_firewall, now=datetime(2026, 12, 22, 6, 30, tzinfo=SYDNEY)
    )
    assert early_status == "before_morning_slot" and early_picks == []
    assert not (folder / fm.MORNING_FILE).exists()

    # At 08:30 the game opened, v2 filtered it out → lock the day with 0 picks.
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented_empty" and picks == []
    assert (folder / fm.MORNING_FILE).exists()


def test_forward_eval_rollback_verdict_and_freeze(tmp_path):
    script = REPO / "docs/experiments/patches/nba_featured_morning/forward_eval.py"
    spec = importlib.util.spec_from_file_location("featured_morning_eval", script)
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)

    records = []
    for i in range(100):
        day = f"2026-12-{22 + (i // 10):02d}"
        records.append({
            "day": day, "tracking_kind": "featured", "slot": "morning_supplement",
            "rule": "nba-featured-ou-v2-morning", "state": "lost", "profit": -1.0,
        })
        records.append({
            "day": day, "tracking_kind": "featured",
            "rule": "nba-featured-ou-v2", "state": "won", "profit": 0.9,
        })

    state = ev.status(records=records)[ev.TEST]
    assert state["ready"] is True and state["bets"] == 100
    res = ev.evaluate(out_dir=tmp_path, only=ev.TEST, records=records)[ev.TEST]
    assert res["verdict"] == "recommend_rollback" and res["ci95"][0] < 0 and res["roi"] < res["baseline_roi"]
    assert ev.evaluate(out_dir=tmp_path, only=ev.TEST, records=[])[ev.TEST] == res


def _fake_clock(monkeypatch, fake_now: datetime):
    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now if tz is not None else fake_now.replace(tzinfo=None)

    from services import nba_published_analysis
    monkeypatch.setattr(fm, "datetime", FakeDT)
    monkeypatch.setattr(nba_published_analysis, "datetime", FakeDT)
    monkeypatch.setattr(nba_tracking, "datetime", FakeDT)


def test_partial_production_with_ou_excluded_by_v2_blocks_supplement_even_if_later_prod_empty(tmp_path):
    """FIX 1a: 首次 partial production 有盤（被 v2 剔走），就算後來完整 production 冇盤都唔准補揀。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    v1_pick = _pick("P1", edge=0.09, team="AAA")
    _write_snapshot(
        folder, "01-prod-partial", "production", PROD_AT,
        {
            "AAA_BBB": {
                "odds": _odds_with_ou(TIP_LATER, "P1"),
                "sidecar": {
                    "featured": [],
                    "featured_v1_shadow": [v1_pick],
                    "featured_v2_exclusions": [{"pick": v1_pick, "reason": "signed_buffer_below_0.5"}],
                    "two_way_legs": [{"player": "P1", "market": "pts", "line": 24.5, "side": "under"}],
                    "legs": [_leg_row("P1", mu=24.2)],
                },
            },
        },
        completeness="partial",
        blocked_game_tags=["CCC_DDD"],
    )
    prod_full = _write_snapshot(
        folder, "02-prod-full", "production", "2026-12-21T10:10:00+00:00",
        {
            "AAA_BBB": {
                "odds": _odds_empty(TIP_LATER),
                "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": [], "legs": [_leg_row("P1", mu=20.0)]},
            },
        },
    )
    sup = _write_snapshot(
        folder, "03-sup", "final_refresh", SUP_AT,
        {
            "AAA_BBB": {
                "odds": _odds_with_ou(TIP_LATER, "P1"),
                "sidecar": {
                    "featured": [_pick("P1", edge=0.09, team="AAA", rule="nba-featured-ou-v2")],
                    "featured_v1_shadow": [v1_pick],
                    "two_way_legs": [{"player": "P1", "market": "pts", "line": 24.5, "side": "under"}],
                    "legs": [_leg_row("P1", mu=20.0)],
                },
            },
        },
    )
    status, picks = fm.run_supplement(DAY, folder, prod_full, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented_empty" and picks == []
    saved = json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))
    assert saved["picks"] == [] and saved["decision_snapshot"] == "03-sup"


def test_partial_production_emitted_pick_stays_frozen_across_card_supplement_and_tracking(tmp_path, monkeypatch):
    """FIX 1b: 首次 partial production 已出注 → Telegram 卡、補揀、dashboard 全部凍結喺 partial。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    p_ev_v1 = _pick("EvPlayer", edge=0.09, price=1.9, team="AAA")
    p_ev_v2 = _pick("EvPlayer", edge=0.09, price=1.9, team="AAA", rule="nba-featured-ou-v2")
    p_am_v1 = _pick("AmPlayer", edge=0.08, price=1.9, team="CCC")
    p_am_v2 = _pick("AmPlayer", edge=0.08, price=1.9, team="CCC", rule="nba-featured-ou-v2")
    _write_snapshot(
        folder, "01-prod-partial", "production", PROD_AT,
        {
            "AAA_BBB": {
                "odds": _odds_with_ou(TIP_LATER, "EvPlayer"),
                "sidecar": {
                    "featured": [p_ev_v2],
                    "featured_v1_shadow": [p_ev_v1],
                    "two_way_legs": [{"player": "EvPlayer", "market": "pts", "line": 24.5, "side": "under"}],
                    "legs": [_leg_row("EvPlayer", mu=20.0)],
                },
            },
        },
        completeness="partial",
        blocked_game_tags=["CCC_DDD"],
    )
    prod_full = _write_snapshot(
        folder, "02-prod-full", "production", "2026-12-21T10:10:00+00:00",
        {
            "AAA_BBB": {
                "odds": _odds_with_ou(TIP_LATER, "EvPlayer", under="2.30"),
                "sidecar": {
                    "featured": [_pick("EvPlayer", edge=0.15, price=2.30, team="AAA", rule="nba-featured-ou-v2")],
                    "featured_v1_shadow": [_pick("EvPlayer", edge=0.15, price=2.30, team="AAA")],
                    "two_way_legs": [{"player": "EvPlayer", "market": "pts", "line": 24.5, "side": "under"}],
                    "legs": [_leg_row("EvPlayer", mu=20.0)],
                },
            },
            "CCC_DDD": {
                "odds": _odds_empty(TIP_LATER),
                "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": [], "legs": [_leg_row("AmPlayer", mu=20.0)]},
            },
        },
    )
    sup = _write_snapshot(
        folder, "03-sup", "final_refresh", SUP_AT,
        {
            "AAA_BBB": {
                "odds": _odds_with_ou(TIP_LATER, "EvPlayer", under="2.30"),
                "sidecar": {
                    "featured": [_pick("EvPlayer", edge=0.15, price=2.30, team="AAA", rule="nba-featured-ou-v2")],
                    "featured_v1_shadow": [_pick("EvPlayer", edge=0.15, price=2.30, team="AAA")],
                    "two_way_legs": [{"player": "EvPlayer", "market": "pts", "line": 24.5, "side": "under"}],
                    "legs": [_leg_row("EvPlayer", mu=20.0)],
                },
            },
            "CCC_DDD": {
                "odds": _odds_with_ou(TIP_LATER, "AmPlayer", over="1.9", under="1.9"),
                "sidecar": {
                    "featured": [p_am_v2],
                    "featured_v1_shadow": [p_am_v1],
                    "two_way_legs": [{"player": "AmPlayer", "market": "pts", "line": 24.5, "side": "under"}],
                    "legs": [_leg_row("AmPlayer", mu=20.0)],
                },
            },
        },
    )
    card_picks = fc.snapshot_picks(prod_full, firewall=_ok_firewall)
    assert len(card_picks) == 1 and card_picks[0]["game_tag"] == "AAA_BBB" and card_picks[0]["price"] == 1.9

    status, picks = fm.run_supplement(DAY, folder, prod_full, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented" and [p["game_tag"] for p in picks] == ["CCC_DDD"]

    _fake_clock(monkeypatch, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc))
    out = nba_tracking.build_tracking([tmp_path], tmp_path, _ok_firewall, target_date=DAY, cards_only=True)
    by_tag = {r["game_tag"]: r for r in out["featured_records"]}
    assert by_tag["AAA_BBB"]["odds"] == 1.9 and by_tag["AAA_BBB"]["snapshot_id"] == "01-prod-partial"
    assert by_tag["CCC_DDD"]["slot"] == "morning_supplement"


@pytest.mark.parametrize("bad_odds,bad_sidecar", [
    ({"event_start_time": TIP_LATER, "sportsbet_event_id": 123456, "player_props_two_way": {}}, {"two_way_legs": []}),
    ({"event_start_time": TIP_LATER, "sportsbet_event_id": 123456, "two_way_capture": {"ou_pairs": 0}}, {"two_way_legs": []}),
    ({"event_start_time": TIP_LATER, "sportsbet_event_id": 123456, "player_props_two_way": {}, "two_way_capture": {"ou_pairs": 0}}, {}),
])
def test_missing_zero_ou_evidence_fails_closed(tmp_path, bad_odds, bad_sidecar):
    """FIX 1c: 缺零盤證據（ou_pairs / player_props_two_way / two_way_legs）一律拒絕補揀。"""
    assert fm.had_no_ou_at_production(bad_odds, bad_sidecar) is False
    folder = tmp_path / f"{DAY} NBA Analysis"
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": bad_odds, "sidecar": {"featured": [], "featured_v1_shadow": [], **bad_sidecar}},
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "P2"),
            "sidecar": {
                "featured": [_pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")],
                "featured_v1_shadow": [_pick("P2", edge=0.09, team="CCC")],
                "legs": [_leg_row("P2", mu=20.0)],
            },
        },
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented_empty" and picks == []
    assert json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))["picks"] == []


def test_actual_decision_time_under_30min_rejected_and_tampered_load_rejected(tmp_path, monkeypatch):
    """FIX 2a: 08:30 開始、08:32 凍結、09:00 開波（剩 28 分鐘）必須拒絕。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    tip_0900 = "2026-12-21T22:00:00+00:00"   # 09:00 AEDT
    sup_0831 = "2026-12-21T21:31:00+00:00"   # 08:31 AEDT
    now_0832 = datetime(2026, 12, 22, 8, 32, tzinfo=SYDNEY)
    v1 = _pick("P2", edge=0.09, team="CCC")
    v2 = _pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": _odds_empty(tip_0900), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", sup_0831, {
        "CCC_DDD": {
            "odds": _odds_with_ou(tip_0900, "P2"),
            "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row("P2", mu=20.0)]},
        },
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=now_0832)
    assert status == "supplemented_empty" and picks == []
    assert json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))["picks"] == []

    # Even if a forged file claimed created_at=08:30 (< sup 08:31), load_verified_supplement rejects it.
    _fake_clock(monkeypatch, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc))
    prod_sha = hashlib.sha256((prod / "manifest.json").read_bytes()).hexdigest()
    sup_sha = hashlib.sha256((sup / "manifest.json").read_bytes()).hexdigest()
    forged = {
        "schema_version": fm.SCHEMA_VERSION,
        "rule": fm.MORNING_RULE,
        "slot": fm.MORNING_SLOT,
        "target_date": DAY,
        "created_at": MORNING_AT.isoformat(),
        "production_snapshot": prod.name,
        "production_manifest_sha256": prod_sha,
        "production_sources": {"CCC_DDD": {"snapshot": prod.name, "manifest_sha256": prod_sha, "created_at": PROD_AT}},
        "supplement_snapshot": sup.name,
        "supplement_manifest_sha256": sup_sha,
        "supplement_sources": {"CCC_DDD": {"snapshot": sup.name, "manifest_sha256": sup_sha, "created_at": sup_0831}},
        "picks": [{**v2, "game_tag": "CCC_DDD", "rule": fm.MORNING_RULE, "slot": fm.MORNING_SLOT}],
    }
    (folder / fm.MORNING_FILE).write_text(json.dumps(forged), encoding="utf-8")
    assert fm.load_verified_supplement(folder, DAY, _ok_firewall) == []


def test_sportsbet_raw_price_mismatch_rejected_on_select_and_load(tmp_path, monkeypatch):
    """FIX 2b: Sportsbet 原始 1.75、sidecar 1.95 → 選注同讀回都要拒絕。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    v1 = _pick("P2", edge=0.09, price=1.95, team="CCC")
    v2 = _pick("P2", edge=0.09, price=1.95, team="CCC", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": _odds_empty(TIP_LATER), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "P2", over="1.9", under="1.75"),
            "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row("P2", mu=20.0)]},
        },
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented_empty" and picks == []
    assert json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))["picks"] == []

    _fake_clock(monkeypatch, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc))
    prod_sha = hashlib.sha256((prod / "manifest.json").read_bytes()).hexdigest()
    sup_sha = hashlib.sha256((sup / "manifest.json").read_bytes()).hexdigest()
    forged = {
        "schema_version": fm.SCHEMA_VERSION,
        "rule": fm.MORNING_RULE,
        "slot": fm.MORNING_SLOT,
        "target_date": DAY,
        "created_at": MORNING_AT.isoformat(),
        "production_snapshot": prod.name,
        "production_manifest_sha256": prod_sha,
        "production_sources": {"CCC_DDD": {"snapshot": prod.name, "manifest_sha256": prod_sha, "created_at": PROD_AT}},
        "supplement_snapshot": sup.name,
        "supplement_manifest_sha256": sup_sha,
        "supplement_sources": {"CCC_DDD": {"snapshot": sup.name, "manifest_sha256": sup_sha, "created_at": SUP_AT}},
        "picks": [{**v2, "game_tag": "CCC_DDD", "rule": fm.MORNING_RULE, "slot": fm.MORNING_SLOT}],
    }
    (folder / fm.MORNING_FILE).write_text(json.dumps(forged), encoding="utf-8")
    assert fm.load_verified_supplement(folder, DAY, _ok_firewall) == []


def test_time_inversion_missing_captured_at_and_event_id_mismatch_rejected(tmp_path):
    """FIX 2c: 缺 captured_at_utc、時間倒序、或 sportsbet_event_id 唔一致一律拒絕。"""
    v1 = _pick("P2", edge=0.09, team="CCC")
    v2 = _pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")
    cases = [
        ("missing_cap", _odds_empty(TIP_LATER, captured_at_utc=PROD_AT), _odds_with_ou(TIP_LATER, "P2"), False),
        ("inverted_cap", _odds_empty(TIP_LATER, captured_at_utc=PROD_AT), _odds_with_ou(TIP_LATER, "P2", captured_at_utc="2026-12-21T21:29:00+00:00"), True),
        ("event_id_diff", _odds_empty(TIP_LATER, event_id=111, captured_at_utc=PROD_AT), _odds_with_ou(TIP_LATER, "P2", event_id=222, captured_at_utc=SUP_AT), True),
    ]
    for label, p_odds, s_odds, fill_defaults in cases:
        folder = tmp_path / label / f"{DAY} NBA Analysis"
        p_odds_full = {"target_analysis_date": DAY, "away_team": "CCC", "home_team": "DDD", **p_odds}
        s_odds_full = {"target_analysis_date": DAY, "away_team": "CCC", "home_team": "DDD", **s_odds}
        prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
            "CCC_DDD": {"odds": p_odds_full, "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
        }, fill_odds_defaults=fill_defaults)
        sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
            "CCC_DDD": {"odds": s_odds_full, "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row("P2", mu=20.0)]}},
        }, fill_odds_defaults=fill_defaults)
        status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
        assert (status, picks) == ("supplemented_empty", []), label
        assert json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))["picks"] == []


def test_partial_final_refresh_first_eligible_quote_preserved_across_retry(tmp_path, monkeypatch):
    """FIX 2d: partial final_refresh 重試唔可以換走首次合資格報價。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    p_fair_195 = round((1 / 1.95) / (1 / 1.85 + 1 / 1.95), 4)
    p_fair_210 = round((1 / 2.10) / (1 / 1.75 + 1 / 2.10), 4)
    v1_195 = _pick("P2", edge=0.09, price=1.95, other_price=1.85, p_fair=p_fair_195, team="CCC")
    v2_195 = _pick("P2", edge=0.09, price=1.95, other_price=1.85, p_fair=p_fair_195, team="CCC", rule="nba-featured-ou-v2")
    v1_210 = _pick("P2", edge=0.12, price=2.10, other_price=1.75, p_fair=p_fair_210, team="CCC")
    v2_210 = _pick("P2", edge=0.12, price=2.10, other_price=1.75, p_fair=p_fair_210, team="CCC", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": _odds_empty(TIP_LATER), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    _write_snapshot(
        folder, "02-sup-0831-partial", "final_refresh", "2026-12-21T21:31:00+00:00",
        {
            "CCC_DDD": {
                "odds": _odds_with_ou(TIP_LATER, "P2", over="1.85", under="1.95"),
                "sidecar": {"featured": [v2_195], "featured_v1_shadow": [v1_195], "legs": [_leg_row("P2", mu=20.0)]},
            },
        },
        completeness="partial",
        blocked_game_tags=["ZZZ_YYY"],
    )
    sup_retry = _write_snapshot(
        folder, "03-sup-0840", "final_refresh", "2026-12-21T21:40:00+00:00",
        {
            "CCC_DDD": {
                "odds": _odds_with_ou(TIP_LATER, "P2", over="1.75", under="2.10"),
                "sidecar": {"featured": [v2_210], "featured_v1_shadow": [v1_210], "legs": [_leg_row("P2", mu=20.0)]},
            },
        },
    )
    status, picks = fm.run_supplement(
        DAY, folder, prod, sup_retry, _ok_firewall, now=datetime(2026, 12, 22, 8, 41, tzinfo=SYDNEY),
    )
    assert status == "supplemented" and len(picks) == 1
    assert picks[0]["price"] == 1.95 and picks[0]["supplement_snapshot"] == "02-sup-0831-partial"

    # Forged file trying to switch to the later 2.10 retry must be rejected on readback.
    _fake_clock(monkeypatch, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc))
    prod_sha = hashlib.sha256((prod / "manifest.json").read_bytes()).hexdigest()
    retry_sha = hashlib.sha256((sup_retry / "manifest.json").read_bytes()).hexdigest()
    forged = {
        "schema_version": fm.SCHEMA_VERSION,
        "rule": fm.MORNING_RULE,
        "slot": fm.MORNING_SLOT,
        "target_date": DAY,
        "created_at": datetime(2026, 12, 22, 8, 41, tzinfo=SYDNEY).isoformat(),
        "production_snapshot": prod.name,
        "production_manifest_sha256": prod_sha,
        "production_sources": {"CCC_DDD": {"snapshot": prod.name, "manifest_sha256": prod_sha, "created_at": PROD_AT}},
        "supplement_snapshot": sup_retry.name,
        "supplement_manifest_sha256": retry_sha,
        "supplement_sources": {"CCC_DDD": {"snapshot": sup_retry.name, "manifest_sha256": retry_sha, "created_at": "2026-12-21T21:40:00+00:00"}},
        "picks": [{**v2_210, "game_tag": "CCC_DDD", "rule": fm.MORNING_RULE, "slot": fm.MORNING_SLOT}],
    }
    (folder / fm.MORNING_FILE).write_text(json.dumps(forged), encoding="utf-8")
    assert fm.load_verified_supplement(folder, DAY, _ok_firewall) == []


def test_final_refresh_without_production_blocked_in_published_analysis_and_tracking(tmp_path, monkeypatch):
    """FIX 4: 冇 production 嘅場次唔准由 final_refresh 直接入 verified_published_reports 或普通精選。"""
    from services import nba_published_analysis
    folder = tmp_path / f"{DAY} NBA Analysis"
    v2 = _pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")
    _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "P2"),
            "sidecar": {"featured": [v2], "featured_v1_shadow": [v2], "legs": [_leg_row("P2", mu=20.0)]},
        },
    })
    _fake_clock(monkeypatch, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc))
    assert nba_published_analysis.verified_published_reports(folder, DAY, _ok_firewall) == []
    assert nba_published_analysis.verified_published_reports(folder, DAY, _ok_firewall, all_publications=True) == []
    out = nba_tracking.build_tracking([tmp_path], tmp_path, _ok_firewall, target_date=DAY, cards_only=True)
    assert out["featured_records"] == []


def test_supplement_deploy_failure_isolated_and_retry_uses_frozen_picks(tmp_path, monkeypatch):
    """FIX 3 & 5: 補揀專屬 deploy 失敗唔影響主流程／Telegram；重試只讀原凍結注單補 deploy；SGM update 照拋。"""
    class _Log:
        def __init__(self):
            self.steps = []
        def step(self, name, status, **kw):
            self.steps.append((name, status, kw))

    folder = tmp_path / f"{DAY} NBA Analysis"
    v1 = _pick("P2", edge=0.09, team="CCC")
    v2 = _pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": _odds_empty(TIP_LATER), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", MORNING_AT.astimezone(timezone.utc).isoformat(), {
        "CCC_DDD": {
            "odds": _odds_with_ou(TIP_LATER, "P2"),
            "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row("P2", mu=20.0)]},
        },
    })
    # Pretend clock is slightly after MORNING_AT so load_verified_supplement passes.
    monkeypatch.setattr(schedule, "now_sydney", lambda: MORNING_AT + timedelta(seconds=1))
    monkeypatch.setattr(fm, "datetime", type("DT", (datetime,), {
        "now": classmethod(lambda cls, tz=None: (MORNING_AT + timedelta(seconds=2)) if tz else (MORNING_AT + timedelta(seconds=2)).replace(tzinfo=None))
    }))

    def _latest(_f, *, role=None, include_partial=None):
        return prod if role is schedule.FreshnessRole.PRODUCTION else sup

    log = _Log()
    with mock.patch.object(schedule, "live_dir", return_value=folder), \
            mock.patch.object(schedule, "latest_snapshot", side_effect=_latest), \
            mock.patch.object(schedule, "nba_publication_firewall", _ok_firewall), \
            mock.patch.object(schedule, "sportsbet_tags", return_value=["CCC_DDD"]), \
            mock.patch.object(schedule, "schedule_coverage_problems", return_value=[]), \
            mock.patch.object(schedule, "record_prediction_decision_if_configured", return_value={"status": "skipped"}), \
            mock.patch.object(schedule, "published_leg_availability_alert", return_value=None), \
            mock.patch.object(schedule, "_market_ledger"), \
            mock.patch.object(schedule, "_morning_update_text", return_value=None), \
            mock.patch.object(schedule, "_deploy", side_effect=schedule.TemporaryFailure("deploy boom")), \
            mock.patch.object(schedule, "notify_once", return_value={"ok": True, "status": "sent"}) as notify, \
            mock.patch.object(schedule, "_sgm_value_step") as sgm_value:
        status = schedule.run_pregame(
            DAY, log, freshness_role=schedule.FreshnessRole.FINAL_REFRESH,
            at=MORNING_AT, schedule_events=({"CCC_DDD": datetime.fromisoformat(TIP_LATER)}, True),
        )
    assert status == "complete"
    assert notify.call_count == 1
    assert sgm_value.call_count == 1
    state = fm.read_notify_state(folder)
    assert state["deploy_status"] == "failed" and state["notify_status"] == "sent"

    # Retry sees ONLY deploy pending (no re-pick, no duplicate Telegram).
    snap_name, pending, need_deploy, need_notify = fm.pending_delivery(folder, DAY, _ok_firewall)
    assert snap_name == "02-sup" and len(pending) == 1 and need_deploy is True and need_notify is False

    # Existing SGM morning update deploy failure MUST still propagate.
    with mock.patch.object(schedule, "live_dir", return_value=folder), \
            mock.patch.object(schedule, "latest_snapshot", side_effect=_latest), \
            mock.patch.object(schedule, "nba_publication_firewall", _ok_firewall), \
            mock.patch.object(schedule, "sportsbet_tags", return_value=["CCC_DDD"]), \
            mock.patch.object(schedule, "schedule_coverage_problems", return_value=[]), \
            mock.patch.object(schedule, "record_prediction_decision_if_configured", return_value={"status": "skipped"}), \
            mock.patch.object(schedule, "published_leg_availability_alert", return_value=None), \
            mock.patch.object(schedule, "_market_ledger"), \
            mock.patch.object(schedule, "_morning_update_text", return_value="🔄 SGM update"), \
            mock.patch.object(schedule, "_deploy", side_effect=RuntimeError("auth failed")):
        with pytest.raises(RuntimeError, match="auth failed"):
            schedule.run_pregame(
                DAY, _Log(), freshness_role=schedule.FreshnessRole.FINAL_REFRESH,
                at=MORNING_AT, schedule_events=({"CCC_DDD": datetime.fromisoformat(TIP_LATER)}, True),
            )


def test_r2_1_decision_clock_read_inside_lock_after_verify(tmp_path, monkeypatch):
    """Astra R2 #1 / Rule D: 正式路徑唔傳 now；10:00 開波、鎖內驗證後 09:30:01 必拒。"""
    import ast
    source = (HERE.parent / "nba_daily_schedule.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    plan_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_featured_morning_plan"
    ]
    assert len(plan_calls) >= 2
    for call in plan_calls:
        for kw in call.keywords:
            if kw.arg == "now":
                assert isinstance(kw.value, ast.Name) and kw.value.id == "now"

    folder = tmp_path / f"{DAY} NBA Analysis"
    tip_1000 = "2026-12-21T23:00:00+00:00"     # 10:00 AEDT
    sup_0831 = "2026-12-21T21:31:00+00:00"     # 08:31 AEDT
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": _odds_empty(tip_1000), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    v1 = _pick("P2", edge=0.09, team="CCC")
    v2 = _pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")
    sup = _write_snapshot(folder, "02-sup", "final_refresh", sup_0831, {
        "CCC_DDD": {"odds": _odds_with_ou(tip_1000, "P2"), "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row("P2")]}},
    })
    # Clock returns 09:30:01 AEDT (29m59s before 10:00 tip) when read inside the lock.
    _fake_clock(monkeypatch, datetime(2026, 12, 22, 9, 30, 1, tzinfo=SYDNEY))
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall)
    assert status == "supplemented_empty" and picks == []
    saved = json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))
    assert saved["created_at"] == datetime(2026, 12, 22, 9, 30, 1, tzinfo=SYDNEY).isoformat()
    assert saved["skipped_started_games"] == ["CCC_DDD"]


def test_r2_2_pre_0830_and_prior_day_snapshots_rejected_no_exemption(tmp_path):
    """Astra R2 #2 / Rule C: 06:30 / 08:25 / 前一日 09:00 快照冇豁免，一律拒絕。"""
    assert fm._is_in_morning_slot(datetime(2026, 12, 21, 9, 0, tzinfo=SYDNEY), target_date=DAY) is False
    assert fm._is_in_morning_slot(datetime(2026, 12, 22, 8, 25, tzinfo=SYDNEY), target_date=DAY) is False
    assert fm._is_in_morning_slot(datetime(2026, 12, 22, 8, 30, tzinfo=SYDNEY), target_date=DAY) is True

    for label, sup_at in [("0630", "2026-12-21T19:30:00+00:00"), ("0825", "2026-12-21T21:25:00+00:00")]:
        folder = tmp_path / label / f"{DAY} NBA Analysis"
        v1 = _pick("P2", edge=0.09, team="CCC")
        v2 = _pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")
        prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
            "CCC_DDD": {"odds": _odds_empty(TIP_LATER), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
        })
        sup = _write_snapshot(folder, "02-sup-early", "final_refresh", sup_at, {
            "CCC_DDD": {"odds": _odds_with_ou(TIP_LATER, "P2"), "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row("P2")]}},
        })
        status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=datetime(2026, 12, 22, 8, 35, tzinfo=SYDNEY))
        assert status == "before_morning_slot" and picks == [], label
        assert not (folder / fm.MORNING_FILE).exists(), label


def test_r2_3_single_decision_snapshot_never_merges_later_batch(tmp_path):
    """Astra R2 #3 / Rule C: 08:31 partial 只有 A，08:40 有更高 edge 嘅 B → 只用 08:31，絕唔合併。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    pa_v1 = _pick("PlayerA", edge=0.07, team="AAA")
    pa_v2 = _pick("PlayerA", edge=0.07, team="AAA", rule="nba-featured-ou-v2")
    pb_v1 = _pick("PlayerB", edge=0.18, team="BBB")
    pb_v2 = _pick("PlayerB", edge=0.18, team="BBB", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "AAA_H": {"odds": _odds_empty(TIP_LATER, event_id=1), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
        "BBB_H": {"odds": _odds_empty(TIP_LATER, event_id=2), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    _write_snapshot(
        folder, "02-sup-0831-partial", "final_refresh", "2026-12-21T21:31:00+00:00",
        {
            "AAA_H": {"odds": _odds_with_ou(TIP_LATER, "PlayerA", event_id=1), "sidecar": {"featured": [pa_v2], "featured_v1_shadow": [pa_v1], "legs": [_leg_row("PlayerA")]}},
        },
        completeness="partial",
        blocked_game_tags=["BBB_H"],
    )
    sup2 = _write_snapshot(
        folder, "03-sup-0840-full", "final_refresh", "2026-12-21T21:40:00+00:00",
        {
            "AAA_H": {"odds": _odds_with_ou(TIP_LATER, "PlayerA", event_id=1), "sidecar": {"featured": [pa_v2], "featured_v1_shadow": [pa_v1], "legs": [_leg_row("PlayerA")]}},
            "BBB_H": {"odds": _odds_with_ou(TIP_LATER, "PlayerB", event_id=2), "sidecar": {"featured": [pb_v2], "featured_v1_shadow": [pb_v1], "legs": [_leg_row("PlayerB")]}},
        },
    )
    # Even when caller passes 08:40 explicitly, first completed >= 08:30 snapshot (08:31) wins alone.
    status, picks = fm.run_supplement(DAY, folder, prod, sup2, _ok_firewall, now=datetime(2026, 12, 22, 8, 41, tzinfo=SYDNEY))
    assert status == "supplemented"
    assert [p["game_tag"] for p in picks] == ["AAA_H"]
    saved = json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))
    assert saved["decision_snapshot"] == "02-sup-0831-partial"
    assert saved["candidate_game_tags"] == ["AAA_H"]
    assert fm.run_supplement(DAY, folder, prod, sup2, _ok_firewall, now=datetime(2026, 12, 22, 8, 42, tzinfo=SYDNEY))[0] == "already_supplemented"


def test_r2_3_empty_first_snapshot_locks_day_and_blocks_later_snapshot(tmp_path):
    """Rule C: 第一個 >=08:30 快照揀出 0 注亦即刻凍結，唔重試後續有新開盤快照。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "AAA_H": {"odds": _odds_empty(TIP_LATER, event_id=1), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
        "BBB_H": {"odds": _odds_empty(TIP_LATER, event_id=2), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup1 = _write_snapshot(folder, "02-sup-0830", "final_refresh", SUP_AT, {
        "AAA_H": {"odds": _odds_empty(TIP_LATER, event_id=1), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    }, completeness="partial", blocked_game_tags=["BBB_H"])
    pb_v1 = _pick("PlayerB", edge=0.12, team="BBB")
    pb_v2 = _pick("PlayerB", edge=0.12, team="BBB", rule="nba-featured-ou-v2")
    sup2 = _write_snapshot(folder, "03-sup-0840", "final_refresh", "2026-12-21T21:40:00+00:00", {
        "BBB_H": {"odds": _odds_with_ou(TIP_LATER, "PlayerB", event_id=2), "sidecar": {"featured": [pb_v2], "featured_v1_shadow": [pb_v1], "legs": [_leg_row("PlayerB")]}},
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup1, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented_empty" and picks == []
    status2, picks2 = fm.run_supplement(DAY, folder, prod, sup2, _ok_firewall, now=datetime(2026, 12, 22, 8, 41, tzinfo=SYDNEY))
    assert status2 == "already_supplemented" and picks2 == []


def test_r2_4_partial_production_10_picks_never_bumped_by_full_production(tmp_path, monkeypatch):
    """Astra R2 #4 / Rule A: partial 已發 10 注（含 T0_BBB），full 有更高 edge 嘅 NEW_BBB 亦唔准擠走或取代。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    partial_games = {}
    for i in range(9):
        tag = f"T{i:02d}_AAA"
        p = _pick(f"P{i}", edge=0.07 + i * 0.002, team=f"T{i:02d}", rule="nba-featured-ou-v2")
        v1 = _pick(f"P{i}", edge=0.07 + i * 0.002, team=f"T{i:02d}")
        partial_games[tag] = {
            "odds": _odds_with_ou(TIP_LATER, f"P{i}", event_id=100 + i),
            "sidecar": {"featured": [p], "featured_v1_shadow": [v1], "two_way_legs": [{"player": f"P{i}", "market": "pts", "line": 24.5, "side": "under"}], "legs": [_leg_row(f"P{i}")]},
        }
    partial_games["T0_BBB"] = {
        "odds": _odds_with_ou(TIP_LATER, "Tenth", event_id=200),
        "sidecar": {
            "featured": [_pick("Tenth", edge=0.06, team="T0", rule="nba-featured-ou-v2")],
            "featured_v1_shadow": [_pick("Tenth", edge=0.06, team="T0")],
            "two_way_legs": [{"player": "Tenth", "market": "pts", "line": 24.5, "side": "under"}],
            "legs": [_leg_row("Tenth")],
        },
    }
    _write_snapshot(folder, "01-prod-partial", "production", PROD_AT, partial_games, completeness="partial", blocked_game_tags=["NEW_BBB"])
    full_games = {
        **partial_games,
        "NEW_BBB": {
            "odds": _odds_with_ou(TIP_LATER, "Higher", event_id=300),
            "sidecar": {
                "featured": [_pick("Higher", edge=0.25, team="NEW", rule="nba-featured-ou-v2")],
                "featured_v1_shadow": [_pick("Higher", edge=0.25, team="NEW")],
                "two_way_legs": [{"player": "Higher", "market": "pts", "line": 24.5, "side": "under"}],
                "legs": [_leg_row("Higher")],
            },
        },
    }
    prod_full = _write_snapshot(folder, "02-prod-full", "production", "2026-12-21T10:10:00+00:00", full_games)

    card_picks = fc.snapshot_picks(prod_full, firewall=_ok_firewall)
    card_tags = {p["game_tag"] for p in card_picks}
    assert len(card_picks) == 10
    assert "T0_BBB" in card_tags and "NEW_BBB" not in card_tags

    # Firewall failure must cause Telegram card read to fail closed.
    assert fc.snapshot_picks(prod_full, firewall=lambda *_a, **_kw: (False, ["fw_fail"])) == []

    _fake_clock(monkeypatch, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc))
    out = nba_tracking.build_tracking([tmp_path], tmp_path, _ok_firewall, target_date=DAY, cards_only=True)
    track_tags = {r["game_tag"] for r in out["featured_records"]}
    assert track_tags == card_tags


def test_r2_5_readback_detects_deleted_pick_and_espn_tip_constraint(tmp_path, monkeypatch):
    """Astra R2 #5 / Rules D & E: 刪走一注必須標記 invalid 並報 warning；ESPN 25m/Sportsbet 35m 選注與讀回俱拒。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    pa_v1 = _pick("PlayerA", edge=0.09, team="AAA")
    pa_v2 = _pick("PlayerA", edge=0.09, team="AAA", rule="nba-featured-ou-v2")
    pb_v1 = _pick("PlayerB", edge=0.08, team="BBB")
    pb_v2 = _pick("PlayerB", edge=0.08, team="BBB", rule="nba-featured-ou-v2")
    prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
        "AAA_H": {"odds": _odds_empty(TIP_LATER, event_id=1), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
        "BBB_H": {"odds": _odds_empty(TIP_LATER, event_id=2), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup = _write_snapshot(folder, "02-sup", "final_refresh", SUP_AT, {
        "AAA_H": {"odds": _odds_with_ou(TIP_LATER, "PlayerA", event_id=1), "sidecar": {"featured": [pa_v2], "featured_v1_shadow": [pa_v1], "legs": [_leg_row("PlayerA")]}},
        "BBB_H": {"odds": _odds_with_ou(TIP_LATER, "PlayerB", event_id=2), "sidecar": {"featured": [pb_v2], "featured_v1_shadow": [pb_v1], "legs": [_leg_row("PlayerB")]}},
    })
    status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=MORNING_AT)
    assert status == "supplemented" and len(picks) == 2

    _fake_clock(monkeypatch, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc))
    ok_status, ok_rows, ok_err = fm.verify_supplement_status(folder, DAY, _ok_firewall)
    assert ok_status == "valid" and len(ok_rows) == 2 and ok_err is None

    # Delete one pick (and even recompute picks_sha256!) → whole-card set check MUST mark invalid.
    saved = json.loads((folder / fm.MORNING_FILE).read_text(encoding="utf-8"))
    saved["picks"] = saved["picks"][:1]
    saved["picks_sha256"] = fm._picks_sha256(saved["picks"])
    (folder / fm.MORNING_FILE).write_text(json.dumps(saved), encoding="utf-8")
    bad_status, bad_rows, bad_err = fm.verify_supplement_status(folder, DAY, _ok_firewall)
    assert bad_status == "invalid" and bad_rows == [] and bad_err == "picks_count_mismatch"

    out = nba_tracking.build_tracking([tmp_path], tmp_path, _ok_firewall, target_date=DAY, cards_only=True)
    assert out["featured_records"] == []
    assert any(w.startswith(f"morning_supplement_invalid:{DAY}:") for w in out["warnings"])

    # ESPN tip 25m away while Sportsbet tip is 35m away → rejected on selection AND readback.
    folder2 = tmp_path / "espn" / f"{DAY} NBA Analysis"
    sb_tip_35 = MORNING_AT + timedelta(minutes=35)
    espn_tip_25 = MORNING_AT + timedelta(minutes=25)
    prod2 = _write_snapshot(folder2, "01-prod", "production", PROD_AT, {
        "CCC_DDD": {"odds": _odds_empty(sb_tip_35.isoformat()), "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
    })
    sup2 = _write_snapshot(folder2, "02-sup", "final_refresh", SUP_AT, {
        "CCC_DDD": {"odds": _odds_with_ou(sb_tip_35.isoformat(), "P2"), "sidecar": {"featured": [_pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")], "featured_v1_shadow": [_pick("P2", edge=0.09, team="CCC")], "legs": [_leg_row("P2")]}},
    })
    st, pk = fm.run_supplement(DAY, folder2, prod2, sup2, _ok_firewall, now=MORNING_AT, event_starts={"CCC_DDD": espn_tip_25})
    assert st == "supplemented_empty" and pk == []
    assert fm.verify_supplement_status(folder2, DAY, _ok_firewall)[0] == "valid_empty"
    # Even if a forged file tried to include CCC_DDD claiming Sportsbet 35m tip, ESPN 25m tip rejects it on readback.
    saved2 = json.loads((folder2 / fm.MORNING_FILE).read_text(encoding="utf-8"))
    forged_pick = {
        **_pick("P2", edge=0.09, team="CCC", rule=fm.MORNING_RULE),
        "slot": fm.MORNING_SLOT,
        "game_tag": "CCC_DDD",
        "supplement_snapshot": "02-sup",
        "supplement_manifest_sha256": saved2["decision_snapshot_manifest_sha256"],
    }
    saved2["eligible_game_tags"] = ["CCC_DDD"]
    saved2["sealed_event_starts"]["CCC_DDD"] = sb_tip_35.isoformat()
    saved2["picks"] = [forged_pick]
    saved2["picks_sha256"] = fm._picks_sha256(saved2["picks"])
    (folder2 / fm.MORNING_FILE).write_text(json.dumps(saved2), encoding="utf-8")
    assert fm.verify_supplement_status(folder2, DAY, _ok_firewall, event_starts={"CCC_DDD": espn_tip_25})[0] == "invalid"


def test_r2_6_forward_eval_waits_for_full_settlement_baseline_and_reports_invalid(tmp_path):
    """Astra R2 #6 / Rule F: pending、缺 baseline、或 invalid day 一律 not_ready，唔准提早凍結反轉判決。"""
    script = REPO / "docs/experiments/patches/nba_featured_morning/forward_eval.py"
    spec = importlib.util.spec_from_file_location("featured_morning_eval_r2", script)
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)

    # Morning: 100 settled bets at -5% avg profit (50 wins +0.9, 50 losses -1.0).
    morning = [
        {"day": f"2026-12-{22 + (i // 10):02d}", "tracking_kind": "featured",
         "slot": "morning_supplement", "rule": "nba-featured-ou-v2-morning",
         "state": "won" if i % 2 == 0 else "lost",
         "profit": 0.9 if i % 2 == 0 else -1.0}
        for i in range(100)
    ]
    # Evening: 6 settled (0% ROI) + 1 pending bet.
    evening_pending = [
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "won", "profit": 1.0},
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "won", "profit": 1.0},
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "won", "profit": 1.0},
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "lost", "profit": -1.0},
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "lost", "profit": -1.0},
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "lost", "profit": -1.0},
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "pending", "profit": None},
    ]
    assert ev.status(records=morning + evening_pending)[ev.TEST]["ready"] is False
    res_pending = ev.evaluate(out_dir=tmp_path, only=ev.TEST, records=morning + evening_pending)[ev.TEST]
    assert res_pending["status"] == "not_ready"
    assert not (tmp_path / f"{ev.EXPERIMENT}-{ev.TEST}-result.json").exists()

    # No baseline at all → not_ready (never silently continue).
    assert ev.status(records=morning)[ev.TEST]["ready"] is False
    assert ev.evaluate(out_dir=tmp_path, only=ev.TEST, records=morning)[ev.TEST]["reason"] == "missing_baseline"

    # Invalid day warning → not_ready and surfaced in invalid_days.
    inv_status = ev.status(records=morning + evening_pending[:6], warnings=["morning_supplement_invalid:2026-12-22:picks_count_mismatch"])[ev.TEST]
    assert inv_status["ready"] is False and inv_status["invalid_days"][0]["day"] == "2026-12-22"

    # Once pending evening bet settles as loss (-14.29% < -5%) → continue and freeze now.
    evening_done = evening_pending[:-1] + [
        {"day": "2026-12-22", "tracking_kind": "featured", "rule": "nba-featured-ou-v2", "state": "lost", "profit": -1.0},
    ]
    assert ev.status(records=morning + evening_done)[ev.TEST]["ready"] is True
    final = ev.evaluate(out_dir=tmp_path, only=ev.TEST, records=morning + evening_done)[ev.TEST]
    assert final["verdict"] == "continue"
    assert (tmp_path / f"{ev.EXPERIMENT}-{ev.TEST}-result.json").exists()


def test_r2_7_disagree_evaluator_excludes_morning_supplement(monkeypatch):
    """Astra R2 #7: EXP-20261202-03 disagree/avoid evaluator 排除朝早補揀。"""
    script = REPO / "docs/experiments/patches/nba_featured_disagree/evaluate.py"
    spec = importlib.util.spec_from_file_location("nba_featured_disagree_eval_r2", script)
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)

    evening_rec = {
        "id": "e1", "day": "2026-12-22", "tracking_kind": "featured",
        "rule": "nba-featured-ou-v2", "state": "won", "odds": 1.9,
        "legs": [{"market": "pts", "player": "A", "team": "AAA", "ou_line": 24.5, "side": "under"}],
    }
    morning_rec = {
        "id": "m1", "day": "2026-12-22", "tracking_kind": "featured",
        "slot": "morning_supplement", "rule": "nba-featured-ou-v2-morning",
        "state": "lost", "odds": 2.0,
        "legs": [{"market": "pts", "player": "B", "team": "BBB", "ou_line": 20.5, "side": "over"}],
    }
    monkeypatch.setattr(ev, "_export_with_timeout", lambda _repo: {"status": "valid", "featured_records": [evening_rec, morning_rec]})
    ev._cache().clear()
    got = ev.featured_records()
    assert [r["id"] for r in got] == ["e1"]
    ev._cache().clear()

    monkeypatch.setattr(ev, "tag_pick", lambda _data, _rec: {a: True for a in ev.ARMS})
    rows = ev.build_rows({}, [evening_rec, morning_rec])
    assert [r["id"] for r in rows] == ["e1"]


def test_real_snapshot_odds_captured_before_seal_is_accepted(tmp_path):
    """12-22 真實數據：賠率 08:30:10 抓、快照 08:31:00 封，唔可以當時間倒序；08:30 前抓嘅舊價照拒絕。"""
    v1 = _pick("P2", edge=0.09, team="CCC")
    v2 = _pick("P2", edge=0.09, team="CCC", rule="nba-featured-ou-v2")
    sealed = "2026-12-21T21:31:00+00:00"
    decide = datetime(2026, 12, 22, 8, 32, tzinfo=SYDNEY)
    for label, cap, expect in (("real", "2026-12-21T21:30:10+00:00", "supplemented"),
                               ("stale", "2026-12-21T21:29:00+00:00", "supplemented_empty")):
        folder = tmp_path / label / f"{DAY} NBA Analysis"
        p_odds = {"target_analysis_date": DAY, "away_team": "CCC", "home_team": "DDD",
                  **_odds_empty(TIP_LATER, captured_at_utc=PROD_AT)}
        s_odds = {"target_analysis_date": DAY, "away_team": "CCC", "home_team": "DDD",
                  **_odds_with_ou(TIP_LATER, "P2", captured_at_utc=cap)}
        prod = _write_snapshot(folder, "01-prod", "production", PROD_AT, {
            "CCC_DDD": {"odds": p_odds, "sidecar": {"featured": [], "featured_v1_shadow": [], "two_way_legs": []}},
        }, fill_odds_defaults=True)
        sup = _write_snapshot(folder, "02-sup", "final_refresh", sealed, {
            "CCC_DDD": {"odds": s_odds, "sidecar": {"featured": [v2], "featured_v1_shadow": [v1], "legs": [_leg_row("P2", mu=20.0)]}},
        }, fill_odds_defaults=True)
        status, picks = fm.run_supplement(DAY, folder, prod, sup, _ok_firewall, now=decide)
        assert status == expect, (label, status)
        assert (len(picks) == 1) == (expect == "supplemented"), label
