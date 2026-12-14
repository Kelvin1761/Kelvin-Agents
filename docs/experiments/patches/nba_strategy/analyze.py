#!/usr/bin/env python3
"""NBA 精選緩衝＋穩膽 vs Value 策略分析腳本（純讀 ~/WongChoiData）。

切分原則（嚴格防洩漏）：
  - 賽日 <= dev_until（預設 2026-12-07）= dev，計所有表現、校準、回撤、功效與 95% bootstrap CI。
  - 賽日 >  dev_until（>= 2026-12-08）= holdout 保留期，只數樣本量，絕不計算或讀取任何表現指標。

輸出（寫入 --out）：
  - JSON：完整結構化數據（無 NaN/Inf）。
  - Markdown：港式中文分析報告，涵蓋 A–E 全部表格與方法說明。

用法：
  python3 docs/experiments/patches/nba_strategy/analyze.py --out docs/experiments/patches/nba_strategy/out
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import itertools
import json
import math
from pathlib import Path
import random
import re
import sys
from typing import Any, Callable, Iterable, Mapping

REPO = Path(__file__).resolve().parents[4]
DEFAULT_DATA_ROOT = Path.home() / "WongChoiData"
DEFAULT_DEV_UNTIL = "2026-12-07"
DEFAULT_SEED = 20261214
DEFAULT_DRAWS = 2000
FEATURED_START_DATE = "2026-11-11"

STAT_ORDER = ("pts", "reb", "ast", "fg3m")
STAT_UPPER = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "FG3M"}
STAT_LABELS = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "3PM"}
STAT_MAP = {
    "pts": "pts", "points": "pts",
    "reb": "reb", "rebounds": "reb",
    "ast": "ast", "assists": "ast",
    "fg3m": "fg3m", "3pm": "fg3m", "threes": "fg3m", "threes_made": "fg3m",
}

BUFFER_BUCKETS = ("<0.5", "0.5–1", "1–2", "2–3", "≥3")
ODDS_BANDS = ("<1.5", "1.5–1.8", "1.8–2.2", "2.2–3", ">3")
EDGE_BUCKETS = ("<-5pp", "-5–0pp", "0–3pp", "3–5pp", "5–10pp", "≥10pp")

TARGET_ROI_DIFF = 0.05
Z_ALPHA_TWO_SIDED = 1.959963984540054
Z_ALPHA_ONE_SIDED = 1.6448536269514722
Z_BETA_80 = 0.8416212335729143
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# ── repo imports (lazy, pure read-only) ─────────────────────────────────────

def _ensure_paths() -> None:
    for entry in (
        REPO / "Horse_Racing_Dashboard" / "backend",
        REPO / ".agents" / "skills" / "nba",
        REPO / ".agents" / "skills" / "nba" / "nba_daily_auto",
    ):
        text = str(entry)
        if text not in sys.path:
            sys.path.insert(0, text)


def _load_repo_helpers() -> dict[str, Any]:
    _ensure_paths()
    from services.multisport_exporter import nba_publication_firewall, nba_report_sidecar
    from services.nba_published_analysis import verified_published_reports
    from services.nba_tracking import _valid_pick
    from nba_engine import model as nba_model
    from nba_engine.featured import daily_top
    from nba_identity import player_name_key
    import nba_featured_availability as featured_availability
    import nba_market_ledger as market_ledger

    return {
        "verified_published_reports": verified_published_reports,
        "firewall": nba_publication_firewall,
        "report_sidecar": nba_report_sidecar,
        "valid_pick": _valid_pick,
        "nba_model": nba_model,
        "daily_top": daily_top,
        "player_name_key": player_name_key,
        "featured_availability": featured_availability,
        "devig_two_way": market_ledger.devig_two_way_proportional,
    }


# ── basic helpers ───────────────────────────────────────────────────────────

def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _float_or_none(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _norm_market(value: Any) -> str | None:
    if value is None:
        return None
    return STAT_MAP.get(str(value).strip().lower())


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None and parsed.utcoffset() is not None else None


def _verified_settlement(row: Mapping[str, Any], *, now: datetime) -> bool:
    settled = _parse_iso(row.get("settled_at"))
    if settled is None or settled > now:
        return False
    if SHA256_RE.match(str(row.get("results_sha256") or "")) is None:
        return False
    return row.get("outcome") == "void" or _is_num(row.get("actual"))


def _round_opt(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _sample_sd(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(max(var, 0.0))


def _buffer_bucket(buf: float | None) -> str:
    if buf is None:
        return "missing"
    if buf < 0.5:
        return "<0.5"
    if buf < 1.0:
        return "0.5–1"
    if buf < 2.0:
        return "1–2"
    if buf < 3.0:
        return "2–3"
    return "≥3"


def _odds_band(odds: float) -> str:
    if odds < 1.5:
        return "<1.5"
    if odds < 1.8:
        return "1.5–1.8"
    if odds < 2.2:
        return "1.8–2.2"
    if odds <= 3.0:
        return "2.2–3"
    return ">3"


def _edge_bucket(edge: float) -> str:
    if edge < -0.05:
        return "<-5pp"
    if edge < 0.0:
        return "-5–0pp"
    if edge < 0.03:
        return "0–3pp"
    if edge < 0.05:
        return "3–5pp"
    if edge < 0.10:
        return "5–10pp"
    return "≥10pp"


# ── day-cluster bootstrap ───────────────────────────────────────────────────

def bootstrap_ratio(
    rows: list[dict[str, Any]],
    num_fn: Callable[[dict[str, Any]], float],
    den_fn: Callable[[dict[str, Any]], float] | None = None,
    *,
    seed: int = DEFAULT_SEED,
    draws: int = DEFAULT_DRAWS,
) -> dict[str, Any]:
    """Day-cluster percentile bootstrap for sum(num_fn) / sum(den_fn)."""
    by_day: dict[str, list[float]] = {}
    for row in rows:
        day = row["day"]
        entry = by_day.get(day)
        num = float(num_fn(row))
        den = 1.0 if den_fn is None else float(den_fn(row))
        if entry is None:
            by_day[day] = [num, den]
        else:
            entry[0] += num
            entry[1] += den

    if not by_day:
        return {"value": None, "ci95": [None, None], "se_boot": None, "days": 0}

    days = sorted(by_day)
    pairs = [(by_day[d][0], by_day[d][1]) for d in days]
    total_num = sum(p[0] for p in pairs)
    total_den = sum(p[1] for p in pairs)
    if total_den <= 0:
        return {"value": None, "ci95": [None, None], "se_boot": None, "days": len(days)}
    point = total_num / total_den

    if len(pairs) == 1:
        return {"value": point, "ci95": [point, point], "se_boot": 0.0, "days": 1}

    rng = random.Random(seed)
    n_days = len(pairs)
    samples: list[float] = []
    for _ in range(draws):
        s_num = 0.0
        s_den = 0.0
        for _ in range(n_days):
            pn, pd = pairs[rng.randrange(n_days)]
            s_num += pn
            s_den += pd
        if s_den > 0:
            samples.append(s_num / s_den)

    if not samples:
        return {"value": point, "ci95": [None, None], "se_boot": None, "days": n_days}

    samples.sort()
    lo_idx = int(0.025 * len(samples))
    hi_idx = min(len(samples) - 1, max(0, int(0.975 * len(samples)) - 1))
    return {
        "value": point,
        "ci95": [samples[lo_idx], samples[hi_idx]],
        "se_boot": _sample_sd(samples),
        "days": n_days,
    }


def _streak_and_drawdown(ordered_rows: list[dict[str, Any]]) -> tuple[int, float, float]:
    """Return (max_losing_streak, max_drawdown_bet_level, max_drawdown_day_level)."""
    cur_streak = 0
    max_streak = 0
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    daily_pnl: dict[str, float] = defaultdict(float)
    for row in ordered_rows:
        if row["won"]:
            cur_streak = 0
        else:
            cur_streak += 1
            if cur_streak > max_streak:
                max_streak = cur_streak
        pnl = float(row["profit"])
        cum += pnl
        if cum > peak:
            peak = cum
        dd = peak - cum
        if dd > max_dd:
            max_dd = dd
        daily_pnl[row["day"]] += pnl

    day_cum = 0.0
    day_peak = 0.0
    day_max_dd = 0.0
    for day in sorted(daily_pnl):
        day_cum += daily_pnl[day]
        if day_cum > day_peak:
            day_peak = day_cum
        dd = day_peak - day_cum
        if dd > day_max_dd:
            day_max_dd = dd
    return max_streak, max_dd, day_max_dd


def bootstrap_path_metrics(
    ordered_rows: list[dict[str, Any]],
    *,
    seed: int = DEFAULT_SEED,
    draws: int = DEFAULT_DRAWS,
) -> dict[str, Any]:
    """Day-block bootstrap for max losing streak and max drawdown."""
    by_day: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    for row in ordered_rows:
        by_day[row["day"]].append((bool(row["won"]), float(row["profit"])))
    if not by_day:
        return {
            "max_losing_streak": 0, "max_losing_streak_ci95": [None, None],
            "max_drawdown": 0.0, "max_drawdown_ci95": [None, None],
            "max_drawdown_daily": 0.0,
        }
    streak, max_dd, day_dd = _streak_and_drawdown(ordered_rows)
    days = sorted(by_day)
    blocks = [by_day[d] for d in days]
    n_days = len(blocks)
    if n_days == 1:
        return {
            "max_losing_streak": streak, "max_losing_streak_ci95": [streak, streak],
            "max_drawdown": round(max_dd, 4), "max_drawdown_ci95": [round(max_dd, 4), round(max_dd, 4)],
            "max_drawdown_daily": round(day_dd, 4),
        }

    rng = random.Random(seed)
    streaks: list[int] = []
    dds: list[float] = []
    for _ in range(draws):
        cur_s = 0
        max_s = 0
        cum = 0.0
        peak = 0.0
        dd_max = 0.0
        for _ in range(n_days):
            for won, pnl in blocks[rng.randrange(n_days)]:
                if won:
                    cur_s = 0
                else:
                    cur_s += 1
                    if cur_s > max_s:
                        max_s = cur_s
                cum += pnl
                if cum > peak:
                    peak = cum
                dd = peak - cum
                if dd > dd_max:
                    dd_max = dd
        streaks.append(max_s)
        dds.append(dd_max)

    streaks.sort()
    dds.sort()
    lo = int(0.025 * draws)
    hi = min(draws - 1, max(0, int(0.975 * draws) - 1))
    return {
        "max_losing_streak": streak,
        "max_losing_streak_ci95": [streaks[lo], streaks[hi]],
        "max_drawdown": round(max_dd, 4),
        "max_drawdown_ci95": [round(dds[lo], 4), round(dds[hi], 4)],
        "max_drawdown_daily": round(day_dd, 4),
    }


# ── projection extraction & NB reference SD ─────────────────────────────────

def _nb_sd_for(nba_model: Any, market: str, mu: float) -> float | None:
    stat_upper = STAT_UPPER.get(market)
    if stat_upper is None or not _is_num(mu) or mu <= 0:
        return None
    s = nba_model.config()["season_rate"]
    base_k = float(s["dispersion_k"][stat_upper])
    scale, power = s["dispersion"][stat_upper]
    ref = float(s["dispersion_ref"][stat_upper])
    k = base_k * float(scale) * (max(float(mu), 0.3) / ref) ** float(power)
    if k <= 0:
        return None
    return math.sqrt(float(mu) + (float(mu) ** 2) / k)


def _nb_ref_sd(nba_model: Any, market: str) -> float:
    stat_upper = STAT_UPPER[market]
    ref = float(nba_model.config()["season_rate"]["dispersion_ref"][stat_upper])
    sd = _nb_sd_for(nba_model, market, ref)
    return float(sd) if sd is not None else 1.0


def _active_minutes_ratio(leg: Mapping[str, Any] | None) -> float | None:
    """Match nba_tracking._why and static_template.html nbaAdjExpect."""
    if not isinstance(leg, Mapping):
        return None
    identity = str(leg.get("probability_model_id") or "")
    candidates: tuple[str, ...]
    if identity.startswith("nba_engine:ms2m3:"):
        candidates = ("minutes_ratio_m3", "minutes_ratio_m2", "minutes_ratio")
    elif identity.startswith("nba_engine:ms2m2:"):
        candidates = ("minutes_ratio_m2", "minutes_ratio")
    elif identity.startswith("nba_engine:ms2:"):
        candidates = ("minutes_ratio",)
    else:
        return None
    for key in candidates:
        val = leg.get(key)
        if _is_num(val) and float(val) > 0:
            return float(val)
    return None


def _extract_featured_projection(
    report_path: Path,
    tag: str,
    pick: Mapping[str, Any],
    sidecar: Mapping[str, Any],
    package_cache: dict[Path, dict[str, Any] | None],
    helpers: Mapping[str, Any],
) -> tuple[float | None, str, float | None, float | None]:
    """Return (projection, source, base_mu, minutes_ratio) strictly from pre-tip snapshot."""
    market = _norm_market(pick.get("market"))
    if market is None:
        return None, "missing", None, None
    ou_line = _float_or_none(pick.get("ou_line"))
    milestone_line = _float_or_none(pick.get("milestone_line"))
    if milestone_line is None and ou_line is not None:
        milestone_line = float(math.ceil(ou_line))

    matched_leg: Mapping[str, Any] | None = None
    for leg in sidecar.get("legs") or []:
        if not isinstance(leg, Mapping):
            continue
        if (
            leg.get("player") == pick.get("player")
            and _norm_market(leg.get("market")) == market
            and milestone_line is not None
            and _is_num(leg.get("line"))
            and abs(float(leg["line"]) - milestone_line) < 1e-6
        ):
            matched_leg = leg
            break

    ratio = _active_minutes_ratio(matched_leg)
    explain = (matched_leg or {}).get("explain")
    expect = explain.get("expect") if isinstance(explain, Mapping) else None
    if isinstance(expect, Mapping) and _is_num(expect.get("mu")):
        base_mu = float(expect["mu"])
        proj = base_mu * ratio if ratio is not None else base_mu
        return proj, "sidecar_expect", base_mu, ratio

    # Fallback for older snapshots before explain.expect was persisted in sidecar:
    # reconstruct from the exact same frozen pre-tip nba_game_data_<tag>.json.
    pkg_path = report_path.parent / f"nba_game_data_{tag}.json"
    if pkg_path not in package_cache:
        try:
            data = json.loads(pkg_path.read_text(encoding="utf-8"))
            package_cache[pkg_path] = data if isinstance(data, dict) else None
        except (OSError, ValueError):
            package_cache[pkg_path] = None
    package = package_cache[pkg_path]
    if not isinstance(package, Mapping):
        return None, "missing", None, ratio

    players_by_team = package.get("players") or {}
    if not isinstance(players_by_team, Mapping):
        return None, "missing", None, ratio

    name_key = helpers["player_name_key"]
    target_key = name_key(str(pick.get("player") or ""))
    team_order = []
    if pick.get("team") and pick["team"] in players_by_team:
        team_order.append(pick["team"])
    for t in players_by_team:
        if t not in team_order:
            team_order.append(t)

    found_team: str | None = None
    found_player: Mapping[str, Any] | None = None
    for t in team_order:
        roster = players_by_team.get(t) or []
        matches = [p for p in roster if isinstance(p, Mapping) and name_key(str(p.get("name") or "")) == target_key]
        if len(matches) == 1:
            found_team = t
            found_player = matches[0]
            break

    if found_player is None or not found_team:
        return None, "missing", None, ratio

    season = (package.get("meta") or {}).get("roster_season")
    opp_ctx = (package.get("opponent_context") or {}).get(found_team)
    gamelog = found_player.get("gamelog") or {}
    fit = helpers["nba_model"].season_fit(
        gamelog.get("season_log"),
        STAT_UPPER[market],
        opp_ctx,
        season,
        found_team,
    )
    if isinstance(fit, Mapping) and _is_num(fit.get("mu")):
        base_mu = float(fit["mu"])
        proj = base_mu * ratio if ratio is not None else base_mu
        return proj, "reconstructed_season_fit", base_mu, ratio

    return None, "missing", None, ratio


# ── data loading ────────────────────────────────────────────────────────────

def _read_day_settlements_and_exclusions(
    ledger_root: Path,
    day: str,
    *,
    now: datetime,
) -> tuple[dict[tuple[str, str, str], dict[str, Any]], set[str | None]]:
    """Stream one ledger day for verified player-market actuals and no_prediction exclusions."""
    actuals: dict[tuple[str, str, str], dict[str, Any]] = {}
    excluded: set[str | None] = set()
    path = ledger_root / "ledger" / f"{day}.jsonl"
    if not path.is_file():
        return actuals, excluded
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if '"settlement"' not in line and '"no_prediction"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("target_date") != day:
                continue
            kind = row.get("row_type")
            if kind == "no_prediction":
                excluded.add(row.get("game_tag"))
            elif (
                kind == "settlement"
                and row.get("outcome") in {"hit", "miss", "void"}
                and _verified_settlement(row, now=now)
            ):
                market = _norm_market(row.get("market"))
                tag = row.get("game_tag")
                player = row.get("player")
                if market and tag and player:
                    actuals.setdefault((tag, player, market), row)
    return actuals, excluded


def load_featured_data(
    analysis_roots: list[Path],
    ledger_root: Path,
    *,
    dev_until: str,
    helpers: Mapping[str, Any],
    firewall: Callable[..., tuple[bool | None, list[str]]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Load featured picks identically to nba_tracking (read-only), enforcing dev/holdout split."""
    now = now or datetime.now(timezone.utc)
    fw = firewall or helpers["firewall"]
    verified_reports = helpers["verified_published_reports"]
    report_sidecar = helpers["report_sidecar"]
    valid_pick = helpers["valid_pick"]
    daily_top = helpers["daily_top"]
    availability = helpers["featured_availability"]

    folders: dict[str, list[Path]] = defaultdict(list)
    for root in analysis_roots:
        if not root.is_dir():
            continue
        for folder in sorted(root.glob("????-??-?? NBA Analysis*")):
            if not folder.is_dir():
                continue
            day = folder.name[:10]
            try:
                datetime.strptime(day, "%Y-%m-%d")
            except ValueError:
                continue
            if day >= FEATURED_START_DATE:
                folders[day].append(folder)

    dev_settled: list[dict[str, Any]] = []
    dev_counts = {
        "featured_total": 0, "featured_settled": 0, "featured_void": 0, "featured_pending": 0,
        "featured_days": 0,
        "featured_projection_sources": {"sidecar_expect": 0, "reconstructed_season_fit": 0, "missing": 0},
    }
    holdout_counts = {
        "featured_total": 0, "featured_settled": 0, "featured_void": 0, "featured_pending": 0,
        "featured_days": 0,
        "featured_by_market": {m: 0 for m in STAT_ORDER},
        "featured_by_side": {"over": 0, "under": 0},
    }
    dev_days_seen: set[str] = set()
    holdout_days_seen: set[str] = set()
    package_cache: dict[Path, dict[str, Any] | None] = {}

    for day, sources in sorted(folders.items()):
        actuals, excluded = _read_day_settlements_and_exclusions(ledger_root, day, now=now)
        if None in excluded:
            continue

        publications = []
        for folder in sources:
            publications.extend(verified_reports(folder, day, fw, all_publications=True))

        featured_seen: set[str] = set()
        day_picks: list[tuple[dict[str, Any], str, Path, dict[str, Any], dict[str, Any], str]] = []
        for tag, report, odds_path, published in sorted(
            publications,
            key=lambda r: (datetime.fromisoformat(r[3].replace("Z", "+00:00")), str(r[1])),
        ):
            if tag in excluded or tag in featured_seen:
                continue
            try:
                sidecar = report_sidecar(report)
                if not sidecar:
                    continue
                odds = json.loads(odds_path.read_text(encoding="utf-8"))
                featured_seen.add(tag)
                for pick in sidecar.get("featured") or []:
                    if valid_pick(pick):
                        day_picks.append((pick, tag, report, odds, sidecar, published))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue

        if not day_picks:
            continue

        pulled = availability.withdrawn(sources)
        by_tag = {tag: (report, odds, sidecar, published) for _, tag, report, odds, sidecar, published in day_picks}
        selected = daily_top([{**p, "game_tag": tag} for p, tag, *_ in day_picks])
        is_dev = day <= dev_until

        for pick in selected:
            tag = pick["game_tag"]
            report, odds, sidecar, published = by_tag[tag]
            market = _norm_market(pick.get("market")) or str(pick.get("market") or "").lower()
            side = pick["side"]
            ou_line = float(pick["ou_line"])
            price = float(pick["price"])

            row = actuals.get((tag, pick["player"], market), {})
            gone = pulled.get(tag) if availability.matches(pulled.get(tag), pick) else None

            if not is_dev:
                # Holdout: count sample status ONLY. Never inspect win/loss/actual/profit.
                holdout_counts["featured_total"] += 1
                holdout_days_seen.add(day)
                if market in holdout_counts["featured_by_market"]:
                    holdout_counts["featured_by_market"][market] += 1
                if side in holdout_counts["featured_by_side"]:
                    holdout_counts["featured_by_side"][side] += 1
                if gone or row.get("outcome") == "void":
                    holdout_counts["featured_void"] += 1
                elif _is_num(row.get("actual")):
                    holdout_counts["featured_settled"] += 1
                else:
                    holdout_counts["featured_pending"] += 1
                continue

            # Dev split: full settlement & projection enrichment.
            dev_counts["featured_total"] += 1
            if gone or row.get("outcome") == "void":
                dev_counts["featured_void"] += 1
                continue
            if not _is_num(row.get("actual")):
                dev_counts["featured_pending"] += 1
                continue

            actual = float(row["actual"])
            won = (actual > ou_line) if side == "over" else (actual < ou_line)
            profit = (price - 1.0) if won else -1.0
            lost_by_1 = (not won) and (abs(actual - ou_line) <= 1.0 + 1e-9)

            proj, proj_src, base_mu, ratio = _extract_featured_projection(
                report, tag, pick, sidecar, package_cache, helpers
            )
            dev_counts["featured_projection_sources"][proj_src] += 1
            signed_buffer = (
                ((proj - ou_line) if side == "over" else (ou_line - proj))
                if proj is not None else None
            )
            nb_sd = _nb_sd_for(helpers["nba_model"], market, proj) if proj is not None else None

            dev_counts["featured_settled"] += 1
            dev_days_seen.add(day)
            dev_settled.append({
                "id": f"nba:{day}:{tag}:featured",
                "day": day,
                "game_tag": tag,
                "start_time_utc": odds.get("event_start_time") or "",
                "published_at": published,
                "player": pick["player"],
                "team": pick.get("team") or "",
                "market": market,
                "side": side,
                "ou_line": ou_line,
                "odds": price,
                "edge": float(pick["edge"]),
                "p_model": _float_or_none(pick.get("p_model")),
                "p_fair": _float_or_none(pick.get("p_fair")),
                "actual": actual,
                "won": won,
                "profit": profit,
                "lost_by_1": lost_by_1,
                "projection": proj,
                "projection_source": proj_src,
                "base_mu": base_mu,
                "minutes_ratio": ratio,
                "signed_buffer": signed_buffer,
                "nb_sd": nb_sd,
            })

    dev_counts["featured_days"] = len(dev_days_seen)
    holdout_counts["featured_days"] = len(holdout_days_seen)
    dev_settled.sort(key=lambda r: (r["day"], r["start_time_utc"], r["game_tag"], r["player"], r["market"]))
    return {
        "dev_settled": dev_settled,
        "dev_counts": dev_counts,
        "holdout_counts": holdout_counts,
        "dev_days": sorted(dev_days_seen),
        "holdout_days": sorted(holdout_days_seen),
    }


