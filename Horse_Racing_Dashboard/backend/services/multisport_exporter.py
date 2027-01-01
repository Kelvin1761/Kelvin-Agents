"""Versioned NBA / Tennis dashboard snapshot exporters.

The dashboard must not calculate betting recommendations in the browser.  This
module only normalises artifacts already produced by the domain pipelines:

* NBA: validated Sportsbet JSON + each Full Analysis report's ``.market_legs.json``
  sidecar (the Markdown itself is for people and is never parsed).
* Tennis: evidence-gated ``prop_tracker`` / ``combo_tracker`` rows in
  tennis_wc.db.

If the evidence pair is incomplete, the exporter returns a blocked snapshot
instead of inventing a line, odds, probability, or recommendation.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

_NBA_SKILL = Path(__file__).resolve().parents[3] / ".agents" / "skills" / "nba"
if str(_NBA_SKILL) not in sys.path:
    sys.path.insert(0, str(_NBA_SKILL))
from nba_engine.slips.payout import expected_value  # noqa: E402  single EV definition
from nba_identity import leg_identity  # noqa: E402


SCHEMA_VERSION = 2
NBA_DIR_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}) NBA Analysis$")
NBA_REPORT_RE = re.compile(r"^Game_(.+?)_Full_Analysis\.md$")


def sydney_today() -> str:
    """NBA folders and event dates are Sydney dates; so is "today" on the page."""
    return datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat()


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 6)


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _empty_snapshot(sport: str, analysis_run_id: str, status: str, warnings: Iterable[str]) -> Dict[str, Any]:
    return {
        "sport": sport,
        "analysis_run_id": analysis_run_id,
        "generated_at": _utc_now(),
        "validation_status": status,
        "recommendations": [],
        "source_files": [],
        "warnings": list(dict.fromkeys(warnings)),
    }


def _nba_archive_root() -> Optional[Path]:
    """Where postgame moves finished NBA days (same default as the scheduler).

    Tests get no archive unless they set the env var, so they never read
    production data.
    """
    configured = os.environ.get("WONGCHOI_NBA_DATA_ROOT")
    if configured:
        return Path(configured)
    if "pytest" in sys.modules:
        return None
    return Path.home() / "WongChoiData" / "Wong Choi NBA Analysis"


def _find_nba_analysis_dir(
    root: Path, target_date: Optional[str], archive_root: Optional[Path] = None
) -> Tuple[Optional[Path], Optional[str]]:
    root = Path(root)
    if target_date:
        candidate = root / f"{target_date} NBA Analysis"
        return (candidate, target_date) if candidate.is_dir() else (None, target_date)
    # Postgame moves each finished day to the archive, so the repo root alone
    # only ever holds today's live folder plus days whose archiving failed.
    # On 2026-11-04 (no games) that made a stranded 2026-10-23 folder the
    # "latest analysis" the page reported, eleven days after 11-03's card.
    # Live folders win a date tie (rank 1 sorts after the archive's 0).
    candidates = []
    for rank, base in ((1, root), (0, archive_root)):
        if not base or not Path(base).is_dir():
            continue
        for item in Path(base).iterdir():
            match = NBA_DIR_RE.match(item.name)
            if item.is_dir() and match:
                candidates.append((match.group(1), rank, item))
    if not candidates:
        return None, None
    # The newest folder is often one the scheduler created but could not
    # analyse (player markets not open yet).  Picking it blindly made the feed
    # "blocked", and the deploy merge then republished the last valid feed
    # forever: on 2026-10-20 the page still showed 10-15 preseason combos as
    # today's picks, five days later.  Prefer the newest folder that actually
    # has a Full Analysis; staleness is judged by the caller.
    ordered = sorted(candidates, key=lambda row: row[:2], reverse=True)
    for analysis_date, _rank, directory in ordered:
        if any(directory.glob("Game_*_Full_Analysis.md")):
            return directory, analysis_date
    analysis_date, _rank, directory = ordered[0]
    return directory, analysis_date


def _utc_iso(value: Any) -> Optional[str]:
    """``2026-10-21T06:00:00+11:00`` -> ``2026-10-20T19:00:00Z``; None if unusable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sportsbet_tag(path: Path, payload: Dict[str, Any]) -> str:
    if payload.get("game_tag"):
        return str(payload["game_tag"]).strip()
    return path.stem.replace("Sportsbet_Odds_", "")


def _valid_sportsbet_payload(payload: Dict[str, Any], target_date: str) -> bool:
    props = payload.get("player_props")
    if not isinstance(props, dict) or not props:
        return False
    explicit_date = payload.get("target_analysis_date") or payload.get("event_local_date")
    if explicit_date and str(explicit_date) != target_date:
        return False
    source = str(payload.get("source") or "").lower()
    return not source or "sportsbet" in source


NBA_SIDECAR_SCHEMA = "nba-market-eval-legs/v1"
NBA_SIDECAR_SUFFIX = ".market_legs.json"
NBA_STEADY_POLICY = "banker-steady-b2-v1"
NBA_STEADY_INSIGHT = ("正式穩膽 = steady（B2，EXP-20261027-21）：命中率產品線，模型預期 EV 為負；"
                      "固定 $1 平注；累計 −10u 或 60 注後 ROI 上限 <0 自動暫停。")
NBA_STAT_LABELS = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "3PM"}
# Combo titles of reports written before the sidecar carried its own heading
# (old engine, frozen).  Key: (combo_id, combo has selection_rule).
NBA_LEGACY_TITLES = {
    ("1", False): "🛡️ 組合 1: 穩膽 SGM (Low Risk)",
    ("2", False): "🔥 組合 2: 價值膽 Multi-Leg (Mid Risk)",
    ("3", False): "💎 組合 3: 高倍率 (High Return)",
    ("X", False): "💣 組合 X: 💣 Value Bomb (莊家低估)",
    ("1", True): "🛡️ 組合 1: Banker SGM",
    ("2", True): "🔥 組合 2: 價值膽 Multi-Leg",
    ("3", True): "💎 組合 3: 高倍率 SGM",
}


def nba_report_sidecar(report: Path) -> Dict[str, Any]:
    """The report's machine-readable sidecar, or {} when missing or not bound to it.

    The sidecar is the only machine interface of an NBA report; the Markdown is
    for people.  ``report_sha256`` binds the pair so an edited report (or a
    sidecar from another run) is never read as this report's data.
    """
    import hashlib
    sidecar = _read_json(Path(str(report) + NBA_SIDECAR_SUFFIX))
    try:
        digest = hashlib.sha256(Path(report).read_bytes()).hexdigest()
    except OSError:
        return {}
    return sidecar if sidecar.get("report_sha256") == digest else {}


def _nba_leg(leg: Dict[str, Any], reference: Dict[str, Any]) -> Dict[str, Any]:
    price = _safe_float(leg.get("price"))
    probability = _safe_float(leg.get("p_final"))
    market_probability = reference.get("p_market")
    if market_probability is None and price:
        # Old-engine sidecars carry no p_market; their reports printed the
        # edge against the implied probability rounded to 4 places.
        market_probability = round(1 / price, 4)
    stat = NBA_STAT_LABELS.get(str(leg.get("market") or "").lower(), str(leg.get("market") or "").upper())

    def rounded(value):
        return None if value is None else _safe_float(round(value, 4))

    return {
        "selection": leg.get("desc") or "",
        "market": f"Player {stat}" if stat else "NBA player/team milestone",
        "odds": price,
        "player": leg.get("player") or "",
        "team": leg.get("team") or "",
        **leg_identity(leg),
        "stat": stat,
        "line": _safe_float(leg.get("line")),
        "metrics": {
            "l10_hit_rate": _safe_float(reference.get("p_l10_base_rate")),
            "model_probability": probability,
            "edge": rounded(probability - market_probability)
            if probability is not None and market_probability is not None else None,
            "expected_value": rounded(expected_value(probability, price)) if probability is not None and price else None,
            "coefficient_of_variation": _safe_float(reference.get("cov")),
        },
    }


