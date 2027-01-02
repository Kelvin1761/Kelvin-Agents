"""Telegram: 精選 cards, the unified ROI board row, forward-test milestones, alerts.

Audience (Kelvin 2026-11-05): 精選 and ROI go to ``content`` (Kelvin + Heison);
errors and system notices go to ``primary`` (Kelvin only). Credentials live in
``~/.wongchoi_notify.env``. 精選 messages are sent only when TENNIS_NOTIFY_BETS=1.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

_LOG = logging.getLogger("tennis_wc")
NOTIFY_ENV_PATH = Path.home() / ".wongchoi_notify.env"
FORWARD_STATE = "featured-forward-state.json"


def _env(path: Path | None = None) -> dict[str, str]:
    try:
        text = (path or NOTIFY_ENV_PATH).read_text()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        if sep:
            values[key.strip()] = value.strip().strip("'\"")
    return values


def targets(path: Path | None = None, *, audience: str = "primary") -> list[str]:
    values = _env(path)
    primary = values.get("WC_NOTIFY_TELEGRAM_CHAT")
    if not primary:
        return []
    out = [primary]
    if audience == "content":
        out += [x.strip() for x in re.split(r"[,;]", values.get("WC_NOTIFY_TELEGRAM_EXTRA", "")) if x.strip()]
    return list(dict.fromkeys(out))


def chunks(text: str, *, limit: int = 3800) -> list[str]:
    out: list[str] = []
    current = ""
    for line in text.splitlines():
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            out.append(current)
        while len(line) > limit:
            out.append(line[:limit])
            line = line[limit:]
        current = line
    if current:
        out.append(current)
    return out or [""]


def notify(text: str, *, audience: str = "primary", path: Path | None = None) -> bool:
    if os.environ.get("WC_TELEGRAM_DISABLE", "").strip().lower() in {"1", "true", "yes"}:
        return False
    token = _env(path).get("WC_NOTIFY_TELEGRAM_TOKEN")
    chats = targets(path, audience=audience)
    if not token or not chats:
        _LOG.info("Notify skipped: no Telegram credentials")
        return False
    sent = 0
    for chat in chats:
        ok = True
        for part in chunks(text):
            try:
                body = urllib.parse.urlencode({"chat_id": chat, "text": part}).encode()
                request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body)
                with urllib.request.urlopen(request, timeout=15) as response:
                    ok = ok and 200 <= response.status < 300
            except Exception as exc:  # noqa: BLE001 - one recipient failing is logged
                ok = False
                _LOG.warning("Notify failed for one %s recipient: %s", audience, exc)
                break
        sent += int(ok)
    if audience == "primary":
        try:
            skills = str(Path(__file__).resolve().parents[4] / '.agents' / 'skills')
            if skills not in sys.path:
                sys.path.insert(0, skills)
            from shared_wong_choi.notice_intake import record
            record(text, sender=Path(sys.argv[0]).stem, status="sent" if sent == len(chats) else "request_failed")
        except Exception:
            pass
    _LOG.info("Notify %s: %d/%d recipients", audience, sent, len(chats))
    return sent == len(chats)


def _default_log_dir() -> Path:
    return Path(os.environ.get("TENNIS_LOG_DIR") or (Path(__file__).resolve().parents[3] / "data" / "logs"))


def load_forward_state(log_dir: Path | None = None, *, strict: bool = False) -> dict:
    path = (log_dir or _default_log_dir()) / FORWARD_STATE
    try:
        state = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}
    if not isinstance(state, dict) and strict:
        raise ValueError("forward state is not an object")
    return state if isinstance(state, dict) else {}


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".featured-forward-")
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _seal_prices(match_date: str, added: list[dict], pool: list, now: datetime) -> None:
    """I429：精選凍結嗰刻，將每注實際價、來源、報價時間、模型版本、機率同成個候選池抄入四旺財共用嘅
    落注價封存。只抄唔揀（`featured_picks` 照舊係正本）；失敗只寫 log，唔阻出卡。"""
    if not added:
        return
    try:
        skills = str(Path(__file__).resolve().parents[4] / ".agents" / "skills")
        if skills not in sys.path:
            sys.path.append(skills)
        from shared_wong_choi import bet_price_seal
        candidates = [{"prop_id": c.prop_id, "match_id": c.match_id, "market_key": c.market_key,
                       "selection": c.selection, "odds": c.odds, "edge": c.edge, "ev": c.ev,
                       "model_prob": c.model_prob} for c in pool]
        bets = []
        for row in added:
            prop = json.loads(row["frozen_evidence_json"] or "{}").get("prop") or {}
            bets.append({
                "bet_id": f"tennis:{row['prop_id']}", "price": row["odds"],
                "source": "sportsbet",          # candidates() 只收 Sportsbet 定價（mock 已剔走）
                "quoted_at": prop.get("priced_at") or prop.get("recorded_at"),
                "start": row["start_time_utc"], "line": prop.get("feed_line"), "side": prop.get("side"),
                "selection": f"{row['match_label']}｜{row['feed_market_name']}｜{row['feed_selection_name']}",
                "ref": {"prop_id": row["prop_id"], "match_id": row["match_id"], "market_key": row["market_key"],
                        "feed_market_name": row["feed_market_name"],
                        "feed_selection_name": row["feed_selection_name"],
                        "market_prob_fair": prop.get("market_prob_fair"), "run_id": row["run_id"]},
                "model_version": row["rule"], "prob": row["model_prob"],
                "second_quote": {"missing": "網球精選係 Sportsbet 副盤；Betfair 只收獨贏盤，冇同線第二莊報價"},
                "candidates": candidates})
        bet_price_seal.seal("tennis", match_date, bets, sealed_at=now)
    except Exception as exc:  # noqa: BLE001 - diagnostics must never block publishing
        _LOG.warning("精選落注價封存 skipped: %s", exc)


def publish_featured(match_date: str, run_label: str, *, main: bool, before_send=None,
                     send: bool = True, log_dir: Path | None = None) -> list[dict]:
    """Record 精選 for the date, then send the main card or a top-up of new picks.

    ``send=False`` (the 21:00 pass) records and deploys but sends nothing.

    ``before_send`` runs between recording and sending (the dashboard deploy),
    so the dashboard already shows the picks when the message arrives.
    """
    from tennis_wc.store.db import get_connection
    from tennis_wc.select import featured, featured_shadow

    with get_connection() as conn:
        now = datetime.now(timezone.utc)
        run_id = featured.default_run_id(run_label, now)   # 同一輪 live／shadow 共用，逐輪配對（EXP-20261130-01）
        pool = featured.candidates(conn, match_date, now, require_complete=False)
        added = featured.record(conn, match_date, run_label, now=now, run_id=run_id, pool=pool)
        _seal_prices(match_date, added, pool, now)
        try:
            # Paper-only shadow arms (EXP-20261116-14); never sent, never block 精選.
            try:
                shadow_state = load_forward_state(log_dir, strict=True)
            except (OSError, ValueError) as exc:
                _LOG.warning("shadow 凍結狀態讀唔到：%s", exc)
                shadow_state = False
            featured_shadow.record(conn, match_date, run_label, now=now, run_id=run_id,
                                   candidates=pool, state=shadow_state)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("精選 shadow arms skipped: %s", exc)
        try:
            from tennis_wc.select.learning_seal import seal_run
            seal_run(conn, match_date, run_label, run_id, now)
        except Exception as exc:  # noqa: BLE001 - archival must never block publishing
            _LOG.warning("精選 learning seal skipped: %s", exc)
        today = featured.picks_with_results(conn, since=match_date, until=match_date)
        from tennis_wc.select.visible_price import visible_price
        for pick in today:
            pick["visible_price"] = visible_price(conn, pick)
            pick["past_odds_used"] = featured.past_odds_used(conn, pick.get("frozen_evidence_json"))
        perf = featured.performance(featured_shadow.old_rule_series(conn))
        gated_perf = featured.performance(featured_shadow.gated_live_series(conn))
        elo2_perf = featured.performance(
            [r for r in featured.picks_with_results(conn) if r.get("rule") == featured.rule_for_date(match_date)]
        ) if featured.rule_for_date(match_date) in featured.ZERO_BASED_RULES else None
        # 主卡「今日預測」＋零注原因（K253 第 4 點）；同 dashboard、報告同一份。只讀，讀唔到會寫讀唔到。
        from tennis_wc.publish import daily_view
        view = daily_view.build(conn, match_date) if main and send else None
    _LOG.info("精選 %s @ %s: +%d (total %d)", match_date, run_label, len(added), len(today))
    if before_send is not None:
        before_send()
    if not send:
        return added
    if main:
        message = featured.telegram_message(match_date, today, kind="main", perf=perf, gated_perf=gated_perf, elo2_perf=elo2_perf,
                                            state=load_forward_state(log_dir), view=view)
    elif added:
        new_ids = {row["prop_id"] for row in added}
        message = featured.telegram_message(match_date, [r for r in today if r["prop_id"] in new_ids],
                                            kind="topup", perf=perf, gated_perf=gated_perf, elo2_perf=elo2_perf,
                                            state=load_forward_state(log_dir))
    else:
        return added
    if os.environ.get("TENNIS_NOTIFY_BETS") == "1":
        if not notify(message, audience="content"):
            raise RuntimeError("featured Telegram send failed")
    return added


def _roi_board():
    shared = Path(__file__).resolve().parents[4] / ".agents" / "skills" / "shared_racing" / "scripts"
    if str(shared) not in sys.path:
        sys.path.insert(0, str(shared))
    import wongchoi_roi
    return wongchoi_roi


def _roi_row(profile: dict) -> dict:
    settled = int(profile.get("settled") or 0)
    return {"bets": settled, "hits": int(profile.get("wins") or 0),
            "stake": float(profile.get("staked") or settled), "pnl": float(profile.get("pnl") or 0.0)}


def featured_performance(match_date: str) -> dict:
    from tennis_wc.store.db import get_connection
    from tennis_wc.select import featured

    with get_connection() as conn:
        day = featured.picks_with_results(conn, since=match_date, until=match_date)
        overall = featured.picks_with_results(conn, until=match_date)
    return {"daily": featured.performance(day), "overall": featured.performance(overall),
            "by_day": settled_by_day(overall)}


def settled_by_day(rows: list[dict]) -> dict:
    """Per match-date board rows (settled, non-void 精選 only), for the dashboard Portfolio."""
    days: dict[str, dict] = {}
    for r in rows:
        if r.get("unit_profit") is None or r.get("result_status") == "VOID":
            continue
        cell = days.setdefault(str(r["match_date"]), {"bets": 0, "hits": 0, "stake": 0.0, "pnl": 0.0})
        cell["bets"] += 1
        cell["hits"] += int(r.get("result_status") == "WON")
        cell["stake"] += 1.0
        cell["pnl"] = round(cell["pnl"] + float(r["unit_profit"]), 4)
    return days


def send_roi_board(match_date: str, today: str) -> bool:
    """Yesterday's settled 精選 onto the unified Wong Choi ROI board (only if any settled)."""
    perf = featured_performance(match_date)
    board = _roi_board()
    entry = board.record("tennis", day=match_date, latest=_roi_row(perf["daily"]),
                         cumulative=_roi_row(perf["overall"]), days=perf["by_day"])
    if not (entry.get("latest") or {}).get("bets"):
        return False
    return notify(board.render(updated="tennis", today=today), audience="content")


