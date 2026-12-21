"""EXP-20261221-07：大細盤精選「朝早補揀」（紙上盤，試上線・forward 監察中）。

Kelvin 2026-12-21 拍板：
- 按每場首次有效 production（包括 partial）凍結資格及已出注數，21:00 已出精選唔換、唔作廢、唔重揀。
- 朝早補揀只處理 **首次有效 production 快照時明確冇任何球員大細盤（ou_pairs==0、player_props_two_way 空且 two_way_legs 空）** 嘅場次。
- 缺零盤證據、21:00 有盤但係 v2 剔走（例如 signed_buffer_below_0.5）嘅場次 **唔准補揀**。
- 每個賽日最多補一次（澳洲悉尼時間 08:30 起第一個有新開盤合資格場次嘅 final_refresh，含 partial），
  以實際決策時間、快照時間同 Sportsbet captured_at_utc 驗證 ≥30 分鐘且無時間倒序；
  補揀後無論出幾多注（包括 0 注）即刻鎖定當日紀錄，唔再重揀。
- 「已凍結」同「已通知／已部署」狀態分開記錄，重試只讀返原有凍結注單補發。
- 選注邏輯直接重用未改動嘅 ``nba_engine.featured.daily_top`` 同 ``nba_engine.featured.v2_day``，
  每日總上限沿用 ``DAILY_LIMIT``（計埋首次有效 production 已出注數）。
- 補揀注標示 ``rule = "nba-featured-ou-v2-morning"``、``slot = "morning_supplement"``，
  價錢核對並凍結喺首次見到嗰張 ``final_refresh`` 快照。
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

MORNING_RULE = "nba-featured-ou-v2-morning"
MORNING_SLOT = "morning_supplement"
MORNING_FILE = "Featured_Morning_Supplement.json"
NOTIFY_FILE = "Featured_Morning_Supplement.notify.json"
MORNING_START_DATE = "2026-12-22"
MORNING_SLOT_FROM = time(8, 30)
MIN_MINUTES_BEFORE_TIP = 30
SYDNEY = ZoneInfo("Australia/Sydney")
SCHEMA_VERSION = 2

_NBA_ROOT = Path(__file__).resolve().parents[1]
if str(_NBA_ROOT) not in sys.path:
    sys.path.insert(0, str(_NBA_ROOT))

from nba_engine.featured import DAILY_LIMIT, daily_top, v2_day  # noqa: E402
from nba_engine.legs import CATEGORY as _CATEGORY_TO_STAT, MARKET as _STAT_TO_MARKET  # noqa: E402

_CATEGORY_BY_MARKET = {
    _STAT_TO_MARKET[stat]: category
    for category, stat in _CATEGORY_TO_STAT.items()
    if stat in _STAT_TO_MARKET
}


def _parse_dt(value: object) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _is_valid_tag(tag: object) -> bool:
    return isinstance(tag, str) and bool(tag) and all(c.isalnum() or c == "_" for c in tag)


def _valid_pick(pick: object) -> bool:
    if not isinstance(pick, dict):
        return False
    ou = _finite_number(pick.get("ou_line"))
    price = _finite_number(pick.get("price"))
    edge = _finite_number(pick.get("edge"))
    return (
        pick.get("side") in ("over", "under")
        and isinstance(pick.get("player"), str) and bool(pick.get("player"))
        and pick.get("market") in _CATEGORY_BY_MARKET
        and ou is not None and not ou.is_integer()
        and price is not None and price > 1
        and edge is not None
    )


def _pick_identity(pick: dict[str, Any]) -> tuple[Any, ...]:
    ou = _finite_number(pick.get("ou_line"))
    price = _finite_number(pick.get("price"))
    return (pick.get("player"), pick.get("market"), ou, pick.get("side"), price)


def _nested_ou_pair_count(two_way: object) -> int | None:
    """Return nested pair count, or None if ``player_props_two_way`` is missing or malformed."""
    if not isinstance(two_way, dict):
        return None
    total = 0
    for players in two_way.values():
        if not isinstance(players, dict):
            return None
        for lines in players.values():
            if not isinstance(lines, dict):
                return None
            total += len(lines)
    return total


def _ou_pair_count(odds: dict[str, Any]) -> int:
    """Count two-way O/U pairs conservatively (fail closed if either source says > 0)."""
    if not isinstance(odds, dict):
        return 0
    nested_raw = _nested_ou_pair_count(odds.get("player_props_two_way"))
    nested = nested_raw if nested_raw is not None else 0
    capture = odds.get("two_way_capture")
    captured = capture.get("ou_pairs") if isinstance(capture, dict) else None
    if isinstance(captured, (int, float)) and not isinstance(captured, bool) and captured >= 0:
        return max(nested, int(captured))
    return nested


def had_no_ou_at_production(odds: dict[str, Any], sidecar: dict[str, Any]) -> bool:
    """True only if production snapshot has explicit evidence of zero O/U markets.

    Missing ``player_props_two_way``, missing ``two_way_capture.ou_pairs``, missing
    ``two_way_legs``, malformed structures, or any v2 exclusions all fail closed (False).
    """
    if not isinstance(odds, dict) or not isinstance(sidecar, dict):
        return False
    nested = _nested_ou_pair_count(odds.get("player_props_two_way"))
    if nested != 0:
        return False
    capture = odds.get("two_way_capture")
    if not isinstance(capture, dict):
        return False
    ou_pairs = capture.get("ou_pairs")
    if isinstance(ou_pairs, bool) or not isinstance(ou_pairs, (int, float)) or ou_pairs != 0:
        return False
    two_way_legs = sidecar.get("two_way_legs")
    if not isinstance(two_way_legs, list) or len(two_way_legs) != 0:
        return False
    return (
        not (sidecar.get("featured") or [])
        and not (sidecar.get("featured_v1_shadow") or [])
        and not (sidecar.get("featured_v2_exclusions") or [])
    )


def _verify_odds_identity(odds: dict[str, Any], *, target_date: str, tag: str) -> tuple[str, datetime, datetime] | None:
    """Verify Sportsbet odds identity and timestamps; fail closed on missing/mismatched fields."""
    if not isinstance(odds, dict):
        return None
    if odds.get("target_analysis_date") != target_date:
        return None
    away, home = odds.get("away_team"), odds.get("home_team")
    if not isinstance(away, str) or not isinstance(home, str) or not away or not home:
        return None
    if f"{away}_{home}" != tag:
        return None
    event_id = odds.get("sportsbet_event_id")
    if isinstance(event_id, bool) or not isinstance(event_id, (str, int)) or not str(event_id).strip():
        return None
    captured = _parse_dt(odds.get("captured_at_utc"))
    tip = _parse_dt(odds.get("event_start_time"))
    if captured is None or tip is None:
        return None
    return str(event_id).strip(), captured, tip


def _pick_matches_sportsbet_odds(pick: dict[str, Any], odds: dict[str, Any]) -> bool:
    """Verify pick player, market, line, side, price (and other_price/p_fair/team) against raw Sportsbet odds."""
    if not _valid_pick(pick) or not isinstance(odds, dict):
        return False
    category = _CATEGORY_BY_MARKET.get(str(pick.get("market")))
    two_way = odds.get("player_props_two_way")
    if not category or not isinstance(two_way, dict):
        return False
    by_player = two_way.get(category)
    if not isinstance(by_player, dict):
        return False
    player = pick["player"]
    lines = by_player.get(player)
    if not isinstance(lines, dict):
        return False
    target_line = _finite_number(pick.get("ou_line"))
    if target_line is None:
        return False
    matches = []
    for line_key, prices in lines.items():
        val = _finite_number(line_key)
        if val is not None and math.isclose(val, target_line, abs_tol=1e-9):
            matches.append(prices)
    if len(matches) != 1 or not isinstance(matches[0], dict):
        return False
    prices = matches[0]
    over_val = _finite_number(prices.get("over"))
    under_val = _finite_number(prices.get("under"))
    if over_val is None or under_val is None or over_val < 1.01 or under_val < 1.01:
        return False
    side = pick["side"]
    expected_price = over_val if side == "over" else under_val
    expected_other = under_val if side == "over" else over_val
    pick_price = _finite_number(pick.get("price"))
    if pick_price is None or not math.isclose(pick_price, expected_price, rel_tol=1e-9, abs_tol=1e-6):
        return False
    if pick.get("other_price") is not None:
        pick_other = _finite_number(pick.get("other_price"))
        if pick_other is None or not math.isclose(pick_other, expected_other, rel_tol=1e-9, abs_tol=1e-6):
            return False
    if pick.get("p_fair") is not None:
        pick_fair = _finite_number(pick.get("p_fair"))
        fair_over = (1.0 / over_val) / (1.0 / over_val + 1.0 / under_val)
        expected_fair = fair_over if side == "over" else 1.0 - fair_over
        if pick_fair is None or not math.isclose(pick_fair, expected_fair, abs_tol=1e-3):
            return False
    team = pick.get("team")
    if team:
        away, home = odds.get("away_team"), odds.get("home_team")
        if away and home and team not in (away, home):
            return False
    return True


def _morning_window_start(target_date: str) -> datetime | None:
    try:
        day = date.fromisoformat(target_date)
    except ValueError:
        return None
    return datetime.combine(day, MORNING_SLOT_FROM, tzinfo=SYDNEY)


def _is_in_morning_slot(ts: datetime) -> bool:
    return ts.astimezone(SYDNEY).time().replace(tzinfo=None) >= MORNING_SLOT_FROM


def _manifest_info(
    snapshot: Path,
    *,
    target_date: str,
    expected_role: str,
) -> tuple[dict[str, Any], str, dict[str, dict[str, Any]], datetime] | None:
    manifest_path = Path(snapshot) / "manifest.json"
    try:
        raw = manifest_path.read_bytes()
        manifest = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None
    captured = _parse_dt(manifest.get("created_at"))
    if (
        manifest.get("sport") != "nba"
        or manifest.get("target_date") != target_date
        or manifest.get("append_only") is not True
        or manifest.get("snapshot_role") != expected_role
        or captured is None
    ):
        return None
    raw_files = manifest.get("files")
    if not isinstance(raw_files, list):
        return None
    files: dict[str, dict[str, Any]] = {}
    for row in raw_files:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            return None
        files[row["name"]] = row
    if len(files) != len(raw_files):
        return None
    return manifest, hashlib.sha256(raw).hexdigest(), files, captured


def _list_role_snapshots(
    folder: Path,
    *,
    target_date: str,
    expected_role: str,
    extra_snapshots: Iterable[Path] = (),
    max_time: datetime | None = None,
) -> list[tuple[Path, dict[str, Any], str, dict[str, dict[str, Any]], datetime]]:
    """List valid append-only snapshots (including partial) ordered chronologically."""
    candidates: list[Path] = []
    seen_paths: set[Path] = set()
    root = Path(folder) / "_prediction_snapshots"
    if root.is_dir():
        for path in sorted(root.glob("*")):
            if not (path / "manifest.json").is_file():
                continue
            resolved = path.resolve()
            if resolved not in seen_paths:
                seen_paths.add(resolved)
                candidates.append(path)
    for extra in extra_snapshots:
        if extra is None:
            continue
        extra_path = Path(extra)
        if not (extra_path / "manifest.json").is_file():
            continue
        resolved = extra_path.resolve()
        if resolved not in seen_paths:
            seen_paths.add(resolved)
            candidates.append(extra_path)
    rows: list[tuple[Path, dict[str, Any], str, dict[str, dict[str, Any]], datetime]] = []
    for path in candidates:
        info = _manifest_info(path, target_date=target_date, expected_role=expected_role)
        if info is None:
            continue
        manifest, sha, files, captured = info
        if max_time is not None and captured > max_time:
            continue
        rows.append((path, manifest, sha, files, captured))
    rows.sort(key=lambda r: (r[4], r[0].name))
    return rows


def _verified_game_files(
    snapshot: Path,
    files: dict[str, dict[str, Any]],
    tag: str,
    validation_time: datetime,
    firewall: Callable[..., tuple[bool, Any]],
    *,
    manifest_sha256: str | None = None,
    target_date: str | None = None,
) -> dict[str, Any] | None:
    if not _is_valid_tag(tag):
        return None
    names = [
        f"Game_{tag}_Full_Analysis.md",
        f"Sportsbet_Odds_{tag}.json",
        f"Game_{tag}_Full_Analysis.md.market_legs.json",
        f"nba_game_data_{tag}.json",
    ]
    snap_resolved = Path(snapshot).resolve()
    paths: list[Path] = []
    hashes: dict[str, str] = {}
    for name in names:
        meta = files.get(name)
        if not isinstance(meta, dict):
            return None
        path = Path(snapshot) / name
        try:
            if not path.resolve().is_relative_to(snap_resolved) or not path.is_file():
                return None
            raw = path.read_bytes()
        except OSError:
            return None
        digest = hashlib.sha256(raw).hexdigest()
        if digest != meta.get("sha256") or len(raw) != meta.get("bytes"):
            return None
        paths.append(path)
        hashes[name] = digest
    report_path, odds_path, sidecar_path, _data_path = paths
    try:
        odds = json.loads(odds_path.read_text(encoding="utf-8"))
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        if not isinstance(odds, dict) or not isinstance(sidecar, dict):
            return None
        if sidecar.get("report_sha256") != hashes[names[0]]:
            return None
        passed, _ = firewall(report_path, odds_path, validation_time=validation_time)
        if passed is not True:
            return None
    except (OSError, ValueError, TypeError):
        return None
    event_id = None
    odds_captured = _parse_dt(odds.get("captured_at_utc"))
    tip = _parse_dt(odds.get("event_start_time"))
    if target_date is not None:
        ident = _verify_odds_identity(odds, target_date=target_date, tag=tag)
        if ident is None:
            return None
        event_id, odds_captured, tip = ident
    return {
        "tag": tag,
        "report": report_path,
        "odds_path": odds_path,
        "odds": odds,
        "sidecar": sidecar,
        "odds_sha256": hashes[names[1]],
        "sidecar_sha256": hashes[names[2]],
        "snapshot_name": Path(snapshot).name,
        "manifest_sha256": manifest_sha256,
        "manifest_created_at": validation_time,
        "event_id": event_id,
        "odds_captured_at": odds_captured,
        "tip": tip,
    }


def collect_first_production_games(
    folder: Path,
    target_date: str,
    firewall: Callable[..., tuple[bool, Any]],
    *,
    extra_snapshots: Iterable[Path] = (),
    max_time: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """Per game, return the first valid production snapshot entry (including partial)."""
    prod_snaps = _list_role_snapshots(
        folder,
        target_date=target_date,
        expected_role="production",
        extra_snapshots=extra_snapshots,
        max_time=max_time,
    )
    games: dict[str, dict[str, Any]] = {}
    for snap_path, manifest, sha, files, captured in prod_snaps:
        blocked = set(manifest.get("blocked_game_tags") or [])
        for tag in manifest.get("game_tags") or []:
            if tag in games or tag in blocked:
                continue
            verified = _verified_game_files(
                snap_path,
                files,
                tag,
                captured,
                firewall,
                manifest_sha256=sha,
                target_date=target_date,
            )
            if verified is None:
                continue
            if verified["odds_captured_at"] is not None and verified["odds_captured_at"] > captured:
                # Reject inverted odds capture vs production manifest timestamp.
                continue
            games[tag] = verified
    return games


def _collect_first_morning_games(
    folder: Path,
    target_date: str,
    supplement_snapshot: Path,
    firewall: Callable[..., tuple[bool, Any]],
    *,
    max_time: datetime,
) -> dict[str, dict[str, Any]]:
    """Collect the earliest eligible final_refresh snapshot per game (covers partial retries)."""
    morning_start = _morning_window_start(target_date)
    sup_resolved = Path(supplement_snapshot).resolve()
    snaps = _list_role_snapshots(
        folder,
        target_date=target_date,
        expected_role="final_refresh",
        extra_snapshots=(supplement_snapshot,),
        max_time=max_time,
    )
    games: dict[str, dict[str, Any]] = {}
    for snap_path, manifest, sha, files, captured in snaps:
        is_explicit = snap_path.resolve() == sup_resolved
        # Only scan earlier snapshots inside the target morning slot (08:30+ Sydney),
        # while always allowing the explicitly passed supplement snapshot.
        if not is_explicit and (morning_start is None or captured < morning_start):
            continue
        blocked = set(manifest.get("blocked_game_tags") or [])
        for tag in manifest.get("game_tags") or []:
            if tag in games or tag in blocked:
                continue
            verified = _verified_game_files(
                snap_path,
                files,
                tag,
                captured,
                firewall,
                manifest_sha256=sha,
                target_date=target_date,
            )
            if verified is None:
                continue
            if verified["odds_captured_at"] is None or verified["odds_captured_at"] > captured:
                continue
            # Only lock onto a snapshot as "first seen" once this game actually has O/U lines.
            if _ou_pair_count(verified["odds"]) == 0:
                continue
            games[tag] = verified
    return games


def _production_picks_from_games(games: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    picks: list[dict[str, Any]] = []
    baseline: list[dict[str, Any]] = []
    for tag, game in sorted(games.items()):
        sidecar = game["sidecar"]
        for pick in sidecar.get("featured") or []:
            if _valid_pick(pick):
                picks.append({**pick, "game_tag": tag})
        for pick in sidecar.get("featured_v1_shadow", sidecar.get("featured")) or []:
            if _valid_pick(pick):
                baseline.append({**pick, "game_tag": tag})
    allowed = {p["game_tag"] for p in daily_top(baseline)}
    return daily_top([p for p in picks if p["game_tag"] in allowed])


def _effective_tip(sup: dict[str, Any], tag: str, event_starts: dict[str, datetime] | None) -> datetime | None:
    tip = sup.get("tip") or _parse_dt((sup.get("odds") or {}).get("event_start_time"))
    sched_tip = (event_starts or {}).get(tag)
    if isinstance(sched_tip, datetime) and sched_tip.tzinfo is not None:
        tip = min(tip, sched_tip) if tip is not None else sched_tip
    return tip


def _timestamps_valid_for_supplement(
    prod: dict[str, Any],
    sup: dict[str, Any],
    *,
    tag: str,
    decision_at: datetime,
    event_starts: dict[str, datetime] | None,
) -> tuple[bool, str | None]:
    """Validate identity consistency, monotonic timestamps, and >=30 min pre-tip."""
    if prod.get("event_id") and sup.get("event_id") and prod["event_id"] != sup["event_id"]:
        return False, "identity_mismatch"
    prod_captured = prod.get("manifest_created_at")
    sup_captured = sup.get("manifest_created_at")
    prod_odds_cap = prod.get("odds_captured_at")
    sup_odds_cap = sup.get("odds_captured_at")
    if not all(isinstance(t, datetime) and t.tzinfo is not None for t in (prod_captured, sup_captured, sup_odds_cap)):
        return False, "missing_timestamp"
    if prod_odds_cap is not None and (prod_odds_cap > prod_captured or sup_odds_cap < prod_odds_cap):
        return False, "time_inversion"
    if sup_captured < prod_captured or sup_odds_cap < prod_captured:
        return False, "time_inversion"
    if sup_odds_cap > sup_captured or sup_captured > decision_at:
        return False, "time_inversion"
    tip = _effective_tip(sup, tag, event_starts)
    min_delta = timedelta(minutes=MIN_MINUTES_BEFORE_TIP)
    if tip is None:
        return False, "missing_tip"
    if tip - decision_at < min_delta or tip - sup_captured < min_delta or tip - sup_odds_cap < min_delta:
        return False, "under_30min"
    return True, None


def select_supplement(
    prod_games: dict[str, dict[str, Any]],
    sup_games: dict[str, dict[str, Any]],
    *,
    now: datetime,
    event_starts: dict[str, datetime] | None = None,
    daily_limit: int = DAILY_LIMIT,
) -> dict[str, Any]:
    """Select morning supplement picks from games with explicit zero O/U lines at first production.

    Reuses unchanged ``nba_engine.featured.daily_top`` and ``nba_engine.featured.v2_day``.
    """
    production_picks = _production_picks_from_games(prod_games)
    production_pick_tags = {p["game_tag"] for p in production_picks}
    remaining = max(0, daily_limit - len(production_picks))

    eligible_tags: list[str] = []
    skipped_had_ou: list[str] = []
    skipped_started: list[str] = []
    skipped_invalid: list[dict[str, str]] = []
    eligible_sidecars: dict[str, dict[str, Any]] = {}
    v1_candidates: list[dict[str, Any]] = []

    for tag, sup in sorted(sup_games.items()):
        if tag in production_pick_tags:
            continue
        prod = prod_games.get(tag)
        if prod is None:
            # Fail closed: cannot prove first production had no O/U market.
            continue
        if not had_no_ou_at_production(prod["odds"], prod["sidecar"]):
            skipped_had_ou.append(tag)
            continue
        if _ou_pair_count(sup["odds"]) == 0:
            continue
        # Back-fill parsed timestamps if caller passed synthetic dicts directly.
        prod_ts = {
            **prod,
            "manifest_created_at": prod.get("manifest_created_at"),
            "odds_captured_at": prod.get("odds_captured_at") or _parse_dt((prod.get("odds") or {}).get("captured_at_utc")),
        }
        sup_ts = {
            **sup,
            "manifest_created_at": sup.get("manifest_created_at"),
            "odds_captured_at": sup.get("odds_captured_at") or _parse_dt((sup.get("odds") or {}).get("captured_at_utc")),
            "tip": sup.get("tip") or _parse_dt((sup.get("odds") or {}).get("event_start_time")),
        }
        if prod_ts["manifest_created_at"] is not None and sup_ts["manifest_created_at"] is not None:
            ok, reason = _timestamps_valid_for_supplement(
                prod_ts, sup_ts, tag=tag, decision_at=now, event_starts=event_starts,
            )
            if not ok:
                if reason in ("under_30min", "missing_tip"):
                    skipped_started.append(tag)
                else:
                    skipped_invalid.append({"game_tag": tag, "reason": str(reason)})
                continue
        else:
            tip = _effective_tip(sup_ts, tag, event_starts)
            if tip is None or tip - now < timedelta(minutes=MIN_MINUTES_BEFORE_TIP):
                skipped_started.append(tag)
                continue
            if sup_ts["odds_captured_at"] is not None and sup_ts["odds_captured_at"] > now:
                skipped_invalid.append({"game_tag": tag, "reason": "time_inversion"})
                continue

        raw_v1 = sup["sidecar"].get("featured_v1_shadow", sup["sidecar"].get("featured")) or []
        valid_game_v1 = [
            {**pick, "game_tag": tag}
            for pick in raw_v1
            if _valid_pick(pick) and _pick_matches_sportsbet_odds(pick, sup["odds"])
        ]
        if raw_v1 and not valid_game_v1:
            skipped_invalid.append({"game_tag": tag, "reason": "odds_price_mismatch"})
            continue

        eligible_tags.append(tag)
        eligible_sidecars[tag] = sup["sidecar"]
        v1_candidates.extend(valid_game_v1)

    capped = daily_top(v1_candidates, limit=remaining) if remaining > 0 else []
    retained, _shadow, excluded = v2_day(capped, eligible_sidecars) if capped else ([], [], [])

    picks: list[dict[str, Any]] = []
    for pick in retained:
        tag = pick["game_tag"]
        sup = sup_games[tag]
        if not _pick_matches_sportsbet_odds(pick, sup["odds"]):
            skipped_invalid.append({"game_tag": tag, "reason": "retained_price_mismatch"})
            continue
        odds_cap = sup.get("odds_captured_at") or _parse_dt((sup.get("odds") or {}).get("captured_at_utc"))
        picks.append({
            **pick,
            "rule": MORNING_RULE,
            "slot": MORNING_SLOT,
            "game_tag": tag,
            "odds_sha256": sup["odds_sha256"],
            "sidecar_sha256": sup["sidecar_sha256"],
            **({"odds_captured_at_utc": odds_cap.isoformat()} if odds_cap is not None else {}),
            **({"supplement_snapshot": sup["snapshot_name"]} if sup.get("snapshot_name") else {}),
            **({"supplement_manifest_sha256": sup["manifest_sha256"]} if sup.get("manifest_sha256") else {}),
        })

    return {
        "production_picks": production_picks,
        "production_pick_tags": sorted(production_pick_tags),
        "remaining_budget": remaining,
        "eligible_tags": eligible_tags,
        "skipped_had_ou": skipped_had_ou,
        "skipped_started": skipped_started,
        "skipped_invalid": skipped_invalid,
        "excluded_v2": excluded,
        "picks": picks,
    }


def _write_once(path: Path, payload: dict[str, Any]) -> bool:
    """Atomically create ``path`` if it does not already exist; never overwrite."""
    fd, tmp_name = tempfile.mkstemp(prefix=".featured_morning.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, allow_nan=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp_name, path)
            return True
        except FileExistsError:
            return False
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _write_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".featured_morning_state.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, allow_nan=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def read_notify_state(folder: Path) -> dict[str, Any]:
    path = Path(folder) / NOTIFY_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def mark_notify_state(
    folder: Path,
    *,
    notify_status: str | None = None,
    deploy_status: str | None = None,
    supplement_snapshot: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """Update mutable delivery state separately from the immutable frozen picks file."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".featured_morning.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_notify_state(folder)
        if notify_status is not None:
            state["notify_status"] = notify_status
        if deploy_status is not None:
            state["deploy_status"] = deploy_status
        if supplement_snapshot is not None:
            state["supplement_snapshot"] = supplement_snapshot
        if error is not None:
            state["last_error"] = error
        elif notify_status in ("sent", "skipped_empty") or deploy_status in ("ok", "disabled"):
            state.pop("last_error", None)
        state["updated_at"] = datetime.now(SYDNEY).isoformat()
        _write_atomic(folder / NOTIFY_FILE, state)
        return state