def nba_combos(
    sidecar: Dict[str, Any],
    analysis_date: str,
    game_tag: str,
    source_files: List[str],
) -> List[Dict[str, Any]]:
    """Dashboard combo rows built from a verified report sidecar.

    A combo is shown at the price the report printed: the Sportsbet SGM quote
    when one was taken, else the product of the leg prices.  Only a quote with
    status ok at that price makes the row ``sportsbet_sgm_quoted``; publication
    (quote freshness, legs, availability) is the firewall's job, not this one.
    """
    references = {
        (row.get("player"), row.get("market"), row.get("line")): row
        for row in sidecar.get("legs") or [] if isinstance(row, dict)
    }
    insight = (NBA_STEADY_INSIGHT.replace("B2，EXP-20261027-21", "C，EXP-20261129-10")
               if sidecar.get("strategy_profile") == "banker-steady-c-ms2-v1" else
               NBA_STEADY_INSIGHT if sidecar.get("strategy_profile") == NBA_STEADY_POLICY
               else "由 NBA Wong Choi Python Auto-Selection 正式報告直接匯出。")
    recommendations = []
    for combo in sidecar.get("combos") or []:
        legs = [
            _nba_leg(leg, references.get((leg.get("player"), leg.get("market"), leg.get("line")), {}))
            for leg in combo.get("legs") or [] if isinstance(leg, dict)
        ]
        if not legs:
            continue
        combo_key = str(combo.get("combo_id"))
        combined_odds = _safe_float(combo.get("sportsbet_sgm_price") or combo.get("product_of_leg_prices"))
        heading = combo.get("heading") or (
            f"{NBA_LEGACY_TITLES.get((combo_key, 'selection_rule' in combo), f'組合 {combo_key}')}"
            f" — 組合賠率 @{combined_odds}"
        )
        risk_match = re.search(r"\((Low|Mid|High)[^)]*\)", heading, re.IGNORECASE)
        row = {
            "id": f"nba:{analysis_date}:{game_tag}:combo:{combo_key}",
            "sport": "nba",
            "category": "sgm",
            "event_date": analysis_date,
            "event_name": game_tag.replace("_", " @ "),
            "market": "Same Game Multi",
            "selection": heading,
            "odds": combined_odds,
            "odds_status": "independent_leg_estimate",
            "bet_type": "combo",
            "legs": legs,
            "metrics": {
                "leg_count": len(legs),
                "model_probability": _safe_float(
                    _product(leg["metrics"]["model_probability"] for leg in legs)
                ),
                "average_edge": _safe_float(_mean(leg["metrics"]["edge"] for leg in legs)),
            },
            "insight": insight,
            "risk": risk_match.group(1).title() if risk_match else "",
            "decision": "BET",
            "confidence": None,
            "outcome": "pending",
            "actual": "待賽果",
            "provenance": f"NBA Wong Choi · Game_{game_tag}_Full_Analysis.md",
            "source_files": source_files,
            "validation_status": "valid",
        }
        quote = combo.get("sgm_quote") or {}
        if quote.get("status") == "ok" and quote.get("decimal_odds") == combined_odds:
            joint = combo.get("adjusted_joint_prob")
            row.update(odds_status="sportsbet_sgm_quoted", sgm_quote=quote,
                       quote_expires_at=quote.get("expires_at"))
            row["metrics"].update(
                model_probability=joint,
                expected_value=None if joint is None else expected_value(joint, combined_odds),
                correlation_penalty=combo.get("correlation_penalty"),
                product_of_leg_prices=combo.get("product_of_leg_prices"),
            )
        recommendations.append(row)
    return recommendations


def _product(values: Iterable[Optional[float]]) -> Optional[float]:
    usable = [float(value) for value in values if value is not None]
    if not usable:
        return None
    result = 1.0
    for value in usable:
        result *= value
    return result


def _mean(values: Iterable[Optional[float]]) -> Optional[float]:
    usable = [float(value) for value in values if value is not None]
    return sum(usable) / len(usable) if usable else None