def ml_forward_milestone(log_dir: Path) -> str | None:
    """機器學習勝率試上線（EXP-20261227-02 A）夠 3,000 場凍結判決，通知失敗會重試；開關閂咗就唔讀唔發。"""
    from tennis_wc.model import ml_alone
    from tennis_wc.select import ml_forward
    from tennis_wc.store.db import get_connection

    if not ml_alone.enabled():
        return None
    path = log_dir / FORWARD_STATE
    state = load_forward_state(log_dir, strict=True)
    for n in ml_forward.MILESTONES:
        if f"ml_alone:{n}" in state:
            continue
        with get_connection() as conn:
            result = ml_forward.comparison(conn, limit=n)
        verdict = ml_forward.verdict(result)
        if result["n"] < n or verdict is None:
            continue
        ci = result["rollback"]["ci"]
        message = (f"🎾 網球機器學習勝率（試上線）{n} 場檢查：{verdict}（實際 {result['n']} 場、{result['days']} 日）。"
                   f"A 減舊公式 Δlog-loss {result['rollback']['delta']:+.4f}，95% CI [{ci[0]:+.4f}, {ci[1]:+.4f}]，"
                   "負數＝A 準啲；下界 >0 先撤回。只係機率準唔準，未證明贏莊家。")
        if result["market"]["delta"] is not None:
            message += f"A 減市場 {result['market']['delta']:+.4f}（{result['market_n']} 場）。"
        state[f"ml_alone:{n}"] = {"verdict": verdict, "comparison": result, "message": message, "notification_pending": True}
        _atomic_json(path, state)
    sent = None
    for n in ml_forward.MILESTONES:
        sent = _send_frozen(path, state, f"ml_alone:{n}", sent_only=True) or sent
    return sent


