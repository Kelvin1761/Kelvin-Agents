"""Sportsbet milestone lines + the ESPN game package -> one scored row per leg.

A leg is "player X records at least N of stat S" (Sportsbet's integer milestone ladder;
decimal O/U lines are not milestones). Every number the selector or the report uses is
computed here, once.
"""
from __future__ import annotations

import math
import warnings
from dataclasses import asdict, dataclass, field

from nba_availability import classify_injury_status
from nba_identity import player_name_key, roster_player_matches
from nba_minutes import minutes_ratio, minutes_ratio_m2, minutes_ratio_m3
from nba_schedule import canonical_team_abbr

from . import model, new_base, three_point_shadow
from datetime import datetime
from zoneinfo import ZoneInfo

CATEGORY = {"points": "PTS", "rebounds": "REB", "assists": "AST", "threes_made": "FG3M"}
LABEL = {"PTS": "PTS", "REB": "REB", "AST": "AST", "FG3M": "3PM"}
MARKET = {"PTS": "pts", "REB": "reb", "AST": "ast", "FG3M": "fg3m"}
MIN_HISTORY_GAMES = 5      # below this the leg is outside C's fitted population
BENCH_MINUTES = 25.0       # L10 average minutes under this = bench role
EARLY_PREVIOUS_GAMES = 6   # EXP-20261026-06: L10 mostly last season -> AST/3PM unreliable
NEW_TEAM_MIN_GAMES = 5


@dataclass
class Leg:
    player: str
    team: str
    opponent: str
    stat: str                    # PTS / REB / AST / FG3M
    line: float                  # milestone N, i.e. stat >= N
    price: float
    l10: list[float]
    minutes_l10: float
    hit_l10: float               # fractions, 0..1
    hit_l5: float
    hit_l3: float
    avg: float
    median: float
    l3_avg: float
    cov: float
    market: float                # 1/price
    p_c: float | None            # C layer
    p_s: float | None            # season-rate model, price-free
    p_ms: float | None           # market + S: legacy probability
    availability: str            # ok / dtd   (out players never become legs)
    flags: list[str] = field(default_factory=list)
    p_s2: float | None = None    # S with the v2 minutes forecast (EXP-20261111-03)
    p_ms2: float | None = None
    minutes_ratio: float | None = None
    expect: dict | None = None   # display only: S's mean and its factors (model.season_fit), rounded
    p_s3: float | None = None    # S with the M2 minutes forecast (EXP-20261202-05/-06)
    p_ms3: float | None = None   # MS2 formula on p_s3 —— published (Kelvin 2026-12-02)
    minutes_ratio_m2: float | None = None
    pool_persist: float | None = None   # minutes of regulars out last game AND Out at 21:00

    roster_name: str | None = None
    player_id: str | None = None

    p_s4: float | None = None
    p_ms2_m2: float | None = None
    p_ms4: float | None = None
    minutes_ratio_m3: float | None = None
    first_game_out_pool: float = 0.0
    returning_pool: float = 0.0
    p_new_base: float | None = None
    _p_official: float | None = None
    official_source: str | None = None
    official_reason: str | None = None
    # EXP-20261231-01（WC_NBA_ABSENCE_BASE=1 先有值；關住時全部 None、唔輸出）
    p_new_base_absence: float | None = None
    _p_official_new_base: float | None = None
    absence_status: str | None = None
    absence_model_id: str | None = None

    @property
    def live_formula(self) -> str:
        mode = model.minutes_mode()
        if mode == "m3" and self.p_ms4 is not None:
            return "m3"
        if mode != "v2" and self.p_ms3 is not None:
            return "m2"
        if self.p_ms2 is not None:
            return "v2"
        return "legacy" if self.p_ms is not None else "c"

    @property
    def p_final(self) -> float | None:
        return {"m3": self.p_ms4, "m2": self.p_ms3, "v2": self.p_ms2,
                "legacy": self.p_ms, "c": self.p_c}[self.live_formula]

    @property
    def p_official(self) -> float | None:
        if self.official_source == "excluded":
            return None
        return self._p_official if self._p_official is not None else self.p_final

    def official_fields(self, side="over", digits=None):
        if self.official_source is None:
            return {}
        result = {"official_source": self.official_source, "official_reason": self.official_reason}
        keys = ("p_new_base", "p_official")
        if self.absence_status is not None:          # 第二模型開咗：新模型機率＋現行新底對照（撤回監察配對用）
            keys += ("p_new_base_absence", "p_official_new_base")
            result.update(absence_status=self.absence_status, absence_model_id=self.absence_model_id)
        for key in keys:
            value = getattr(self, key)
            if value is not None:
                value = value if side == "over" else 1 - value
                if digits is not None:
                    value = round(value, digits)
            result[key] = value
        return result

    @property
    def p_official_new_base(self) -> float | None:
        """現行新底（冇 L 臂）會出嘅正式機率：用咗第二模型就係封存對照，否則同 p_official 一樣。"""
        return self._p_official_new_base if self._p_official_new_base is not None else self.p_official

    @property
    def p_legacy(self) -> float | None:
        return self.p_ms if self.p_ms is not None else self.p_c

    @property
    def probability_model_id(self) -> str | None:
        formula = self.live_formula
        if formula in {"m3", "m2", "v2"}:
            return model.probability_model_id(mode=formula)
        if formula == "legacy":
            return model.legacy_probability_model_id()
        return model.c_probability_model_id() if self.p_c is not None else None

    @property
    def label(self) -> str:
        return LABEL[self.stat]

    @property
    def desc(self) -> str:
        return f"{self.player} ({self.team}) {self.label} {self.line:g}+"

    def to_dict(self) -> dict:
        row = asdict(self)
        for key in ("p_new_base", "_p_official", "official_source", "official_reason",
                    "p_new_base_absence", "_p_official_new_base", "absence_status", "absence_model_id"):
            del row[key]
        return {**row, "p_final": self.p_final, "p_legacy": self.p_legacy, "label": self.label, "desc": self.desc,
                **self.official_fields()}