def _build_nba_bankers(combos: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    bankers = []
    for combo in combos:
        if not str(combo.get("id") or "").endswith(":combo:1"):
            continue
        legs = combo.get("legs") or []
        if not legs:
            continue
        leg = max(
            legs,
            key=lambda item: (
                item.get("metrics", {}).get("expected_value") is not None,
                item.get("metrics", {}).get("expected_value") or float("-inf"),
                item.get("metrics", {}).get("edge") or float("-inf"),
                item.get("metrics", {}).get("l10_hit_rate") or float("-inf"),
            ),
        )
        bankers.append(
            {
                "id": str(combo["id"]).replace(":combo:1", ":banker"),
                "sport": "nba",
                "category": "banker",
                "event_date": combo["event_date"],
                "event_name": combo["event_name"],
                "market": leg.get("market") or "NBA player prop",
                "selection": leg.get("selection") or "",
                "odds": leg.get("odds"),
                "odds_status": "sportsbet_extracted",
                "bet_type": "single",
                "legs": [],
                "metrics": leg.get("metrics") or {},
                "insight": "組合 1 入面最高 EV 嘅正式 Banker leg；直接由 Python Auto-Selection 表格匯出。",
                "risk": combo.get("risk") or "",
                "decision": "BET",
                "confidence": (
                    (leg.get("metrics") or {}).get("model_probability")
                ),
                "outcome": "pending",
                "actual": "待賽果",
                "provenance": combo.get("provenance"),
                "source_files": combo.get("source_files") or [],
                "validation_status": "valid",
                "settlement_contract": {
                    "player": leg.get("player") or "",
                    "team": leg.get("team") or "",
                    **leg_identity(leg),
                    "stat": leg.get("stat") or "",
                    "line": leg.get("line"),
                    "direction": "over_or_milestone",
                },
            }
        )
    return bankers


REPO_ROOT = Path(__file__).resolve().parents[3]
_NBA_SKILLS_DIR = REPO_ROOT / ".agents" / "skills" / "nba"
_NBA_VALIDATOR = _NBA_SKILLS_DIR / "nba_wong_choi" / "scripts" / "validate_nba_output.py"


def nba_publication_firewall(
    report_path: Path, sportsbet_path: Optional[Path] = None, *, validation_time=None
) -> Tuple[Optional[bool], List[str]]:
    """Run the NBA pipeline's own publication firewall on one report.

    Returns ``(passed, blocks)``; ``passed`` is ``None`` when the validator
    cannot be loaded, which callers must treat as NOT publishable.

    Why the exporter re-runs it: the orchestrator refuses to deploy a blocked
    day, but every other domain's deploy rebuilds this feed from whatever
    reports sit in the checkout.  On 2026-10-21 all three opening-night reports
    were BLOCKED by FW-04 and the live dashboard still served 13 picks from
    them, because only the orchestrator's own deploy honoured the verdict.
    """
    if not _NBA_VALIDATOR.is_file():
        return None, ["validator_not_found"]
    added = [str(_NBA_SKILLS_DIR), str(_NBA_VALIDATOR.parent)]
    for entry in added:
        sys.path.insert(0, entry)
    try:
        spec = importlib.util.spec_from_file_location(
            "_wc_validate_nba_output", _NBA_VALIDATOR
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        result = module.validate_file(
            str(report_path), str(sportsbet_path) if sportsbet_path else None,
            **({"now": validation_time} if validation_time is not None else {})
        )
    except Exception as exc:  # fail closed: an unreadable verdict is not a pass
        return None, [f"validator_error:{type(exc).__name__}"]
    finally:
        for entry in added:
            try:
                sys.path.remove(entry)
            except ValueError:
                pass
    return bool(result.get("passed")), list(result.get("blocks") or [])


def nba_no_firewall(
    report_path: Path, sportsbet_path: Optional[Path] = None
) -> Tuple[Optional[bool], List[str]]:
    """Explicit opt-out for callers that grade or parse and never publish."""
    return True, []


def export_nba_snapshot(
    root: Path,
    target_date: Optional[str] = None,
    today: Optional[str] = None,
    firewall=nba_publication_firewall,
    *, include_legacy_strategies: bool = False,
    archive_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Export validated NBA combos from one orchestrator analysis directory."""
    analysis_dir, analysis_date = _find_nba_analysis_dir(Path(root), target_date, archive_root)
    run_id = f"nba:{analysis_date or target_date or 'unavailable'}"
    if not analysis_dir:
        return _empty_snapshot("nba", run_id, "unavailable", ["nba_analysis_directory_not_found"])
    # NBA dates are Sydney game dates; once that date is behind us every game
    # has tipped off.  Auto-selected stale analysis is not "today's picks".
    if not target_date and analysis_date < (today or sydney_today()):
        return _empty_snapshot(
            "nba", run_id, "expired", [f"nba_latest_analysis_expired:{analysis_date}"]
        )

    sportsbet_by_tag = {}
    invalid_sportsbet_tags = set()
    all_source_files = []
    for path in sorted(analysis_dir.glob("Sportsbet_Odds_*.json")):
        payload = _read_json(path)
        if (_valid_sportsbet_payload(payload, analysis_date)
                and _sportsbet_tag(path, payload) == path.stem.removeprefix("Sportsbet_Odds_")):
            sportsbet_by_tag[_sportsbet_tag(path, payload)] = path
            all_source_files.append(path.name)
        else:
            invalid_sportsbet_tags.add(path.stem.replace("Sportsbet_Odds_", ""))

    reports = sorted(analysis_dir.glob("Game_*_Full_Analysis.md"))
    warnings = [] if reports else ["nba_full_analysis_not_found"]
    recommendations = []
    # One verdict per game, so one game's problem cannot decide the others when this
    # view is merged with the live one: recommended / no_combo / rejected are answers;
    # source_missing / unverified mean this checkout could not judge the game.
    game_status = {tag: "source_missing" for tag in sportsbet_by_tag}
    game_status.update({tag: "rejected" for tag in invalid_sportsbet_tags})
    for report in reports:
        match = NBA_REPORT_RE.match(report.name)
        if not match:
            continue
        game_tag = match.group(1)
        sidecar = nba_report_sidecar(report)
        if sidecar.get("schema_version") != NBA_SIDECAR_SCHEMA:
            if game_tag not in sportsbet_by_tag and game_tag not in invalid_sportsbet_tags:
                warnings.append("missing_matching_sportsbet_json")
            warnings.append(f"nba_report_validation_failed:{game_tag}")
            game_status[game_tag] = "rejected"
            continue
        sportsbet_path = sportsbet_by_tag.get(game_tag)
        if not sportsbet_path:
            invalid = game_tag in invalid_sportsbet_tags
            if not invalid and sidecar.get("combos") == []:
                passed, blocks = firewall(report, None)
                if (passed is True or (passed is None and blocks == ["validator_not_found"])) and nba_report_sidecar(report) == sidecar:
                    game_status[game_tag] = "no_combo"
                    all_source_files.append(report.name)
                    continue
                if nba_report_sidecar(report) != sidecar or passed is not None or blocks != ["validator_not_found"]:
                    game_status[game_tag] = "rejected"
                    warnings.append(f"nba_firewall_blocked:{game_tag}")
                    continue
            warnings.append("invalid_matching_sportsbet_json" if invalid else "missing_matching_sportsbet_json")
            game_status[game_tag] = "rejected" if invalid else "source_missing"
            continue
        odds_before = _read_json(sportsbet_path)
        if (not _valid_sportsbet_payload(odds_before, analysis_date)
                or _sportsbet_tag(sportsbet_path, odds_before) != game_tag):
            warnings.append(f"nba_odds_changed_during_validation:{game_tag}")
            game_status[game_tag] = "rejected"
            continue
        passed, blocks = firewall(report, sportsbet_path)
        if passed is None and blocks == ["validator_not_found"] and sidecar.get("combos") == []:
            if _read_json(sportsbet_path) == odds_before and nba_report_sidecar(report) == sidecar:
                game_status[game_tag] = "no_combo"
                all_source_files.extend([sportsbet_path.name, report.name])
                continue
            game_status[game_tag] = "rejected"
            warnings.append(f"nba_report_changed_during_validation:{game_tag}")
            continue
        if passed is None:
            warnings.append(f"nba_firewall_unavailable:{game_tag}")
            game_status[game_tag] = "unverified" if blocks == ["validator_not_found"] else "rejected"
            continue
        if not passed:
            warnings.append(f"nba_firewall_blocked:{game_tag}")
            game_status[game_tag] = "rejected"
            continue
        if _read_json(sportsbet_path) != odds_before:
            warnings.append(f"nba_odds_changed_during_validation:{game_tag}")
            game_status[game_tag] = "rejected"
            continue
        if nba_report_sidecar(report) != sidecar:
            warnings.append(f"nba_report_changed_during_validation:{game_tag}")
            game_status[game_tag] = "rejected"
            continue
        source_files = [sportsbet_path.name, report.name]
        combos = nba_combos(sidecar, analysis_date, game_tag, source_files)
        # New formal publications are banker-only; older strategies stay available for history.
        if not include_legacy_strategies:
            combos = [row for row in combos if row["id"].endswith(":combo:1")]
        game_status[game_tag] = "recommended" if combos else "no_combo"
        # Banker-only means one SGM ticket, not an extra single-leg BET.
        game_recs = combos + (_build_nba_bankers(combos) if include_legacy_strategies else [])
        # The page can only tell "today" from "yesterday" by date.  The tip-off
        # lets it stop offering 確認落注 on a game that has already started
        # (2026-10-21: BOS@DET tipped 06:00 and still showed the button at noon).
        start_utc = _utc_iso(_read_json(sportsbet_path).get("event_start_time"))
        if start_utc:
            for rec in game_recs:
                rec["start_time_utc"] = start_utc
        recommendations.extend(game_recs)
        all_source_files.extend(source_files)

    analysis_cards = []
    saved_reports = []
    if firewall is nba_publication_firewall:
        from .nba_published_analysis import verified_published_reports
        live_ids = {row["id"] for row in recommendations}
        saved_reports = verified_published_reports(analysis_dir, analysis_date, firewall)
        for tag, report, odds_path, captured in saved_reports:
            odds = _read_json(odds_path)
            if not _valid_sportsbet_payload(odds, analysis_date):
                continue
            cards = nba_combos(nba_report_sidecar(report), analysis_date, tag,
                               [str(report.relative_to(analysis_dir)), str(odds_path.relative_to(analysis_dir))])
            for card in cards:
                if card["id"] in live_ids or card["odds_status"] != "sportsbet_sgm_quoted":
                    continue
                card.update(analysis_only=True, validation_status="analysis_only", decision="OBSERVE", category="published_analysis",
                            published_at=captured, odds_status="published_snapshot_price",
                            start_time_utc=_utc_iso(odds.get("event_start_time")))
                card["risk"] = "已驗證賽前快照；報價／傷停須重新驗證，唔係即時 +EV 或可直接投注建議。"
                analysis_cards.append(card)

    from .nba_latest_analysis import build_latest_analysis
    latest_saved = saved_reports
    if firewall is nba_publication_firewall:
        latest_saved = verified_published_reports(analysis_dir, analysis_date, firewall, include_warmup=True)
    latest_analysis = build_latest_analysis(analysis_dir, analysis_date, firewall, latest_saved)

    if not recommendations:
        if not warnings:
            warnings.append("no_validated_nba_combos")
        status = "blocked"
    else:
        status = "valid" if not warnings else "partial"
    return {
        "sport": "nba",
        "analysis_run_id": run_id,
        "generated_at": _utc_now(),
        "validation_status": status,
        "recommendations": recommendations,
        "analysis_cards": analysis_cards,
        "latest_analysis": latest_analysis,
        "game_status": game_status,
        "source_files": sorted(set(all_source_files)),
        "warnings": list(dict.fromkeys(warnings)),
    }


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return bool(row)


def _tennis_daily_view_module():
    """tennis_wc.publish.daily_view（唯讀）；「已完成分析」同零注原因嘅唯一定義喺嗰度。"""
    src = Path(__file__).resolve().parents[3] / "tennis-wong-choi" / "src"
    if str(src) not in sys.path:
        sys.path.append(str(src))
    from tennis_wc.publish import daily_view
    return daily_view


def _resolve_tennis_date(connection: sqlite3.Connection, target_date: Optional[str]) -> Optional[str]:
    if target_date:
        return target_date
    today = sydney_today()
    # 今日已完成分析（readiness ok）就係今日，就算 0 注、冇主要賽事、冇 market_predictions
    # （2026-12-29：73 場全部 UTR／ITF，feed 仲停喺 tennis:2026-12-28，補班兩次都報失敗）。
    # 未完成或者證明唔到就照舊攞最近有數據嗰日；嗰日唔係今日，補班會照報未發佈。
    try:
        if _tennis_daily_view_module().analysis_completed(connection, today):
            return today
    except ImportError:
        pass
    candidate_queries = [
        """
        SELECT MAX(m.match_date)
        FROM market_predictions mp
        JOIN matches m ON m.id = mp.match_id
        WHERE m.match_date <= ?
        """,
        """
        SELECT MAX(ct.match_date)
        FROM combo_tracker ct
        WHERE ct.match_date <= ?
        """,
    ]
    if _table_exists(connection, "odds_snapshots"):
        candidate_queries.append(
            """
            SELECT MAX(m.match_date)
            FROM odds_snapshots o
            JOIN matches m ON m.id = o.match_id
            WHERE o.source_provider = 'sportsbet' AND m.match_date <= ?
            """
        )
    row = connection.execute(
        "SELECT MAX(candidate_date) FROM ("
        + " UNION ALL ".join(
            f"SELECT ({query.strip()}) AS candidate_date" for query in candidate_queries
        )
        + ")",
        tuple(today for _ in candidate_queries),
    ).fetchone()
    return row[0] if row and row[0] else None


def _tennis_coverage(connection: sqlite3.Connection, analysis_date: str) -> Dict[str, Any]:
    """Expose the live-card completeness counters used by the dashboard."""
    fixtures = connection.execute(
        "SELECT COUNT(*) FROM matches WHERE match_date = ?",
        (analysis_date,),
    ).fetchone()[0]

    priced_match_ids: set[int] = set()
    singles_candidate_ids: set[int] = set()
    latest_scrape = None
    if _table_exists(connection, "odds_snapshots"):
        latest_scrape = connection.execute(
            """
            SELECT MAX(o.fetched_at)
            FROM odds_snapshots o
            JOIN matches m ON m.id = o.match_id
            WHERE m.match_date = ? AND o.source_provider = 'sportsbet'
            """,
            (analysis_date,),
        ).fetchone()[0]
        priced_rows = connection.execute(
            """
            SELECT DISTINCT m.id, t.name AS tournament_name
            FROM odds_snapshots o
            JOIN matches m ON m.id = o.match_id
            LEFT JOIN tournaments t ON t.id = m.tournament_id
            WHERE m.match_date = ? AND o.source_provider = 'sportsbet'
            """,
            (analysis_date,),
        ).fetchall()
        priced_match_ids = {int(row["id"]) for row in priced_rows}
        singles_candidate_ids = {
            int(row["id"])
            for row in priced_rows
            if not re.search(r"\bdoubles\b", str(row["tournament_name"] or ""), re.IGNORECASE)
        }

    # `run_daily_source_errors` is written at the END of a Tennis daily run (`tennis_wc.run._record_run`,
    # since the 2026-11-06 rebuild), after its predictions. Filtering predictions `>= latest marker`
    # counted 0 modelled matches every day, so every feed after 2026-11-20 was "unavailable" and the
    # live dashboard stayed on tennis:2026-11-20 (Kelvin 2026-11-29). Count every prediction for the
    # date up to the latest COMPLETED run: a match modelled by an earlier run that day (e.g. before a
    # rerun that skips started matches) is still modelled (Sol 2026-11-29). An in-progress run's rows
    # newer than the latest marker wait for its marker.
    latest_run_started = None   # kept for the panel: the latest completed run's marker
    if _table_exists(connection, "raw_api_responses"):
        row = connection.execute(
            """
            SELECT fetched_at
            FROM raw_api_responses
            WHERE provider_name = 'tennis_wc_pipeline'
              AND entity_type = 'run_daily_source_errors'
              AND entity_external_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (analysis_date,),
        ).fetchone()
        latest_run_started = row[0] if row else None

    def _run_window(alias: str) -> tuple[str, tuple[Any, ...]]:
        if not latest_run_started:
            return "", ()
        return f" AND {alias}.created_at <= ?", (latest_run_started,)

    modelled_match_ids: set[int] = set()
    latest_analysis = None
    if _table_exists(connection, "predictions"):
        time_clause, window = _run_window("p")
        params: tuple[Any, ...] = (analysis_date, *window)
        modelled_rows = connection.execute(
            f"""
            SELECT DISTINCT p.match_id, p.created_at
            FROM predictions p
            JOIN matches m ON m.id = p.match_id
            WHERE m.match_date = ?{time_clause}
            """,
            params,
        ).fetchall()
        modelled_match_ids = {int(row["match_id"]) for row in modelled_rows}
        latest_analysis = max(
            (row["created_at"] for row in modelled_rows if row["created_at"]),
            default=None,
        )
    elif _table_exists(connection, "feature_snapshots"):
        time_clause, window = _run_window("f")
        params = (analysis_date, *window)
        modelled_rows = connection.execute(
            f"""
            SELECT DISTINCT f.match_id, f.created_at
            FROM feature_snapshots f
            JOIN matches m ON m.id = f.match_id
            WHERE m.match_date = ?{time_clause}
            """,
            params,
        ).fetchall()
        modelled_match_ids = {int(row["match_id"]) for row in modelled_rows}
        latest_analysis = max(
            (row["created_at"] for row in modelled_rows if row["created_at"]),
            default=None,
        )
    else:
        modelled_rows = connection.execute(
            """
            SELECT DISTINCT mp.match_id, mp.created_at
            FROM market_predictions mp
            JOIN matches m ON m.id = mp.match_id
            WHERE m.match_date = ?
            """,
            (analysis_date,),
        ).fetchall()
        modelled_match_ids = {int(row["match_id"]) for row in modelled_rows}
        latest_analysis = max(
            (row["created_at"] for row in modelled_rows if row["created_at"]),
            default=None,
        )

    fixtures = int(fixtures or 0)
    priced = len(priced_match_ids)
    modelled = len(modelled_match_ids & singles_candidate_ids)
    return {
        "fixtures_found": fixtures,
        "sportsbet_priced_matches": priced,
        "singles_candidates": len(singles_candidate_ids),
        "modelled_matches": modelled,
        "unmodelled_priced_matches": len(singles_candidate_ids - modelled_match_ids),
        "priced_ratio": round(priced / fixtures, 4) if fixtures else None,
        "latest_sportsbet_scrape": latest_scrape,
        "latest_run_started": latest_run_started,
        "latest_analysis": latest_analysis,
        **_tennis_input_completeness(connection, analysis_date),
    }


def _tennis_input_completeness(connection: sqlite3.Connection,
                               analysis_date: str) -> Dict[str, Any]:
    """How many of today's priced fixtures have both players' real inputs.

    "Modelled" says a probability was produced, not that it was produced from
    anything. The model has 168 feature leaves and 164 of them are one signal
    -- past results -- re-sliced; only Elo, surface Elo, rest days and rank
    carry independent information, and 27% of predictions land within 0.05 of
    0.5 because they were priced without them.

    This is the number Phase 1 moves, so it belongs on the page rather than in
    a notebook: on the 49.5% of fixtures where all three are present the model
    draws level with the market (Delta log-loss +0.0161, CI [-0.0063, +0.0379]);
    on the rest it loses by +0.0639.
    """
    # The exporter reads a database it does not own, so it must not assume the
    # schema: a fixture or an older copy can carry `players` without these
    # columns, and an OperationalError here is swallowed by the caller's
    # `except sqlite3.Error` and turns the whole tennis panel into
    # "unavailable" -- a diagnostic taking down the thing it describes.
    if not _table_exists(connection, "players"):
        return {}
    player_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(players)").fetchall()
    }
    if not {"current_rank", "overall_elo"} <= player_columns:
        return {}
    # Rank is counted AS-OF, from `rankings_history`, because that is what the
    # model reads (`feature_builder._rank_as_of`). `players.current_rank` is a
    # mutable column with no date: counting it would overstate this number --
    # measured 58.8% against the model's own 31.2% on the same fixtures -- and a
    # progress indicator that flatters the thing it tracks is worse than none.
    has_asof = _table_exists(connection, "rankings_history")
    rank_expr = (
        """SUM(CASE WHEN EXISTS(SELECT 1 FROM rankings_history r
                     WHERE r.player_id = m.player_a_id AND r.ranking_date < m.match_date)
                 AND EXISTS(SELECT 1 FROM rankings_history r
                     WHERE r.player_id = m.player_b_id AND r.ranking_date < m.match_date)
                THEN 1 ELSE 0 END)"""
        if has_asof else
        "SUM(CASE WHEN pa.current_rank IS NOT NULL AND pb.current_rank IS NOT NULL THEN 1 ELSE 0 END)"
    )
    row = connection.execute(
        f"""
        SELECT COUNT(*) AS n,
               {rank_expr} AS ranked,
               SUM(CASE WHEN pa.overall_elo IS NOT NULL
                         AND pb.overall_elo IS NOT NULL THEN 1 ELSE 0 END) AS elo
        FROM matches m
        JOIN players pa ON pa.id = m.player_a_id
        JOIN players pb ON pb.id = m.player_b_id
        LEFT JOIN tournaments t ON t.id = m.tournament_id
        WHERE m.match_date = ?
          -- Doubles never enter the singles pipeline (`feature_builder` drops
          -- them), and a doubles "player" is a pair label with no ranking by
          -- definition. Counting them here would hold this number permanently
          -- down against fixtures the model is right to ignore -- 413 of the
          -- 1,636 unranked priced players are pairs.
          AND COALESCE(t.name, '') NOT LIKE '%Doubles%'
          AND pa.name NOT LIKE '%/%'
          AND pb.name NOT LIKE '%/%'
        """,
        (analysis_date,),
    ).fetchone()
    total = int(row["n"] or 0)
    if not total:
        return {}
    return {
        "both_players_ranked": int(row["ranked"] or 0),
        "both_players_ranked_ratio": round((row["ranked"] or 0) / total, 4),
        "both_players_elo": int(row["elo"] or 0),
        "both_players_elo_ratio": round((row["elo"] or 0) / total, 4),
    }


def _load_pricing_json(value: Any) -> Dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _tennis_outcome(status: Any) -> str:
    value = str(status or "PENDING").strip().lower()
    return {
        "win": "won",
        "won": "won",
        "loss": "lost",
        "lost": "lost",
        "void": "void",
        "push": "void",
    }.get(value, "pending")


def _tennis_prop_family(market_key: Any) -> str:
    key = str(market_key or "")
    if key.startswith("player_double_faults_"):
        return "player_double_faults"
    if key.startswith("player_total_games_"):
        return "player_total_games"
    if key.startswith("player_win_a_set_"):
        return "player_win_a_set"
    if key.startswith("first_set_winner_"):
        return "first_set_winner"
    if key.startswith("player_game_handicap_"):
        return "player_game_handicap"
    if key.startswith("player_set_handicap_"):
        return "player_set_handicap"
    if key.startswith("player_exact_set_score_"):
        return "player_exact_set_score"
    if key.startswith("total_match_games"):
        return "match_total_games"
    if key.startswith("total_aces") or key == "total_aces_in_the_match":
        return "match_total_aces"
    if "_aces" in key:
        return "player_aces"
    return key


def _normalise_tennis_quality(value: Any) -> float:
    quality = _safe_float(value) or 0.0
    if quality > 1.0:
        quality /= 100.0
    return max(0.0, min(1.0, quality))


def _tennis_confidence_score(data_quality: Any, family_stats: Dict[str, Any]) -> int:
    quality = _normalise_tennis_quality(data_quality)
    evidence = min(
        1.0, float(family_stats.get("scorecard_settled") or 0) / 120.0
    )
    try:
        advantage = float(family_stats["market_brier"]) - float(
            family_stats["model_brier"]
        )
        skill = max(0.0, min(1.0, 0.5 + advantage / 0.04))
    except (KeyError, TypeError, ValueError):
        skill = 0.25
    return round(100 * (0.45 * quality + 0.35 * evidence + 0.20 * skill))


def _tennis_stake_units(
    probability: Any,
    odds: Any,
    confidence_score: Any,
    *,
    combo: bool = False,
    early: bool = False,
) -> float:
    """Mirror Tennis' confidence-haircut tenth-Kelly display stake."""
    p = _safe_float(probability) or 0.0
    price = _safe_float(odds) or 0.0
    reliability = max(
        0.0, min(1.0, (_safe_float(confidence_score) or 0.0) / 100.0)
    )
    if not 0 < p < 1 or price <= 1 or reliability < 0.70:
        return 0.0
    full_kelly = (p * price - 1.0) / (price - 1.0)
    if full_kelly <= 0:
        return 0.0
    cap = 0.5 if early else 1.0 if combo else 2.0
    units = min(cap, full_kelly * 0.10 * 100.0 * reliability)
    units = max(0.5, units)
    return min(cap, round(units / 0.5) * 0.5)


def _tennis_source_quality(
    connection: sqlite3.Connection, row: Dict[str, Any]
) -> float:
    """Return the evidence quality of the model that priced this prop.

    Aces and double-fault models are built from serve-count history, so a
    general match feature score is neither necessary nor sufficient for those
    families.  Older dashboard fixtures/databases do not carry the newer
    subject-player fields; they retain the general-quality fallback instead of
    failing the export.
    """
    general = _normalise_tennis_quality(row.get("data_quality_score"))
    family = _tennis_prop_family(row.get("market_key"))
    if family not in {
        "player_aces", "match_total_aces", "player_double_faults"
    } or not _table_exists(connection, "player_match_history"):
        return general
    match_id = row.get("match_id")
    match_date = row.get("match_date")
    if match_id is None or not match_date:
        return general
    match = connection.execute(
        "SELECT player_a_id, player_b_id FROM matches WHERE id = ?",
        (match_id,),
    ).fetchone()
    if not match:
        return general
    subject = row.get("subject_player_id")
    if family == "match_total_aces":
        player_ids = (match["player_a_id"], match["player_b_id"])
        column = "ace_count"
    elif family == "player_aces" and subject is not None:
        opponent = (
            match["player_b_id"]
            if subject == match["player_a_id"] else match["player_a_id"]
        )
        player_ids = (subject, opponent)
        column = "ace_count"
    elif family == "player_double_faults" and subject is not None:
        player_ids = (subject,)
        column = "double_fault_count"
    else:
        return general
    history_columns = {
        item["name"]
        for item in connection.execute(
            "PRAGMA table_info(player_match_history)"
        ).fetchall()
    }
    if column not in history_columns:
        return general
    counts = [
        connection.execute(
            f"SELECT COUNT(*) FROM (SELECT 1 FROM player_match_history "
            f"WHERE player_id = ? AND match_date < ? AND {column} IS NOT NULL "
            "ORDER BY match_date DESC LIMIT 15)",
            (player_id, match_date),
        ).fetchone()[0]
        for player_id in player_ids if player_id is not None
    ]
    return min(counts, default=0) / 15.0


def _tennis_strategy_state(
    connection: sqlite3.Connection, as_of_date: Optional[str] = None
) -> Dict[str, Any]:
    """Mirror the pipeline's pre-registered prop evidence gate for display."""
    if not _table_exists(connection, "prop_tracker"):
        return {
            "status": "RESEARCH_ONLY",
            "enabled_families": [],
            "raw_scorecard_settled": 0,
            "reason": "prop_tracker unavailable",
        }
    prop_columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(prop_tracker)").fetchall()
    }
    canonical_clause = "AND p.side='over'" if "side" in prop_columns else ""
    # The pipeline's gate is fed by `model_vs_market_scorecard` and
    # `prop_roi_report`, both restricted to rows written before the match
    # started. This mirror read every row, so the page showed a better family
    # record than the gate it claims to mirror. `= 1`, never `!= 0`.
    pit_score_clause = pit_family_clause = ""
    if "is_point_in_time" in prop_columns:
        pit_score_clause = "AND p.is_point_in_time = 1"
        pit_family_clause = "AND prop_tracker.is_point_in_time = 1"
    if {"prop_scope", "subject_player_id"} <= prop_columns:
        canonical_clause += (
            " AND (p.prop_scope!='player_first_set' "
            "OR p.subject_player_id=m.player_a_id)"
        )
    score_date_clause = "AND p.match_date < ?" if as_of_date else ""
    score_params = (as_of_date,) if as_of_date else ()
    score_rows = connection.execute(
        f"""
        SELECT p.match_id, p.market_key, p.model_prob_raw, p.market_prob_fair, p.result_status
        FROM prop_tracker p JOIN matches m ON m.id=p.match_id
        WHERE p.result_status IN ('WON','LOST')
          AND p.model_prob_raw IS NOT NULL
          AND p.market_prob_fair IS NOT NULL
          {canonical_clause}
          {pit_score_clause}
          {score_date_clause}
        """,
        score_params,
    ).fetchall()
    raw_n = len(score_rows)
    subject_sql = (
        "subject_player_id"
        if "subject_player_id" in prop_columns else "NULL AS subject_player_id"
    )
    family_date_clause = (
        "AND prop_tracker.match_date < ?" if as_of_date else ""
    )
    family_params = (as_of_date,) if as_of_date else ()
    family_rows = connection.execute(
        f"""
        SELECT prop_tracker.match_id, prop_tracker.match_date, market_key,
               result_status, stake_units, profit_loss_units,
               {subject_sql},
               (SELECT MIN(fs.data_quality_score)
                FROM feature_snapshots fs
                WHERE fs.match_id = prop_tracker.match_id) AS data_quality_score
        FROM prop_tracker
        WHERE result_status IN ('WON','LOST')
          AND stake_units > 0
          AND is_value = 1
          AND blended_prob >= 0.58
          AND decimal_odds BETWEEN 1.30 AND 2.25
          AND edge > 0
          AND ev > 0
          {pit_family_clause}
          {family_date_clause}
        """,
        family_params,
    ).fetchall()
    families: Dict[str, Dict[str, float]] = {}
    for row in family_rows:
        item = dict(row)
        if _tennis_source_quality(connection, item) < 0.65:
            continue
        bucket = families.setdefault(
            _tennis_prop_family(row["market_key"]),
            {"settled": 0, "staked": 0.0, "pnl": 0.0},
        )
        bucket["settled"] += 1
        bucket["staked"] += float(row["stake_units"] or 0)
        bucket["pnl"] += float(row["profit_loss_units"] or 0)
    enabled = []
    validated = []
    early_main = []
    supported = (
        "match_total_aces", "player_aces", "player_double_faults",
        "player_total_games", "player_win_a_set", "first_set_winner",
        "player_game_handicap", "player_set_handicap",
        "player_exact_set_score",
    )
    recommendable_player_families = set(supported) - {"match_total_aces"}
    family_scores: Dict[str, list] = {}
    for row in score_rows:
        family_scores.setdefault(_tennis_prop_family(row["market_key"]), []).append(row)
    for family in supported:
        stats = families.setdefault(
            family, {"settled": 0, "staked": 0.0, "pnl": 0.0}
        )
        staked = float(stats.get("staked") or 0)
        stats["roi"] = float(stats.get("pnl") or 0) / staked if staked else None
        score_sample = family_scores.get(family) or []
        if score_sample:
            model_brier = sum(
                (float(row["model_prob_raw"]) - (1 if row["result_status"] == "WON" else 0)) ** 2
                for row in score_sample
            ) / len(score_sample)
            market_brier = sum(
                (float(row["market_prob_fair"]) - (1 if row["result_status"] == "WON" else 0)) ** 2
                for row in score_sample
            ) / len(score_sample)
        else:
            model_brier = market_brier = None
        score_count = (
            len({int(row["match_id"]) for row in score_sample})
            if family == "player_exact_set_score"
            else len(score_sample)
        )
        stats["scorecard_settled"] = score_count
        stats["model_brier"] = model_brier
        stats["market_brier"] = market_brier
        stats["recommendable_player_prop"] = family in recommendable_player_families
        qualified = (
            family in recommendable_player_families
            and score_count >= 120
            and model_brier is not None
            and market_brier is not None
            and model_brier <= market_brier - 0.005
            and int(stats.get("settled") or 0) >= 50
            and stats["roi"] is not None
            and stats["roi"] > 0
        )
        early_qualified = (
            not qualified
            and family in recommendable_player_families
            and score_count >= 50
            and model_brier is not None
            and market_brier is not None
            and model_brier <= market_brier - 0.005
            and int(stats.get("settled") or 0) >= 3
            and stats["roi"] is not None
            and stats["roi"] > 0
        )
        stats["tier"] = (
            "VALIDATED" if qualified
            else "EARLY_MAIN" if early_qualified
            else "RESEARCH_ONLY"
        )
        stats["enabled"] = qualified or early_qualified
        stats["validated"] = qualified
        stats["early_main"] = early_qualified
        if qualified or early_qualified:
            enabled.append(family)
        if qualified:
            validated.append(family)
        elif early_qualified:
            early_main.append(family)
    return {
        "status": (
            "VALIDATED_SINGLE" if validated
            else "EARLY_MAIN" if early_main
            else "RESEARCH_ONLY"
        ),
        "enabled_families": enabled,
        "validated_families": validated,
        "early_main_families": early_main,
        "raw_scorecard_settled": raw_n,
        "families": families,
        "reason": None if enabled else "minimum evidence gate not met",
    }


