"""Read-only, uncapped Tennis model tracking; never promotes a recommendation.

One record per saved source row. CLV mirrors of props are deduplicated by
source identity. Untimed/late/disputed entries remain visible but cannot enter
point-in-time model ROI. Actual D1 wagers remain a separate authority.
"""

from datetime import datetime, timezone
import json
import math
import re
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from .tennis_reasons import pick_reasons


def _number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def _time(value):
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo is not None and d.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None


def _rows(c, table, where=""):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return None
    return [dict(r) for r in c.execute("SELECT * FROM " + table + where)]


def _json(value):
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def _state(value):
    return {"WON": "won", "LOST": "lost", "VOID": "void", "PUSH": "void", "PENDING": "pending"}.get(
        str(value or "PENDING").upper(), "unverified"
    )


def _subject(row, match, players):
    """Resolve only explicit subject identity belonging to this exact fixture."""
    raw = row.get("subject_player_id")
    if raw is None:
        encoded = re.fullmatch(r"player_win_a_set_(\d+)", str(row.get("market_key") or ""))
        raw = encoded.group(1) if encoded else None
    identity = int(str(raw)) if str(raw).isdigit() else None
    if identity not in (match.get("player_a_id"), match.get("player_b_id")):
        identity = None
    name = players.get(identity) if identity is not None else None
    return {"subject_player_id": identity if name else None, "subject_player_name": name or None}


def _match_predictions(c, match_ids):
    """Match-winner predictions for the featured matches, oldest first; {} if unreadable."""
    ids = [i for i in match_ids if i is not None]
    if not ids:
        return {}
    try:
        rows = c.execute(
            "SELECT id, match_id, selection_player_id, model_probability, no_vig_market_probability, created_at "
            f"FROM predictions WHERE match_id IN ({','.join('?' * len(ids))}) ORDER BY id", ids).fetchall()
    except sqlite3.Error:
        return {}
    out = {}
    for r in rows:
        out.setdefault(r["match_id"], []).append(dict(r))
    return out


def _prediction_at(rows, featured_at):
    """Latest prediction made no later than the pick (never one written after it)."""
    cutoff = _time(featured_at)
    if not rows or cutoff is None:
        return None
    usable = [r for r in rows if (made := _time(r.get("created_at"))) is not None and made <= cutoff]
    return max(usable, key=lambda r: (_time(r["created_at"]), r["id"])) if usable else None


def _sportsbet_event_id(c, match_id, cache):
    """Latest Sportsbet event id seen for a fixture, for the「開 Sportsbet」link; None if unknown."""
    if match_id is None:
        return None
    if match_id not in cache:
        try:
            row = c.execute(
                "SELECT event_id FROM odds_snapshots WHERE match_id = ? AND source_provider = 'sportsbet' "
                "ORDER BY id DESC LIMIT 1", (match_id,)).fetchone()
        except sqlite3.Error:
            row = None
        event = str(row["event_id"]) if row else ""
        cache[match_id] = event if event.isdigit() else None
    return cache[match_id]


def _courts(c):
    """(tournament_id, tour) -> surface ("" if unknown), same row order as the feature builder."""
    rows = _rows(c, "tournament_levels")
    if rows is None:
        return {}
    best = {}
    rank = lambda r: (r.get("source_provider") == "curated_tournament_metadata",
                      r.get("level") not in (None, "", "UNKNOWN", "未確認"),
                      r.get("surface") not in (None, ""), r.get("id") or 0)
    for r in rows:
        key = (r.get("tournament_id"), r.get("tour"))
        if key not in best or rank(r) > rank(best[key]):
            best[key] = r
    return {key: str(r.get("surface") or "") for key, r in best.items()}