def past_odds_forward_milestone(log_dir: Path) -> str | None:
    """過往賠率實力試上線（EXP-20270102-17）600／1,500 場各凍結一次（要 ≥20 個比賽日），通知失敗會重試；
    開關閂咗或者係數缺／停用就唔讀唔發（唔會 crash）。"""
    from tennis_wc.model import past_odds
    from tennis_wc.select import past_odds_forward
    from tennis_wc.store.db import get_connection

    if not past_odds.active():
        return None
    path = log_dir / FORWARD_STATE
    state = load_forward_state(log_dir, strict=True)
    for n in past_odds_forward.MILESTONES:
        if f"past_odds:{n}" in state:
            continue
        with get_connection() as conn:
            result = past_odds_forward.comparison(conn, limit=n)
        verdict = past_odds_forward.verdict(result)
        if result["n"] < n or verdict is None:
            continue
        ci = result["rollback"]["ci"]
        message = (f"🎾 網球過往賠率實力（試上線）{n} 場檢查：{verdict}（實際 {result['n']} 場、{result['days']} 日）。"
                   f"混合減 A Δlog-loss {result['rollback']['delta']:+.4f}，95% CI [{ci[0]:+.4f}, {ci[1]:+.4f}]，"
                   "負數＝混合準啲；下界 >0 先撤回。只係機率準唔準，仍未贏市場。")
        if result["market"]["delta"] is not None:
            message += f"混合減市場 {result['market']['delta']:+.4f}（{result['market_n']} 場）。"
        state[f"past_odds:{n}"] = {"verdict": verdict, "comparison": result, "message": message, "notification_pending": True}
        _atomic_json(path, state)
    sent = None
    for n in past_odds_forward.MILESTONES:
        sent = _send_frozen(path, state, f"past_odds:{n}", sent_only=True) or sent
    return sent


def forward_milestone(log_dir: Path) -> str | None:
    """新版精選、實力分、機器學習勝率同過往賠率實力各自夠數時凍結，通知失敗會重試。"""
    verdict = None
    failure = None
    for monitor in (ml_forward_milestone, past_odds_forward_milestone, _k253_forward_milestone, _elo_forward_milestone):
        try:
            verdict = monitor(log_dir) or verdict
        except Exception as exc:
            failure = exc
            _LOG.exception("%s failed", monitor.__name__)
    if failure is not None and verdict is None:
        raise failure
    return verdict


def _k253_forward_milestone(log_dir: Path) -> str | None:
    from tennis_wc.select import featured
    from tennis_wc.store.db import get_connection

    path = log_dir / FORWARD_STATE
    state = load_forward_state(log_dir, strict=True)
    key = featured.K253_FORWARD_KEY
    if featured.RULE not in featured.K253_RULES and key not in state:
        return None
    if key not in state:
        with get_connection() as conn:
            rows = featured.k253_forward_sample(conn)
        if len(rows) < featured.K253_FORWARD_TARGET:
            return None
        perf = featured.performance(rows)
        verdict = featured.k253_forward_verdict(perf)
        message = (f"🎾 網球精選 {featured.K253_RULE}：{perf['settled']} 注結算，"
                   f"ROI {perf['roi']:+.1%}，95% CI [{perf['ci_low']:+.1%}, {perf['ci_high']:+.1%}]。"
                   f"{verdict}。結果已凍結，系統唔會自動改精選規則。")
        spec = featured.k253_forward_spec()
        state[key] = {"frozen_spec": spec.version, "verdict": verdict, "settled": perf["settled"],
                      "performance": perf, "sample": [[r["prop_id"], r["result_status"], r["unit_profit"]] for r in rows],
                      "message": message, "notification_pending": True}
        _atomic_json(path, state)
    return _send_frozen(path, state, key, featured.k253_forward_spec(), sent_only=True)


def _elo_forward_milestone(log_dir: Path) -> str | None:
    from tennis_wc.model import match
    from tennis_wc.select import elo_forward
    from tennis_wc.store.db import get_connection

    if match.ELO_VERSION != "v2" or match.ELO_V2_SINCE is None:
        return None
    path = log_dir / FORWARD_STATE
    state = load_forward_state(log_dir, strict=True)
    milestones = elo_forward.MILESTONES
    missing = [n for n in milestones if f"elo_v2:{n}" not in state]
    if missing:
        for n in missing:
            with get_connection() as conn:
                result = elo_forward.comparison(conn, match.ELO_V2_SINCE, limit=n)
            if result["n"] < n or result["days"] < elo_forward.MIN_DAYS:
                continue
            ci = result["rollback"]["ci"]
            verdict = elo_forward.verdict(result)
            message = (f"🎾 實力分新版 {n} 場檢查：{verdict}（實際 {result['n']} 場、{result['days']} 日）。"
                       f"新版減舊版 Δlog-loss {result['rollback']['delta']:+.4f}，95% CI [{ci[0]:+.4f}, {ci[1]:+.4f}]，負數＝新版準啲。")
            if result["market"]["delta"] is not None:
                message += f"新版減市場 {result['market']['delta']:+.4f}（{result['market_n']} 場）。"
            state[f"elo_v2:{n}"] = {"verdict": verdict, "comparison": result,
                                    "message": message, "notification_pending": True}
            _atomic_json(path, state)
    sent = None
    for n in milestones:
        sent = _send_frozen(path, state, f"elo_v2:{n}", sent_only=True) or sent
    return sent