def _export_tennis_singles(
    connection: sqlite3.Connection,
    analysis_date: str,
    strategy: Dict[str, Any],
) -> List[Dict[str, Any]]:
    enabled = set(strategy.get("enabled_families") or [])
    if (
        not enabled
        or not _table_exists(connection, "prop_tracker")
        or not _table_exists(connection, "feature_snapshots")
    ):
        return []
    prop_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(prop_tracker)").fetchall()
    }
    subject_sql = (
        "p.subject_player_id"
        if "subject_player_id" in prop_columns else "NULL AS subject_player_id"
    )
    rows = connection.execute(
        f"""
        SELECT
            p.id, p.match_id, p.market_key, p.selection, p.side, p.line,
            p.decimal_odds, p.blended_prob, p.market_prob_fair, p.edge, p.ev,
            p.result_status, p.profit_loss_units, p.match_label,
            {subject_sql},
            (SELECT MIN(fs.data_quality_score)
             FROM feature_snapshots fs
             WHERE fs.match_id = p.match_id) AS data_quality_score,
            m.match_date, m.tour, m.round,
            pa.name AS player_a, pb.name AS player_b,
            t.name AS tournament_name
        FROM prop_tracker p
        JOIN matches m ON m.id = p.match_id
        LEFT JOIN players pa ON pa.id = m.player_a_id
        LEFT JOIN players pb ON pb.id = m.player_b_id
        LEFT JOIN tournaments t ON t.id = m.tournament_id
        WHERE m.match_date = ?
          AND p.is_value = 1
          AND p.result_status = 'PENDING'
          AND p.blended_prob >= 0.58
          AND p.decimal_odds BETWEEN 1.30 AND 2.25
        ORDER BY p.ev DESC, p.id
        """,
        (analysis_date,),
    ).fetchall()
    recommendations = []
    selected_matches: set[int] = set()
    for row in rows:
        item = dict(row)
        family = _tennis_prop_family(item.get("market_key"))
        if family not in enabled:
            continue
        source_quality = _tennis_source_quality(connection, item)
        if source_quality < 0.65:
            continue
        match_id = int(item["match_id"])
        if match_id in selected_matches:
            continue
        event_name = f"{item.get('player_a') or '?'} vs {item.get('player_b') or '?'}"
        line = item.get("line")
        selection = str(item.get("selection") or "").strip()
        if line is not None and str(line) not in selection:
            selection = f"{selection} {line:g}" if isinstance(line, (int, float)) else f"{selection} {line}"
        outcome = _tennis_outcome(item.get("result_status"))
        model_probability = _safe_float(item.get("blended_prob"))
        odds = _safe_float(item.get("decimal_odds"))
        family_stats = (strategy.get("families") or {}).get(family) or {}
        early = family_stats.get("tier") == "EARLY_MAIN"
        confidence_score = _tennis_confidence_score(
            source_quality, family_stats
        )
        recommendations.append(
            {
                "id": f"tennis:prop:{item['id']}",
                "sport": "tennis",
                "category": "early_main_prop" if early else "validated_prop",
                "event_date": item["match_date"],
                "event_name": event_name,
                "market": item.get("market_key"),
                "selection": selection,
                "odds": odds,
                "odds_status": "sportsbet_extracted",
                "bet_type": "single",
                "legs": [],
                "metrics": {
                    "model_probability": model_probability,
                    "hit_probability": model_probability,
                    "market_fair_probability": _safe_float(item.get("market_prob_fair")),
                    "edge": _safe_float(item.get("edge")),
                    "expected_value": _safe_float(item.get("ev")),
                    "data_quality": source_quality,
                    "confidence": confidence_score,
                    "confidence_score": confidence_score,
                    "stake_units": _tennis_stake_units(
                        model_probability, odds, confidence_score, early=early
                    ),
                    "profit_loss_units": _safe_float(item.get("profit_loss_units")),
                },
                "insight": (
                    f"{family} · EARLY_MAIN early profitable trend"
                    if early else f"{family} · evidence gate validated"
                ),
                "risk": (
                    "早期樣本有限；每注上限 0.5u，ROI 或模型優勢轉負即降級。"
                    if early else "模型即使已驗證仍有短期波動。"
                ),
                "decision": "BET",
                "confidence": confidence_score,
                "outcome": outcome,
                "actual": (
                    "待賽果"
                    if outcome == "pending"
                    else f"{item.get('result_status')} · {item.get('profit_loss_units') or 0:+g}u"
                ),
                "provenance": f"tennis_wc.db · prop_tracker#{item['id']}",
                "source_files": ["tennis-wong-choi/tennis_wc.db"],
                "validation_status": "valid",
                "context": {
                    "tour": item.get("tour"),
                    "round": item.get("round"),
                    "tournament": item.get("tournament_name"),
                    "match_id": item.get("match_id"),
                },
            }
        )
        selected_matches.add(match_id)
        if len(recommendations) == 2:
            break
    return recommendations