def _rate(values, line):
    return sum(v >= line for v in values) / len(values) if values else 0.0


def _stats(values):
    """(mean, median, coefficient of variation)."""
    n = len(values)
    if not n:
        return 0.0, 0.0, 0.0
    avg = sum(values) / n
    s = sorted(values)
    median = (s[n // 2 - 1] + s[n // 2]) / 2 if n % 2 == 0 else s[n // 2]
    sd = math.sqrt(sum((v - avg) ** 2 for v in values) / n)
    return avg, median, (sd / avg if avg else 0.0)


def _find(players, name):
    matches = [p for p in players if roster_player_matches(name, p)]
    return matches[0] if len(matches) == 1 else None


def _injury(injuries, team, name):
    statuses = (injuries or {}).get(team) or {}
    key = player_name_key(name)
    return next((s for n, s in statuses.items() if player_name_key(n) == key), "")


def _flags(stat, gamelog, team, season, minutes):
    flags = []
    if minutes < BENCH_MINUTES:
        flags.append("bench_minutes")
    seasons = gamelog.get("l10_seasons") or []
    if stat in ("AST", "FG3M") and season and sum(s != season for s in seasons) >= EARLY_PREVIOUS_GAMES:
        flags.append("l10_mostly_previous_season")
    teams = [canonical_team_abbr(str(m).split()[0]) for m in gamelog.get("l10_matchups") or [] if str(m).split()]
    if teams and any(t != canonical_team_abbr(team) for t in teams) and teams.count(canonical_team_abbr(team)) < NEW_TEAM_MIN_GAMES:
        flags.append("new_team")
    return flags


def _spread(odds: dict) -> float | None:
    """The away side's handicap as Sportsbet quotes it ("+4.5" = away is the underdog)."""
    try:
        value = float(str((odds.get("game_lines") or {}).get("spread_away")).replace("+", ""))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _departed(package: dict, team: str, player: dict, raw_status) -> bool:
    """球員已離隊：ESPN 現役 roster 冇佢（傷停表亦會將佢加返入 roster，標 Not On Verified Roster）。"""
    if "roster" in str(raw_status or "").lower() or player.get("roster_verified") is False:
        return True
    rosters = ((package.get("meta") or {}).get("availability") or {}).get("rosters") or {}
    names = rosters.get(team)
    if isinstance(names, list) and names:
        return player_name_key(player.get("name", "")) not in {player_name_key(n) for n in names}
    return False


def _clean_history(history) -> dict:
    """{player_id: (average, missed)}；缺欄位／非有限數字／格式壞嘅球員跳過（唔准令發佈中斷）。"""
    clean = {}
    for pid, v in (history or {}).items():
        try:
            avg, missed = float(v["average"]), int(v["missed"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(avg) and avg > 0 and missed >= 0:
            clean[str(pid)] = (avg, missed)
    return clean


def _verified_roster_ids(package: dict, team: str, roster: list) -> set:
    """現役 roster（ESPN 球隊名單，唔包傷停表加入嘅離隊球員）內嘅 player_id；冇名單元數據 = 空（保守）。"""
    names = (((package.get("meta") or {}).get("availability") or {}).get("rosters") or {}).get(team)
    if not isinstance(names, list):
        return set()
    keys = {player_name_key(n) for n in names}
    return {str(p.get("player_id")) for p in roster if player_name_key(p.get("name", "")) in keys}


def _m3_history(package: dict, team: str):
    """M3 池嘅歷史輸入；舊 extractor package 冇 `m3_history` = M3 不可用（None），唔准當 0。"""
    ctx = package.get("minutes_context") or {}
    raw = ctx.get("m3_history")
    if not isinstance(raw, dict):
        return None
    return raw.get(team) if isinstance(raw.get(team), dict) else {}


def _shadow_role(position):
    pos = str(position or "").upper().strip()
    return {"PG": "guard", "SG": "guard", "G": "guard", "GUARD": "guard",
            "SF": "forward", "PF": "forward", "F": "forward", "FORWARD": "forward",
            "C": "center", "CENTER": "center"}.get(pos)


def _shadow_distribution(player, players, tip, fit, ratio):
    try:
        dt = datetime.fromisoformat(str(tip).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return None, "invalid_tip"
        cutoff = dt.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    except (ValueError, TypeError):
        return None, "invalid_tip"
    role = _shadow_role(player.get("position"))
    if role is None:
        return None, "unknown_role"
    totals = three_point_shadow.history_totals((player.get("gamelog") or {}).get("season_log") or {}, cutoff)
    if totals is None:
        return None, "missing_history"
    peers = [three_point_shadow.history_totals((p.get("gamelog") or {}).get("season_log") or {}, cutoff)
             for roster in players.values() for p in roster
             if p is not player and str(p.get("player_id")) != str(player.get("player_id"))
             and _shadow_role(p.get("position")) == role]
    peers = [p for p in peers if p is not None]
    rate = three_point_shadow.role_shrunk_rate(totals[0], totals[1],
                                               sum(p[0] for p in peers), sum(p[1] for p in peers))
    if rate is None:
        return None, "missing_role_peers"
    if fit is None or ratio is None:
        return None, "missing_projection"
    pmf, reason = three_point_shadow.probabilities(fit["mu"] * ratio, rate * fit["minutes"] * ratio)
    return pmf, reason or "ok"


def _apply_official(legs, package, estimates=None, *, whole_game_base=False):
    """只准略過訓練母體以外嘅球員，其餘缺料照退底。"""
    # 只核對有計分盤口嘅球員。
    required = {leg.player_id: leg.team for leg in legs}
    if estimates is not None:
        for pid in required:
            estimates.pop(pid, None)
    if any(required[leg.player_id] != leg.team for leg in legs):
        distributions, reasons, reason, model_id = {}, {}, "conflicting_player_teams", None
    else:
        distributions, reasons, reason, model_id = new_base.game_probabilities(package, required=required)
    tails = []
    for leg in legs:
        pmf = distributions.get(leg.player_id, {}).get(leg.stat)
        tails.append(new_base.tail(pmf, leg.line) if pmf is not None else None)
    # 有分佈先可以局部剔人；全場退底繼續用舊機率。
    excluded = set()
    if distributions and not whole_game_base:
        excluded = {pid for pid, why in reasons.items() if why in new_base.POPULATION_REASONS}
    incomplete = not distributions or any(
        p is None or (excluded and leg.live_formula != "m3")
        for leg, p in zip(legs, tails) if leg.player_id not in excluded
    )
    # EXP-20261231-01：開關開、而且現行新底齊料先計第二模型；唔齊就成場留喺現行新底（唔係退舊底）
    absence = new_base.absence_enabled()
    a_tails, a_dists, a_reasons, a_reason, a_model_id = [None] * len(legs), {}, {}, "absence:base_unavailable", None
    if absence and not incomplete:
        a_dists, a_reasons, a_reason, a_model_id = new_base.absence_probabilities(package, required=required)
        a_tails = []
        for leg in legs:
            pmf = a_dists.get(leg.player_id, {}).get(leg.stat)
            a_tails.append(new_base.tail(pmf, leg.line) if pmf is not None else None)
    a_incomplete = any(p is None and leg.player_id not in excluded for leg, p in zip(legs, a_tails))
    for leg, p, pa in zip(legs, tails, a_tails):
        leg.official_source, leg.official_reason = "legacy", None
        leg._p_official = leg.p_new_base = None
        leg._p_official_new_base = leg.p_new_base_absence = leg.absence_model_id = None
        leg.absence_status = "absence:base_unavailable" if absence else None
        if incomplete:
            leg.official_reason = reasons.get(leg.player_id) or (
                "game_missing_features" if distributions else reason)
            continue
        if leg.player_id in excluded:
            leg.official_source, leg.official_reason = "excluded", reasons[leg.player_id]
            if absence:
                leg.absence_status = "excluded"
            continue
        leg.p_new_base = p
        formula = leg.live_formula
        if formula != "m3":
            leg.official_reason = f"not_m3:{formula}"
            continue
        leg._p_official = model.ms2_prob(leg.stat, leg.price, p)
        leg.official_source = "new_base"
        scored, scored_id = distributions, model_id
        if absence:
            if a_incomplete:
                leg.absence_status = a_reasons.get(leg.player_id) or (
                    "absence:game_missing_features" if a_dists else a_reason)
            else:
                leg._p_official_new_base = leg._p_official
                leg.p_new_base_absence = pa
                leg._p_official = model.ms2_prob(leg.stat, leg.price, pa)
                leg.official_source = new_base.ABSENCE_SOURCE
                leg.absence_status, leg.absence_model_id = "used", a_model_id
                scored, scored_id = a_dists, a_model_id
        if estimates is not None and leg.player_id not in estimates:
            estimates[leg.player_id] = {
                "player": leg.roster_name, "team": leg.team, "model_id": scored_id,
                **{MARKET[stat]: math.fsum(i * mass for i, mass in enumerate(pmf))
                   for stat, pmf in scored[leg.player_id].items()},
            }


def build_legs(odds: dict, package: dict, *, estimates=None, whole_game_base=False) -> tuple[list[Leg], dict]:
    """All scoreable milestones and skip counts. Frozen 2026 replays use whole_game_base."""
    away, home = odds["away_team"], odds["home_team"]
    season = (package.get("meta") or {}).get("roster_season")
    players = package.get("players") or {}
    skipped: dict[str, int] = {}
    legs = []
    minutes_ctx = ((package.get("minutes_context") or {}).get("teams") or {})
    minutes_coef = (model.config().get("minutes_v2") or {}).get("coefficients") or []
    minutes_coef_m2 = (model.config().get("minutes_m2") or {}).get("coefficients") or []
    absent_prev = ((package.get("minutes_context") or {}).get("absent_prev") or {})
    away_spread = _spread(odds)
    persist_by_team = {}
    m3_by_team = {}
    m3_on = model.minutes_mode() == "m3"
    for t in (away, home):
        # 持續傷缺：上一場已缺陣（absent_prev）而 21:00 ESPN 列 Out 嘅常規球員分鐘總和
        roster = players.get(t, []) or []
        out_ids = set()
        departed_ids = set()
        for p in roster:
            raw = _injury(package.get("injuries"), t, p.get("name", "")) or p.get("status")
            # 同訓練一致（當場 DNP）：Out／Doubtful／停賽計；離隊（not on verified roster）唔計 —— Sol 12-03
            if classify_injury_status(raw) == "out" and "roster" not in str(raw or "").lower():
                out_ids.add(str(p.get("player_id")))
            if _departed(package, t, p, raw):
                departed_ids.add(str(p.get("player_id")))
        # M3 特徵（只影響 M3；M2 上面嘅 out_ids／persist 同 origin/main 逐位一樣）：
        # 離隊球員（傷停表會將佢哋加返入 roster，標 "Not On Verified Roster"）唔計入任何池。
        history = _m3_history(package, t)
        on_roster = _verified_roster_ids(package, t, roster)
        if history is None and m3_on:
            warnings.warn(f"M3 history missing for {t} (old extractor package); M3 features unavailable, using M2")
        valid = _clean_history(history)
        m3_by_team[t] = None if history is None else {
            "first_game_out_pool": sum(avg for pid, (avg, missed) in valid.items()
                                       if pid in out_ids and pid not in departed_ids and missed == 0),
            "returning_pool": sum(avg for pid, (avg, missed) in valid.items()
                                  if pid not in out_ids and pid not in departed_ids
                                  and missed >= 3 and pid in on_roster),
        }
        persist_by_team[t] = round(sum(float(m) for pid, m in (absent_prev.get(t) or {}).items() if str(pid) in out_ids), 3)
    for category, by_player in (odds.get("player_props") or {}).items():
        stat = CATEGORY.get(category)
        if stat is None:
            continue
        for name, entry in by_player.items():
            matching_teams = [t for t in (away, home) if _find(players.get(t, []), name)]
            team = matching_teams[0] if len(matching_teams) == 1 else None
            if team is None:
                skipped["unmatched_roster"] = skipped.get("unmatched_roster", 0) + 1
                continue
            p = _find(players[team], name)
            level = classify_injury_status(_injury(package.get("injuries"), team, p.get("name", "")) or _injury(package.get("injuries"), team, name) or p.get("status"))
            if level == "out":
                skipped["out"] = skipped.get("out", 0) + 1
                continue
            gamelog = p.get("gamelog") or {}
            if any(v is None for v in [*(gamelog.get(stat) or []), *(gamelog.get("MIN") or [])]):
                # ESPN 缺欄（unknown）：呢個統計停用，唔准當 0 計 L10／S
                skipped["incomplete_history"] = skipped.get("incomplete_history", 0) + 1
                continue
            l10 = [float(v) for v in gamelog.get(stat) or []]
            if len(l10) < MIN_HISTORY_GAMES:
                skipped["short_history"] = skipped.get("short_history", 0) + 1
                continue
            mins = [float(m) for m in gamelog.get("MIN") or []]
            minutes = sum(mins) / len(mins) if mins else 0.0
            avg, median, cov = _stats(l10)
            l3 = l10[:3]
            opponent = home if team == away else away
            opp_ctx = (package.get("opponent_context") or {}).get(team)
            flags = _flags(stat, gamelog, team, season, minutes)
            if stat == "FG3M" and round(cov, 3) > 0.5:
                flags.append("volatile_3pm")
            team_spread = None if away_spread is None else (away_spread if team == away else -away_spread)
            ratio = minutes_ratio((minutes_ctx.get(team) or {}).get(str(p.get("player_id"))),
                                  team_spread, team_spread is not None and team_spread < 0, minutes_coef)
            pool_persist = persist_by_team.get(team, 0.0)
            ratio_m2 = minutes_ratio_m2((minutes_ctx.get(team) or {}).get(str(p.get("player_id"))),
                                        team_spread, team_spread is not None and team_spread < 0,
                                        minutes_coef_m2, pool_persist) if minutes_coef_m2 else None
            f = (minutes_ctx.get(team) or {}).get(str(p.get("player_id"))) or {}
            pools = m3_by_team[team] or {"first_game_out_pool": 0.0, "returning_pool": 0.0}
            # M3 role counts this team's appearances only (m3_start_known); old packages fall back.
            bench = float(f.get("m3_start_known", f.get("start_known", 5)) >= 3
                          and f.get("m3_start_share", f.get("start_share", 1.0)) <= 0.5)
            m3_features = {**pools, "first_x_bench": pools["first_game_out_pool"] * bench, "returning_x_bench": pools["returning_pool"] * bench}
            ratio_m3 = None
            if m3_on and m3_by_team[team] is not None:
                try:
                    ratio_m3 = minutes_ratio_m3(ratio_m2, f.get("m_hl", 0), m3_features)
                except Exception as exc:  # 壞係數／壞輸入：退 M2，唔准中斷發佈
                    warnings.warn(f"M3 coefficients invalid; using M2: {exc}")
            fit = model.season_fit(gamelog.get("season_log"), stat, opp_ctx, season, team)
            expect = None if fit is None else {
                "mu": round(fit["mu"], 2), "minutes": round(fit["minutes"], 1),
                "per_minute": None if fit["per_minute"] is None else round(fit["per_minute"], 4),
                "opponent_factor": round(fit["opponent_factor"], 3), "games": fit["games"]}
            for line_text, price_text in (entry.get("lines") or {}).items():
                line, price = float(line_text), float(price_text)
                if not line.is_integer() or line < 1 or price < 1.01:
                    continue
                hit10 = _rate(l10, line)
                p_s = model.s_prob(gamelog.get("season_log"), stat, line, opp_ctx, season, team)
                p_s2 = None if ratio is None else model.s2_prob(
                    gamelog.get("season_log"), stat, line, opp_ctx, season, team, ratio)
                p_s3 = None if ratio_m2 is None else model.s2_prob(
                    gamelog.get("season_log"), stat, line, opp_ctx, season, team, ratio_m2)
                p_s4 = None if ratio_m3 is None else model.s2_prob(
                    gamelog.get("season_log"), stat, line, opp_ctx, season, team, ratio_m3)
                leg = Leg(
                    player=name, team=team, opponent=opponent, stat=stat, line=line, price=price,
                    roster_name=p.get("name"), player_id=str(p.get("player_id") or ""),
                    l10=l10, minutes_l10=round(minutes, 1), hit_l10=hit10, hit_l5=_rate(l10[:5], line),
                    hit_l3=_rate(l3, line), avg=round(avg, 2), median=median, l3_avg=round(sum(l3) / len(l3), 2),
                    cov=round(cov, 3), market=1.0 / price,
                    p_c=model.c_prob(stat, price, hit10),
                    p_s=p_s, p_ms=model.ms_prob(stat, price, p_s),
                    availability=level, flags=list(flags),
                    p_s2=p_s2, p_ms2=model.ms2_prob(stat, price, p_s2),
                    minutes_ratio=None if ratio is None else round(ratio, 4), expect=expect,
                    p_s3=p_s3, p_ms3=model.ms2_prob(stat, price, p_s3),
                    minutes_ratio_m2=None if ratio_m2 is None else round(ratio_m2, 4),
                    pool_persist=pool_persist, p_s4=p_s4, p_ms2_m2=(model.ms2_prob(stat, price, p_s3)
                        or model.ms2_prob(stat, price, p_s2) or model.ms_prob(stat, price, p_s)
                        or model.c_prob(stat, price, hit10)),
                    p_ms4=model.ms2_prob(stat, price, p_s4),
                    minutes_ratio_m3=None if ratio_m3 is None else round(ratio_m3, 4), **pools)
                # EXP-20261212-02 3PM_BB shadow：REJECT，Kelvin 2026-12-26 停（D13）→ 唔再每日計／寫 p_3pm_bb。
                # _shadow_distribution 同 three_point_shadow 保留俾研究／凍結評估用。
                legs.append(leg)
    if legs and new_base.enabled():
        _apply_official(legs, package, estimates, whole_game_base=whole_game_base)
    return legs, skipped