def _send_frozen(path: Path, state: dict, key: str, spec=None, *, sent_only=False) -> str | None:
    """發已凍結嘅判決訊息；失敗留低待發，下次重發同一句。舊紀錄冇待發標記，當已處理。
    有登記 spec 嘅要經共用核心驗到「有效」先發；殘缺就唔發判決、唔改 state。"""
    item = state.get(key)
    if not isinstance(item, dict):
        return None
    if not item.get("notification_pending"):
        return None
    if spec is not None:
        from tennis_wc.select import featured
        reading = featured.frozen_core().check(item, spec)
        if not reading.valid:
            _LOG.warning("%s frozen verdict not sent: %s", key, reading.note())
            return None
    try:
        if notify(item["message"], audience="primary"):
            receipt = dict(item, notification_pending=False, sent_at=datetime.now().isoformat())
            _atomic_json(path, {**state, key: receipt})
            state[key] = receipt
            return item["verdict"]
        else:
            _LOG.warning("%s verdict notification failed; will retry frozen message", key)
    except Exception:
        _LOG.exception("%s verdict notification failed; will retry frozen message", key)
    return None if sent_only else item["verdict"]


def _send_shadow(path: Path, state: dict, arm: str) -> str | None:
    """250 同 600 都可能仲未送到，順次序重發。"""
    from tennis_wc.select import featured

    first = featured.frozen_core().check(state.get(f"{arm}:{featured.FORWARD_FIRST_VERDICT}"), featured.shadow_spec(featured.FORWARD_FIRST_VERDICT))
    milestones = (featured.FORWARD_FIRST_VERDICT,) if arm == "cap3" and first.valid else (featured.FORWARD_FIRST_VERDICT, featured.FORWARD_FINAL_VERDICT)
    sent = [_send_frozen(path, state, f"{arm}:{n}", featured.shadow_spec(n)) for n in milestones]
    return next((v for v in reversed(sent) if v), None)


def shadow_forward_milestones(log_dir: Path) -> dict[str, str | None]:
    """Telegram once per 精選 shadow arm when it first reaches 250, and again at 600."""
    from tennis_wc.store.db import get_connection
    from tennis_wc.select import featured, featured_shadow

    state_path = log_dir / FORWARD_STATE
    out: dict[str, str | None] = {}
    with get_connection() as conn:
        for arm in featured_shadow.ARMS.values():
            if arm.name == "pre_max20":
                state = json.loads(state_path.read_text()) if state_path.exists() else {}
                milestones = (featured_shadow.LIVE_MAX20_INTERIM, featured_shadow.LIVE_MAX20_FINAL)
                missing = [m for m in milestones if featured.max20_state_key(m) not in state]
                cmp = featured_shadow.live_max20_comparison(conn) if missing else None
                if cmp and cmp["verdict"] is not None:
                    n = cmp["live"]["settled"]
                    for milestone in missing:
                        if n < milestone:
                            continue
                        verdict = cmp["verdict"]
                        confirmation = ("；確認變差" if cmp.get("confirmed_worse") else
                                        "；未確認變差" if cmp.get("confirmed_worse") is False else "")
                        if cmp.get("verdict_note"):
                            confirmation += "；" + cmp["verdict_note"]
                        message = (f"🎾 網球 max20 試上線 {milestone} 注：{verdict}；"
                                   f"同日配對 ROI 差（現役−pre_max20）{cmp['roi_diff']}，95% CI [{cmp['ci_low']}, {cmp['ci_high']}]；"
                                   f"EXP-20261216-09{confirmation}，等 Kelvin 決定。")
                        state[featured.max20_state_key(milestone)] = {
                            "verdict": verdict, "settled": n, "comparison": cmp,
                            "message": message, "notification_pending": True}
                        _atomic_json(state_path, state)
                result = None
                for milestone in milestones:
                    frozen = state.get(featured.max20_state_key(milestone))
                    if not frozen or not frozen.get("notification_pending"):
                        continue
                    result = frozen["verdict"]
                    try:
                        if notify(frozen["message"], audience="primary"):
                            frozen["notification_pending"] = False
                            frozen["sent_at"] = datetime.now().isoformat()
                            _atomic_json(state_path, state)
                    except Exception:
                        _LOG.exception("live_max20 verdict notification failed; will retry frozen result")
                out[arm.name] = result
                continue
            if arm.name == "no_odds_cap":
                inp = featured_shadow.gate_inputs(conn, arm.name, featured.ODDS_CAP_SINCE)
                cmp = featured.gate_comparison(inp["live"], inp["shadow"], inp["paired_days"], threshold=featured.ODDS_CAP_VERDICT)
                key = f"{arm.name}:{featured.ODDS_CAP_VERDICT}"
                state = json.loads(state_path.read_text()) if state_path.exists() else {}
                if cmp["verdict"] is not None and key not in state:
                    verdict = "建議撤回 cap3（等 Kelvin）" if cmp["ci_high"] < 0 else "保留"
                    message = (f"🎾 Tennis cap3 forward：{cmp['live_settled']} 注，{cmp['days']} 個完整配對日；"
                               f"live − no_odds_cap 每日盈虧差 95% CI [{cmp['ci_low']:+.2f}, {cmp['ci_high']:+.2f}]u。"
                               f"{verdict}（EXP-20261212-03）")
                    state[key] = {"verdict": verdict, "settled": cmp["live_settled"], "comparison": cmp,
                                  "message": message, "notification_pending": True}
                    _atomic_json(state_path, state)
                out[arm.name] = _send_frozen(state_path, state, key, featured.cap3_spec())
                continue
            if arm.name == "no_data_gate":
                continue  # 判法係同日整個 arm 盈虧比較，見 gate_forward_milestone
            state = json.loads(state_path.read_text()) if state_path.exists() else {}
            all_rows = featured_shadow.picks_with_results(conn, arm.name)
            try:
                rows, disputed = featured_shadow.without_disputed(conn, all_rows)
            except featured_shadow.DisputeCheckUnavailable as exc:
                _LOG.error("%s shadow verdict not frozen: %s", arm.name, exc)   # 唔當冇爭議；已凍結嘅照舊重發
                out[arm.name] = _send_shadow(state_path, state, arm.name)
                continue
            perf = featured.performance(rows)
            settled = perf["settled"]   # 剔後數字；里程碑、凍結、總板、dashboard 一致
            milestone = (featured.FORWARD_FINAL_VERDICT if settled >= featured.FORWARD_FINAL_VERDICT
                         else featured.FORWARD_FIRST_VERDICT if settled >= featured.FORWARD_FIRST_VERDICT else None)
            key = f"{arm.name}:{milestone}"
            first = featured.frozen_core().check(state.get(f"{arm.name}:{featured.FORWARD_FIRST_VERDICT}"), featured.shadow_spec(featured.FORWARD_FIRST_VERDICT))
            if arm.name == "cap3" and first.valid:
                out[arm.name] = _send_shadow(state_path, state, arm.name)
                continue
            if milestone is None or key in state:
                out[arm.name] = _send_shadow(state_path, state, arm.name)
                continue
            verdict = featured.forward_verdict(perf)
            real = featured_shadow.real_arm_same_dates(conn, all_rows, arm.name)   # 剔前日子，剔同一批爭議賽果
            exclusion = featured_shadow.exclusion_record(all_rows, rows, disputed)
            missing_rounds = featured_shadow.missing_rounds(conn, arm.name) if arm.name == "cap3" else 0

            def fmt(p):
                roi = f"{p['roi']:+.1%}" if p["roi"] is not None else "—"
                ci = f"[{p['ci_low']:+.1%}, {p['ci_high']:+.1%}]" if p["ci_low"] is not None else "—"
                return f"{p['settled']} 注｜中 {p['wins']}｜ROI {roi}｜95% CI {ci}"

            message = (f"🎾 Tennis 精選 shadow arm「{arm.name}」夠數（{milestone} 注）\n"
                       f"shadow：{fmt(perf)}\n"
                       f"同期舊現役規則：{fmt(real)}\n"
                       f"剔走有爭議賽果：shadow {len(disputed)} 注（已結算 {exclusion['settled_before']}→{settled}）；"
                       f"同期 {len(real['disputed_exclusion']['excluded'])} 注\n"
                       f"預先登記判決：{verdict}\n"
                       f"{arm.experiment}。紙上測試，系統唔會自動改精選規則，由 Kelvin 決定。")
            if missing_rounds:
                message += f"\n有 {missing_rounds} 輪狀態讀唔到，同期對照可能唔齊。"
            # 先凍結樣本同判決再發，之後先結算嘅注唔會改到第一次夠數嘅結果。
            state[key] = {"verdict": verdict, "settled": settled, "performance": perf, "baseline": real,
                          "sample": [[r.get("prop_id"), r["result_status"], r["unit_profit"]] for r in rows
                                     if r["unit_profit"] is not None and r["result_status"] != "VOID"],
                          "disputed_exclusion": exclusion,
                          "message": message, "notification_pending": True}
            if missing_rounds:
                state[key]["missing_rounds"] = missing_rounds
            _atomic_json(state_path, state)
            out[arm.name] = _send_shadow(state_path, state, arm.name)
    return out