def _export_tennis_reference_singles(
    connection: sqlite3.Connection,
    analysis_date: str,
) -> List[Dict[str, Any]]:
    """Match-winner model-edge singles, exported as REFERENCE, never as BET.

    These are the rows the daily report lists under "參考：Match-winner 模型
    edge 單（唔係建議）".  The dashboard used to drop them entirely, so on every
    day the prop gate passed nothing the Tennis tab was blank while the report
    had 2-10 picks.  They stay out of ``recommendations`` (that list is the
    evidence-gated one) and carry the backtest warning with them.
    """
    if not _table_exists(connection, "predictions"):
        return []
    prediction_columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(predictions)").fetchall()
    }
    required = {
        "selection_name", "current_market_odds", "model_probability",
        "no_vig_market_probability", "edge", "minimum_acceptable_odds",
        "stake_units", "confidence", "risk", "decision",
    }
    if not required <= prediction_columns:
        # Optional section: an older schema must not block the gated feed.
        return []
    match_columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(matches)").fetchall()
    }
    start_sql = "m.start_time_utc" if "start_time_utc" in match_columns else "NULL AS start_time_utc"
    odds_filter = (
        "AND EXISTS (SELECT 1 FROM odds_snapshots o WHERE o.match_id = m.id"
        " AND o.source_provider = 'sportsbet')"
        if _table_exists(connection, "odds_snapshots") else ""
    )
    rows = connection.execute(
        f"""
        SELECT p.id, p.match_id, p.selection_name, p.current_market_odds,
               p.model_probability, p.no_vig_market_probability, p.edge,
               p.minimum_acceptable_odds, p.stake_units, p.confidence, p.risk,
               m.match_date, m.tour, m.round, {start_sql},
               pa.name AS player_a, pb.name AS player_b, t.name AS tournament_name
        FROM predictions p
        JOIN matches m ON m.id = p.match_id
        LEFT JOIN players pa ON pa.id = m.player_a_id
        LEFT JOIN players pb ON pb.id = m.player_b_id
        LEFT JOIN tournaments t ON t.id = m.tournament_id
        WHERE m.match_date = ?
          AND p.decision = 'BET'
          AND p.id IN (SELECT MAX(id) FROM predictions GROUP BY match_id)
          {odds_filter}
        ORDER BY p.edge DESC, p.id
        """,
        (analysis_date,),
    ).fetchall()
    picks = []
    for row in rows:
        item = dict(row)
        odds = _safe_float(item.get("current_market_odds"))
        if odds is None or odds <= 1:
            continue
        picks.append(
            {
                "id": f"tennis:reference:{item['id']}",
                "sport": "tennis",
                "category": "reference_model_edge",
                "event_date": item["match_date"],
                "start_time_utc": item.get("start_time_utc"),
                "event_name": f"{item.get('player_a') or '?'} vs {item.get('player_b') or '?'}",
                "market": "Match Winner",
                "selection": str(item.get("selection_name") or "").strip(),
                "odds": odds,
                "odds_status": "sportsbet_extracted",
                "bet_type": "single",
                "legs": [],
                "metrics": {
                    "model_probability": _safe_float(item.get("model_probability")),
                    "market_fair_probability": _safe_float(item.get("no_vig_market_probability")),
                    "edge": _safe_float(item.get("edge")),
                    "minimum_acceptable_odds": _safe_float(item.get("minimum_acceptable_odds")),
                    "stake_units": _safe_float(item.get("stake_units")),
                    "confidence": item.get("confidence"),
                },
                "insight": "Match-winner 模型 edge 單 · 只供參考，未通過正式落注閘。",
                "risk": (
                    "回測 15,299 注 walk-forward：呢類模型 edge 單長期 −5~−10%，edge 越大蝕越多。"
                    "要跟只可平注細注，賠率跌穿最低可接受即棄。"
                ),
                "decision": "BET",
                "outcome": "pending",
                "actual": "待賽果",
                "provenance": f"tennis_wc.db · predictions#{item['id']}",
                "source_files": ["tennis-wong-choi/tennis_wc.db"],
                "validation_status": "reference",
                "context": {
                    "tour": item.get("tour"),
                    "round": item.get("round"),
                    "tournament": item.get("tournament_name"),
                    "match_id": item.get("match_id"),
                },
            }
        )
    return picks


