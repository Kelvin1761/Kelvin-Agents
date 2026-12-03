"""EXP-20261203-01 修訂 7：今季 (b) —— M3 會唔會令今季真實盤口嘅機率準度變差。

母體：今季（target_date >= 2026-11-01）market ledger 每條腿第一個開波前 production model_obs，
有價、有核實結算（hit／miss）。每條腿用佢當時嗰個 immutable prediction snapshot 入面凍結嘅
`nba_game_data_<tag>.json`（含 21:00 production 傷停名單）＋`Sportsbet_Odds_<tag>.json`，
用接線分支嘅 live `nba_engine.legs.build_legs` **重算**：
  M2 版 = WC_NBA_MINUTES_MODEL=m2 嘅 p_final；M3 版 = 預設 m3 嘅 p_final。
M3 特徵（first／returning pool）要 `m3_history`；舊 snapshot 冇存，所以用 live 嘅
`nba_minutes.team_features` 由 ESPN box-score 本機 cache 重建：只用 game 日期嚴格早過
該場 US 日（`history_cutoff_day`）嘅比賽，即係當時已知嘅上陣紀錄。Out 名單只讀 snapshot 自己嘅 injuries。
舊 snapshot 冇 `absent_prev`（M2 前）就同樣用嗰份重建補（只影響 M2 嘅 pool_persist）。

結果：log-loss 差 = M3 − M2（逐腿，結算二元），按日 bootstrap 2,000、seed 20261205。

用法：PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 season_b.py
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[4]
# M3_CODE_ROOT：想固定喺某個 code 狀態（例如 git archive 出嚟嘅接線 commit）就設呢個；預設用本 repo。
CODE_ROOT = Path(os.environ.get("M3_CODE_ROOT") or REPO)
NBA = CODE_ROOT / ".agents/skills/nba"
sys.path.insert(0, str(NBA))
sys.path.insert(0, str(REPO / "Horse_Racing_Dashboard/backend"))

HERE = Path(__file__).resolve().parent
LEDGER = Path.home() / "WongChoiData/NBA_Market_Eval/ledger"
ANALYSIS = Path.home() / "WongChoiData/Wong Choi NBA Analysis"
SCHEDULER = Path.home() / "wongchoi-scheduler"   # newest days' snapshots can still live here
START = "2026-11-01"
SEED, N_BOOT = 20261205, 2000
ENV = "WC_NBA_MINUTES_MODEL"
ROUNDING_TOL = 1e-4
ZERO_TOL = 1e-12
MARKET = {"PTS": "pts", "REB": "reb", "AST": "ast", "FG3M": "fg3m"}


class OfflineHistory(RuntimeError):
    """ESPN box-score cache lacks a game the reconstruction needs (never fetch: point-in-time)."""


def ll(p, y):
    p = min(max(float(p), 1e-6), 1 - 1e-6)
    return -math.log(p if y else 1 - p)


@contextlib.contextmanager
def minutes_mode(mode):
    old = os.environ.get(ENV)
    if mode is None:
        os.environ.pop(ENV, None)
    else:
        os.environ[ENV] = mode
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = old


def game_day(package):
    """US game date of the event: same rule as the extractor's history_cutoff_day."""
    text = str((package.get("meta") or {}).get("date"))
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("Australia/Sydney"))
    return parsed.astimezone(ZoneInfo("America/New_York")).date()


# ---------------------------------------------------------------- history reconstruction
_SEASON_CACHE = {}


def install_offline_history():
    """Point-in-time and offline: ESPN cache only, no network, cache hits ignore freshness."""
    import nba_espn_http
    import nba_espn_league

    def cached_only(url, *, get=None, timeout=15, fresh_after=None):
        hit = nba_espn_http.cached(url, datetime(1970, 1, 1, tzinfo=timezone.utc))
        if hit is None:
            raise OfflineHistory(url)
        return hit

    nba_espn_http.get_json = cached_only
    real = nba_espn_league.season_games

    def memo(season, date_to, *, get=None, season_types=(nba_espn_league.REGULAR_SEASON,)):
        key = (season, date_to, tuple(season_types))
        if key not in _SEASON_CACHE:
            _SEASON_CACHE[key] = real(season, date_to, get=None, season_types=season_types)
        return _SEASON_CACHE[key]

    nba_espn_league.season_games = memo
    return memo


def reconstruct_context(package):
    """minutes_context rebuilt from games strictly before this event's US day.

    Returns the live `nba_minutes.game_context` dict (teams / absent_prev / m3_history)."""
    import nba_minutes
    meta = package.get("meta") or {}
    away, home = (meta.get("away") or {}).get("abbr"), (meta.get("home") or {}).get("abbr")
    ctx = nba_minutes.game_context(meta.get("roster_season"), meta.get("history_date_to"), game_day(package), (away, home))
    return ctx