def run_supplement(
    target_date: str,
    folder: Path,
    production_snapshot: Path | None,
    supplement_snapshot: Path,
    firewall: Callable[..., tuple[bool, Any]],
    *,
    now: datetime | None = None,
    event_starts: dict[str, datetime] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Run the once-per-day morning supplement and freeze its picks on disk.

    Returns ``(status, picks)``. Never modifies production snapshots or existing picks.
    When ``now`` is omitted, uses the actual wall-clock decision time inside the lock.
    """
    if target_date < MORNING_START_DATE:
        return "before_start", []
    folder = Path(folder)
    out_path = folder / MORNING_FILE
    if out_path.exists():
        return "already_supplemented", []
    explicit_now = now
    check_now = explicit_now if explicit_now is not None else datetime.now(SYDNEY)
    if check_now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not _is_in_morning_slot(check_now):
        return "before_morning_slot", []

    sup_info = _manifest_info(supplement_snapshot, target_date=target_date, expected_role="final_refresh")
    if sup_info is None:
        return "invalid_supplement_snapshot", []
    if production_snapshot is not None:
        prod_check = _manifest_info(production_snapshot, target_date=target_date, expected_role="production")
        if prod_check is None:
            return "invalid_production_snapshot", []

    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".featured_morning.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if out_path.exists():
            return "already_supplemented", []

        # Re-read the actual freeze/decision clock right inside the lock when not pinned by caller.
        decision_now = explicit_now if explicit_now is not None else datetime.now(SYDNEY)
        if not _is_in_morning_slot(decision_now):
            return "before_morning_slot", []

        sup_manifest, sup_sha, _sup_files, sup_captured = sup_info
        if sup_captured > decision_now:
            return "invalid_supplement_time", []

        prod_extra = (production_snapshot,) if production_snapshot is not None else ()
        prod_games = collect_first_production_games(
            folder,
            target_date,
            firewall,
            extra_snapshots=prod_extra,
            max_time=decision_now,
        )
        if not prod_games:
            return "invalid_production_snapshot", []

        sup_games = _collect_first_morning_games(
            folder,
            target_date,
            supplement_snapshot,
            firewall,
            max_time=decision_now,
        )

        selected = select_supplement(prod_games, sup_games, now=decision_now, event_starts=event_starts)
        if not selected["eligible_tags"]:
            return "no_newly_opened_games", []

        # Record per-game provenance (covers partial production and partial final_refresh retries).
        prod_sources = {
            tag: {
                "snapshot": g["snapshot_name"],
                "manifest_sha256": g["manifest_sha256"],
                "created_at": g["manifest_created_at"].isoformat(),
            }
            for tag, g in sorted(prod_games.items())
        }
        sup_sources = {
            tag: {
                "snapshot": sup_games[tag]["snapshot_name"],
                "manifest_sha256": sup_games[tag]["manifest_sha256"],
                "created_at": sup_games[tag]["manifest_created_at"].isoformat(),
            }
            for tag in sorted(selected["eligible_tags"])
            if tag in sup_games
        }
        primary_prod_name = (
            Path(production_snapshot).name
            if production_snapshot is not None
            else next(iter(prod_sources.values()))["snapshot"]
        )
        primary_prod_info = (
            _manifest_info(production_snapshot, target_date=target_date, expected_role="production")
            if production_snapshot is not None
            else None
        )
        primary_prod_sha = (
            primary_prod_info[1]
            if primary_prod_info is not None
            else next(iter(prod_sources.values()))["manifest_sha256"]
        )
        primary_sup_name = Path(supplement_snapshot).name
        primary_sup_sha = sup_sha
        # If every pick came from one earlier partial final_refresh snapshot, point top-level metadata there.
        pick_snaps = {(p.get("supplement_snapshot"), p.get("supplement_manifest_sha256")) for p in selected["picks"]}
        if len(pick_snaps) == 1:
            only_name, only_sha = next(iter(pick_snaps))
            if only_name and only_sha:
                primary_sup_name, primary_sup_sha = only_name, only_sha

        payload = {
            "schema_version": SCHEMA_VERSION,
            "rule": MORNING_RULE,
            "slot": MORNING_SLOT,
            "target_date": target_date,
            "created_at": decision_now.isoformat(),
            "production_snapshot": primary_prod_name,
            "production_manifest_sha256": primary_prod_sha,
            "production_sources": prod_sources,
            "supplement_snapshot": primary_sup_name,
            "supplement_manifest_sha256": primary_sup_sha,
            "supplement_sources": sup_sources,
            "daily_limit": DAILY_LIMIT,
            "production_pick_count": len(selected["production_picks"]),
            "production_pick_tags": selected["production_pick_tags"],
            "eligible_game_tags": selected["eligible_tags"],
            "skipped_had_ou_at_production": selected["skipped_had_ou"],
            "skipped_started_games": selected["skipped_started"],
            "skipped_invalid_games": selected["skipped_invalid"],
            "excluded_v2_games": [
                {"game_tag": (e.get("pick") or {}).get("game_tag"), "reason": e.get("reason")}
                for e in selected["excluded_v2"]
            ],
            "picks": selected["picks"],
        }
        if not _write_once(out_path, payload):
            return "already_supplemented", []
        _write_atomic(folder / NOTIFY_FILE, {
            "supplement_snapshot": primary_sup_name,
            "notify_status": "skipped_empty" if not selected["picks"] else "pending",
            "deploy_status": "skipped_empty" if not selected["picks"] else "pending",
            "picks_count": len(selected["picks"]),
            "updated_at": decision_now.isoformat(),
        })
        return ("supplemented" if selected["picks"] else "supplemented_empty"), selected["picks"]


def _resolve_snapshot_dir(folder: Path, snap_root: Path, name: object) -> Path | None:
    if not isinstance(name, str) or not name or "/" in name or "\\" in name:
        return None
    snap = Path(folder) / "_prediction_snapshots" / name
    try:
        if not snap.resolve().is_relative_to(snap_root):
            return None
    except OSError:
        return None
    return snap if snap.is_dir() else None


def load_verified_supplement(
    folder: Path,
    target_date: str,
    firewall: Callable[..., tuple[bool, Any]],
    *,
    production_pick_tags: Iterable[str] = (),
    excluded_tags: Iterable[str] = (),
    daily_limit: int = DAILY_LIMIT,
) -> list[tuple[dict[str, Any], str, Path, dict[str, Any], str]]:
    """Verify and load frozen morning supplement picks for dashboard tracking / delivery retry.

    Returns rows shaped like ``day_picks`` in ``services.nba_tracking``:
    ``(pick, game_tag, report_path, odds_dict, published_at_iso)``.
    """
    if target_date < MORNING_START_DATE:
        return []
    folder = Path(folder)
    path = folder / MORNING_FILE
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") not in (1, SCHEMA_VERSION)
        or payload.get("rule") != MORNING_RULE
        or payload.get("slot") != MORNING_SLOT
        or payload.get("target_date") != target_date
    ):
        return []
    created = _parse_dt(payload.get("created_at"))
    if created is None or created > datetime.now(timezone.utc) or not _is_in_morning_slot(created):
        return []
    raw_picks = payload.get("picks")
    if not isinstance(raw_picks, list) or not raw_picks:
        return []

    snap_root = (folder / "_prediction_snapshots").resolve()
    prod_sources = payload.get("production_sources") if isinstance(payload.get("production_sources"), dict) else {}
    sup_sources = payload.get("supplement_sources") if isinstance(payload.get("supplement_sources"), dict) else {}
    default_prod_name = payload.get("production_snapshot")
    default_prod_sha = payload.get("production_manifest_sha256")
    default_sup_name = payload.get("supplement_snapshot")
    default_sup_sha = payload.get("supplement_manifest_sha256")

    # Recompute the true first valid production snapshot per game (including partial).
    first_prod_games = collect_first_production_games(folder, target_date, firewall, max_time=created)
    if not first_prod_games:
        return []
    true_prod_picks = _production_picks_from_games(first_prod_games)
    prod_tags_set = set(production_pick_tags) | {p["game_tag"] for p in true_prod_picks}
    excluded_set = set(excluded_tags)
    remaining = max(0, daily_limit - len(prod_tags_set))
    if remaining == 0:
        return []

    # Also detect earlier morning-window final_refresh snapshots so a later retry cannot bypass first-seen price.
    morning_start = _morning_window_start(target_date)
    all_morning_snaps = _list_role_snapshots(
        folder, target_date=target_date, expected_role="final_refresh", max_time=created,
    )

    out: list[tuple[dict[str, Any], str, Path, dict[str, Any], str]] = []
    seen: set[str] = set()
    published_iso = created.isoformat()

    for raw in raw_picks:
        if len(out) >= remaining:
            break
        if not _valid_pick(raw):
            continue
        tag = raw.get("game_tag")
        if (
            not _is_valid_tag(tag)
            or tag in seen
            or tag in prod_tags_set
            or tag in excluded_set
        ):
            continue

        # 1. Verify against the TRUE first valid production snapshot for this game.
        prod_game = first_prod_games.get(tag)
        if prod_game is None or not had_no_ou_at_production(prod_game["odds"], prod_game["sidecar"]):
            continue
        recorded_prod = prod_sources.get(tag) if tag in prod_sources else None
        if isinstance(recorded_prod, dict):
            if (
                recorded_prod.get("snapshot") != prod_game["snapshot_name"]
                or recorded_prod.get("manifest_sha256") != prod_game["manifest_sha256"]
            ):
                continue
        elif payload.get("schema_version") == 1:
            if (
                default_prod_name != prod_game["snapshot_name"]
                or default_prod_sha != prod_game["manifest_sha256"]
            ):
                continue
        else:
            continue

        # 2. Verify against the frozen supplement snapshot for this game.
        recorded_sup = sup_sources.get(tag) if tag in sup_sources else None
        sup_name = (
            raw.get("supplement_snapshot")
            or (recorded_sup.get("snapshot") if isinstance(recorded_sup, dict) else None)
            or default_sup_name
        )
        sup_sha_expected = (
            raw.get("supplement_manifest_sha256")
            or (recorded_sup.get("manifest_sha256") if isinstance(recorded_sup, dict) else None)
            or default_sup_sha
        )
        sup_snap = _resolve_snapshot_dir(folder, snap_root, sup_name)
        if sup_snap is None:
            continue
        sup_info = _manifest_info(sup_snap, target_date=target_date, expected_role="final_refresh")
        if sup_info is None:
            continue
        sup_manifest, sup_sha, sup_files, sup_captured = sup_info
        if sup_sha != sup_sha_expected or tag in set(sup_manifest.get("blocked_game_tags") or []):
            continue
        sup_game = _verified_game_files(
            sup_snap, sup_files, tag, sup_captured, firewall,
            manifest_sha256=sup_sha, target_date=target_date,
        )
        if sup_game is None or _ou_pair_count(sup_game["odds"]) == 0:
            continue

        # Reject if an earlier morning-window final_refresh snapshot already had eligible O/U lines for this game.
        earlier_exists = False
        if morning_start is not None:
            for m_path, m_manifest, m_sha, m_files, m_captured in all_morning_snaps:
                if m_captured < morning_start:
                    continue
                if (m_captured, m_path.name) >= (sup_captured, sup_snap.name):
                    break
                if tag in set(m_manifest.get("blocked_game_tags") or []):
                    continue
                m_game = _verified_game_files(
                    m_path, m_files, tag, m_captured, firewall,
                    manifest_sha256=m_sha, target_date=target_date,
                )
                if m_game is not None and _ou_pair_count(m_game["odds"]) > 0 and m_game["odds_captured_at"] <= m_captured:
                    earlier_exists = True
                    break
        if earlier_exists:
            continue

        # 3. Verify odds_captured_at_utc, identity consistency, monotonic timestamps, and >=30 min pre-tip.
        if raw.get("odds_captured_at_utc") is not None:
            rec_cap = _parse_dt(raw.get("odds_captured_at_utc"))
            if rec_cap is None or rec_cap != sup_game["odds_captured_at"]:
                continue
        ok, _ = _timestamps_valid_for_supplement(
            prod_game, sup_game, tag=tag, decision_at=created, event_starts=None,
        )
        if not ok:
            continue

        # 4. Verify pick matches raw Sportsbet player_props_two_way and immutable sidecar.
        if not _pick_matches_sportsbet_odds(raw, sup_game["odds"]):
            continue
        sidecar_featured = sup_game["sidecar"].get("featured") or []
        if not any(_valid_pick(p) and _pick_identity(p) == _pick_identity(raw) for p in sidecar_featured):
            continue
        clean = {**raw, "rule": MORNING_RULE, "slot": MORNING_SLOT, "game_tag": tag}
        seen.add(tag)
        out.append((clean, tag, sup_game["report"], sup_game["odds"], published_iso))

    return out


def pending_delivery(
    folder: Path,
    target_date: str,
    firewall: Callable[..., tuple[bool, Any]],
) -> tuple[str | None, list[dict[str, Any]], bool, bool]:
    """Return ``(frozen_snapshot_name, picks, need_deploy, need_notify)`` for retry.

    Reads strictly from the immutable frozen file; never re-selects picks.
    """
    folder = Path(folder)
    out_path = folder / MORNING_FILE
    if target_date < MORNING_START_DATE or not out_path.is_file():
        return None, [], False, False
    try:
        payload = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, [], False, False
    if not isinstance(payload, dict) or not (payload.get("picks") or []):
        return None, [], False, False
    state = read_notify_state(folder)
    need_deploy = state.get("deploy_status") not in ("ok", "disabled", "skipped_empty")
    need_notify = state.get("notify_status") not in ("sent", "duplicate_skipped", "skipped_empty")
    if not need_deploy and not need_notify:
        return None, [], False, False
    rows = load_verified_supplement(folder, target_date, firewall)
    if not rows:
        return None, [], False, False
    picks = [row[0] for row in rows]
    snap_name = str(payload.get("supplement_snapshot") or state.get("supplement_snapshot") or "frozen")
    return snap_name, picks, need_deploy, need_notify