def _normalise_tennis_leg(leg: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(leg.get("id") or ""),
        "event_name": str(leg.get("match_label") or ""),
        "market": str(leg.get("market_name") or leg.get("market_key") or ""),
        "selection": str(leg.get("selection_name") or ""),
        "line": leg.get("line"),
        "odds": _safe_float(leg.get("odds")),
        "confidence": leg.get("confidence"),
        "confidence_score": leg.get("confidence_score"),
        "hit_probability": leg.get("hit_probability"),
        "edge": _safe_float(leg.get("edge")),
        "data_quality": _safe_float(leg.get("data_quality")),
    }


def _export_tennis_combos(
    connection: sqlite3.Connection,
    analysis_date: str,
    strategy: Dict[str, Any],
) -> List[Dict[str, Any]]:
    enabled = set(strategy.get("enabled_families") or [])
    if not enabled:
        return []
    rows = connection.execute(
        """
        SELECT combo_key, match_date, match_label, tier, legs_json, combo_odds,
               adjusted_confidence, adjusted_edge, stake_units, result_status,
               profit_loss_units, recorded_at
        FROM combo_tracker
        WHERE match_date = ?
          AND tier = 'PROP_2_LEG_TRIAL'
          AND result_status = 'PENDING'
        ORDER BY ((adjusted_confidence / 100.0) * combo_odds - 1.0) DESC,
                 recorded_at, combo_key
        """,
        (analysis_date,),
    ).fetchall()
    recommendations = []
    for row in rows:
        item = dict(row)
        try:
            raw_legs = json.loads(item.get("legs_json") or "[]")
        except (TypeError, ValueError):
            raw_legs = []
        legs = [_normalise_tennis_leg(leg) for leg in raw_legs if isinstance(leg, dict)]
        if len(legs) != 2 or len(raw_legs) != 2:
            continue
        if len({leg.get("match_id") for leg in raw_legs}) != 2:
            continue
        if any(
            _tennis_prop_family(leg.get("market_key")) not in enabled
            or float(leg.get("odds") or 0) < 1.30
            or float(leg.get("odds") or 0) > 2.25
            or float(leg.get("confidence") or 0) < 58
            or float(leg.get("confidence_score") or 0) < 70
            or _normalise_tennis_quality(leg.get("data_quality")) < 0.65
            for leg in raw_legs
        ):
            continue
        joint_probability = _product(
            float(leg.get("confidence") or 0) / 100 for leg in raw_legs
        )
        joint_ev = (
            float(joint_probability or 0) * float(item.get("combo_odds") or 0) - 1
        )
        if joint_ev < 0.03:
            continue
        combo_confidence = min(
            float(leg.get("confidence_score") or 0) for leg in raw_legs
        )
        combo_early = any(
            ((strategy.get("families") or {}).get(
                _tennis_prop_family(leg.get("market_key"))
            ) or {}).get("tier") == "EARLY_MAIN"
            for leg in raw_legs
        )
        outcome = _tennis_outcome(item.get("result_status"))
        selection = " + ".join(leg["selection"] for leg in legs if leg["selection"])
        recommendations.append(
            {
                "id": f"tennis:combo:{item['combo_key']}",
                "sport": "tennis",
                "category": (
                    "early_main_prop_combo" if combo_early
                    else "validated_prop_combo"
                ),
                "event_date": item["match_date"],
                "event_name": (
                    "2-match Combo · EARLY_MAIN_2_LEG" if combo_early
                    else "2-match Combo · VALIDATED_2_LEG"
                ),
                "market": "Tennis Multi",
                "selection": selection,
                "odds": _safe_float(item.get("combo_odds")),
                "odds_status": "sportsbet_extracted",
                "bet_type": "combo",
                "legs": legs,
                "metrics": {
                    "model_probability": _safe_float(joint_probability),
                    "hit_probability": _safe_float(joint_probability),
                    "confidence_score": combo_confidence,
                    "edge": _safe_float(item.get("adjusted_edge")),
                    "expected_value": _safe_float(joint_ev),
                    "stake_units": _tennis_stake_units(
                        joint_probability, item.get("combo_odds"),
                        combo_confidence, combo=True, early=combo_early,
                    ),
                    "profit_loss_units": _safe_float(item.get("profit_loss_units")),
                },
                "insight": (
                    "兩腳跨場 player prop · EARLY_MAIN early trend"
                    if combo_early else
                    "兩腳跨場 player prop · evidence gate validated"
                ),
                "risk": (
                    "早期兩腳組合上限 0.5u；任何一腳落空會令整注落空，"
                    "ROI 或模型優勢轉負即降級。"
                    if combo_early else
                    "組合注要逐腳結算；任何一腳落空會令整注落空。"
                ),
                "decision": "BET",
                "confidence": item.get("adjusted_confidence"),
                "outcome": outcome,
                "actual": "待賽果" if outcome == "pending" else str(item.get("result_status")),
                "provenance": f"tennis_wc.db · combo_tracker#{item['combo_key']}",
                "source_files": ["tennis-wong-choi/tennis_wc.db"],
                "validation_status": "valid",
            }
        )
        break
    return recommendations