def _shadow_arms(c, log_dir=None):
    """精選 shadow arms (paper only) beside the real 精選 over the same match dates.

    Rules, labels and the verdict ruler come from tennis_wc itself
    (select/featured_shadow.py, select/featured.py) so the page cannot drift
    from what is being tested. [] when the table or the package is missing.
    """
    import sys

    src = Path(__file__).resolve().parents[3] / "tennis-wong-choi" / "src"
    if str(src) not in sys.path:
        sys.path.append(str(src))
    try:
        from tennis_wc.select import featured, featured_shadow
    except Exception:  # noqa: BLE001 - a missing package must not break the export
        return []
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='featured_shadow_picks'").fetchone():
        return []

    def rows(sql, params):
        out = []
        for r in c.execute(sql, params).fetchall():
            row = dict(r)
            row["unit_profit"] = featured.unit_profit(row.get("result_status"), float(row["odds"]))
            out.append(row)
        return out

    def summary(perf):
        return {k: perf.get(k) for k in ("picks", "settled", "wins", "pending", "pnl", "roi", "ci_low", "ci_high")}

    arms = []
    for arm in featured_shadow.ARMS.values():
        shadow = featured_shadow.picks_with_results(c, arm.name, read_only=True)
        dates = sorted({r["match_date"] for r in shadow})
        real = rows("SELECT f.match_date, f.odds, p.result_status FROM featured_picks f "
                    "LEFT JOIN prop_tracker p ON p.id = f.prop_id WHERE f.match_date IN ({})".format(
                        ",".join("?" for _ in dates)), dates) if dates else []
        old_baseline, error = None, None
        if arm.name in featured_shadow.FORWARD_VERDICT_ARMS:
            try:   # 同 Telegram 凍結同一個剔後數字（剔有爭議賽果，日子照舊）
                old_baseline = featured_shadow.real_arm_same_dates(c, shadow, arm.name)
                shadow = featured_shadow.without_disputed(c, shadow)[0]
            except featured_shadow.DisputeCheckUnavailable as exc:
                error, shadow = f"dispute_check_unavailable:{exc}", []   # 唔出未剔數字
        perf = featured.performance(shadow)
        from tennis_wc.publish.telegram import load_forward_state
        reading = (featured.frozen_arm_reading(load_forward_state(log_dir), arm.name)
                   if arm.name not in {"pre_max20", "no_data_gate", "no_odds_cap"} else None)
        verdict = reading.result["verdict"] if reading and reading.valid else None
        if arm.name == "cap3" and verdict == "CONTINUE_TO_600":
            verdict = "未證實；250 注終止收集"
        target = featured.FORWARD_FIRST_VERDICT
        # 同總板一樣：凍結判決分中期／終判；中期照收集，另外顯示最新帳本進度。
        stage = verdict_settled = latest_settled = None
        verdict_note = reading.note() if reading else None
        if reading and reading.valid:
            stage = "final" if featured.frozen_is_final(arm.name, reading.result) else "interim"
            verdict_settled = reading.result["settled"]
            if stage == "interim":
                latest_settled, target = perf["settled"], featured.FORWARD_FINAL_VERDICT
            perf = reading.result["performance"]
            # 舊判決冇存同期對照就留空，唔可以用今日對照充當當時數字。
            old_baseline = reading.result.get("baseline") or featured.performance([])
        progress = None
        if arm.name == "pre_max20":
            state = load_forward_state(log_dir)
            final = state.get(featured.max20_state_key(featured_shadow.LIVE_MAX20_FINAL))
            frozen = final or state.get(featured.max20_state_key(featured_shadow.LIVE_MAX20_INTERIM)) or {}
            cmp = (final or {}).get("comparison") or featured_shadow.live_max20_comparison(c)
            verdict = frozen.get("verdict")
            verdict_note = (frozen.get("comparison") or {}).get("verdict_note")
            target = featured_shadow.LIVE_MAX20_FINAL if frozen else featured_shadow.LIVE_MAX20_INTERIM
            if frozen:
                stage = "final" if final else "interim"
                verdict_settled = frozen.get("settled")
                latest_settled = None if final else cmp["live"]["settled"]
            perf, real = cmp["shadow"], None
            dates = featured_shadow.paired_days(c, arm.name, min((r[0] for r in featured_shadow._max20_runs(c)), default="9999-12-31"))
            progress = {"settled": cmp["live"]["settled"], "target": target, "paired_days": cmp["paired_days"], "days": cmp["days"]}
        if arm.name == "no_data_gate":
            # EXP-20261130-01：進度同判決同 Telegram／總板一個函數（已核實配對日子），分母 = 配對日 live 已結算注數
            inp = featured_shadow.gate_inputs(c)
            cmp = featured.gate_comparison(inp["live"], inp["shadow"], inp["paired_days"])
            try:  # 已凍結嘅 no_data_gate:600 判決優先（同總板一樣，唔重算）
                from tennis_wc.publish.telegram import load_forward_state
                state = load_forward_state(log_dir)
            except Exception:  # noqa: BLE001
                state = {}
            verdict, target = featured.gate_display_verdict(cmp, state), featured.GATE_FINAL_VERDICT
            shadow, real = inp["shadow"], inp["live"]
            perf = featured.performance(shadow)
            dates = inp["paired_days"]
            progress = {"settled": cmp["live_settled"], "target": target, "paired_days": cmp["paired_days"],
                        "days": cmp["days"]}
        if arm.name == "no_odds_cap":
            inp = featured_shadow.gate_inputs(c, arm.name, featured.ODDS_CAP_SINCE)
            cmp = featured.gate_comparison(inp["live"], inp["shadow"], inp["paired_days"], threshold=featured.ODDS_CAP_VERDICT)
            from tennis_wc.publish.telegram import load_forward_state
            # 同總板同一個驗證器（cap3_spec）：殘缺／舊格式唔顯示判決，亦唔用即時重算頂上。
            fv = featured.frozen_core()
            key = f"no_odds_cap:{featured.ODDS_CAP_VERDICT}"
            state = load_forward_state(log_dir)
            cap = fv.check(state[key], featured.cap3_spec()) if key in state else fv.Reading(fv.UNJUDGED)
            verdict, verdict_note, stage = None, cap.note(), None
            verdict_settled = latest_settled = None
            if cap.valid:
                verdict, stage, verdict_settled = cap.result["verdict"], "final", cap.result["settled"]
                latest_settled = cmp["live_settled"]
            elif cap.state == fv.UNJUDGED and cmp["verdict"] is not None:
                verdict = "建議撤回 cap3（等 Kelvin）" if cmp["ci_high"] < 0 else "保留"
            target = featured.ODDS_CAP_VERDICT
            shadow, real, dates = inp["shadow"], inp["live"], inp["paired_days"]
            perf = featured.performance(shadow)
            # 有效凍結：進度用判決時樣本數；最新帳本另列 latest_settled（只供參考）。
            progress = {"settled": verdict_settled if cap.valid else cmp["live_settled"], "target": target,
                        "paired_days": cmp["paired_days"], "days": cmp["days"]}
        stop = featured_shadow.stop_note(arm, load_forward_state(log_dir))
        if stop:
            verdict_note = "；".join(x for x in (verdict_note, stop) if x)
        arms.append({
            "name": arm.name, "label": arm.label or arm.name, "experiment": arm.experiment,
            "since": dates[0] if dates else None, "target": target,
            "verdict": verdict,
            "verdict_stage": stage, "verdict_settled": verdict_settled, "latest_settled": latest_settled,
            "verdict_note": verdict_note, "shadow_frozen": bool(reading and reading.valid),
            "shadow": summary(perf), "real_same_dates": summary(cmp["live"] if arm.name == "pre_max20" else old_baseline if old_baseline is not None else featured.performance(real)),
            "progress": progress,
        })
        if error:
            arms[-1]["error"] = error
            if not reading.valid:   # 冇凍結判決：唔顯示任何未剔爭議嘅數字
                arms[-1]["shadow"], arms[-1]["real_same_dates"] = {}, {}
    return arms