def gate_forward_milestone(log_dir: Path) -> str | None:
    """EXP-20261130-01：門檻後 live 夠 600 注已結算，第一次判一次（同日整個 arm 盈虧比較）。"""
    from tennis_wc.store.db import get_connection
    from tennis_wc.select import featured, featured_shadow

    key = f"no_data_gate:{featured.GATE_FINAL_VERDICT}"
    state_path = log_dir / FORWARD_STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if key in state:
        return _send_frozen(state_path, state, key)
    with get_connection() as conn:
        cmp = featured_shadow.gate_comparison(conn)
    if cmp["verdict"] is None:
        return None
    ci = f"[{cmp['ci_low']:+.2f}, {cmp['ci_high']:+.2f}]u/日"
    message = (f"🎾 Tennis 精選數據門檻判決夠數（有對照日子嘅門檻後 live {cmp['live_settled']} 注）\n"
               f"同日比較（有門檻（12-14 起不設賠率上限）− 舊規則 no_data_gate，已核實配對 {cmp['paired_days']} 日）：{cmp['days']} 日｜總差 {cmp['total_diff']:+.2f}u｜"
               f"平均 {cmp['mean_daily_diff']:+.3f}u/日｜95% CI {ci}\n"
               f"預先登記判決：{cmp['verdict']}（GATE_HURTS＝門檻蝕底；GATE_HELPS＝門檻有幫助）\n"
               f"{featured.GATE_EXPERIMENT}。系統唔會自動改規則，由 Kelvin 決定。")
    state[key] = {"verdict": cmp["verdict"], "settled": cmp["live_settled"],
                  "comparison": cmp, "message": message, "notification_pending": True}
    _atomic_json(state_path, state)
    return _send_frozen(state_path, state, key)