def _tennis_verified_record(connection: sqlite3.Connection) -> Dict[str, Any]:
    """The record on rows that were provably written before the match started.

    The panel showed a family scorecard and four archived July props and no
    overall figure at all, which reads as "quietly ticking along". It is not.
    2026-08-26: 9,594 of 13,658 prop rows were written by one run on 08-10 for
    match dates going back to 05-10, and the whole tracker then read +2.86% ROI
    while the rows that can be shown to predate their match read -23.38%
    (95% CI [-33.92, -12.65]). The profitable-looking half is the half that
    cannot be timed.

    So the page states the admissible sample and its result, and how much is
    excluded. `is_point_in_time = 1` -- never `!= 0`, which would let the
    untimeable rows back in through NULL. Returns {} on an older database
    without the column rather than guessing.
    """
    if not _table_exists(connection, "prop_tracker"):
        return {}
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(prop_tracker)").fetchall()
    }
    if "is_point_in_time" not in columns:
        return {}
    row = connection.execute(
        """
        SELECT
          SUM(CASE WHEN is_point_in_time = 1 THEN 1 ELSE 0 END) AS graded,
          SUM(CASE WHEN is_point_in_time = 1 THEN stake_units ELSE 0 END) AS staked,
          SUM(CASE WHEN is_point_in_time = 1 THEN profit_loss_units ELSE 0 END) AS pnl,
          SUM(CASE WHEN is_point_in_time = 1 AND result_status = 'WON'
                   THEN 1 ELSE 0 END) AS won,
          SUM(CASE WHEN is_point_in_time IS NOT 1 THEN 1 ELSE 0 END) AS excluded
        FROM prop_tracker
        WHERE result_status IN ('WON','LOST') AND is_value = 1 AND stake_units > 0
        """
    ).fetchone()
    graded = int(row["graded"] or 0)
    staked = float(row["staked"] or 0.0)
    if not graded or staked <= 0:
        return {}
    return {
        "point_in_time_settled": graded,
        "point_in_time_won": int(row["won"] or 0),
        "point_in_time_roi": round(float(row["pnl"] or 0.0) / staked, 4),
        "excluded_from_judgement": int(row["excluded"] or 0),
        "live_stakes_placed": 0 if not _table_exists(connection, "prop_live_bets")
        else connection.execute("SELECT COUNT(*) FROM prop_live_bets").fetchone()[0],
    }


