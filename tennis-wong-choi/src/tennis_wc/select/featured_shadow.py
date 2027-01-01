"""精選 shadow arms: paper-only variants of the 精選 rule, frozen like the real thing.

Pre-registered 2026-11-16 (EXP-20261116-14) before any pick was written:

  cap3   the 精選 rule unchanged, except a candidate's odds must be < 3.0.
         Why: on the odds >= 3 rows the model put ~0.5 where the de-vigged
         market put ~0.2 and the result matched the market (EXP-20261116-08),
         and ranking by raw edge lifts exactly those rows to the top.

Pre-registered 2026-11-20 (EXP-20261120-51) before any pick was written:

  no_game_hcp  the 精選 rule unchanged, except full-match game handicap
         (player_game_handicap) is never a candidate. First-set game handicap
         stays in. Why: the one family negative both before launch (349 value
         bets, -15.8% [-31.6, +0.6], EXP-20261105-10) and in the forward test
         (29 settled, -37.9% [-68.9, -6.6], EXP-20261120-50). The forward number
         was seen before this arm was registered, so this arm is the test of it.

Pre-registered 2026-11-25 (EXP-20261125-10) before any pick was written:

  max_disagree20  the 精選 rule unchanged, except a candidate's edge (model
         probability minus de-vigged fair market probability, prop_tracker.edge,
         the same number 精選 ranks by) must be <= 0.20. Why: read-only diagnosis
         2026-11-25 found 精選 suffers winner's curse -- the biggest edges are
         mostly model noise, and edge >= 0.20 buckets ran ROI ~ -20%. Expected
         to cut losses, not to create an edge.

A shadow arm is never sent as a content pick and never accepts a
live bet; its picks are written to ``featured_shadow_picks`` at the same
moment the real 精選 runs (21:00 / 23:00 / 09:00), with the same freeze and
top-up rules, so both arms see the same candidates at the same prices.

Legacy arms use featured.forward_verdict (250 then 600 settled, counted after
dropping disputed results on both sides, see ``disputed_picks``); pre_max20
uses its separate paired-day protocol (600 interim, 2500 final). Secondary, descriptive only: the real arm's ROI over the
same match dates. Changing the arm after looking = a new arm with a new name.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from tennis_wc.select import featured


@dataclass(frozen=True)
class ShadowArm:
    name: str
    max_odds_exclusive: float
    experiment: str
    excluded_families: frozenset = frozenset()
    label: str = ""  # one line for the dashboard; the rule itself is the fields above
    max_disagreement: float | None = None  # keep only edge <= this (None = no limit)
    since: str | None = None  # no rows for match dates before this (None = no limit)
    cohort: tuple[str, ...] = ()
    direction: str = ""
    # K253 第 3 點：停收新注（紀錄、已凍結判決照留）。stopped_since = 呢日（賽日）起唔再寫新注、唔再寫輪次紀錄；
    # stop_after = 剔爭議賽果後「已結算＋未結算」夠呢個數就唔再收（cap3：舊注結算夠 250 先判，判完停）。
    stopped_since: str | None = None
    stop_after: int | None = None


ARM_LABELS = {
    "pre_max20": "舊現役規則（撤回對照）",
    "cap3": "唔揀賠率 3.0 或以上",
    "no_odds_cap": "冇賠率上限（保留數據完整度門檻）",
    "no_game_hcp": "唔揀全場讓局",
    "max_disagree20": "唔揀模型同市場差距 >20pp",
    "no_data_gate": "冇數據完整度門檻（舊規則；12-01 起 live 要兩位球員發球數據齊）",
}


ARMS: dict[str, ShadowArm] = {
    "pre_max20": ShadowArm("pre_max20", float("inf"), "EXP-20261216-09", label=ARM_LABELS["pre_max20"], since="2026-12-16"),
    "no_odds_cap": ShadowArm("no_odds_cap", float("inf"), "EXP-20261212-03", label=ARM_LABELS["no_odds_cap"], since=featured.ODDS_CAP_SINCE,
                             stopped_since=featured.K253_SINCE),
    "cap3": ShadowArm("cap3", 3.0, "EXP-20261116-14", label=ARM_LABELS["cap3"], stop_after=featured.FORWARD_FIRST_VERDICT),
    "no_game_hcp": ShadowArm("no_game_hcp", float("inf"), "EXP-20261120-51",
                             frozenset({"player_game_handicap"}), label=ARM_LABELS["no_game_hcp"],
                             stopped_since=featured.K253_SINCE),
    "max_disagree20": ShadowArm("max_disagree20", float("inf"), "EXP-20261125-10",
                                label=ARM_LABELS["max_disagree20"], max_disagreement=0.20,
                                stopped_since=featured.K253_SINCE),
    # 2026-11-30：live 加數據完整度門檻之後，紙上追蹤「冇門檻會揀咩」。
    "no_data_gate": ShadowArm("no_data_gate", float("inf"), "EXP-20261130-01", label=ARM_LABELS["no_data_gate"],
                                since=featured.DATA_GATE_SINCE, stopped_since=featured.K253_SINCE),
}


def stop_note(arm: ShadowArm | None, state: dict | None = None, *, as_of: str | None = None) -> str | None:
    """總板用：已停 arm 嘅一句（冇停就 None）。唔出新判決；已凍結判決由原本嗰行照顯示。"""
    if arm is None:
        return None
    if as_of is None:
        from zoneinfo import ZoneInfo
        as_of = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    if arm.stopped_since and as_of >= arm.stopped_since:
        return f"已停（K253，{arm.stopped_since} 起唔再收新注；紀錄保留）"
    if arm.stop_after and f"{arm.name}:{arm.stop_after}" in (state or {}):
        # 判決紀錄殘缺（共用驗證器判無效）：照保守停收，但唔可以講成已凍結判決。
        if not featured.frozen_core().check(state[f"{arm.name}:{arm.stop_after}"], featured.shadow_spec(arm.stop_after)).valid:
            return "判決紀錄唔齊，待核對，暫停收新注"
        return f"已停（K253：{arm.stop_after} 注判決凍結後唔再收新注，唔會判 {featured.FORWARD_FINAL_VERDICT}；紀錄保留）"
    return None


def _slots_before_stop(conn, arm: ShadowArm) -> int | None:
    """stop_after 仲爭幾多注（None = 冇上限）。同里程碑一樣：剔爭議賽果、唔計 VOID；未結算嘅計埋，唔會收過龍。"""
    if not arm.stop_after:
        return None
    rows = picks_with_results(conn, arm.name)
    try:
        rows = without_disputed(conn, rows)[0]
    except DisputeCheckUnavailable:
        pass   # 讀唔到爭議：用未剔數（只會早停唔會收多）；下次讀到再補
    perf = featured.performance(rows)
    return max(0, arm.stop_after - perf["settled"] - perf["pending"])

SCHEMA = """
CREATE TABLE IF NOT EXISTS featured_shadow_picks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arm TEXT NOT NULL,
    prop_id INTEGER NOT NULL,
    match_id INTEGER NOT NULL,
    match_date TEXT NOT NULL,
    rank INTEGER NOT NULL,
    run_label TEXT NOT NULL,
    market_key TEXT NOT NULL,
    selection TEXT NOT NULL,
    match_label TEXT,
    start_time_utc TEXT NOT NULL,
    odds REAL NOT NULL,
    edge REAL,
    ev REAL,
    model_prob REAL,
    featured_at TEXT NOT NULL,
    UNIQUE(arm, match_id),
    UNIQUE(arm, prop_id)
)
"""


# 每個 arm 每次 pass 跑完（包括零注）寫一行；同 featured_run_log 配對先知邊日有完整對照（EXP-20261130-01）。
RUN_LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS featured_shadow_runs (
    arm TEXT NOT NULL,
    match_date TEXT NOT NULL,
    run_label TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ran_at TEXT NOT NULL,
    PRIMARY KEY (arm, match_date, run_label, run_id)
)
"""