def load_ledger_legs(
    ledger_root: Path,
    *,
    dev_until: str,
    helpers: Mapping[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Load deduplicated pre-tip milestone and two-way O/U priced legs from nba_market_ledger."""
    now = now or datetime.now(timezone.utc)
    devig_two_way = helpers["devig_two_way"]
    ledger_dir = ledger_root / "ledger"

    dev_ms_settled: list[dict[str, Any]] = []
    dev_ms_with_voids: list[dict[str, Any]] = []
    dev_ou_settled: list[dict[str, Any]] = []
    dev_ou_with_voids: list[dict[str, Any]] = []

    dev_counts = {
        "milestone_settled": 0, "milestone_void": 0, "milestone_days": 0,
        "ou_two_way_settled": 0, "ou_two_way_void": 0, "ou_two_way_days": 0,
    }
    holdout_counts = {
        "milestone_settled": 0, "milestone_void": 0, "milestone_days": 0,
        "ou_two_way_settled": 0, "ou_two_way_void": 0, "ou_two_way_days": 0,
    }
    dev_ms_days: set[str] = set()
    dev_ou_days: set[str] = set()
    holdout_ms_days: set[str] = set()
    holdout_ou_days: set[str] = set()

    if not ledger_dir.is_dir():
        return {
            "dev_ms_settled": dev_ms_settled,
            "dev_ms_with_voids": dev_ms_with_voids,
            "dev_ou_settled": dev_ou_settled,
            "dev_ou_with_voids": dev_ou_with_voids,
            "dev_counts": dev_counts,
            "holdout_counts": holdout_counts,
            "dev_ms_days": [],
            "dev_ou_days": [],
            "holdout_days": [],
        }

    for path in sorted(ledger_dir.glob("????-??-??.jsonl")):
        day = path.stem
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            continue
        is_dev = day <= dev_until

        excluded: set[str | None] = set()
        settlements_by_leg: dict[tuple[str, str, str, float, str], dict[str, Any]] = {}
        actuals_by_pm: dict[tuple[str, str, str], dict[str, Any]] = {}
        # key -> (rank_tuple, row)
        models: dict[tuple[str, str, str, float, str], tuple[tuple[int, str, str, str], dict[str, Any]]] = {}
        two_way_quotes: dict[tuple[str, str, str, float], list[tuple[datetime, float, float]]] = defaultdict(list)

        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not (
                    '"model_obs"' in line
                    or '"settlement"' in line
                    or '"ou_two_way"' in line
                    or '"no_prediction"' in line
                ):
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or row.get("target_date") != day:
                    continue
                kind = row.get("row_type")
                if kind == "no_prediction":
                    excluded.add(row.get("game_tag"))
                    continue
                if kind == "settlement":
                    if row.get("outcome") in {"hit", "miss", "void"} and _verified_settlement(row, now=now):
                        market = _norm_market(row.get("market"))
                        tag = row.get("game_tag")
                        player = row.get("player")
                        line_val = _float_or_none(row.get("line"))
                        side = row.get("side") or "over"
                        if market and tag and player:
                            actuals_by_pm.setdefault((tag, player, market), row)
                            if line_val is not None:
                                settlements_by_leg.setdefault((tag, player, market, line_val, side), row)
                    continue
                if row.get("season_phase") == "PRESEASON":
                    continue
                if kind == "model_obs":
                    role = row.get("snapshot_role")
                    if role not in {"production", "final_refresh"}:
                        continue
                    if row.get("post_tip") or row.get("late_write") or row.get("tip_unknown"):
                        continue
                    market = _norm_market(row.get("market"))
                    tag = row.get("game_tag")
                    player = row.get("player")
                    line_val = _float_or_none(row.get("line"))
                    price = _float_or_none(row.get("price_at_model"))
                    p_final = _float_or_none(row.get("p_final"))
                    side = row.get("side") or "over"
                    if (
                        not market or not tag or not player
                        or line_val is None or price is None or price <= 1.0
                        or p_final is None or not (0.0 <= p_final <= 1.0)
                    ):
                        continue
                    key = (tag, player, market, line_val, side)
                    rank = (
                        0 if role == "production" else 1,
                        str(row.get("recorded_at") or ""),
                        str(row.get("snapshot_created_at") or ""),
                        str(row.get("snapshot_id") or ""),
                    )
                    prev = models.get(key)
                    if prev is None or rank < prev[0]:
                        models[key] = (rank, row)
                elif kind == "price_obs" and row.get("price_source") == "ou_two_way":
                    if row.get("post_tip") or row.get("late_write") or row.get("tip_unknown"):
                        continue
                    market = _norm_market(row.get("market"))
                    tag = row.get("game_tag")
                    player = row.get("player")
                    ou_line = _float_or_none(row.get("ou_line"))
                    if ou_line is None:
                        raw_line = _float_or_none(row.get("line"))
                        if raw_line is not None and raw_line.is_integer():
                            ou_line = raw_line - 0.5
                    price = _float_or_none(row.get("price"))
                    other = _float_or_none(row.get("complement_price"))
                    captured = _parse_iso(row.get("captured_at"))
                    if (
                        not market or not tag or not player
                        or ou_line is None or ou_line.is_integer()
                        or price is None or other is None or price < 1.01 or other < 1.01
                        or captured is None
                    ):
                        continue
                    over, under = (price, other) if (row.get("side") or "over") == "over" else (other, price)
                    two_way_quotes[(tag, player, market, ou_line)].append((captured, over, under))

        if None in excluded:
            continue

        # 1) Deduplicated milestone legs
        for key in sorted(models):
            tag, player, market, line_val, side = key
            if tag in excluded:
                continue
            _, mrow = models[key]
            s = settlements_by_leg.get(key)
            if s is None:
                continue
            outcome = s.get("outcome")
            y = s.get("y")
            is_void = outcome == "void" or y not in (0, 1)

            if not is_dev:
                # Holdout: sample counts only! Never inspect y/actual/win/loss.
                if is_void:
                    holdout_counts["milestone_void"] += 1
                else:
                    holdout_counts["milestone_settled"] += 1
                    holdout_ms_days.add(day)
                continue

            price = float(mrow["price_at_model"])
            p_final = float(mrow["p_final"])
            p_raw = 1.0 / price
            edge_raw = p_final - p_raw
            entry_base = {
                "day": day,
                "game_tag": tag,
                "tip_off": str(mrow.get("tip_off") or ""),
                "player": player,
                "market": market,
                "line": line_val,
                "side": side,
                "price": price,
                "p_final": p_final,
                "p_market": p_raw,
                "edge": edge_raw,
                "state": "void" if is_void else ("won" if y == 1 else "lost"),
            }
            if is_void:
                dev_counts["milestone_void"] += 1
                dev_ms_with_voids.append(entry_base)
            else:
                won = y == 1
                profit = (price - 1.0) if won else -1.0
                full = {**entry_base, "won": won, "profit": profit, "actual": _float_or_none(s.get("actual"))}
                dev_counts["milestone_settled"] += 1
                dev_ms_days.add(day)
                dev_ms_settled.append(full)
                dev_ms_with_voids.append(full)

        # 2) Deduplicated two-way O/U legs (paired at bet-time <= odds_captured_at)
        for qkey in sorted(two_way_quotes):
            tag, player, market, ou_line = qkey
            if tag in excluded:
                continue
            mkey = (tag, player, market, float(math.ceil(ou_line)), "over")
            entry = models.get(mkey)
            if entry is None:
                continue
            _, mrow = entry
            seen = (
                _parse_iso(mrow.get("odds_captured_at"))
                or _parse_iso(mrow.get("snapshot_created_at"))
                or _parse_iso(mrow.get("recorded_at"))
            )
            if seen is None:
                continue
            usable = [q for q in two_way_quotes[qkey] if q[0] <= seen]
            if not usable:
                continue
            _, over_price, under_price = max(usable, key=lambda q: q[0])

            s = actuals_by_pm.get((tag, player, market)) or settlements_by_leg.get(mkey)
            if s is None:
                continue
            is_void = s.get("outcome") == "void" or not _is_num(s.get("actual"))

            if not is_dev:
                # Holdout: sample counts only (2 sides per O/U line). Never inspect actual/win/loss.
                if is_void:
                    holdout_counts["ou_two_way_void"] += 2
                else:
                    holdout_counts["ou_two_way_settled"] += 2
                    holdout_ou_days.add(day)
                continue

            p_over = float(mrow["p_final"])
            fair_over = devig_two_way(over_price, under_price)
            actual = None if is_void else float(s["actual"])
            for side, price, p_model, p_fair in (
                ("over", over_price, p_over, fair_over),
                ("under", under_price, 1.0 - p_over, 1.0 - fair_over),
            ):
                base = {
                    "day": day,
                    "game_tag": tag,
                    "tip_off": str(mrow.get("tip_off") or ""),
                    "player": player,
                    "market": market,
                    "line": ou_line,
                    "side": side,
                    "price": price,
                    "p_final": p_model,
                    "p_market": p_fair,
                    "edge": p_model - p_fair,
                }
                if is_void:
                    dev_counts["ou_two_way_void"] += 1
                    dev_ou_with_voids.append({**base, "state": "void"})
                else:
                    assert actual is not None
                    won = (actual > ou_line) if side == "over" else (actual < ou_line)
                    profit = (price - 1.0) if won else -1.0
                    full = {
                        **base,
                        "state": "won" if won else "lost",
                        "won": won,
                        "profit": profit,
                        "actual": actual,
                    }
                    dev_counts["ou_two_way_settled"] += 1
                    dev_ou_days.add(day)
                    dev_ou_settled.append(full)
                    dev_ou_with_voids.append(full)

    dev_counts["milestone_days"] = len(dev_ms_days)
    dev_counts["ou_two_way_days"] = len(dev_ou_days)
    holdout_counts["milestone_days"] = len(holdout_ms_days)
    holdout_counts["ou_two_way_days"] = len(holdout_ou_days)
    holdout_all_days = sorted(holdout_ms_days | holdout_ou_days)
    return {
        "dev_ms_settled": dev_ms_settled,
        "dev_ms_with_voids": dev_ms_with_voids,
        "dev_ou_settled": dev_ou_settled,
        "dev_ou_with_voids": dev_ou_with_voids,
        "dev_counts": dev_counts,
        "holdout_counts": holdout_counts,
        "dev_ms_days": sorted(dev_ms_days),
        "dev_ou_days": sorted(dev_ou_days),
        "holdout_days": holdout_all_days,
    }


# ── Section A: Featured buffer & candidate rules & multis ───────────────────

def _featured_cell_metrics(
    rows: list[dict[str, Any]],
    *,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "n": 0, "days": 0, "wins": 0, "losses": 0,
            "hit_rate": None, "hit_rate_ci95": [None, None],
            "avg_odds": None,
            "roi": None, "roi_ci95": [None, None], "roi_se_boot": None,
            "lost_by_1_n": 0,
            "lost_by_1_of_all": None, "lost_by_1_of_all_ci95": [None, None],
            "lost_by_1_of_losses": None, "lost_by_1_of_losses_ci95": [None, None],
            "negative_buffer_n": 0,
        }
    wins = sum(1 for r in rows if r["won"])
    losses = n - wins
    lb1_n = sum(1 for r in rows if r["lost_by_1"])
    neg_buf = sum(1 for r in rows if r["signed_buffer"] is not None and r["signed_buffer"] < 0)

    hit_b = bootstrap_ratio(rows, lambda r: 1.0 if r["won"] else 0.0, seed=seed, draws=draws)
    roi_b = bootstrap_ratio(rows, lambda r: r["profit"], seed=seed, draws=draws)
    lb1_all_b = bootstrap_ratio(rows, lambda r: 1.0 if r["lost_by_1"] else 0.0, seed=seed, draws=draws)
    lb1_loss_b = bootstrap_ratio(
        rows,
        lambda r: 1.0 if r["lost_by_1"] else 0.0,
        lambda r: 0.0 if r["won"] else 1.0,
        seed=seed,
        draws=draws,
    )
    return {
        "n": n,
        "days": hit_b["days"],
        "wins": wins,
        "losses": losses,
        "hit_rate": _round_opt(hit_b["value"]),
        "hit_rate_ci95": [_round_opt(hit_b["ci95"][0]), _round_opt(hit_b["ci95"][1])],
        "avg_odds": _round_opt(sum(r["odds"] for r in rows) / n),
        "roi": _round_opt(roi_b["value"]),
        "roi_ci95": [_round_opt(roi_b["ci95"][0]), _round_opt(roi_b["ci95"][1])],
        "roi_se_boot": _round_opt(roi_b["se_boot"], 6),
        "lost_by_1_n": lb1_n,
        "lost_by_1_of_all": _round_opt(lb1_all_b["value"]),
        "lost_by_1_of_all_ci95": [_round_opt(lb1_all_b["ci95"][0]), _round_opt(lb1_all_b["ci95"][1])],
        "lost_by_1_of_losses": _round_opt(lb1_loss_b["value"]),
        "lost_by_1_of_losses_ci95": [_round_opt(lb1_loss_b["ci95"][0]), _round_opt(lb1_loss_b["ci95"][1])],
        "negative_buffer_n": neg_buf,
    }


def _simulate_cross_game_multis(
    rows: list[dict[str, Any]],
    k: int,
    *,
    mode: str,
    seed: int,
    draws: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Simulate k-leg cross-game independent multis (mode='top_k' or 'all_combos')."""
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_day[r["day"]].append(r)

    tickets: list[dict[str, Any]] = []
    for day in sorted(by_day):
        # Guarantee at most 1 pick per game_tag (featured already enforces this, belt-and-braces).
        best_by_game: dict[str, dict[str, Any]] = {}
        for pick in sorted(by_day[day], key=lambda p: (-p["edge"], p["game_tag"], p["player"])):
            best_by_game.setdefault(pick["game_tag"], pick)
        ordered = sorted(best_by_game.values(), key=lambda p: (-p["edge"], p["game_tag"], p["player"]))
        if len(ordered) < k:
            continue
        combos: Iterable[tuple[dict[str, Any], ...]]
        if mode == "top_k":
            combos = [tuple(ordered[:k])]
        elif mode == "all_combos":
            combos = itertools.combinations(ordered, k)
        else:
            raise ValueError(f"unknown multi mode: {mode}")
        for legs in combos:
            odds = math.prod(leg["odds"] for leg in legs)
            won = all(leg["won"] for leg in legs)
            profit = (odds - 1.0) if won else -1.0
            tickets.append({
                "day": day,
                "odds": odds,
                "won": won,
                "profit": profit,
                "games": [leg["game_tag"] for leg in legs],
            })

    n = len(tickets)
    if n == 0:
        return {
            "n": 0, "days": 0, "wins": 0,
            "hit_rate": None, "hit_rate_ci95": [None, None],
            "avg_odds": None,
            "roi": None, "roi_ci95": [None, None], "roi_se_boot": None,
        }, tickets

    hit_b = bootstrap_ratio(tickets, lambda t: 1.0 if t["won"] else 0.0, seed=seed, draws=draws)
    roi_b = bootstrap_ratio(tickets, lambda t: t["profit"], seed=seed, draws=draws)
    return {
        "n": n,
        "days": hit_b["days"],
        "wins": sum(1 for t in tickets if t["won"]),
        "hit_rate": _round_opt(hit_b["value"]),
        "hit_rate_ci95": [_round_opt(hit_b["ci95"][0]), _round_opt(hit_b["ci95"][1])],
        "avg_odds": _round_opt(sum(t["odds"] for t in tickets) / n),
        "roi": _round_opt(roi_b["value"]),
        "roi_ci95": [_round_opt(roi_b["ci95"][0]), _round_opt(roi_b["ci95"][1])],
        "roi_se_boot": _round_opt(roi_b["se_boot"], 6),
    }, tickets


def compute_section_a(
    dev_featured: list[dict[str, Any]],
    *,
    nba_model: Any,
    seed: int,
    draws: int,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    """Section A: Featured buffer buckets + candidate rules + 2/3-leg multi simulation."""
    with_proj = [r for r in dev_featured if r["signed_buffer"] is not None]

    # Per-stat SD computed strictly on dev.
    stat_sd_info: dict[str, dict[str, Any]] = {}
    stat_sd: dict[str, float] = {}
    actual_sd_map: dict[str, float] = {}
    for stat in STAT_ORDER:
        resids = [r["actual"] - r["projection"] for r in with_proj if r["market"] == stat]
        acts = [r["actual"] for r in dev_featured if r["market"] == stat]
        nb_ref = _nb_ref_sd(nba_model, stat)
        emp_resid_sd = _sample_sd(resids) if len(resids) >= 5 else None
        emp_actual_sd = _sample_sd(acts) if len(acts) >= 2 else None
        if emp_resid_sd is not None and emp_resid_sd > 0:
            sd_used, source = emp_resid_sd, "dev_residual_sd"
        else:
            sd_used, source = nb_ref, "nb_ref_sd_fallback"
        stat_sd[stat] = sd_used
        actual_sd_map[stat] = emp_actual_sd if (emp_actual_sd and emp_actual_sd > 0) else nb_ref
        stat_sd_info[stat] = {
            "sd": _round_opt(sd_used),
            "n_residuals": len(resids),
            "source": source,
            "actual_sd": _round_opt(emp_actual_sd),
            "nb_ref_sd": _round_opt(nb_ref),
        }

    # Marginals & cross-tabs
    bucket_keys = (*BUFFER_BUCKETS, "missing")
    by_buffer = {
        b: _featured_cell_metrics([r for r in dev_featured if _buffer_bucket(r["signed_buffer"]) == b], seed=seed, draws=draws)
        for b in bucket_keys
    }
    by_stat = {
        s: _featured_cell_metrics([r for r in dev_featured if r["market"] == s], seed=seed, draws=draws)
        for s in STAT_ORDER
    }
    by_side = {
        side: _featured_cell_metrics([r for r in dev_featured if r["side"] == side], seed=seed, draws=draws)
        for side in ("over", "under")
    }

    by_buffer_x_stat = []
    for b in bucket_keys:
        for s in STAT_ORDER:
            sub = [r for r in dev_featured if _buffer_bucket(r["signed_buffer"]) == b and r["market"] == s]
            if sub:
                by_buffer_x_stat.append({"buffer": b, "stat": s, **_featured_cell_metrics(sub, seed=seed, draws=draws)})

    by_buffer_x_side = []
    for b in bucket_keys:
        for side in ("over", "under"):
            sub = [r for r in dev_featured if _buffer_bucket(r["signed_buffer"]) == b and r["side"] == side]
            if sub:
                by_buffer_x_side.append({"buffer": b, "side": side, **_featured_cell_metrics(sub, seed=seed, draws=draws)})

    by_buffer_x_stat_x_side = []
    for b in bucket_keys:
        for s in STAT_ORDER:
            for side in ("over", "under"):
                sub = [
                    r for r in dev_featured
                    if _buffer_bucket(r["signed_buffer"]) == b and r["market"] == s and r["side"] == side
                ]
                if sub:
                    by_buffer_x_stat_x_side.append({
                        "buffer": b, "stat": s, "side": side,
                        **_featured_cell_metrics(sub, seed=seed, draws=draws),
                    })

    # Candidate rules
    rule_defs: list[tuple[str, str, Callable[[dict[str, Any]], bool]]] = [
        ("baseline_all", "全部精選（基線）", lambda r: True),
        ("buffer_ge_1", "帶方向緩衝 ≥ 1.0", lambda r: r["signed_buffer"] is not None and r["signed_buffer"] >= 1.0),
        ("buffer_ge_1_5", "帶方向緩衝 ≥ 1.5", lambda r: r["signed_buffer"] is not None and r["signed_buffer"] >= 1.5),
        ("buffer_ge_2", "帶方向緩衝 ≥ 2.0", lambda r: r["signed_buffer"] is not None and r["signed_buffer"] >= 2.0),
        (
            "z_ge_0_5",
            "z ≥ 0.5（用項目殘差 SD）",
            lambda r: r["signed_buffer"] is not None and (r["signed_buffer"] / stat_sd[r["market"]]) >= 0.5,
        ),
        (
            "z_ge_0_5_actual_sd",
            "z ≥ 0.5（敏感度：項目實際值 SD）",
            lambda r: r["signed_buffer"] is not None and (r["signed_buffer"] / actual_sd_map[r["market"]]) >= 0.5,
        ),
        (
            "z_ge_0_5_nb_sd",
            "z ≥ 0.5（敏感度：每注 NB 模型 SD）",
            lambda r: r["signed_buffer"] is not None and r["nb_sd"] is not None and r["nb_sd"] > 0
            and (r["signed_buffer"] / r["nb_sd"]) >= 0.5,
        ),
    ]

    candidate_rules: dict[str, Any] = {}
    rule_rows_for_power: dict[str, list[dict[str, Any]]] = {}
    for key, label, pred in rule_defs:
        subset = [r for r in dev_featured if pred(r)]
        single = _featured_cell_metrics(subset, seed=seed, draws=draws)
        m2_top, m2_top_tickets = _simulate_cross_game_multis(subset, 2, mode="top_k", seed=seed, draws=draws)
        m2_all, _ = _simulate_cross_game_multis(subset, 2, mode="all_combos", seed=seed, draws=draws)
        m3_top, m3_top_tickets = _simulate_cross_game_multis(subset, 3, mode="top_k", seed=seed, draws=draws)
        m3_all, _ = _simulate_cross_game_multis(subset, 3, mode="all_combos", seed=seed, draws=draws)
        candidate_rules[key] = {
            "label": label,
            "single": single,
            "multi_2_top": m2_top,
            "multi_2_all_combos": m2_all,
            "multi_3_top": m3_top,
            "multi_3_all_combos": m3_all,
        }
        rule_rows_for_power[key] = subset
        if key in ("baseline_all", "buffer_ge_1", "buffer_ge_1_5", "buffer_ge_2", "z_ge_0_5"):
            rule_rows_for_power[f"{key}_multi2_top"] = m2_top_tickets
            rule_rows_for_power[f"{key}_multi3_top"] = m3_top_tickets

    section_a = {
        "overall": _featured_cell_metrics(dev_featured, seed=seed, draws=draws),
        "with_projection": _featured_cell_metrics(with_proj, seed=seed, draws=draws),
        "stat_sd_dev": {
            "method": "empirical residual SD(actual - projection) on dev featured (fallback NB ref SD if n < 5)",
            "by_stat": stat_sd_info,
        },
        "by_buffer_bucket": by_buffer,
        "by_stat": by_stat,
        "by_side": by_side,
        "by_buffer_x_stat": by_buffer_x_stat,
        "by_buffer_x_side": by_buffer_x_side,
        "by_buffer_x_stat_x_side": by_buffer_x_stat_x_side,
        "candidate_rules": candidate_rules,
    }
    return section_a, rule_rows_for_power


# ── Section B: All priced legs (Odds band × Edge bucket) ────────────────────

def _priced_cell_metrics(
    rows: list[dict[str, Any]],
    *,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "n": 0, "days": 0,
            "hit_rate": None, "hit_rate_ci95": [None, None],
            "mean_p_final": None,
            "calib_diff": None, "calib_diff_ci95": [None, None],
            "avg_odds": None,
            "roi": None, "roi_ci95": [None, None],
        }
    hit_b = bootstrap_ratio(rows, lambda r: 1.0 if r["won"] else 0.0, seed=seed, draws=draws)
    cal_b = bootstrap_ratio(rows, lambda r: (1.0 if r["won"] else 0.0) - r["p_final"], seed=seed, draws=draws)
    roi_b = bootstrap_ratio(rows, lambda r: r["profit"], seed=seed, draws=draws)
    return {
        "n": n,
        "days": hit_b["days"],
        "hit_rate": _round_opt(hit_b["value"]),
        "hit_rate_ci95": [_round_opt(hit_b["ci95"][0]), _round_opt(hit_b["ci95"][1])],
        "mean_p_final": _round_opt(sum(r["p_final"] for r in rows) / n),
        "calib_diff": _round_opt(cal_b["value"]),
        "calib_diff_ci95": [_round_opt(cal_b["ci95"][0]), _round_opt(cal_b["ci95"][1])],
        "avg_odds": _round_opt(sum(r["price"] for r in rows) / n),
        "roi": _round_opt(roi_b["value"]),
        "roi_ci95": [_round_opt(roi_b["ci95"][0]), _round_opt(roi_b["ci95"][1])],
    }


def _odds_x_edge_table(
    rows: list[dict[str, Any]],
    *,
    note: str,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    by_odds_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_edge_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    grid_rows: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        ob = _odds_band(r["price"])
        eb = _edge_bucket(r["edge"])
        by_odds_rows[ob].append(r)
        by_edge_rows[eb].append(r)
        grid_rows[(ob, eb)].append(r)

    grid = []
    for ob in ODDS_BANDS:
        for eb in EDGE_BUCKETS:
            sub = grid_rows.get((ob, eb), [])
            if sub:
                grid.append({"odds_band": ob, "edge_bucket": eb, **_priced_cell_metrics(sub, seed=seed, draws=draws)})

    return {
        "note": note,
        "overall": _priced_cell_metrics(rows, seed=seed, draws=draws),
        "by_odds_band": {ob: _priced_cell_metrics(by_odds_rows.get(ob, []), seed=seed, draws=draws) for ob in ODDS_BANDS},
        "by_edge_bucket": {eb: _priced_cell_metrics(by_edge_rows.get(eb, []), seed=seed, draws=draws) for eb in EDGE_BUCKETS},
        "grid": grid,
    }


def compute_section_b(
    dev_ou_settled: list[dict[str, Any]],
    dev_ms_settled: list[dict[str, Any]],
    *,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    return {
        "ou_two_way_devigged": _odds_x_edge_table(
            dev_ou_settled,
            note="兩邊大細盤（Over + Under），精確比例去水 edge = p_final − p_fair。",
            seed=seed,
            draws=draws,
        ),
        "milestone_raw_implied": _odds_x_edge_table(
            dev_ms_settled,
            note="全部去重 milestone 腿（單邊 X+，覆蓋 <1.5 至 >3），edge_raw = p_final − 1/price（含抽水，非去水）。",
            seed=seed,
            draws=draws,
        ),
    }


# ── Section C: Daily N selection strategies ─────────────────────────────────

def _strategy_summary(
    ordered_settled: list[dict[str, Any]],
    *,
    target_n: int,
    picked_void_n: int,
    label: str,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    n = len(ordered_settled)
    if n == 0:
        return {
            "label": label,
            "target_n": target_n,
            "picked_void_n": picked_void_n,
            "n": 0, "days": 0, "wins": 0,
            "hit_rate": None, "hit_rate_ci95": [None, None],
            "avg_odds": None,
            "roi": None, "roi_ci95": [None, None], "roi_se_boot": None,
            "max_losing_streak": 0, "max_losing_streak_ci95": [None, None],
            "max_drawdown": 0.0, "max_drawdown_ci95": [None, None],
            "max_drawdown_daily": 0.0,
        }
    hit_b = bootstrap_ratio(ordered_settled, lambda r: 1.0 if r["won"] else 0.0, seed=seed, draws=draws)
    roi_b = bootstrap_ratio(ordered_settled, lambda r: r["profit"], seed=seed, draws=draws)
    path_b = bootstrap_path_metrics(ordered_settled, seed=seed, draws=draws)
    price_key = "odds" if "odds" in ordered_settled[0] else "price"
    return {
        "label": label,
        "target_n": target_n,
        "picked_void_n": picked_void_n,
        "n": n,
        "days": hit_b["days"],
        "wins": sum(1 for r in ordered_settled if r["won"]),
        "hit_rate": _round_opt(hit_b["value"]),
        "hit_rate_ci95": [_round_opt(hit_b["ci95"][0]), _round_opt(hit_b["ci95"][1])],
        "avg_odds": _round_opt(sum(r[price_key] for r in ordered_settled) / n),
        "roi": _round_opt(roi_b["value"]),
        "roi_ci95": [_round_opt(roi_b["ci95"][0]), _round_opt(roi_b["ci95"][1])],
        "roi_se_boot": _round_opt(roi_b["se_boot"], 6),
        **path_b,
    }


def _run_daily_strategies_on_pool(
    pool_with_voids: list[dict[str, Any]],
    daily_n: Mapping[str, int],
    *,
    prefix: str,
    seed: int,
    draws: int,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in pool_with_voids:
        if row["day"] in daily_n:
            by_day[row["day"]].append(row)

    target_total = sum(daily_n.values())
    strategies: list[tuple[str, str, Callable[[dict[str, Any]], bool], Callable[[dict[str, Any]], tuple]]] = [
        (
            "steady_max_p",
            "穩膽（p_final 最高）",
            lambda r: True,
            lambda r: (-r["p_final"], -r["edge"], r["game_tag"], r["player"], r["market"], r["line"], r["side"]),
        ),
        (
            "value_max_edge",
            "Value（edge 最大）",
            lambda r: True,
            lambda r: (-r["edge"], -r["p_final"], r["game_tag"], r["player"], r["market"], r["line"], r["side"]),
        ),
        (
            "value_mid_odds_1_7_2_3",
            "中賠 Value（1.7–2.3 內 edge 最大）",
            lambda r: 1.7 <= r["price"] <= 2.3,
            lambda r: (-r["edge"], -r["p_final"], r["game_tag"], r["player"], r["market"], r["line"], r["side"]),
        ),
        (
            "balanced_edge5_p55_1_7_2_3",
            "平衡（edge≥5pp 且 p≥55% 且 1.7–2.3）",
            lambda r: r["edge"] >= 0.05 and r["p_final"] >= 0.55 and 1.7 <= r["price"] <= 2.3,
            lambda r: (-r["edge"], -r["p_final"], r["game_tag"], r["player"], r["market"], r["line"], r["side"]),
        ),
    ]

    results: dict[str, Any] = {}
    power_rows: dict[str, list[dict[str, Any]]] = {}
    for key, label, filt, rank_fn in strategies:
        picked_settled: list[dict[str, Any]] = []
        void_count = 0
        for day in sorted(daily_n):
            n_pick = daily_n[day]
            if n_pick <= 0:
                continue
            eligible = [r for r in by_day.get(day, []) if filt(r)]
            # At most 1 leg per game (same structural constraint as featured picks).
            best_by_game: dict[str, dict[str, Any]] = {}
            for row in sorted(eligible, key=rank_fn):
                best_by_game.setdefault(row["game_tag"], row)
            chosen = sorted(best_by_game.values(), key=rank_fn)[:n_pick]
            for row in chosen:
                if row.get("state") == "void":
                    void_count += 1
                elif row.get("state") in ("won", "lost"):
                    picked_settled.append(row)
        picked_settled.sort(
            key=lambda r: (r["day"], r.get("tip_off") or "", r["game_tag"], r["player"], r["market"], r["line"], r["side"])
        )
        results[key] = _strategy_summary(
            picked_settled,
            target_n=target_total,
            picked_void_n=void_count,
            label=label,
            seed=seed,
            draws=draws,
        )
        power_rows[f"{prefix}_{key}"] = picked_settled
    return results, power_rows


def compute_section_c(
    dev_featured: list[dict[str, Any]],
    dev_ou_with_voids: list[dict[str, Any]],
    dev_ms_with_voids: list[dict[str, Any]],
    *,
    seed: int,
    draws: int,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    daily_n: dict[str, int] = defaultdict(int)
    for r in dev_featured:
        daily_n[r["day"]] += 1

    ordered_featured = sorted(
        dev_featured,
        key=lambda r: (r["day"], r.get("start_time_utc") or "", r["game_tag"], r["player"], r["market"]),
    )
    baseline = _strategy_summary(
        ordered_featured,
        target_n=len(ordered_featured),
        picked_void_n=0,
        label="現行精選（基線）",
        seed=seed,
        draws=draws,
    )
    ou_res, ou_power = _run_daily_strategies_on_pool(
        dev_ou_with_voids, daily_n, prefix="c_ou", seed=seed, draws=draws
    )
    ms_res, ms_power = _run_daily_strategies_on_pool(
        dev_ms_with_voids, daily_n, prefix="c_ms", seed=seed, draws=draws
    )
    counts = list(daily_n.values())
    section_c = {
        "daily_n_summary": {
            "days": len(daily_n),
            "total_target_n": sum(counts),
            "min_n": min(counts) if counts else 0,
            "max_n": max(counts) if counts else 0,
            "avg_n": _round_opt(sum(counts) / len(counts), 2) if counts else None,
        },
        "baseline_featured": baseline,
        "ou_two_way_devigged": ou_res,
        "milestone_raw_implied": ms_res,
    }
    return section_c, {**ou_power, **ms_power}


# ── Section D: Calibration deciles (p_final vs actual) ──────────────────────

def _calibration_table(
    rows: list[dict[str, Any]],
    *,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "overall": {
                "n": 0, "days": 0, "mean_p": None, "actual_rate": None, "actual_rate_ci95": [None, None],
                "calib_diff": None, "calib_diff_ci95": [None, None], "brier": None, "logloss": None, "ece": None,
            },
            "fixed_deciles": [],
            "quantile_deciles": [],
        }

    eps = 1e-6
    brier = sum((r["p_final"] - (1.0 if r["won"] else 0.0)) ** 2 for r in rows) / n
    logloss = -sum(
        (1.0 if r["won"] else 0.0) * math.log(min(1 - eps, max(eps, r["p_final"])))
        + (0.0 if r["won"] else 1.0) * math.log(1.0 - min(1 - eps, max(eps, r["p_final"])))
        for r in rows
    ) / n
    hit_b = bootstrap_ratio(rows, lambda r: 1.0 if r["won"] else 0.0, seed=seed, draws=draws)
    cal_b = bootstrap_ratio(rows, lambda r: (1.0 if r["won"] else 0.0) - r["p_final"], seed=seed, draws=draws)

    # 1) Fixed 0.1 probability bins: [0.0, 0.1), ..., [0.9, 1.0]
    fixed_bins: list[dict[str, Any]] = []
    ece_num = 0.0
    for idx in range(10):
        lo = idx / 10.0
        hi = (idx + 1) / 10.0
        members = [
            r for r in rows
            if (lo <= r["p_final"] < hi) or (idx == 9 and r["p_final"] == 1.0)
        ]
        if not members:
            continue
        m_hit = bootstrap_ratio(members, lambda r: 1.0 if r["won"] else 0.0, seed=seed, draws=draws)
        m_cal = bootstrap_ratio(members, lambda r: (1.0 if r["won"] else 0.0) - r["p_final"], seed=seed, draws=draws)
        m_roi = bootstrap_ratio(members, lambda r: r["profit"], seed=seed, draws=draws)
        mean_p = sum(r["p_final"] for r in members) / len(members)
        act_rate = float(m_hit["value"])
        ece_num += len(members) * abs(act_rate - mean_p)
        fixed_bins.append({
            "bin": f"{lo:.1f}–{hi:.1f}",
            "p_min": _round_opt(min(r["p_final"] for r in members)),
            "p_max": _round_opt(max(r["p_final"] for r in members)),
            "n": len(members),
            "days": m_hit["days"],
            "mean_p": _round_opt(mean_p),
            "actual_rate": _round_opt(act_rate),
            "actual_rate_ci95": [_round_opt(m_hit["ci95"][0]), _round_opt(m_hit["ci95"][1])],
            "calib_diff": _round_opt(m_cal["value"]),
            "calib_diff_ci95": [_round_opt(m_cal["ci95"][0]), _round_opt(m_cal["ci95"][1])],
            "avg_odds": _round_opt(sum(r["price"] for r in members) / len(members)),
            "roi": _round_opt(m_roi["value"]),
            "roi_ci95": [_round_opt(m_roi["ci95"][0]), _round_opt(m_roi["ci95"][1])],
        })

    # 2) Equal-count quantile deciles (Q1..Q10)
    ordered = sorted(rows, key=lambda r: (r["p_final"], r["day"], r["game_tag"], r["player"], r["market"], r["line"], r["side"]))
    quantile_bins: list[dict[str, Any]] = []
    n_groups = min(10, n)
    for idx in range(n_groups):
        start = (idx * n) // n_groups
        end = ((idx + 1) * n) // n_groups
        members = ordered[start:end]
        if not members:
            continue
        m_hit = bootstrap_ratio(members, lambda r: 1.0 if r["won"] else 0.0, seed=seed, draws=draws)
        m_cal = bootstrap_ratio(members, lambda r: (1.0 if r["won"] else 0.0) - r["p_final"], seed=seed, draws=draws)
        m_roi = bootstrap_ratio(members, lambda r: r["profit"], seed=seed, draws=draws)
        mean_p = sum(r["p_final"] for r in members) / len(members)
        quantile_bins.append({
            "decile": f"D{idx + 1}",
            "p_min": _round_opt(members[0]["p_final"]),
            "p_max": _round_opt(members[-1]["p_final"]),
            "n": len(members),
            "days": m_hit["days"],
            "mean_p": _round_opt(mean_p),
            "actual_rate": _round_opt(m_hit["value"]),
            "actual_rate_ci95": [_round_opt(m_hit["ci95"][0]), _round_opt(m_hit["ci95"][1])],
            "calib_diff": _round_opt(m_cal["value"]),
            "calib_diff_ci95": [_round_opt(m_cal["ci95"][0]), _round_opt(m_cal["ci95"][1])],
            "avg_odds": _round_opt(sum(r["price"] for r in members) / len(members)),
            "roi": _round_opt(m_roi["value"]),
            "roi_ci95": [_round_opt(m_roi["ci95"][0]), _round_opt(m_roi["ci95"][1])],
        })

    return {
        "overall": {
            "n": n,
            "days": hit_b["days"],
            "mean_p": _round_opt(sum(r["p_final"] for r in rows) / n),
            "actual_rate": _round_opt(hit_b["value"]),
            "actual_rate_ci95": [_round_opt(hit_b["ci95"][0]), _round_opt(hit_b["ci95"][1])],
            "calib_diff": _round_opt(cal_b["value"]),
            "calib_diff_ci95": [_round_opt(cal_b["ci95"][0]), _round_opt(cal_b["ci95"][1])],
            "brier": _round_opt(brier, 5),
            "logloss": _round_opt(logloss, 5),
            "ece": _round_opt(ece_num / n, 5),
        },
        "fixed_deciles": fixed_bins,
        "quantile_deciles": quantile_bins,
    }


def compute_section_d(
    dev_ou_settled: list[dict[str, Any]],
    dev_ms_settled: list[dict[str, Any]],
    *,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    return {
        "ou_two_way": _calibration_table(dev_ou_settled, seed=seed, draws=draws),
        "milestone_all": _calibration_table(dev_ms_settled, seed=seed, draws=draws),
    }


# ── Section E: Statistical power (80% power for 5pp ROI difference) ─────────

def _power_n(sd: float, delta: float, z_alpha: float, z_beta: float) -> int:
    return math.ceil(((z_alpha + z_beta) * sd / delta) ** 2)


def _rule_power(
    rows: list[dict[str, Any]],
    *,
    baseline_sd: float,
    total_featured_days: int,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    n_dev = len(rows)
    days_dev = len({r["day"] for r in rows})
    price_key = "odds" if (rows and "odds" in rows[0]) else "price"
    avg_odds = sum(r[price_key] for r in rows) / n_dev if n_dev else None
    pnls = [float(r["profit"]) for r in rows]
    obs_sd = _sample_sd(pnls)

    if obs_sd is not None and obs_sd > 0 and n_dev >= 10:
        sd_iid = obs_sd
        sd_source = "observed_dev_pnl_sd"
    elif avg_odds is not None and avg_odds > 1.0:
        sd_iid = math.sqrt(max(avg_odds - 1.0, 0.25))
        sd_source = "fallback_odds_implied_sd"
    else:
        sd_iid = 1.0
        sd_source = "fallback_unit_sd"

    roi_b = bootstrap_ratio(rows, lambda r: r["profit"], seed=seed, draws=draws)
    se_boot = roi_b["se_boot"]
    sd_cluster: float | None = None
    deff: float | None = None
    if se_boot is not None and se_boot > 0 and n_dev >= 10 and days_dev >= 5:
        sd_cluster = se_boot * math.sqrt(n_dev)
        deff = (sd_cluster / sd_iid) ** 2 if sd_iid > 0 else None

    n_1s_two = _power_n(sd_iid, TARGET_ROI_DIFF, Z_ALPHA_TWO_SIDED, Z_BETA_80)
    n_1s_one = _power_n(sd_iid, TARGET_ROI_DIFF, Z_ALPHA_ONE_SIDED, Z_BETA_80)
    n_1s_cluster = (
        _power_n(sd_cluster, TARGET_ROI_DIFF, Z_ALPHA_TWO_SIDED, Z_BETA_80)
        if sd_cluster is not None else None
    )
    sd_two_sample = math.sqrt(sd_iid ** 2 + baseline_sd ** 2)
    n_2s_two = _power_n(sd_two_sample, TARGET_ROI_DIFF, Z_ALPHA_TWO_SIDED, Z_BETA_80)

    avg_per_day = (n_dev / total_featured_days) if total_featured_days > 0 else 0.0
    est_days = math.ceil(n_1s_two / avg_per_day) if avg_per_day > 0 else None
    est_days_cluster = math.ceil(n_1s_cluster / avg_per_day) if (n_1s_cluster and avg_per_day > 0) else None

    return {
        "n_dev": n_dev,
        "days_dev": days_dev,
        "avg_bets_per_featured_day": _round_opt(avg_per_day, 2),
        "avg_odds": _round_opt(avg_odds),
        "pnl_sd_observed": _round_opt(obs_sd),
        "pnl_sd_iid_used": _round_opt(sd_iid),
        "sd_source": sd_source,
        "roi_se_boot": _round_opt(se_boot, 6),
        "pnl_sd_cluster": _round_opt(sd_cluster),
        "design_effect": _round_opt(deff, 3),
        "n_req_1sample_two_sided_iid": n_1s_two,
        "n_req_1sample_one_sided_iid": n_1s_one,
        "n_req_1sample_two_sided_cluster": n_1s_cluster,
        "n_req_2sample_vs_baseline_per_arm_iid": n_2s_two,
        "est_days_1sample_two_sided_iid": est_days,
        "est_days_1sample_two_sided_cluster": est_days_cluster,
    }


def compute_section_e(
    rule_rows: Mapping[str, list[dict[str, Any]]],
    *,
    total_featured_days: int,
    seed: int,
    draws: int,
) -> dict[str, Any]:
    base_rows = rule_rows.get("baseline_all", [])
    base_sd = _sample_sd([float(r["profit"]) for r in base_rows])
    if base_sd is None or base_sd <= 0:
        avg_o = sum(r["odds"] for r in base_rows) / len(base_rows) if base_rows else 1.9
        base_sd = math.sqrt(max(avg_o - 1.0, 0.25))

    rules_out = {
        name: _rule_power(
            rows,
            baseline_sd=base_sd,
            total_featured_days=total_featured_days,
            seed=seed,
            draws=draws,
        )
        for name, rows in rule_rows.items()
    }
    return {
        "parameters": {
            "target_roi_diff": TARGET_ROI_DIFF,
            "power": 0.80,
            "alpha_two_sided": 0.05,
            "alpha_one_sided": 0.05,
            "z_alpha_two_sided": Z_ALPHA_TWO_SIDED,
            "z_alpha_one_sided": Z_ALPHA_ONE_SIDED,
            "z_beta": Z_BETA_80,
            "baseline_pnl_sd": _round_opt(base_sd),
        },
        "rules": rules_out,
    }


# ── Markdown rendering ──────────────────────────────────────────────────────

def _fmt_pct(v: float | None, *, signed: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v * 100:+.2f}%" if signed else f"{v * 100:.2f}%"


def _fmt_ci(ci: list[float | None], *, pct: bool = True, signed: bool = False) -> str:
    if not ci or ci[0] is None or ci[1] is None:
        return "—"
    if pct:
        return f"[{_fmt_pct(ci[0], signed=signed)}, {_fmt_pct(ci[1], signed=signed)}]"
    return f"[{ci[0]:.2f}, {ci[1]:.2f}]"


def _fmt_num(v: float | None, digits: int = 2) -> str:
    return "—" if v is None else f"{v:.{digits}f}"


def render_markdown(report: Mapping[str, Any]) -> str:
    meta = report["meta"]
    dev_c = meta["counts"]["dev"]
    ho_c = meta["counts"]["holdout_counts_only"]
    sec_a = report["section_a_featured_buffer"]
    sec_b = report["section_b_priced_legs_odds_x_edge"]
    sec_c = report["section_c_daily_selection_strategies"]
    sec_d = report["section_d_calibration"]
    sec_e = report["section_e_power"]

    lines: list[str] = [
        "# NBA 精選緩衝＋穩膽 vs Value 策略分析（Dev Only）",
        "",
        f"- 產生時間：{meta['generated_at']}",
        f"- 切分：Dev `<= {meta['dev_until']}`（計全部表現）；Holdout `> {meta['dev_until']}`（**只數樣本量，零表現指標**）",
        f"- Bootstrap：按比賽日 cluster，seed `{meta['seed']}`，draws `{meta['bootstrap_draws']}`，95% percentile CI",
        "",
        "## 0. 樣本概覽（Dev vs Holdout 樣本量）",
        "",
        "| 範圍 | 精選已結算（日） | 精選作廢／待結算 | Milestone 去重已結算（日） | 兩邊 O/U 已結算（日） |",
        "|---|---:|---:|---:|---:|",
        f"| Dev (`<= {meta['dev_until']}`) | {dev_c['featured_settled']} ({dev_c['featured_days']}日) | {dev_c['featured_void']} / {dev_c['featured_pending']} | {dev_c['milestone_settled']} ({dev_c['milestone_days']}日) | {dev_c['ou_two_way_settled']} ({dev_c['ou_two_way_days']}日) |",
        f"| Holdout (`> {meta['dev_until']}`, 僅計樣本) | {ho_c['featured_settled']} ({ho_c['featured_days']}日) | {ho_c['featured_void']} / {ho_c['featured_pending']} | {ho_c['milestone_settled']} ({ho_c['milestone_days']}日) | {ho_c['ou_two_way_settled']} ({ho_c['ou_two_way_days']}日) |",
        "",
        f"- Dev 精選 projection 來源：`sidecar_expect={dev_c['featured_projection_sources']['sidecar_expect']}`、`reconstructed_season_fit={dev_c['featured_projection_sources']['reconstructed_season_fit']}`、`missing={dev_c['featured_projection_sources']['missing']}`",
        "",
        "---",
        "",
        "## A. 精選緩衝分析（帶方向緩衝 = Over: proj−line / Under: line−proj）",
        "",
        "### A1. 整體與按緩衝分桶",
        "",
        "| 分組 | n (日) | 命中率 [95% CI] | 平均賠率 | ROI [95% CI] | 差1輸/總 (差1輸/輸) |",
        "|---|---:|---|---:|---|---|",
    ]

    def _a_row(name: str, m: Mapping[str, Any]) -> str:
        lb1 = f"{m['lost_by_1_n']}/{m['n']} ({_fmt_pct(m['lost_by_1_of_all'])}; 佔輸 {_fmt_pct(m['lost_by_1_of_losses'])})"
        return (
            f"| {name} | {m['n']} ({m['days']}) | {_fmt_pct(m['hit_rate'])} {_fmt_ci(m['hit_rate_ci95'])} "
            f"| {_fmt_num(m['avg_odds'])} | {_fmt_pct(m['roi'], signed=True)} {_fmt_ci(m['roi_ci95'], signed=True)} | {lb1} |"
        )

    lines.append(_a_row("全部 Dev 精選", sec_a["overall"]))
    for b in (*BUFFER_BUCKETS, "missing"):
        m = sec_a["by_buffer_bucket"][b]
        if m["n"] > 0 or b != "missing":
            lines.append(_a_row(f"緩衝 {b}", m))

    lines += [
        "",
        "### A2. 按項目與大細",
        "",
        "| 分組 | n (日) | 命中率 [95% CI] | 平均賠率 | ROI [95% CI] | 差1輸/總 (差1輸/輸) |",
        "|---|---:|---|---:|---|---|",
    ]
    for s in STAT_ORDER:
        lines.append(_a_row(STAT_LABELS[s], sec_a["by_stat"][s]))
    for side in ("over", "under"):
        lines.append(_a_row(side.upper(), sec_a["by_side"][side]))

    lines += [
        "",
        "### A3. 緩衝 × 項目 × 大細（僅列 n > 0）",
        "",
        "| 緩衝 | 項目 | 大細 | n (日) | 命中率 [95% CI] | 平均賠率 | ROI [95% CI] | 差1輸 |",
        "|---|---|---|---:|---|---:|---|---:|",
    ]
    for row in sec_a["by_buffer_x_stat_x_side"]:
        lines.append(
            f"| {row['buffer']} | {STAT_LABELS.get(row['stat'], row['stat'])} | {row['side']} "
            f"| {row['n']} ({row['days']}) | {_fmt_pct(row['hit_rate'])} {_fmt_ci(row['hit_rate_ci95'])} "
            f"| {_fmt_num(row['avg_odds'])} | {_fmt_pct(row['roi'], signed=True)} {_fmt_ci(row['roi_ci95'], signed=True)} "
            f"| {row['lost_by_1_n']} ({_fmt_pct(row['lost_by_1_of_all'])}) |"
        )

    lines += [
        "",
        "### A4. 項目 SD（Dev 計算，用於 z ≥ 0.5）",
        "",
        "| 項目 | 採用 SD | 來源 | 殘差樣本 n | Dev 實際值 SD | NB 參考 SD |",
        "|---|---:|---|---:|---:|---:|",
    ]
    for s in STAT_ORDER:
        info = sec_a["stat_sd_dev"]["by_stat"][s]
        lines.append(
            f"| {STAT_LABELS[s]} | {_fmt_num(info['sd'])} | {info['source']} | {info['n_residuals']} "
            f"| {_fmt_num(info['actual_sd'])} | {_fmt_num(info['nb_ref_sd'])} |"
        )

    lines += [
        "",
        "### A5. 候選規則（單注 + 2 腿／3 腿跨場獨立 Multi 模擬）",
        "",
        "| 規則 | 單注 n (日) | 單注命中率 [CI] | 單注 ROI [CI] | 2腿(Top2) n / 命中 / ROI [CI] | 3腿(Top3) n / 命中 / ROI [CI] |",
        "|---|---:|---|---|---|---|",
    ]
    for key, entry in sec_a["candidate_rules"].items():
        s = entry["single"]
        m2 = entry["multi_2_top"]
        m3 = entry["multi_3_top"]
        m2_txt = f"{m2['n']} / {_fmt_pct(m2['hit_rate'])} / {_fmt_pct(m2['roi'], signed=True)} {_fmt_ci(m2['roi_ci95'], signed=True)}"
        m3_txt = f"{m3['n']} / {_fmt_pct(m3['hit_rate'])} / {_fmt_pct(m3['roi'], signed=True)} {_fmt_ci(m3['roi_ci95'], signed=True)}"
        lines.append(
            f"| {entry['label']} (`{key}`) | {s['n']} ({s['days']}) | {_fmt_pct(s['hit_rate'])} {_fmt_ci(s['hit_rate_ci95'])} "
            f"| {_fmt_pct(s['roi'], signed=True)} {_fmt_ci(s['roi_ci95'], signed=True)} | {m2_txt} | {m3_txt} |"
        )

    lines += [
        "",
        "### A6. 候選規則跨場全組合 Multi 模擬（當日全部 C(m, 2)／C(m, 3) 跨場組合）",
        "",
        "| 規則 | 2腿全組合 n (日) | 2腿命中率 [CI] | 2腿 ROI [CI] | 3腿全組合 n (日) | 3腿命中率 [CI] | 3腿 ROI [CI] |",
        "|---|---:|---|---|---:|---|---|",
    ]
    for key, entry in sec_a["candidate_rules"].items():
        m2a = entry["multi_2_all_combos"]
        m3a = entry["multi_3_all_combos"]
        lines.append(
            f"| {entry['label']} (`{key}`) | {m2a['n']} ({m2a['days']}) | {_fmt_pct(m2a['hit_rate'])} {_fmt_ci(m2a['hit_rate_ci95'])} "
            f"| {_fmt_pct(m2a['roi'], signed=True)} {_fmt_ci(m2a['roi_ci95'], signed=True)} "
            f"| {m3a['n']} ({m3a['days']}) | {_fmt_pct(m3a['hit_rate'])} {_fmt_ci(m3a['hit_rate_ci95'])} "
            f"| {_fmt_pct(m3a['roi'], signed=True)} {_fmt_ci(m3a['roi_ci95'], signed=True)} |"
        )

    lines += [
        "",
        "---",
        "",
        "## B. 所有定價腿：賠率帶 × Edge 分桶",
        "",
    ]
    for title, block in (
        ("B1. 兩邊大細盤（精確比例去水 `edge = p_final − p_fair`）", sec_b["ou_two_way_devigged"]),
        ("B2. 全部去重 Milestone 腿（單邊 `X+`，`edge_raw = p_final − 1/price` 未去水）", sec_b["milestone_raw_implied"]),
    ):
        lines += [
            f"### {title}",
            "",
            f"> {block['note']}",
            "",
            "**按賠率帶：**",
            "",
            "| 賠率帶 | n (日) | 預測均值 | 實際命中 [95% CI] | 校準差(實−預) [CI] | 平均賠率 | 平注 ROI [95% CI] |",
            "|---|---:|---:|---|---|---:|---|",
        ]
        for ob in ODDS_BANDS:
            m = block["by_odds_band"][ob]
            lines.append(
                f"| {ob} | {m['n']} ({m['days']}) | {_fmt_pct(m['mean_p_final'])} "
                f"| {_fmt_pct(m['hit_rate'])} {_fmt_ci(m['hit_rate_ci95'])} "
                f"| {_fmt_pct(m['calib_diff'], signed=True)} {_fmt_ci(m['calib_diff_ci95'], signed=True)} "
                f"| {_fmt_num(m['avg_odds'])} | {_fmt_pct(m['roi'], signed=True)} {_fmt_ci(m['roi_ci95'], signed=True)} |"
            )
        lines += [
            "",
            "**賠率帶 × Edge 細表（僅列 n > 0）：**",
            "",
            "| 賠率帶 | Edge 桶 | n (日) | 預測 | 實際命中 [CI] | 校準差 | 平注 ROI [CI] |",
            "|---|---|---:|---:|---|---:|---|",
        ]
        for cell in block["grid"]:
            lines.append(
                f"| {cell['odds_band']} | {cell['edge_bucket']} | {cell['n']} ({cell['days']}) "
                f"| {_fmt_pct(cell['mean_p_final'])} | {_fmt_pct(cell['hit_rate'])} {_fmt_ci(cell['hit_rate_ci95'])} "
                f"| {_fmt_pct(cell['calib_diff'], signed=True)} "
                f"| {_fmt_pct(cell['roi'], signed=True)} {_fmt_ci(cell['roi_ci95'], signed=True)} |"
            )
        lines.append("")

    dn = sec_c["daily_n_summary"]
    lines += [
        "---",
        "",
        f"## C. 每日揀 N 注策略比較（共 {dn['days']} 個精選日，累計目標 N = {dn['total_target_n']}，日均 {_fmt_num(dn['avg_n'])}，每場最多 1 腿）",
        "",
        "| 池／策略 | n / 目標 (void) | 命中率 [95% CI] | 平均賠率 | ROI [95% CI] | 最長連輸 [CI] | 最大回撤 u [CI] (日末) |",
        "|---|---:|---|---:|---|---|---|",
    ]

    def _c_row(pool_tag: str, m: Mapping[str, Any]) -> str:
        s_ci = m["max_losing_streak_ci95"]
        s_ci_txt = f"[{s_ci[0]}, {s_ci[1]}]" if s_ci and s_ci[0] is not None else "—"
        return (
            f"| {pool_tag}：{m['label']} | {m['n']} / {m['target_n']} ({m['picked_void_n']}) "
            f"| {_fmt_pct(m['hit_rate'])} {_fmt_ci(m['hit_rate_ci95'])} | {_fmt_num(m['avg_odds'])} "
            f"| {_fmt_pct(m['roi'], signed=True)} {_fmt_ci(m['roi_ci95'], signed=True)} "
            f"| {m['max_losing_streak']} {s_ci_txt} "
            f"| {_fmt_num(m['max_drawdown'])} {_fmt_ci(m['max_drawdown_ci95'], pct=False)} ({_fmt_num(m['max_drawdown_daily'])}) |"
        )

    lines.append(_c_row("基線", sec_c["baseline_featured"]))
    for pool_label, pool_key in (("兩邊O/U", "ou_two_way_devigged"), ("全部Milestone", "milestone_raw_implied")):
        for strat_key in ("steady_max_p", "value_max_edge", "value_mid_odds_1_7_2_3", "balanced_edge5_p55_1_7_2_3"):
            lines.append(_c_row(pool_label, sec_c[pool_key][strat_key]))

    lines += [
        "",
        "---",
        "",
        "## D. 校準表（`p_final` 十分位 vs 實際）",
        "",
    ]
    for title, cal in (
        ("D1. 兩邊大細盤（`ou_two_way`）", sec_d["ou_two_way"]),
        ("D2. 全部去重 Milestone 腿（`milestone_all`）", sec_d["milestone_all"]),
    ):
        ov = cal["overall"]
        lines += [
            f"### {title}",
            "",
            f"- 整體：n={ov['n']}（{ov['days']} 日），mean_p={_fmt_pct(ov['mean_p'])}，實際={_fmt_pct(ov['actual_rate'])}，"
            f"Brier={_fmt_num(ov['brier'], 5)}，LogLoss={_fmt_num(ov['logloss'], 5)}，ECE={_fmt_num(ov['ece'], 5)}",
            "",
            "**固定 0.1 機率分箱：**",
            "",
            "| 區間 | n (日) | 預測均值 | 實際命中 [95% CI] | 校準差(實−預) [CI] | 平均賠率 | ROI [CI] |",
            "|---|---:|---:|---|---|---:|---|",
        ]
        for b in cal["fixed_deciles"]:
            lines.append(
                f"| {b['bin']} | {b['n']} ({b['days']}) | {_fmt_pct(b['mean_p'])} "
                f"| {_fmt_pct(b['actual_rate'])} {_fmt_ci(b['actual_rate_ci95'])} "
                f"| {_fmt_pct(b['calib_diff'], signed=True)} {_fmt_ci(b['calib_diff_ci95'], signed=True)} "
                f"| {_fmt_num(b['avg_odds'])} | {_fmt_pct(b['roi'], signed=True)} {_fmt_ci(b['roi_ci95'], signed=True)} |"
            )
        lines += [
            "",
            "**等頻十分位（D1–D10）：**",
            "",
            "| 分位 | p_final 範圍 | n (日) | 預測均值 | 實際命中 [95% CI] | 校準差 | ROI [CI] |",
            "|---|---|---:|---:|---|---:|---|",
        ]
        for b in cal["quantile_deciles"]:
            lines.append(
                f"| {b['decile']} | {_fmt_pct(b['p_min'])}–{_fmt_pct(b['p_max'])} | {b['n']} ({b['days']}) "
                f"| {_fmt_pct(b['mean_p'])} | {_fmt_pct(b['actual_rate'])} {_fmt_ci(b['actual_rate_ci95'])} "
                f"| {_fmt_pct(b['calib_diff'], signed=True)} | {_fmt_pct(b['roi'], signed=True)} {_fmt_ci(b['roi_ci95'], signed=True)} |"
            )
        lines.append("")

    lines += [
        "---",
        "",
        "## E. 統計功效（80% 功效判 ROI 差 5pp，雙邊 α=0.05）",
        "",
        "| 規則 | Dev n (日) | 日均注 | PnL SD (來源) | DEFF | 單樣本雙邊 n (i.i.d.) | 單樣本雙邊 n (Cluster) | 雙樣本對基線每臂 n | 預計所需賽日 (i.i.d.) |",
        "|---|---:|---:|---|---:|---:|---:|---:|---:|",
    ]
    for name, pw in sec_e["rules"].items():
        cl_n = str(pw["n_req_1sample_two_sided_cluster"]) if pw["n_req_1sample_two_sided_cluster"] is not None else "—"
        est_d = str(pw["est_days_1sample_two_sided_iid"]) if pw["est_days_1sample_two_sided_iid"] is not None else "—"
        lines.append(
            f"| `{name}` | {pw['n_dev']} ({pw['days_dev']}) | {_fmt_num(pw['avg_bets_per_featured_day'])} "
            f"| {_fmt_num(pw['pnl_sd_iid_used'])} ({pw['sd_source']}) | {_fmt_num(pw['design_effect'], 2)} "
            f"| {pw['n_req_1sample_two_sided_iid']} | {cl_n} | {pw['n_req_2sample_vs_baseline_per_arm_iid']} | {est_d} |"
        )
    lines.append("")
    return "\n".join(lines)


# ── orchestration & CLI ─────────────────────────────────────────────────────

def run_analysis(
    *,
    data_root: Path = DEFAULT_DATA_ROOT,
    analysis_roots: list[Path] | None = None,
    ledger_root: Path | None = None,
    dev_until: str = DEFAULT_DEV_UNTIL,
    seed: int = DEFAULT_SEED,
    draws: int = DEFAULT_DRAWS,
    firewall: Callable[..., tuple[bool | None, list[str]]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    helpers = _load_repo_helpers()
    data_root = Path(data_root).expanduser()
    a_roots = [Path(p).expanduser() for p in analysis_roots] if analysis_roots else [data_root / "Wong Choi NBA Analysis"]
    l_root = Path(ledger_root).expanduser() if ledger_root else (data_root / "NBA_Market_Eval")
    now = now or datetime.now(timezone.utc)

    feat = load_featured_data(a_roots, l_root, dev_until=dev_until, helpers=helpers, firewall=firewall, now=now)
    legs = load_ledger_legs(l_root, dev_until=dev_until, helpers=helpers, now=now)

    section_a, a_power_rows = compute_section_a(
        feat["dev_settled"], nba_model=helpers["nba_model"], seed=seed, draws=draws
    )
    section_b = compute_section_b(
        legs["dev_ou_settled"], legs["dev_ms_settled"], seed=seed, draws=draws
    )
    section_c, c_power_rows = compute_section_c(
        feat["dev_settled"], legs["dev_ou_with_voids"], legs["dev_ms_with_voids"], seed=seed, draws=draws
    )
    section_d = compute_section_d(
        legs["dev_ou_settled"], legs["dev_ms_settled"], seed=seed, draws=draws
    )
    all_power_rows = {**a_power_rows, **c_power_rows}
    section_e = compute_section_e(
        all_power_rows,
        total_featured_days=feat["dev_counts"]["featured_days"],
        seed=seed,
        draws=draws,
    )

    holdout_days = sorted(set(feat["holdout_days"]) | set(legs["holdout_days"]))
    return {
        "meta": {
            "generated_at": now.isoformat(),
            "dev_until": dev_until,
            "seed": seed,
            "bootstrap_draws": draws,
            "data_roots": {
                "analysis_roots": [str(p) for p in a_roots],
                "ledger_root": str(l_root),
            },
            "dev_date_ranges": {
                "featured": [feat["dev_days"][0], feat["dev_days"][-1]] if feat["dev_days"] else None,
                "milestone_legs": [legs["dev_ms_days"][0], legs["dev_ms_days"][-1]] if legs["dev_ms_days"] else None,
                "ou_two_way_legs": [legs["dev_ou_days"][0], legs["dev_ou_days"][-1]] if legs["dev_ou_days"] else None,
            },
            "counts": {
                "dev": {**feat["dev_counts"], **legs["dev_counts"]},
                "holdout_counts_only": {
                    "note": "day > dev_until: sample counts only; zero performance metrics computed",
                    "date_range": [holdout_days[0], holdout_days[-1]] if holdout_days else None,
                    **feat["holdout_counts"],
                    **legs["holdout_counts"],
                },
            },
        },
        "section_a_featured_buffer": section_a,
        "section_b_priced_legs_odds_x_edge": section_b,
        "section_c_daily_selection_strategies": section_c,
        "section_d_calibration": section_d,
        "section_e_power": section_e,
    }


def write_outputs(report: Mapping[str, Any], out: Path) -> tuple[Path, Path]:
    out = Path(out).expanduser()
    if out.suffix.lower() in {".json", ".md"}:
        out.parent.mkdir(parents=True, exist_ok=True)
        json_path = out.with_suffix(".json")
        md_path = out.with_suffix(".md")
    else:
        out.mkdir(parents=True, exist_ok=True)
        json_path = out / "results.json"
        md_path = out / "report.md"

    json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    md_text = render_markdown(report)
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NBA featured buffer & steady vs value strategy analysis")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT,
                        help="WongChoiData root (default: ~/WongChoiData)")
    parser.add_argument("--analysis-root", type=Path, action="append", default=None,
                        help="Override/add NBA Analysis root(s)")
    parser.add_argument("--ledger-root", type=Path, default=None,
                        help="Override NBA_Market_Eval root")
    parser.add_argument("--dev-until", default=DEFAULT_DEV_UNTIL,
                        help="Last dev target date YYYY-MM-DD (default: 2026-12-07)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--draws", type=int, default=DEFAULT_DRAWS)
    parser.add_argument("--out", type=Path, required=True,
                        help="Output directory (writes results.json + report.md) or file prefix (.json/.md)")
    args = parser.parse_args(argv)

    report = run_analysis(
        data_root=args.data_root,
        analysis_roots=args.analysis_root,
        ledger_root=args.ledger_root,
        dev_until=args.dev_until,
        seed=args.seed,
        draws=args.draws,
    )
    json_path, md_path = write_outputs(report, args.out)
    print(json.dumps({"json": str(json_path), "markdown": str(md_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