def with_history(package, ctx):
    """Package whose minutes_context keeps the production `teams` (and `absent_prev` when it has
    one) and adds the reconstructed `m3_history` (+ `absent_prev` if production had none)."""
    out = dict(package)
    mc = dict(package.get("minutes_context") or {})
    mc["m3_history"] = ctx["m3_history"]
    if "absent_prev" not in mc:
        mc["absent_prev"] = ctx["absent_prev"]
    out["minutes_context"] = mc
    return out


def teams_agreement(package, ctx):
    """Max abs difference between production `teams` features and the reconstruction."""
    worst, compared, missing = 0.0, 0, 0
    prod = (package.get("minutes_context") or {}).get("teams") or {}
    for team, players in prod.items():
        rec = ctx["teams"].get(team, {})
        for pid, f in players.items():
            g = rec.get(pid)
            if g is None:
                missing += 1
                continue
            for k, v in f.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and k in g:
                    worst = max(worst, abs(float(v) - float(g[k])))
            compared += 1
    return worst, compared, missing


# ---------------------------------------------------------------- recompute
def recompute(odds, package):
    """[{key, p_v2, p_ms, p_m2, p_m3, first, returning, affected, p_ms2_m2}] for every leg."""
    from nba_engine import legs as L
    built, _ = L.build_legs(odds, package)
    rows = []
    for leg in built:
        with minutes_mode("v2"):
            p_v2 = leg.p_final
        with minutes_mode("m2"):
            p_m2 = leg.p_final
        with minutes_mode(None):
            p_m3 = leg.p_final
        rows.append({
            "key": (leg.player, MARKET[leg.stat], float(leg.line)),
            "p_v2": p_v2, "p_ms": leg.p_ms, "p_ms2": leg.p_ms2, "p_m2": p_m2, "p_m3": p_m3,
            "p_ms2_m2": leg.p_ms2_m2,
            "first": float(leg.first_game_out_pool or 0.0), "returning": float(leg.returning_pool or 0.0),
            "affected": float(leg.first_game_out_pool or 0.0) > 0 or float(leg.returning_pool or 0.0) > 0,
            "moved": p_m3 != p_m2,
        })
    return rows


# ---------------------------------------------------------------- ledger + snapshots
def ledger_rows(ledger=LEDGER, start=START):
    """first pre-tip production model_obs per leg, plus verified settlements (None if unsettled)."""
    from services.nba_tracking import _verified_settlement
    out = []
    for path in sorted(Path(ledger).glob("????-??-??.jsonl")):
        day = path.stem
        if day < start:
            continue
        obs, settle = {}, {}
        for line in path.open():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("target_date") != day:
                continue
            key = (r.get("game_tag"), r.get("player"), r.get("market"), r.get("line"), r.get("side") or "over")
            if r.get("row_type") == "settlement" and r.get("outcome") in ("hit", "miss") and _verified_settlement(r):
                settle.setdefault(key, r)
            elif (r.get("row_type") == "model_obs" and r.get("snapshot_role") == "production" and r.get("post_tip") is False
                  and not r.get("late_write") and r.get("tip_unknown") is not True):
                if key not in obs or str(r.get("recorded_at")) < str(obs[key].get("recorded_at")):
                    obs[key] = r
        for key, r in obs.items():
            s = settle.get(key)
            out.append({"day": day, "key": key, "obs": r, "y": None if s is None else s["outcome"] == "hit"})
    return out


def snapshot_index(roots=(ANALYSIS, SCHEDULER)):
    idx = {}
    for root in roots:
        for d in Path(root).glob("* NBA Analysis/_prediction_snapshots/*") if Path(root) == SCHEDULER \
                else Path(root).glob("*/_prediction_snapshots/*"):
            idx.setdefault(d.name, d)
    return idx


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- statistics
def boot(diffs_by_day, seed=SEED, n=N_BOOT):
    """Pooled-leg mean difference, day-cluster bootstrap; (mean, lo, hi, n_legs, n_days)."""
    days = sorted(diffs_by_day)
    n_legs = sum(len(v) for v in diffs_by_day.values())
    if len(days) < 2:
        return None
    allx = [x for d in days for x in diffs_by_day[d]]
    rng = random.Random(seed)
    means = []
    for _ in range(n):
        xs = [x for d in (rng.choice(days) for _ in days) for x in diffs_by_day[d]]
        means.append(sum(xs) / len(xs))
    means.sort()
    return sum(allx) / len(allx), means[int(0.025 * n)], means[int(0.975 * n) - 1], n_legs, len(days)