def ensure_schema(conn) -> None:
    conn.execute(SCHEMA)
    if "run_id" not in {r[1] for r in conn.execute("PRAGMA table_info(featured_shadow_picks)")}:
        conn.execute("ALTER TABLE featured_shadow_picks ADD COLUMN run_id TEXT")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(featured_shadow_runs)").fetchall()]
    if cols and "run_id" not in cols:
        conn.execute("DROP TABLE featured_shadow_runs")  # 未上線嘅第一版 run log（冇 run_id），重建
    conn.execute(RUN_LOG_SCHEMA)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS featured_shadow_missing_rounds (
            arm TEXT NOT NULL,
            match_date TEXT NOT NULL,
            run_label TEXT NOT NULL,
            run_id TEXT NOT NULL,
            PRIMARY KEY (arm, match_date, run_label, run_id)
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_featured_shadow_arm_date "
        "ON featured_shadow_picks(arm, match_date)"
    )


def arm_candidates(arm: ShadowArm, candidates: list[featured.Candidate]) -> list[featured.Candidate]:
    from tennis_wc.pricing.families import family_for_market

    return [c for c in candidates if c.odds < arm.max_odds_exclusive
            and family_for_market(c.market_key, c.feed_market_name) not in arm.excluded_families
            and (arm.max_disagreement is None or c.edge <= arm.max_disagreement)]