def _tennis_daily_views(connection: sqlite3.Connection, analysis_date: str) -> Dict[str, Any]:
    """K253 第 4 點：「今日預測」＋「值得考慮嘅注」零注原因，按賽日。

    全部由 tennis_wc.publish.daily_view.build 出（報告、Telegram 同一份），呢度唔計任何勝率或門檻。
    一定出悉尼今日同聽日（23:00 主卡係出聽日；休賽期分析日可以係幾日前），另加分析日。讀唔到就寫讀唔到，唔當冇賽事。
    """
    today = date.fromisoformat(sydney_today())
    days = sorted({analysis_date, today.isoformat(), (today + timedelta(days=1)).isoformat()} - {None, ""})
    try:
        daily_view = _tennis_daily_view_module()
    except ImportError as exc:
        return {d: {"match_date": d, "status": "unreadable", "error": f"ImportError: {exc}",
                    "predictions": [], "funnel": {}, "picks": 0, "no_pick_reason": "unreadable",
                    "no_pick_text": f"讀唔到 {d} 嘅資料，唔代表冇賽事。"} for d in days}
    return {d: daily_view.build(connection, d) for d in days}


def _export_tennis_recommendations_snapshot(db_path: Path, target_date: Optional[str] = None) -> Dict[str, Any]:
    """Export only evidence-gated Tennis prop recommendations."""
    db_path = Path(db_path)
    run_id = f"tennis:{target_date or 'unavailable'}"
    if not db_path.is_file():
        return _empty_snapshot("tennis", run_id, "unavailable", ["tennis_database_not_found"])
    try:
        connection = sqlite3.connect(str(db_path))
        connection.row_factory = sqlite3.Row
        required = ["matches", "players", "tournaments", "market_predictions", "combo_tracker"]
        missing = [table for table in required if not _table_exists(connection, table)]
        if missing:
            connection.close()
            return _empty_snapshot(
                "tennis",
                run_id,
                "blocked",
                [f"missing_tennis_table:{table}" for table in missing],
            )
        analysis_date = _resolve_tennis_date(connection, target_date)
        if not analysis_date:
            connection.close()
            return _empty_snapshot(
                "tennis",
                "tennis:unavailable",
                "unavailable",
                ["no_eligible_tennis_date"],
            )
        strategy = _tennis_strategy_state(connection, as_of_date=analysis_date)
        recommendations = _export_tennis_singles(connection, analysis_date, strategy)
        recommendations.extend(_export_tennis_combos(connection, analysis_date, strategy))
        reference_picks = _export_tennis_reference_singles(connection, analysis_date)
        coverage = _tennis_coverage(connection, analysis_date)
        verified_record = _tennis_verified_record(connection)
        daily_views = _tennis_daily_views(connection, analysis_date)
        connection.close()
    except sqlite3.Error as exc:
        return _empty_snapshot("tennis", run_id, "blocked", [f"tennis_database_error:{exc}"])

    # 分析日已完成（daily_view.analysis_completed）、揀注真係跑過、而零注原因係實數（唔係讀唔到／
    # 未有賽程／未到揀注時間）= 一個真答案，要照發分析日日期同原因，唔准變 unavailable 令舊日有注被還原。
    day_view = daily_views.get(analysis_date) or {}
    zero_pick_reason = day_view.get("no_pick_reason")
    if (recommendations or day_view.get("status") != "ok" or day_view.get("analysis_completed") is not True
            or not day_view.get("selected")
            or zero_pick_reason in (None, "unreadable", "no_fixtures", "not_selected_yet")):
        zero_pick_reason = None
    warnings = [] if recommendations else ["no_eligible_tennis_recommendations"]
    if zero_pick_reason:
        warnings.append(f"tennis_zero_pick:{zero_pick_reason}")
    return {
        "sport": "tennis",
        "analysis_run_id": f"tennis:{analysis_date}",
        "generated_at": _utc_now(),
        "validation_status": (
            "valid"
            if recommendations or coverage["modelled_matches"] > 0 or zero_pick_reason
            else "unavailable"
        ),
        "analysis_completed": day_view.get("analysis_completed") is True,
        "no_pick_reason": zero_pick_reason,
        "no_pick_text": day_view.get("no_pick_text") if zero_pick_reason else None,
        "recommendations": recommendations,
        "reference_picks": reference_picks,
        "strategy": strategy,
        "coverage": coverage,
        "verified_record": verified_record,
        "daily_views": daily_views,
        "source_files": [str(db_path)],
        "warnings": warnings,
    }


def export_tennis_snapshot(db_path: Path, target_date: Optional[str] = None) -> Dict[str, Any]:
    from .tennis_tracking import export_tennis_tracking

    snapshot = _export_tennis_recommendations_snapshot(db_path, target_date)
    snapshot["tracking"] = export_tennis_tracking(
        db_path, log_dir=Path(os.environ["TENNIS_LOG_DIR"]) if os.environ.get("TENNIS_LOG_DIR")
        else Path(db_path).parent / "data" / "logs")
    return snapshot


def validate_multisport_feed(feed: Dict[str, Any]) -> List[str]:
    """Return contract errors without mutating the supplied feed."""
    errors = []
    if feed.get("schema_version") != SCHEMA_VERSION:
        errors.append("unsupported_schema_version")
    sports = feed.get("sports")
    if not isinstance(sports, dict):
        return errors + ["sports_must_be_object"]
    seen = set()
    for sport in ("nba", "tennis"):
        snapshot = sports.get(sport) or {}
        cards = snapshot.get("analysis_cards") or []
        if not isinstance(cards, list):
            errors.append(f"analysis_cards_must_be_array:{sport}")
        elif any(not isinstance(card, dict) or card.get("analysis_only") is not True
                 or card.get("decision") != "OBSERVE" or card.get("validation_status") != "analysis_only"
                 for card in cards):
            errors.append(f"unsafe_analysis_card:{sport}")
        recommendations = snapshot.get("recommendations") or []
        if not isinstance(recommendations, list):
            errors.append(f"recommendations_must_be_array:{sport}")
            continue
        for recommendation in recommendations:
            recommendation_id = str(recommendation.get("id") or "")
            if not recommendation_id:
                errors.append(f"missing_recommendation_id:{sport}")
                continue
            if recommendation_id in seen:
                errors.append(f"duplicate_recommendation_id:{recommendation_id}")
            seen.add(recommendation_id)
            if (
                recommendation.get("decision") == "BET"
                and recommendation.get("validation_status") == "valid"
                and recommendation.get("odds") is None
            ):
                errors.append(f"missing_live_odds:{recommendation_id}")
    return errors


def build_multisport_feed(
    repo_root: Path,
    target_date: Optional[str] = None,
    tennis_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    repo_root = Path(repo_root)
    tennis_db = tennis_db_path or repo_root / "tennis-wong-choi" / "tennis_wc.db"
    feed = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utc_now(),
        "sports": {
            "nba": export_nba_snapshot(
                repo_root, target_date=target_date, archive_root=_nba_archive_root()
            ),
            "tennis": export_tennis_snapshot(tennis_db, target_date=target_date),
        },
    }
    from .nba_tracking import export_tracking
    # 只有 dashboard 出口打開收盤檔讀唔到嘅保護（未結注標「未能核對」）；forward 評估器照基準預設。
    # D32（Kelvin 2027-01-01）：正式精選開賽前收盤照計（settle_withdrawn）；凍結評估器照舊預設。
    feed["sports"]["nba"]["tracking"] = export_tracking(repo_root, guard_unavailable=True, official_featured=True,
                                                        settle_withdrawn=True)
    errors = validate_multisport_feed(feed)
    feed["validation_status"] = "valid" if not errors else "blocked"
    feed["validation_errors"] = errors
    return feed