def summarise(rows):
    out = {}
    for name, sel in (("all", lambda r: True), ("affected", lambda r: r["affected"]),
                      ("moved", lambda r: r["moved"])):
        by_day = defaultdict(list)
        for r in rows:
            if sel(r):
                by_day[r["day"]].append(r["d"])
        b = boot(by_day)
        out[name] = None if b is None else {"delta_m3_minus_m2": b[0], "ci95": [b[1], b[2]], "n_legs": b[3], "n_days": b[4]}
    return out


# ---------------------------------------------------------------- main
def run(limit_days=None):
    install_offline_history()
    snaps = snapshot_index()
    rows = ledger_rows()
    if limit_days:
        keep = sorted({r["day"] for r in rows})[:limit_days]
        rows = [r for r in rows if r["day"] in keep]
    excl = Counter()
    by_pkg = defaultdict(list)
    for r in rows:
        o = r["obs"]
        by_pkg[(o.get("snapshot_id"), o["game_tag"], r["day"])].append(r)

    legs_out, check_m2, check_v2, zero_viol, ctx_diag = [], [], [], [], []
    for (sid, tag, day), items in sorted(by_pkg.items(), key=lambda kv: (kv[0][2], str(kv[0][0]), kv[0][1])):
        snap = snaps.get(sid)
        if snap is None:
            excl["snapshot_dir_missing"] += len(items)
            continue
        pkg_path, odds_path = snap / f"nba_game_data_{tag}.json", snap / f"Sportsbet_Odds_{tag}.json"
        if not pkg_path.is_file() or not odds_path.is_file():
            excl["snapshot_file_missing"] += len(items)
            continue
        src = ((items[0]["obs"].get("prop_training") or {}).get("source") or {}).get("sha256")
        if src and sha256(pkg_path) != src:
            excl["snapshot_package_sha_mismatch"] += len(items)
            continue
        package, odds = json.loads(pkg_path.read_text()), json.loads(odds_path.read_text())
        no_m3 = False
        try:
            ctx = reconstruct_context(package)
            worst, compared, missing = teams_agreement(package, ctx)
            ctx_diag.append({"day": day, "tag": tag, "worst_abs_diff": worst, "players": compared, "missing": missing})
            recomputed = {rr["key"]: rr for rr in recompute(odds, with_history(package, ctx))}
        except OfflineHistory:
            # ESPN cache lacks the newest days. M2 production packages carry absent_prev and teams, so the
            # M2 recompute (and its ledger consistency check) still works; M3 needs m3_history, so no scoring.
            if "absent_prev" not in (package.get("minutes_context") or {}):
                excl["history_cache_miss"] += len(items)
                continue
            no_m3 = True
            recomputed = {rr["key"]: rr for rr in recompute(odds, package)}
        except Exception as exc:  # noqa: BLE001
            excl[f"reconstruct_error:{type(exc).__name__}"] += len(items)
            continue
        for r in items:
            o = r["obs"]
            rr = recomputed.get((o["player"], o["market"], float(o["line"])))
            if rr is None:
                excl["leg_not_rebuilt"] += 1
                continue
            # consistency vs the ledger (4-decimal rounding)
            if o.get("p_ms3") is not None:
                check_m2.append((day, tag, o["player"], o["market"], o["line"], rr["p_m2"], o["p_ms3"], r["y"] is not None))
            led_v2 = o.get("p_ms2") if o.get("p_ms2") is not None else o.get("p_ms")
            rec_v2 = rr["p_ms2"] if o.get("p_ms2") is not None else rr["p_ms"]
            if led_v2 is not None and rec_v2 is not None:
                check_v2.append((day, tag, o["player"], o["market"], o["line"], rec_v2, led_v2, r["y"] is not None))
            if not rr["affected"] and abs(rr["p_m3"] - rr["p_m2"]) > ZERO_TOL:
                zero_viol.append((day, tag, o["player"], o["market"], o["line"]))
            if no_m3:
                excl["m3_history_unavailable_cache_miss(m2_consistency_only)"] += 1
                continue
            if r["y"] is None or rr["p_m2"] is None or rr["p_m3"] is None:
                excl["unsettled" if r["y"] is None else "no_probability"] += 1
                continue
            legs_out.append({"day": day, "tag": tag, "player": o["player"], "market": o["market"], "line": o["line"],
                             "affected": rr["affected"], "moved": rr["moved"], "first": rr["first"], "returning": rr["returning"],
                             "d": ll(rr["p_m3"], r["y"]) - ll(rr["p_m2"], r["y"]),
                             "m2_is_production": o.get("p_ms3") is not None})

    def check(name, recs, tol=ROUNDING_TOL):
        if not recs:
            return {"n": 0}
        diffs = [abs(a - b) for *_, a, b, _ in recs]
        over = [x for x in diffs if x > tol + 1e-12]
        return {"n": len(recs), "max_abs_diff": max(diffs), "over_tol": len(over), "tol": tol,
                "settled_n": sum(1 for *_, s in recs if s)}

    import subprocess
    commit = subprocess.run(["git", "-C", str(CODE_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    result = {
        "experiment": "EXP-20261203-01", "revision": 7, "part": "season_b", "seed": SEED, "n_boot": N_BOOT,
        "code_commit": commit, "coef_sha256": sha256(NBA / "nba_engine/minutes_m3_coef.json"),
        "window": {"from": START, "legs_ledger": len(rows), "legs_scored": len(legs_out),
                   "days": len({r['day'] for r in legs_out})},
        "excluded": dict(excl),
        "summary": summarise(legs_out),
        "consistency_m2_vs_ledger_p_ms3": check("m2", check_m2),
        "consistency_v2_replay_vs_ledger": check("v2", check_v2),
        "zero_feature_m3_ne_m2": {"n": len(zero_viol), "tol": ZERO_TOL},
        "history_reconstruction_vs_package_teams": {
            "packages": len(ctx_diag), "worst_abs_diff": max([c["worst_abs_diff"] for c in ctx_diag], default=None),
            "packages_with_any_diff_gt_1e-9": sum(1 for c in ctx_diag if c["worst_abs_diff"] > 1e-9),
            "players_missing_in_reconstruction": sum(c["missing"] for c in ctx_diag)},
        "affected_feature_counts": {
            "first_only": sum(1 for r in legs_out if r["first"] > 0 and r["returning"] == 0),
            "returning_only": sum(1 for r in legs_out if r["returning"] > 0 and r["first"] == 0),
            "both": sum(1 for r in legs_out if r["first"] > 0 and r["returning"] > 0)},
        "m2_production_settled_legs": sum(1 for r in legs_out if r["m2_is_production"]),
    }
    return result, legs_out


def render_md(res):
    s = res["summary"]

    def line(name, label):
        x = s.get(name)
        if not x:
            return f"| {label} | n/a | n/a | n/a | n/a |"
        return (f"| {label} | {x['delta_m3_minus_m2']:+.5f} | [{x['ci95'][0]:+.5f}, {x['ci95'][1]:+.5f}] | "
                f"{x['n_legs']:,} | {x['n_days']} |")

    lines = [
        "# EXP-20261203-01 修訂 7：今季 (b) —— M3 對 M2 log-loss（重算）", "",
        f"母體：target_date >= {res['window']['from']}，ledger 每腿第一個開波前 production model_obs，有價有核實結算；"
        f"ledger 腿 {res['window']['legs_ledger']:,}，入帳 {res['window']['legs_scored']:,} 腿／{res['window']['days']} 日。",
        f"live 函數 commit {res['code_commit']}；係數檔 sha256 {res['coef_sha256'][:12]}。",
        f"M3 − M2 log-loss（負 = M3 較好），按日 bootstrap {res['n_boot']}、seed {res['seed']}。", "",
        "| 子集 | 點估計 | 95% CI | 腿數 | 日數 |", "|---|---|---|---|---|",
        line("all", "全部腿"), line("affected", "受影響腿（first／returning pool > 0）"),
        line("moved", "機率真係郁咗嘅腿（p_m3 ≠ p_m2）"), "",
        f"受影響腿特徵組成：{res['affected_feature_counts']}", "",
        "## 一致性", "",
        f"- 重算 M2 vs ledger 記錄嘅 M2 機率（p_ms3，只 12-04 target 起有）：{res['consistency_m2_vs_ledger_p_ms3']}",
        f"- 重放管線檢查（舊版 p_ms2／p_ms 重算 vs ledger，全部腿，用嚟證明由 snapshot 重算同當時 production 一致）：{res['consistency_v2_replay_vs_ledger']}",
        f"- M3 特徵全零但 M3 ≠ M2（容差 {ZERO_TOL}）：{res['zero_feature_m3_ne_m2']}",
        f"- 重建嘅 `teams` 特徵 vs snapshot 入面 production 記錄：{res['history_reconstruction_vs_package_teams']}", "",
        "## 剔除", "", f"{res['excluded']}", "",
        f"M2 production 已結算腿（有 ledger p_ms3 而且已結算）：{res['m2_production_settled_legs']}。"
        "其餘腿用重算 M2 做對照。", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit-days", type=int)
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args()
    res, legs = run(a.limit_days)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "season_b.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    (out / "season_b.md").write_text(render_md(res))
    print(render_md(res))