def record(conn, match_date: str, run_label: str, now: datetime | None = None,
           *, candidates: list[featured.Candidate] | None = None, run_id: str | None = None,
           complete_pool: list[featured.Candidate] | None = None, state: dict | None = None) -> dict[str, list[dict]]:
    """Freeze new shadow picks for every arm; return the newly added rows per arm.

    ``run_id`` 要同同一輪 featured.record 一樣（publish_featured 傳同一個），先可以逐輪配對。
    """
    now = now or datetime.now(timezone.utc)
    run_id = run_id or featured.default_run_id(run_label, now)
    if state is None:
        from tennis_wc.publish.telegram import load_forward_state
        try:
            state = load_forward_state(strict=True)
        except (OSError, ValueError):
            state = False  # 狀態讀唔到只停依賴凍結狀態嘅 arm
    ensure_schema(conn)
    # shadow arm 一律用冇數據門檻嘅候選池：現有 arm 嘅預先登記規則係「舊規則＋自己嘅篩選」，唔隨 live 改變。
    pool = (featured.candidates(conn, match_date, now, require_complete=False) if candidates is None
            else featured.prediction_allowed_pool(conn, candidates, rule=featured.rule_for_date(match_date)))
    # 有傳齊料子集都只認同一輪原池嘅封存候選；補跑唔重新讀價。
    if complete_pool is not None:
        supplied = set(complete_pool)
        complete_pool = [c for c in pool if c in supplied]
    else:
        complete_pool = pool
    if match_date >= featured.DATA_GATE_SINCE:
        complete_pool = featured.complete_candidates(complete_pool)
    added: dict[str, list[dict]] = {}
    for arm in ARMS.values():
        if arm.since and match_date < arm.since:
            added[arm.name] = []
            continue
        if arm.stopped_since and match_date >= arm.stopped_since:
            added[arm.name] = []   # 已停：唔寫注、唔寫輪次（冇輪次 = 唔會變成配對日）
            continue
        active_stop = arm.stop_after and match_date >= featured.K253_SINCE
        if active_stop and state is False:
            # 只記實際讀取失敗；重試同一輪唔加多次，亦唔當成功配對。
            conn.execute("INSERT OR IGNORE INTO featured_shadow_missing_rounds VALUES (?, ?, ?, ?)",
                         (arm.name, match_date, run_label, run_id))
            added[arm.name] = []
            continue
        # 有 key 就停收，包括殘缺紀錄（保守；總板／dashboard 由 stop_note 寫「判決紀錄唔齊，待核對」）。
        frozen = active_stop and f'{arm.name}:{arm.stop_after}' in state
        if frozen:
            added[arm.name] = []
            continue
        remaining = _slots_before_stop(conn, arm) if active_stop else None
        if remaining == 0:
            added[arm.name] = []
            conn.execute('INSERT OR IGNORE INTO featured_shadow_runs (arm, match_date, run_label, run_id, ran_at) VALUES (?,?,?,?,?)',
                         (arm.name, match_date, run_label, run_id, featured._iso(now)))
            continue
        existing = conn.execute(
            "SELECT match_id, rank FROM featured_shadow_picks WHERE arm = ? AND match_date = ?",
            (arm.name, match_date),
        ).fetchall()
        frozen = conn.execute("SELECT match_id, prop_id FROM featured_shadow_picks WHERE arm = ?", (arm.name,)).fetchall()
        taken = {int(r["match_id"]) for r in frozen}
        used_props = {int(r["prop_id"]) for r in frozen}
        next_rank = max((int(r["rank"]) for r in existing), default=0) + 1
        arm_pool = complete_pool if arm.name == "no_odds_cap" else pool
        if arm.name == "pre_max20":
            arm_pool = [c for c in complete_pool if match_date < featured.ODDS_CAP_SINCE or c.odds < featured.ODDS_CAP]
        slots = featured.MAX_PER_DAY - len(existing)
        # 先過 arm 自己嘅篩選先去重：新編號價錢唔合 arm 條件時，舊編號仍然可以入選。
        eligible = featured.one_listing_per_fixture(conn, arm_candidates(arm, arm_pool), taken)
        picks = featured.choose([c for c in eligible if c.prop_id not in used_props],
                                taken, slots if remaining is None else min(slots, remaining))
        rows = []
        for offset, c in enumerate(picks):
            row = {
                "arm": arm.name, "prop_id": c.prop_id, "match_id": c.match_id,
                "match_date": match_date, "rank": next_rank + offset, "run_label": run_label, "run_id": run_id,
                "market_key": c.market_key, "selection": c.selection, "match_label": c.match_label,
                "start_time_utc": c.start_time_utc, "odds": c.odds, "edge": c.edge, "ev": c.ev,
                "model_prob": c.model_prob, "featured_at": featured._iso(now),
            }
            cur = conn.execute(
                f"INSERT OR IGNORE INTO featured_shadow_picks ({', '.join(row)}) "
                f"VALUES ({', '.join('?' for _ in row)})",
                tuple(row.values()),
            )
            if cur.rowcount == 1:  # 被 UNIQUE(arm, match_id／prop_id) 擋咗嘅唔算新增
                rows.append(row)
        added[arm.name] = rows
        conn.execute("INSERT OR IGNORE INTO featured_shadow_runs (arm, match_date, run_label, run_id, ran_at) "
                     "VALUES (?,?,?,?,?)", (arm.name, match_date, run_label, run_id, featured._iso(now)))
    conn.commit()
    return added