def sharp_forward_milestone(log_dir: Path) -> str | None:
    """Telegram once when the Sportsbet-vs-Betfair paper test (EXP-20261116-23) reaches 300, and again at 1,000."""
    from tennis_wc.store.db import get_connection
    from tennis_wc.select import featured, sharp_forward

    if sharp_forward.STOPPED:  # Kelvin 2026-11-30: stopped, no further pushes
        return None
    with get_connection() as conn:
        rows = sharp_forward.picks_with_results(conn)
        counts = sharp_forward.decision_counts(conn)
    perf = featured.performance(rows)
    settled = perf["settled"]
    milestone = (sharp_forward.FINAL_VERDICT if settled >= sharp_forward.FINAL_VERDICT
                 else sharp_forward.FIRST_LOOK if settled >= sharp_forward.FIRST_LOOK else None)
    state_path = log_dir / FORWARD_STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    key = f"sharp:{milestone}"
    if milestone is None or key in state:
        return None
    verdict = sharp_forward.verdict(perf)
    roi = f"{perf['roi']:+.1%}" if perf["roi"] is not None else "—"
    ci = f"[{perf['ci_low']:+.1%}, {perf['ci_high']:+.1%}]" if perf["ci_low"] is not None else "—"
    clvs = [r["clv"] for r in rows if r.get("clv") is not None]
    clv = f"{sum(clvs) / len(clvs):+.1%}（{len(clvs)} 注有收市價）" if clvs else "—"
    message = (f"🎾 Tennis Sportsbet 對 Betfair 紙上測試夠數（{milestone} 注）\n"
               f"決定 {counts['decisions']} 場｜落注 {counts['bets']}｜已結算 {settled}｜中 {perf['wins']}\n"
               f"ROI {roi}｜95% CI {ci}｜平均 CLV {clv}\n"
               f"預先登記判決：{verdict}\n"
               f"{sharp_forward.EXPERIMENT}。紙上測試，唔會自動落真錢，由 Kelvin 決定。")
    if notify(message, audience="primary"):
        state[key] = {"verdict": verdict, "settled": settled, "sent_at": datetime.now().isoformat()}
        _atomic_json(state_path, state)
    return verdict