def export_tennis_tracking(db_path, log_dir=None):
    result = {
        "status": "unavailable",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "records": [],
        "actual_bets": [],
        "covered_dates": [],
        "source_counts": {},
        "warnings": [],
    }
    import sys
    src = Path(__file__).resolve().parents[3] / "tennis-wong-choi" / "src"
    if str(src) not in sys.path:
        sys.path.append(str(src))
    try:   # EXP-20261227-02 A：開關開住而且凍結模型讀得到先標
        from tennis_wc.model import ml_alone
        if ml_alone.active():
            result["ml_alone_trial"] = {"label": ml_alone.LABEL, "tooltip": ml_alone.TOOLTIP}
    except (ImportError, AttributeError):
        pass
    if not db_path or not Path(db_path).is_file():
        result["warnings"] = ["tennis_tracking_database_unavailable"]
        return result
    try:
        with sqlite3.connect("file:" + str(Path(db_path).resolve()) + "?mode=ro", uri=True) as c:
            c.row_factory = sqlite3.Row
            # One read transaction: counts, results and identities share a view.
            c.execute("BEGIN")
            matches = {r["id"]: r for r in (_rows(c, "matches") or [])}
            courts = _courts(c)
            players = {r["id"]: r.get("name", "") for r in (_rows(c, "players") or [])}
            sources = {
                name: _rows(c, name)
                # One ledger (2026-11-06 rebuild): props, 精選, and real bets.
                # Older match/market/combo paper rows stay in the database as
                # history but are no longer shown.
                for name in ("prop_tracker", "prop_live_bets")
            }
            result["warnings"] = [f"missing_tracking_source:{name}" for name, rows in sources.items() if rows is None]
            records = []
            event_ids = {}

            def make(row, identity, kind):
                m = matches.get(row.get("match_id"), {})
                recorded = _time(row.get("recorded_at") or row.get("created_at"))
                start = _time(m.get("start_time_utc"))
                timed = bool(recorded and start and recorded < start)
                explicit = row.get("is_point_in_time")
                if explicit == 0:
                    timed = False
                elif explicit == 1 and not start:
                    timed = True
                disputed = m.get("fixture_status") == "DISPUTED" or m.get("source_provider") == "mock"
                if disputed:
                    timed = False
                day = (start.astimezone(ZoneInfo("Australia/Sydney")).date().isoformat() if start
                       else row.get("match_date") or m.get("match_date") or "")
                odds = _number(row.get("decimal_odds", row.get("odds_taken", row.get("odds"))))
                state = "unverified" if disputed else _state(row.get("result_status"))
                unit = None
                if odds is not None and odds > 1 and state in ("won", "lost", "void"):
                    stake, pnl = _number(row.get("stake_units")), _number(row.get("profit_loss_units"))
                    if stake and stake > 0 and pnl is not None:
                        unit = pnl / stake
                    else:
                        unit = odds - 1 if state == "won" else -1 if state == "lost" else 0
                event = f"{players.get(m.get('player_a_id')) or '?'} vs {players.get(m.get('player_b_id')) or '?'}"
                if not m:
                    event = row.get("match_label") or "賽事待核實"
                return {
                    "id": identity,
                    **_subject(row, m, players),
                    "day": day,
                    "event_name": event,
                    "start_time_utc": start.isoformat() if start else None,
                    "kind": kind,
                    "tier": row.get("tier") or "模型候選",
                    "tour": m.get("tour") or "",
                    "selection": row.get("selection") or "選項待核實",
                    "market": row.get("market_key") or "",
                    "odds": odds,
                    "state": state,
                    "unit_profit": unit,
                    "point_in_time": timed,
                    "recorded_at": row.get("recorded_at") or row.get("created_at"),
                    "model_probability": _number(row.get("model_prob_raw")) if kind == "prop" else _number(row.get("blended_prob")),
                    "no_vig_market_probability": _number(row.get("market_prob_fair")) if kind == "prop" else None,
                    "pricing_probability": _number(row.get("blended_prob")) if kind == "prop" else None,
                    # Only an open bet needs the link; settled rows skip the lookup.
                    "sportsbet_event_id": _sportsbet_event_id(c, row.get("match_id"), event_ids)
                    if state == "pending" else None,
                    "legs": [],
                    "evidence_note": "賽事身份待核實" if disputed
                    else "賽前時間已核實" if timed else "未有可核實賽前時間",
                }

            prop_ids = set()
            for r in sources["prop_tracker"] or []:
                if r.get("is_value") != 1:
                    continue
                prop_ids.add(r["id"])
                record = make(r, f"tennis:prop:{r['id']}", "prop")
                # Sportsbet's own English market and selection, so a bet can be
                # found on the site as written (Kelvin 2026-11-06).
                record["sportsbet_market"] = r.get("feed_market_name") or None
                if r.get("feed_selection_name"):
                    record["selection"] = r["feed_selection_name"]
                records.append(record)
            # 精選 (2026-11-05): frozen at the price each pick was sent at; the
            # result comes from prop_tracker, the single settlement source.
            # Read separately so a database without the table adds no warning.
            prop_by_id = {r["id"]: r for r in sources["prop_tracker"] or []}
            featured_rows = _rows(c, "featured_picks") or []
            from tennis_wc.select.visible_price import visible_price
            predictions = _match_predictions(c, [f.get("match_id") for f in featured_rows])
            try:
                from tennis_wc.model import past_odds
                from tennis_wc.select import featured as featured_module
                featured_module = featured_module if past_odds.active() else None
            except (ImportError, AttributeError):
                featured_module = None
            for f in featured_rows:
                base = prop_by_id.get(f.get("prop_id"), {})
                status = str(base.get("result_status") or "PENDING").upper()
                frozen = _number(f.get("odds"))
                pnl = None
                if frozen and frozen > 1:
                    pnl = {"WON": frozen - 1, "LOST": -1.0, "VOID": 0.0}.get(status)
                try:
                    evidence = json.loads(f.get("frozen_evidence_json") or "{}")
                    evidence = evidence if isinstance(evidence, dict) else {}
                    frozen_prop = evidence.get("prop") if isinstance(evidence.get("prop"), dict) else {}
                    frozen_match = evidence.get("match") if isinstance(evidence.get("match"), dict) else {}
                except (ValueError, TypeError):
                    frozen_prop, frozen_match = {}, {}
                row = {
                    **frozen_prop,
                    # Legacy pick (no frozen prop): same identity fallback as the reasons.
                    **({} if frozen_prop else {"subject_player_id": base.get("subject_player_id")}),
                    "match_id": f.get("match_id"),
                    "market_key": f.get("market_key"),
                    "selection": f.get("feed_selection_name") or f.get("selection"),
                    "decimal_odds": frozen,
                    "result_status": status,
                    "recorded_at": f.get("featured_at"),
                    "is_point_in_time": None,
                    "stake_units": 1.0 if pnl is not None else None,
                    "profit_loss_units": pnl,
                    "tier": f"精選 #{f.get('rank')}",
                }
                record = make(row, f"tennis:featured:{f.get('prop_id')}", "featured")
                # The card day is frozen with the pick. A match rescheduled past
                # midnight Sydney must not move yesterday's pick (and its result)
                # into today's card: 2026-11-10 showed 11 picks for a 10-a-day cap.
                record.update(
                    day=f.get("match_date") or record["day"],
                    featured=True,
                    featured_rank=f.get("rank"),
                    visible_price=visible_price(c, f),
                    sportsbet_market=f.get("feed_market_name") or None,
                )
                # The pick was chosen on the odds-blind model probability; the
                # blended value on the prop row is the market for some families.
                record["model_probability"] = _number(f.get("model_prob"))
                # Legacy picks have no frozen prop: use identity only, never mutable pricing evidence.
                identity = frozen_prop or {k: base.get(k) for k in ("side", "subject_player_id")}
                match = frozen_match or matches.get(f.get("match_id"), {})
                prediction = (_prediction_at(predictions.get(f.get("match_id")), f.get("featured_at"))
                              if not frozen_prop else None)
                record["reasons"] = pick_reasons(f, identity, match, players, prediction, None)
                # EXP-20270102-17：封存嗰份預測真係用咗混合先標（只標呢注）
                if featured_module is not None and featured_module.past_odds_used(c, f.get("frozen_evidence_json")):
                    record["past_odds"] = True
                records.append(record)
            props = {r["id"]: r for r in sources["prop_tracker"] or []}
            for r in sources["prop_live_bets"] or []:
                prop = props.get(r.get("prop_id"), {})
                actual = make(dict(prop, recorded_at=r.get("placed_at")), f"tennis:live:{r['id']}", "actual")
                # This is a real placement with its own taken price/stake.
                # Never expose the model's normalized $1 P/L as actual profit.
                actual.pop("unit_profit", None)
                actual.update(
                    odds=_number(r.get("odds_taken")),
                    stake_aud=_number(r.get("stake_aud")),
                    currency=r.get("currency") or "AUD",
                    placed_at=r.get("placed_at"),
                )
                result["actual_bets"].append(actual)
            ids = [r["id"] for r in records]
            if len(ids) != len(set(ids)):
                raise ValueError("duplicate_tennis_tracking_identity")
            mixed = sum(bool(r.get("past_odds")) for r in records)
            if mixed:          # 標籤文字；逐注標記同「呢頁幾多注」由頁面按當頁精選數（覆核甲 1）
                result["past_odds_trial"] = {"label": past_odds.LABEL, "tooltip": past_odds.TOOLTIP, "picks": mixed}
            try:
                result["shadow_arms"] = _shadow_arms(c, log_dir)
            except sqlite3.Error:
                result["shadow_arms"] = []
            try:
                from tennis_wc.select import featured
                result["max20_trial"] = featured.max20_active()
            except ImportError:
                result["max20_trial"] = False
            try:
                from tennis_wc.model import match as match_model
                if match_model.ELO_VERSION == "v2":
                    result["elo_v2_trial"] = match_model.ELO_V2_LABEL
            except (ImportError, AttributeError):
                pass
            result.update(
                status="valid" if any(v is not None for v in sources.values()) else "unavailable",
                records=records,
                covered_dates=sorted({r["day"] for r in records if r["day"]}),
                source_counts={name: len(rows) for name, rows in sources.items() if rows is not None},
            )
    except (sqlite3.Error, ValueError, KeyError) as exc:
        result.update(status="unavailable", records=[], actual_bets=[], warnings=[f"tennis_tracking_error:{exc}"])
    return result