def missing_rounds(conn, arm: str) -> int:
    if not _has_table(conn, "featured_shadow_missing_rounds"):
        return 0
    return conn.execute("SELECT COUNT(*) FROM featured_shadow_missing_rounds WHERE arm=?", (arm,)).fetchone()[0]


def picks_with_results(conn, arm: str, *, read_only: bool = False) -> list[dict]:
    if read_only:
        if not _has_table(conn, "featured_shadow_picks"):
            return []
    else:
        ensure_schema(conn)
    rows = []
    excluded = _mixed_rule_days(conn)
    for r in conn.execute(
        "SELECT s.*, p.result_status FROM featured_shadow_picks s "
        "LEFT JOIN prop_tracker p ON p.id = s.prop_id WHERE s.arm = ? "
        "ORDER BY s.match_date, s.rank", (arm,),
    ).fetchall():
        row = dict(r)
        if row["match_date"] in excluded:
            continue
        row["unit_profit"] = featured.unit_profit(row.get("result_status"), float(row["odds"]))
        rows.append(row)
    return rows


def _max20_runs(conn, rules=featured.MAX20_RULES) -> set[tuple[str, str, str]]:
    if not (_has_table(conn, "featured_run_log") and _has_table(conn, "featured_rule_runs")):
        return set()
    return {tuple(r) for r in conn.execute(
        "SELECT r.match_date, r.run_label, r.run_id FROM featured_run_log r "
        f"JOIN featured_rule_runs v ON r.run_id=v.run_id WHERE v.rule IN ({','.join('?' * len(rules))})", tuple(rules))}