def earliest_price_milestone(log_dir: Path) -> str | None:
    """第一次夠數就凍結判決；通知未送到就下次重發同一句。"""
    from tennis_wc.select import earliest_price, earliest_price_eval
    from tennis_wc.store.db import get_connection

    result_path = log_dir / "earliest-price-verdict.json"
    state_path = log_dir / FORWARD_STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    key = "earliest_price:1540"
    item = state.get(key)
    if item and "message" not in item and item.get("notify_failed"):
        # 舊紀錄冇存訊息：只可以由當時凍結嘅判決檔砌返，檔案唔啱就唔重判。
        try:
            result = json.loads(result_path.read_text())
            if result["verdict"] == item["verdict"]:
                item.update(message=_earliest_price_message(result), notification_pending=True)
                _atomic_json(state_path, state)
        except (OSError, ValueError, KeyError, TypeError):
            _LOG.warning("earliest price failed notification cannot be rebuilt from frozen verdict")
    if item:
        verdict = _send_frozen(state_path, state, key)
        if item.get("sent_at") and item.get("notification_pending") is False and item.pop("notify_failed", None):
            _atomic_json(state_path, state)
        return verdict
    result = None
    if result_path.exists():
        try:
            result = json.loads(result_path.read_text())
            if not isinstance(result, dict) or not isinstance(result.get("overall"), dict) or not result.get("verdict"):
                raise ValueError("invalid verdict structure")
            for field in ("evaluable", "missing_rate"):
                if field not in result:
                    raise ValueError("missing verdict field")
            for field in ("mean", "ci_low", "ci_high"):
                if field not in result["overall"]:
                    raise ValueError("missing verdict field")
        except (ValueError, UnicodeDecodeError):
            logging.getLogger(__name__).warning("corrupt earliest price verdict; re-judging")
            result = None
    if result is None:
        with get_connection() as conn:
            rows = earliest_price.outcome_rows(conn)
        result = earliest_price_eval.evaluate(rows)
        if result["verdict"] is None:
            return None
        log_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=log_dir, prefix=".earliest-price-")
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(result, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, result_path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
    state[key] = {"verdict": result["verdict"], "message": _earliest_price_message(result),
                  "notification_pending": True}
    _atomic_json(state_path, state)
    return _send_frozen(state_path, state, key)


def _earliest_price_message(result: dict) -> str:
    overall = result["overall"]
    return (f"🎾 網球最早價研究夠數：{result['evaluable']} 場，未入分\n"
            f"配對 log-loss 差 {overall['mean']:+.5f}，95% CI "
            f"[{overall['ci_low']:+.5f}, {overall['ci_high']:+.5f}]；"
            f"缺失率 {result['missing_rate']:.1%}；判決 {result['verdict']}。")


def _earliest_price_note(missing, denominator, state):
    rate = f"{missing / denominator:.1%}" if denominator else "—"
    note = f"缺失率 {rate}（{missing}/{denominator}）"
    item = state.get("earliest_price:1540", {})
    if item.get("notification_pending") or item.get("notify_failed"):
        note += "；通知失敗"
    return note


def publish_forward_board(log_dir: Path) -> int:
    """共用 forward 總板（系統升級第 5 項）：精選、shadow arms、Sportsbet 對 Betfair 一份快照。唔推 Telegram。"""
    import importlib.util
    from tennis_wc.store.db import get_connection
    from tennis_wc.select import featured, featured_shadow, sharp_forward

    path = Path(__file__).resolve().parents[4] / ".agents" / "skills" / "shared_wong_choi" / "forward_board.py"
    spec = importlib.util.spec_from_file_location("wc_forward_board", path)
    fb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fb)
    state_path = log_dir / FORWARD_STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    fv = featured.frozen_core()

    def status(settled, final, decided_key):
        if decided_key in state:
            return "decided"
        return "ready" if settled >= final else "collecting"

    def perf_fields(p, verdict_fn):
        ci = (p["ci_low"], p["ci_high"]) if p.get("ci_low") is not None else None
        return {"roi": p.get("roi"), "ci": ci, "verdict": verdict_fn(p)}

    rows = []
    with get_connection() as conn:
        # 2026-12-08 停止時凍結；後續結算唔再改變呢個實驗嘅結果。
        rows.append(fb.row("featured", "網球精選前向測試（舊規則序列）", "EXP-20261105-10",
                           count=267, minimum=featured.FORWARD_FINAL_VERDICT, unit="注",
                           status="stop", note="REJECT，Kelvin 2026-12-08",
                           roi=-0.20912734082397014, ci=(-0.3263483146067418, -0.08878277153558055)))
        key = featured.K253_FORWARD_KEY
        target = featured.K253_FORWARD_TARGET
        if key in state:
            reading = fv.check(state[key], featured.k253_forward_spec())
            if reading.valid:
                frozen = reading.result
                note = f"{target} 注結果已凍結"
                if frozen.get("notification_pending"):
                    note += "；通知待重試"
                rows.append(fb.row(featured.K253_RULE, "網球精選 K253 新規則", "K253",
                                   count=frozen["settled"], minimum=target, unit="注", status="decided", note=note,
                                   **perf_fields(frozen["performance"], lambda _p: frozen["verdict"])))
            else:
                rows.append(fb.row(featured.K253_RULE, "網球精選 K253 新規則", "K253",
                                   count=0, minimum=target, unit="注", status="error", note=reading.note()))
        else:
            p = featured.performance(featured.k253_forward_sample(conn))
            rows.append(fb.row(featured.K253_RULE, "網球精選 K253 新規則", "K253",
                               count=p["settled"], minimum=target, unit="注", status=status(p["settled"], target, None),
                               note=f"{featured.K253_SINCE} 起獨立計；{target} 注結算後報 ROI 同 95% CI",
                               **perf_fields(p, lambda _p: None)))
        gate_inputs = featured_shadow.gate_inputs(conn)
        gate_cmp = featured.gate_comparison(gate_inputs["live"], gate_inputs["shadow"], gate_inputs["paired_days"])
        settled_days = set(gate_cmp["settled_days"])
        gp = featured.performance([r for r in gate_inputs["live"] if r["match_date"] in settled_days])
        rows.append(fb.row("featured_gated", "網球精選（數據門檻後 live，獨立序列）", featured.GATE_EXPERIMENT,
                           count=gp["settled"], minimum=featured.GATE_FINAL_VERDICT, unit="注",
                           status=status(gp["settled"], featured.GATE_FINAL_VERDICT,
                                         f"no_data_gate:{featured.GATE_FINAL_VERDICT}"),
                           **perf_fields(gp, lambda _p: featured.gate_display_verdict(gate_cmp, state))))
        for arm in featured_shadow.ARMS.values():
            if arm.name == "pre_max20":
                first, last = featured_shadow.LIVE_MAX20_INTERIM, featured_shadow.LIVE_MAX20_FINAL
                interim = state.get(featured.max20_state_key(first))
                final = state.get(featured.max20_state_key(last))
                frozen = final or interim or {}
                target = last if frozen else first
                count = final["settled"] if final else featured_shadow.live_max20_comparison(conn)["live"]["settled"]
                note = (frozen.get("comparison") or {}).get("verdict_note", "")
                if interim and not final:
                    note = f"{first} 注中期判決：{interim.get('verdict') or '未有紀錄'}。{note}"
                rows.append(fb.row("shadow_pre_max20", arm.label, arm.experiment, count=count, minimum=target,
                                   unit="注", status=status(count, target, featured.max20_state_key(target)),
                                   verdict=frozen.get("verdict"), note=note, interim=bool(interim and not final)))
                continue
            if arm.name == "no_data_gate":
                continue  # 判決已併入 featured_gated（同日整個 arm 比較）
            label = f"精選 shadow：{arm.label or arm.name}"
            if arm.name == "no_odds_cap":
                key = f"{arm.name}:{featured.ODDS_CAP_VERDICT}"
                reading = fv.check(state[key], featured.cap3_spec()) if key in state else fv.Reading(fv.UNJUDGED)
                if reading.valid:   # 凍結咗：只用凍結內容，唔再讀最新帳
                    rows.append(fb.row(f"shadow_{arm.name}", label, arm.experiment, count=reading.result["settled"],
                                       minimum=featured.ODDS_CAP_VERDICT, unit="注", status="decided",
                                       verdict=reading.result["verdict"]))
                    continue
                inp = featured_shadow.gate_inputs(conn, arm.name, featured.ODDS_CAP_SINCE)
                cmp = featured.gate_comparison(inp["live"], inp["shadow"], inp["paired_days"], threshold=featured.ODDS_CAP_VERDICT)
                rows.append(fb.row(f"shadow_{arm.name}", label, arm.experiment,
                                   count=cmp["live_settled"], minimum=featured.ODDS_CAP_VERDICT, unit="注",
                                   status="error" if reading.note() else status(cmp["live_settled"], featured.ODDS_CAP_VERDICT, None),
                                   note=reading.note()))
                continue
            reading = featured.frozen_arm_reading(state, arm.name)
            frozen = reading.result if reading.valid else {}
            if frozen and featured.frozen_is_final(arm.name, frozen):
                # 終判已凍結：只用凍結內容，唔再讀最新帳
                rows.append(fb.row(f"shadow_{arm.name}", label, arm.experiment, count=frozen["settled"],
                                   minimum=featured.FORWARD_FIRST_VERDICT if arm.name == "cap3" else featured.FORWARD_FINAL_VERDICT, unit="注", status="decided",
                                   note=("K253：250 注終止收集；原判決證據保留" if arm.name == "cap3" else f"判決凍結喺 {frozen['settled']} 注"),
                                   **perf_fields(frozen["performance"], lambda _p: ("未證實；已停收" if arm.name == "cap3" and frozen["verdict"] == "CONTINUE_TO_600" else frozen["verdict"]))))
                continue
            target = featured.FORWARD_FIRST_VERDICT if arm.name == "cap3" else featured.FORWARD_FINAL_VERDICT
            try:   # 同凍結同一個剔後數字
                p = featured.performance(featured_shadow.without_disputed(
                    conn, featured_shadow.picks_with_results(conn, arm.name))[0])
            except featured_shadow.DisputeCheckUnavailable as exc:
                rows.append(fb.row(f"shadow_{arm.name}", label, arm.experiment,
                                   count=frozen["settled"] if frozen else 0, minimum=target,
                                   unit="注", status="error", note=f"爭議賽果讀唔到，唔計進度：{exc}"))
                continue
            shown = {**p, "roi": None, "ci_low": None, "ci_high": None, **frozen["performance"]} if frozen else p
            latest = f"{p['roi']:+.1%}" if p["roi"] is not None else "—"
            rows.append(fb.row(f"shadow_{arm.name}", label, arm.experiment,
                               count=frozen["settled"] if frozen else p["settled"], minimum=target, unit="注",
                               status="error" if reading.note() else status(p["settled"], target, None),
                               note=reading.note() or (f"{frozen['settled']} 注中期判決 {frozen['verdict']}；最新 {p['settled']} 注 ROI {latest}（只供參考）"
                                                       if frozen else ""),
                               interim=bool(frozen) and not reading.note(),   # 健康報告照顯示中期判決＋最新進度
                               **perf_fields(shown, lambda _p: None)))   # 中期結果唔係終判，唔觸發停收
        for r in rows:   # K253 第 3 點：停收嘅 arm 由「收集中」改標「已停」；唔加判決。夠數待判（ready）、已判、錯誤照原樣
            name = "no_data_gate" if r["key"] == "featured_gated" else r["key"].removeprefix("shadow_")
            note = featured_shadow.stop_note(featured_shadow.ARMS.get(name), state)
            if note and r["status"] == "collecting":
                r["status"], r["note"] = "stop", "；".join(x for x in (note, r["note"]) if x)
        p = featured.performance(sharp_forward.picks_with_results(conn))
        if sharp_forward.STOPPED:
            rows.append(fb.row("sharp", "Sportsbet 對 Betfair 紙上測試", sharp_forward.EXPERIMENT,
                               count=p["settled"], minimum=sharp_forward.FINAL_VERDICT, unit="注",
                               status="stop", note=sharp_forward.STOP_REASON))
        else:
            rows.append(fb.row("sharp", "Sportsbet 對 Betfair 紙上測試", sharp_forward.EXPERIMENT,
                               count=p["settled"], minimum=sharp_forward.FINAL_VERDICT, unit="注",
                               status=status(p["settled"], sharp_forward.FINAL_VERDICT,
                                             f"sharp:{sharp_forward.FINAL_VERDICT}"),
                               **perf_fields(p, sharp_forward.verdict)))
    from tennis_wc.model import match
    if match.ELO_VERSION == "v2" and match.ELO_V2_SINCE is not None:
        from tennis_wc.select import elo_forward
        with get_connection() as conn:
            cmp = elo_forward.comparison(conn, match.ELO_V2_SINCE)
        final = elo_forward.MILESTONES[-1]
        rows.append(fb.row("elo_v2", match.ELO_V2_LABEL, elo_forward.EXPERIMENT,
                           count=cmp["n"], minimum=final, unit="場",
                           status=status(cmp["n"] if cmp.get("days", 0) >= elo_forward.MIN_DAYS else 0, final, f"elo_v2:{final}"),
                           verdict=(state.get(f"elo_v2:{final}") or state.get(f"elo_v2:{elo_forward.MILESTONES[0]}")
                                    or {}).get("verdict")))
    from tennis_wc.model import ml_alone
    if ml_alone.active():
        from tennis_wc.select import ml_forward
        with get_connection() as conn:
            cmp = ml_forward.comparison(conn)
        final = ml_forward.MILESTONES[-1]
        rows.append(fb.row("ml_alone", ml_alone.LABEL, ml_forward.EXPERIMENT,
                           count=cmp["n"], minimum=final, unit="場",
                           status=status(cmp["n"] if cmp.get("days", 0) >= ml_forward.elo_forward.MIN_DAYS else 0, final, f"ml_alone:{final}"),
                           note="A 減舊公式 log-loss；95% CI 下界 >0 撤回；未證明贏莊家",
                           verdict=(state.get(f"ml_alone:{final}") or {}).get("verdict")))
    from tennis_wc.model import past_odds
    if past_odds.active():
        from tennis_wc.select import past_odds_forward
        with get_connection() as conn:
            cmp = past_odds_forward.comparison(conn)
        final = past_odds_forward.MILESTONES[-1]
        rows.append(fb.row("past_odds", past_odds.LABEL, past_odds_forward.EXPERIMENT,
                           count=cmp["n"], minimum=final, unit="場",
                           status=status(cmp["n"] if cmp.get("days", 0) >= past_odds_forward.elo_forward.MIN_DAYS else 0, final, f"past_odds:{final}"),
                           note="混合減 A log-loss；600／1,500 場 95% CI 下界 >0 撤回；仍未贏市場",
                           verdict=(state.get(f"past_odds:{final}") or state.get(f"past_odds:{past_odds_forward.MILESTONES[0]}")
                                    or {}).get("verdict")))
    from tennis_wc.select import earliest_price, earliest_price_eval
    with get_connection() as conn:
        ep_rows = earliest_price.outcome_rows(conn)
    eligible = [r for r in ep_rows if r.get("decision_id") is not None]
    missing = sum(r.get("early_id") is None or r["early_id"] == r["decision_id"] for r in eligible)
    n = sum(r.get("early_id") is not None and r["early_id"] != r["decision_id"]
            and r.get("winner_a") in (0, 1) and r["card_date"][:7] > earliest_price_eval.START_MONTH
            for r in eligible)
    rows.append(fb.row("earliest_price", "最早價走勢（未入分）", "tennis-earliest-price",
                       count=n, minimum=earliest_price_eval.MILESTONE, unit="場",
                       status=status(n, earliest_price_eval.MILESTONE, "earliest_price:1540"),
                       note=_earliest_price_note(missing, len(eligible), state)))
    fb.publish("tennis", rows)
    return len(rows)


def tennis_source_alert(log_dir: Path, source_errors: list[dict]) -> bool:
    """Notify once per continuous layout incident; retry failed delivery."""
    path = log_dir / "tennis-source-alert-state.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    bad = any("SourceLayoutChanged" in str(e.get("error", "")) and
              str(e.get("source", "")).startswith("tennisexplorer") for e in source_errors)
    if bad and not state.get("open"):
        if notify("⚠️ 網球 TennisExplorer 來源佈局改變，賽果及歷史資料可能缺失；請檢查。", audience="primary"):
            _atomic_json(path, {"open": True})
            return True
    elif not source_errors and state.get("open"):
        _atomic_json(path, {"open": False})
    return False