def _run_key(row: dict) -> tuple:
    return (row["match_date"], row.get("run_label"), row.get("run_id"))


def real_arm_same_dates(conn, shadow_rows: list[dict], arm: str | None = None) -> dict:
    """Original live rule: live before max20, paired pre_max20 afterwards."""
    dates = sorted({r["match_date"] for r in shadow_rows} - _mixed_rule_days(conn))
    if not dates:
        return {**featured.performance([]), "disputed_exclusion": exclusion_record([], [], [])}
    date_set = set(dates)
    switched = _max20_runs(conn)
    real = [r for r in featured.picks_with_results(conn, since=dates[0], until=dates[-1], read_only=True)
            if r["match_date"] in date_set and _run_key(r) not in switched]
    paired = set(paired_days(conn, arm, dates[0])) if arm else set()
    real += [r for r in picks_with_results(conn, "pre_max20", read_only=True)
             if r["match_date"] in date_set & paired and _run_key(r) in switched]
    kept, disputed = without_disputed(conn, real)   # 日子照舊；只剔有爭議嘅注
    return {**featured.performance(kept), "disputed_exclusion": exclusion_record(real, kept, disputed)}


# 用 featured.forward_verdict（250／600）判嘅 arm；呢幾個 arm 嘅前向判決剔走有爭議賽果。
FORWARD_VERDICT_ARMS = frozenset({"cap3", "no_game_hcp", "max_disagree20"})
DISPUTED_RESULT_REASON = "conflicting_result"


class DisputeCheckUnavailable(RuntimeError):
    """讀唔到 match_results／matches：唔可以當冇爭議，唔准凍結判決。"""


def disputed_picks(conn, rows: list[dict]) -> list[dict]:
    """賽果有爭議（store.results.conflicting_result_matches）嘅注；shadow arm 同同期正式精選共用。

    只讀；prop_tracker、結算同 ROI 板照舊。
    """
    from tennis_wc.store.results import conflicting_result_matches

    if not (_has_table(conn, "match_results") and _has_table(conn, "matches")):
        raise DisputeCheckUnavailable("match_results／matches 表唔存在")
    try:
        conflicts = conflicting_result_matches(conn)
    except sqlite3.Error as exc:
        raise DisputeCheckUnavailable(f"讀唔到爭議賽果：{exc}") from exc
    return [r for r in rows if r.get("match_id") is not None and int(r["match_id"]) in conflicts]


def without_disputed(conn, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(剔後嘅注, 剔走嘅注)。"""
    bad = {id(r) for r in disputed_picks(conn, rows)}
    return [r for r in rows if id(r) not in bad], [r for r in rows if id(r) in bad]


def exclusion_record(before: list[dict], after: list[dict], excluded: list[dict]) -> dict:
    """凍結紀錄用：剔走邊啲注、原因、剔前剔後已結算注數。"""
    return {"reason": DISPUTED_RESULT_REASON,
            "excluded": [{k: r.get(k) for k in ("prop_id", "match_id", "match_date", "result_status")}
                         for r in excluded],
            "settled_before": featured.performance(before)["settled"],
            "settled_after": featured.performance(after)["settled"]}


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _mixed_rule_days(conn) -> set[str]:
    """Any day with multiple recorded live RULE versions is excluded from every shadow comparison."""
    versions: dict[str, set[str]] = {}
    if _has_table(conn, "featured_run_log") and _has_table(conn, "featured_rule_runs"):
        for day, rule in conn.execute("SELECT r.match_date, v.rule FROM featured_run_log r "
                                      "JOIN featured_rule_runs v ON r.run_id=v.run_id"):
            if rule:
                versions.setdefault(day, set()).add(rule)
    if _has_table(conn, "featured_picks") and "rule" in {r[1] for r in conn.execute("PRAGMA table_info(featured_picks)")}:
        for day, rule in conn.execute("SELECT DISTINCT match_date, rule FROM featured_picks WHERE rule IS NOT NULL"):
            versions.setdefault(day, set()).add(rule)
    return {day for day, rules in versions.items() if len(rules) > 1}


def _excluded_days(conn, since=None) -> list[dict]:
    return [{"day": day, "reason": "mixed_rule_day"} for day in sorted(_mixed_rule_days(conn))
            if since is None or day >= since]


def _runs(conn, sql: str, params=()) -> dict[str, set[tuple[str, str]]]:
    out: dict[str, set[tuple[str, str]]] = {}
    for r in conn.execute(sql, params).fetchall():
        out.setdefault(r[0], set()).add((r[1], r[2]))
    return out


def paired_days(conn, arm="no_data_gate", since=None) -> list[str]:
    """live 同 no_data_gate 逐輪配對完整嘅賽日（唯讀；EXP-20261130-01）。

    配對單位 = 同一輪（run_label ＋ run_id，publish_featured 兩邊用同一個）。一日配對 =
      * live 同 no_data_gate 嘅所有輪次完全相同（包括零注 pass）；
      * 兩邊每注都記有對應輪次 ID；舊注冇 ID 即無法核實；
      * 非過渡日、門檻日起。
    同 label 重跑出新 live 注但 shadow 冇跟跑 → run_id 對唔上 → 嗰日未配對。
    """
    if not (_has_table(conn, "featured_run_log") and _has_table(conn, "featured_shadow_runs")):
        return []
    since = since or featured.DATA_GATE_SINCE
    live = _runs(conn, "SELECT match_date, run_label, run_id FROM featured_run_log WHERE match_date >= ?",
                 (since,))
    shadow = _runs(conn, "SELECT match_date, run_label, run_id FROM featured_shadow_runs "
                         "WHERE arm = ? AND match_date >= ?", (arm, since))
    baseline = _runs(conn, "SELECT match_date, run_label, run_id FROM featured_shadow_runs "
                           "WHERE arm = 'pre_max20' AND match_date >= ?", (since,)) if arm != "pre_max20" else {}
    switched = _max20_runs(conn)
    # Legacy picks have no provable run identity; reject the entire day.
    picks = {}
    for table, where in (("featured_picks", "1=1"),
                         ("featured_shadow_picks", "arm=" + "'" + arm.replace("'", "''") + "'")):
        if not _has_table(conn, table):
            continue
        columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        run_column = "run_id" if "run_id" in columns else "NULL"
        for day, label, run_id in conn.execute(
                f"SELECT match_date, run_label, {run_column} FROM {table} WHERE {where} AND match_date >= ?",
                (since,)):
            picks.setdefault(day, set()).add((label, run_id))
    out = []
    mixed = _mixed_rule_days(conn)
    for day, runs in live.items():
        if day in mixed or day in featured.TRANSITION_DAYS or runs != shadow.get(day, set()):
            continue
        switched_today = {(label, run_id) for d, label, run_id in switched if d == day}
        if arm != "pre_max20" and switched_today:
            if not switched_today <= baseline.get(day, set()):
                continue
            baseline_picks = conn.execute("SELECT run_label, run_id FROM featured_shadow_picks WHERE arm='pre_max20' AND match_date=?", (day,)).fetchall()
            if not {(r[0], r[1]) for r in baseline_picks} <= runs:
                continue
        if not picks.get(day, set()) <= runs:
            continue
        out.append(day)
    return sorted(out)


def gate_inputs(conn, arm="no_data_gate", since=None) -> dict:
    """EXP-20261130-01 唯一資料來源（唯讀）：已核實配對日子，加兩邊喺嗰啲日子嘅注。

    進度（門檻後 live 已結算注數）、判決、dashboard 同總板全部由呢度出，唔會各自砌。
    """
    # Respect an existing caller transaction; otherwise own a read transaction.
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN")
    try:
        since = since or featured.DATA_GATE_SINCE
        if arm == "no_data_gate":
            old_days = paired_days(conn, arm, since)
            uncapped_days = set(paired_days(conn, "no_odds_cap", max(since, featured.ODDS_CAP_SINCE)))
            days = [d for d in old_days if d < featured.ODDS_CAP_SINCE or d in uncapped_days]
        else:
            days = paired_days(conn, arm, since)
        keep = set(days)
        switched = _max20_runs(conn)
        live = [r for r in featured.picks_with_results(conn, since=since, read_only=True)
                if r["match_date"] in keep and (arm == "pre_max20" or _run_key(r) not in switched)
                and (arm != "no_data_gate" or r["match_date"] < featured.ODDS_CAP_SINCE)]
        if arm != "pre_max20":
            live += [r for r in picks_with_results(conn, "pre_max20", read_only=True)
                     if r["match_date"] in keep and _run_key(r) in switched
                     and (arm != "no_data_gate" or r["match_date"] < featured.ODDS_CAP_SINCE)]
        if arm == "no_data_gate":
            live += [r for r in picks_with_results(conn, "no_odds_cap", read_only=True)
                     if r["match_date"] in keep and r["match_date"] >= featured.ODDS_CAP_SINCE]
        shadow = [r for r in picks_with_results(conn, arm, read_only=True) if r["match_date"] in keep]
        return {"paired_days": days, "live": live, "shadow": shadow, "excluded_days": _excluded_days(conn, since)}
    finally:
        if own_transaction:
            conn.rollback()


def old_rule_series(conn) -> list[dict]:
    """EXP-20261105-10 舊規則連續序列。

    只納入可核實按舊規則、喺原輪次凍結嘅紀錄：
      * 切換日之前嘅 live 精選；
      * 過渡日（TRANSITION_DAYS）只納入原輪次（``featured.TRANSITION_OLD_RULE_PASS``：run_label ＋ 該輪凍結時刻）
        凍結嘅 live 注；之後嘅 23:00／09:00 補揀、同 label 重跑（門檻已上線）、同嗰日嘅 no_data_gate 紙上注一律唔入；
      * 切換日起（非過渡日）嘅 no_data_gate 紙上注。
    """
    mixed = _mixed_rule_days(conn)
    live = [r for r in featured.picks_with_results(conn) if r["match_date"] not in mixed]
    pre, _ = featured.split_by_gate(live)
    transition = []
    for day, (label, frozen_at) in sorted(featured.TRANSITION_OLD_RULE_PASS.items()):
        transition += [r for r in live if r["match_date"] == day and r["run_label"] == label
                       and str(r["featured_at"]) == frozen_at]
    return pre + transition + [
        r for r in picks_with_results(conn, "no_data_gate")
        if r["match_date"] >= featured.DATA_GATE_SINCE and r["match_date"] not in featured.TRANSITION_DAYS]


def gated_live_series(conn) -> list[dict]:
    """門檻後 live 精選，限兩邊全部結算嘅配對日（EXP-20261130-01 進度分母，同判決一樣）。"""
    inp = gate_inputs(conn)
    cmp = featured.gate_comparison(inp["live"], inp["shadow"], inp["paired_days"])
    keep = set(cmp["settled_days"])
    return [r for r in inp["live"] if r["match_date"] in keep]


def gate_comparison(conn) -> dict:
    """EXP-20261130-01 判決資料：同一份已核實配對資料出進度同判決（見 featured.gate_comparison）。"""
    inp = gate_inputs(conn)
    return {**featured.gate_comparison(inp["live"], inp["shadow"], inp["paired_days"]),
            "excluded_days": inp.get("excluded_days", [])}

LIVE_MAX20_INTERIM = 600
LIVE_MAX20_FINAL = 2500


def live_max20_comparison(conn) -> dict:
    """Paired complete days, with day-cluster bootstrap of live minus shadow ROI."""
    import random

    # 只計現行規則：實力分換版之後由零計，唔同舊版嘅日子混。
    rule = featured.RULE if featured.max20_active() else featured.MAX20_RULE
    runs = _max20_runs(conn, (rule,))
    inp = gate_inputs(conn, "pre_max20", min((r[0] for r in runs), default="9999-12-31"))
    # Reject mixed release/rollback days and legacy runs without rule identity.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(featured_picks)")}
    if "rule" not in cols or not _has_table(conn, "featured_rule_runs"):
        inp = {"paired_days": [], "live": [], "shadow": []}
    else:
        valid = {day for day in inp["paired_days"] if not conn.execute(
            "SELECT 1 FROM featured_run_log r LEFT JOIN featured_rule_runs v ON r.run_id=v.run_id WHERE r.match_date=? AND (v.rule IS NULL OR v.rule != ?) LIMIT 1",
            (day, rule)).fetchone() and not conn.execute(
            "SELECT 1 FROM featured_picks WHERE match_date=? AND rule != ? LIMIT 1",
            (day, rule)).fetchone()}
        inp = {"paired_days": sorted(valid), **{side: [r for r in inp[side] if r["match_date"] in valid]
                                                  for side in ("live", "shadow")}}
    live_profit, live_pending = featured._day_profit(inp["live"])
    shadow_profit, shadow_pending = featured._day_profit(inp["shadow"])
    days = sorted(set(inp["paired_days"]) - live_pending - shadow_pending)
    def settled(rows):
        return [r for r in rows if r["match_date"] in days and r["unit_profit"] is not None
                and r.get("result_status") in ("WON", "LOST")]
    live, shadow = settled(inp["live"]), settled(inp["shadow"])
    lp, sp = featured.performance(live), featured.performance(shadow)
    out = {"paired_days": len(inp["paired_days"]), "days": len(days), "live": lp, "shadow": sp,
           "excluded_days": _excluded_days(conn),
           "roi_diff": None, "ci_low": None, "ci_high": None, "ece_live": None, "ece_shadow": None,
           "verdict": None, "confirmed_worse": None}
    def ece(rows):
        valid = [r for r in rows if r.get("model_prob") is not None and 0 <= r["model_prob"] <= 1]
        if not valid:
            return None
        bins = [[] for _ in range(10)]
        for r in valid:
            bins[min(int(r["model_prob"] * 10), 9)].append(r)
        return sum(abs(sum(r["model_prob"] for r in b) - sum(r["result_status"] == "WON" for r in b))
                   for b in bins) / len(valid)
    out["ece_live"], out["ece_shadow"] = ece(live), ece(shadow)
    if not lp["settled"] or not sp["settled"]:
        return out
    out["roi_diff"] = lp["roi"] - sp["roi"]
    ln = {d: sum(r["match_date"] == d for r in live) for d in days}
    sn = {d: sum(r["match_date"] == d for r in shadow) for d in days}
    if len(days) >= 10:
        rng = random.Random(featured.BOOTSTRAP_SEED)
        draws = []
        for _ in range(featured.BOOTSTRAP_DRAWS):
            sample = rng.choices(days, k=len(days))
            a, b = sum(ln[d] for d in sample), sum(sn[d] for d in sample)
            if a and b:
                draws.append(sum(live_profit.get(d, 0) for d in sample) / a - sum(shadow_profit.get(d, 0) for d in sample) / b)
        draws.sort()
        if draws:
            out["ci_low"] = draws[int(.025 * len(draws))]
            out["ci_high"] = draws[int(.975 * len(draws)) - 1]
    if lp["settled"] >= LIVE_MAX20_INTERIM:
        upper = out["ci_high"]
        out["verdict"] = "建議撤回" if upper is not None and upper < 0 else "保留"
        if upper is None:
            out["verdict_note"] = "未有可用信賴區間，未分到，維持現狀"
        elif out["ci_low"] <= 0 <= upper:
            out["verdict_note"] = "信賴區間包含零，未分到，維持現狀"
    if lp["settled"] >= LIVE_MAX20_FINAL and out["ci_high"] is not None:
        out["confirmed_worse"] = out["ci_high"] < 0
    return out
