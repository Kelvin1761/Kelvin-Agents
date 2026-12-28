"""EXP-20261224-47 新球員數據模型（Kelvin 12-28 批「試上線」）：每日賽前特徵（102 個 z_ 欄）。

計法逐行跟 docs/experiments/patches/nba_model_profit_20261224/build27.py（即訓練 build.py 嘅 2026-27 版，
predict.py 用佢出 dev 比較嗰份 p_new）。同 build27 唔同嘅只有「逐場表 → 賽前」三處：
  1. 今場嗰行（r）唔再嚟自今場 box score：球隊／對手／主客／賽事類型由賽程，位置由 ESPN 名單
     （冇就用佢上一場嘅位置）；今場分鐘、有冇落場、首發、讓分盤一概唔讀。
  2. 歷史只收 game_day 之前嘅 US 日（build27「當日賽事計完先入歷史」，呢度直接唔收 ≥ game_day 嘅行）。
  3. 開季日：build27 用成季最早一日；賽前只知已打過嘅最早一日，未打過就當今日
     （只影響開季頭幾日，嗰陣兩隊未夠三場，本身就退舊底）。

逐欄時點（全部係 game_day 之前已完場賽事，或者賽前已公佈嘅資料）：
  z_minutes_s/last/last2/m5/m10/season/sd10/max10/min10/start1/start5/startall/games/pf/newteam、
  z_rate_*、z_usage_level/l5/last ……… 球員自己 game_day 前嘅逐場
  z_minutes_career ……… 凍結 2002–2025 季場數（季前已知）＋ game_day 前兩季場數
  z_minutes_missed ……… 球隊 game_day 前喺佢上一場之後打咗幾多場
  z_minutes_vacated/vacpos ……… 球隊 game_day 前最近十場邊個上過陣
  z_opp_f/l5/pos_* ……… 對手 game_day 前每場失分、位置對位；聯盟位置基準 = game_day 前最近 3000 行
  z_pace_*、z_rest_own/opp days/g7 ……… 兩隊 game_day 前賽果同日期；z_pace_league = game_day 前聯盟平均
  z_rest_home／z_rest_playoff ……… 賽程主客／賽事類型；z_rest_day = game_day − 已知開季日
  z_rest_player ……… 球員上一場日期；z_usage_posg/posc ……… 名單位置
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from nba_schedule import canonical_team_abbr

EXP = "EXP-20261224-47"
CONTRACT = 1
# build27 嘅 REN：hoopR 欄名 → 內部欄名（次序同 build27 一樣）
HOOPR = dict(minutes='MIN', points='PTS', rebounds='REB', assists='AST', three_point_field_goals_made='FG3M',
             field_goals_attempted='FGA', three_point_field_goals_attempted='FG3A', free_throws_attempted='FTA',
             field_goals_made='FGM', free_throws_made='FTM', offensive_rebounds='OREB', defensive_rebounds='DREB',
             turnovers='TOV', steals='STL', blocks='BLK', fouls='PF')
NUM = tuple(HOOPR.values())
RATES = ('PTS', 'REB', 'AST', 'FG3M', 'FGA', 'FG3A', 'FTA', 'OREB', 'TOV')
POS = {'PG': 'G', 'SG': 'G', 'G': 'G', 'GF': 'F', 'SF': 'F', 'PF': 'F', 'F': 'F', 'FC': 'C', 'C': 'C'}
PLAYABLE = (2, 3)            # build27：常規賽＋季後賽；附加賽／季前唔計
PRIOR_FILE_KEY = "prior"


# ── 輸入整理（= build27 load()）────────────────────────────────────────────────
def _missing(v) -> bool:
    if v is None:
        return True
    try:
        return bool(v != v)
    except TypeError:            # pandas NA
        return True


def from_hoopr(record: dict) -> dict:
    """hoopR player_box 一行 → 內部欄名（未篩）。"""
    out = {HOOPR.get(k, k): v for k, v in record.items()}
    out.update(date=str(record["game_date"])[:10], home=record.get("home_away") == "home",
               pos=record.get("athlete_position_abbreviation"))
    return out


def normalize(records, season: int, *, min_team_games: int | None = None, team_ids=None) -> list[dict]:
    """build27 load() 嘅純 Python 版：有上場、常規賽／季後賽、正式球隊、每場兩隊；缺數當 0（同 fillna(0)）。

    min_team_games：hoopR 用（季內場數門檻，build27：今季 8、往季 40）；team_ids：生產用（30 隊白名單）。
    """
    p = [r for r in records if not _missing(r.get("MIN")) and float(r["MIN"]) > 0
         and not _missing(r.get("season_type")) and int(r["season_type"]) in PLAYABLE]
    for r in p:
        r["game_id"], r["team_id"], r["opponent_team_id"] = int(r["game_id"]), int(r["team_id"]), int(r["opponent_team_id"])
        r["athlete_id"] = int(r["athlete_id"])
    if min_team_games is not None:
        games = defaultdict(set)
        for r in p:
            games[r["team_id"]].add(r["game_id"])
        ok = {t for t, g in games.items() if len(g) >= min_team_games}
    else:
        ok = {int(t) for t in team_ids}
    out, seen = [], set()
    for r in p:
        if r["team_id"] not in ok or r["opponent_team_id"] not in ok or (r["game_id"], r["athlete_id"]) in seen:
            continue
        seen.add((r["game_id"], r["athlete_id"]))
        out.append(dict(game_id=r["game_id"], season=season, season_type=int(r["season_type"]), date=str(r["date"])[:10],
                        athlete_id=r["athlete_id"], team_id=r["team_id"],
                        team_abbreviation=canonical_team_abbr(r.get("team_abbreviation")),
                        opponent_team_id=r["opponent_team_id"], starter=r.get("starter"), home=bool(r.get("home")),
                        pos=POS.get(r.get("pos"), 'F'),
                        **{k: 0.0 if _missing(r.get(k)) else float(r[k]) for k in NUM}))
    teams = defaultdict(set)
    for r in out:
        teams[r["game_id"]].add(r["team_id"])
    return [r for r in out if len(teams[r["game_id"]]) == 2]


def _order(r):
    return (r["date"], r["game_id"], r["team_id"], r["athlete_id"])   # build27 sort_values 次序


def mean(v):
    return sum(v) / len(v)


def ew(rows, key, half, prior_rows, prior=30.0):
    """每分鐘產量：指數衰減，向自己整段平均收縮（build27 原句）。"""
    w = [.5 ** (i / half) for i in range(len(rows))]
    base = (sum(x[key] for x in prior_rows) + .2) / (sum(x['MIN'] for x in prior_rows) + 12)
    return (sum(a * x[key] for a, x in zip(w, rows)) + prior * base) / (sum(a * x['MIN'] for a, x in zip(w, rows)) + prior)


def _starter(v) -> float:
    return math.nan if _missing(v) else float(v)      # ESPN 唔知首發 → NaN → 受影響欄缺 → 退舊底


# ── 歷史狀態（= build27 main() 嘅 logs／clubs／league／lpos／roster）─────────────────
class History:
    def __init__(self, year: int, career: dict, cfg: dict | None = None):
        from nba_engine import model as M
        self.M, self.year, self.career = M, int(year), career
        self.cfg = cfg or M.config()
        self.logs, self.clubs, self.league = defaultdict(list), defaultdict(list), defaultdict(list)
        self.lpos = defaultdict(lambda: deque(maxlen=3000))
        self.roster = defaultdict(deque)
        self.opening = {}

    def add_day(self, day: str, rows: list[dict]) -> None:
        """build27「當日賽事計完先入歷史」嗰段，逐句照抄；rows 要已按 _order 排好。"""
        STATS = self.M.STATS
        season = rows[0]["season"]
        self.opening.setdefault(season, day)
        games = {}
        for r in rows:
            t = games.setdefault((r["game_id"], r["team_id"]), dict.fromkeys(NUM, 0.0))
            for k in NUM:
                t[k] += r[k]
        poss = {k: t["FGA"] + .44 * t["FTA"] + t["TOV"] - t["OREB"] for k, t in games.items()}
        old = {k: t["FGA"] + .44 * t["FTA"] + t["TOV"] for k, t in games.items()}
        for r in rows:
            k = (r["game_id"], r["team_id"])
            self.logs[r["athlete_id"]].append(dict({n: r[n] for n in NUM}, date=day, season=season, team=r["team_abbreviation"],
                                                   starter=_starter(r["starter"]), pos=r["pos"],
                                                   load=r["FGA"] + .44 * r["FTA"] + r["TOV"],
                                                   poss=48 * old[k] / (games[k]["MIN"] / 5)))
            for s in (*STATS, "MIN"):
                self.lpos[r["pos"], s].append(r[s])
        by_game = defaultdict(list)
        for r in rows:
            by_game[r["game_id"]].append(r)
        for gid in sorted(by_game):
            g = by_game[gid]
            kind, two = int(g[0]["season_type"]), list(dict.fromkeys(r["team_id"] for r in g))
            for a, b in (two, two[::-1]):
                P = (poss[gid, a] + poss[gid, b]) / 2
                faced = defaultdict(list)
                for r in g:
                    if r["team_id"] == b:
                        faced[r["pos"]].append(r)
                off, de = 100 * games[gid, a]["PTS"] / P, 100 * games[gid, b]["PTS"] / P
                self.clubs[a, season].append(dict(date=day, pace=48 * P / (games[gid, a]["MIN"] / 5), off=off, net=off - de, pos=faced,
                                                  allowed={s: float(games[gid, b][s]) for s in STATS}, **{'def': de}))
                q = self.roster[a, season]
                q.append({r["athlete_id"]: r["MIN"] for r in g if r["team_id"] == a})
                if len(q) > 10:
                    q.popleft()
                if kind == 2:                                                   # 正式聯盟平均只用常規賽
                    self.league[season].append(dict({s: float(games[gid, a][s]) for s in STATS},
                                                    poss=48 * P / (games[gid, a]["MIN"] / 5)))

    def last_pos(self, athlete_id):
        rows = self.logs.get(athlete_id)
        return rows[-1]["pos"] if rows else None

    def features(self, day: str, r: dict):
        """(102 欄 dict, None) 或 (None, 原因)。r = 今場嘅賽前資料：athlete_id／team_id／team_abbreviation／
        opponent_team_id／home／season_type／pos。下面逐句跟 build27（cache 只係記憶，冇改數）。"""
        M, cfg, season = self.M, self.cfg, self.year
        D = date.fromisoformat(day)
        opening = self.opening.get(season, day)
        lg = self.league[season] if len(self.league[season]) >= 100 else self.league[season - 1]
        avg = {s: mean([x[s] for x in lg]) for s in (*M.STATS, 'poss', 'PTS')} if len(lg) >= 100 else None
        logs = self.logs
        past = logs[r['athlete_id']][::-1]
        current = [x for x in past if x['season'] == season]
        if len(current) >= 10 or (D - date.fromisoformat(opening)).days > 26:
            past = current
        mine, theirs = self.clubs[r['team_id'], season], self.clubs[r['opponent_team_id'], season]
        if avg is None:
            return None, 'league_avg_unavailable'
        if len(past) < 5:
            return None, 'history_lt5'
        if len(mine) < 3:
            return None, 'own_team_lt3'
        if len(theirs) < 3:
            return None, 'opp_team_lt3'
        log = dict(dates=[x['date'] for x in past], seasons=[x['season'] for x in past], teams=[x['team'] for x in past],
                   **{f: [x[f] for x in past] for f in M.LOG_FIELDS})
        opp = dict(status='available', league_avg=avg, allowed={s: [x['allowed'][s] for x in theirs[::-1]] for s in M.STATS})
        fits = {s: M.season_fit(log, s, opp, season, r['team_abbreviation'], cfg) for s in M.STATS}
        if any(f is None for f in fits.values()):
            return None, 'season_fit_unavailable'
        if fits['PTS']['minutes'] < 15:                                       # 訓練母體：S 預計 ≥15 分鐘
            return None, 'below_15_minutes'
        now = current or past
        mins = [x['MIN'] for x in past]
        full = logs[r['athlete_id']][::-1]
        gap = lambda z, c=9: min((D - date.fromisoformat(z[-1]['date'])).days, c)  # noqa: E731
        share = lambda z: (sum(x['load'] for x in z) + 1) / (sum(x['poss'] * x['MIN'] / 48 for x in z) + 5)  # noqa: E731
        f = dict(z_minutes_s=fits['PTS']['minutes'], z_minutes_last=mins[0], z_minutes_last2=mean(mins[:2]), z_minutes_m5=mean(mins[:5]),
                 z_minutes_m10=mean(mins[:10]), z_minutes_season=mean([x['MIN'] for x in now]), z_minutes_sd10=float(np.std(mins[:10])),
                 z_minutes_max10=max(mins[:10]), z_minutes_min10=min(mins[:10]), z_minutes_start1=past[0]['starter'],
                 z_minutes_start5=mean([x['starter'] for x in past[:5]]), z_minutes_startall=mean([x['starter'] for x in now]),
                 z_minutes_games=len(current), z_minutes_career=self.career.get(r['athlete_id'], 0) + len(full),
                 z_minutes_pf=ew(past, 'PF', 20, past), z_minutes_newteam=float(past[0]['team'] != r['team_abbreviation']),
                 z_minutes_missed=min(sum(x['date'] > full[0]['date'] for x in mine), 15))
        last = list(self.roster[r['team_id'], season])
        regular = defaultdict(float)
        for g in last[-10:]:
            for a, m in g.items():
                regular[a] += m / len(last[-10:])
        f['z_minutes_vacated'] = sum(m for a, m in regular.items() if a not in last[-1] and a != r['athlete_id'])
        f['z_minutes_vacpos'] = sum(m for a, m in regular.items() if a not in last[-1] and a != r['athlete_id'] and logs[a][-1]['pos'] == r['pos'])
        for s in M.STATS:
            k = s.lower()
            f[f'z_rate_s_{k}'], f[f'z_rate_pm_{k}'] = fits[s]['mu'], fits[s]['per_minute']
            f[f'z_rate_k_{k}'] = fits[s]['k']
            f[f'z_opp_f_{k}'] = fits[s]['opponent_factor']
            f[f'z_opp_l5_{k}'] = mean([x['allowed'][s] for x in theirs[-5:]]) / avg[s]
            v = [x[s] for x in past[:10]]
            f[f'z_rate_sd_{k}'], f[f'z_rate_last_{k}'] = float(np.std(v)), v[0]
            f[f'z_rate_med_{k}'] = float(np.median(v))
            ref = self.lpos[r['pos'], s]
            faced = [x for g in theirs[-15:] for x in g['pos'][r['pos']]]
            lr = sum(ref) / max(sum(self.lpos[r['pos'], 'MIN']), 1)
            f[f'z_opp_pos_{k}'] = ((sum(x[s] for x in faced) + 400 * lr) / (sum(x['MIN'] for x in faced) + 400)) / lr if lr > 0 else 1.0
        for s in RATES:
            f[f'z_rate_e5_{s.lower()}'], f[f'z_rate_e40_{s.lower()}'] = ew(past, s, 5, past), ew(past, s, 40, full)
        made = lambda a, b, p0, n0: (sum(x[a] for x in past) + p0 * n0) / (sum(x[b] for x in past) + n0)  # noqa: E731
        f['z_rate_p3'], f['z_rate_ft'] = made('FG3M', 'FG3A', .36, 100), made('FTM', 'FTA', .78, 50)
        f['z_rate_p2'] = (sum(x['FGM'] - x['FG3M'] for x in past) + 52) / (sum(x['FGA'] - x['FG3A'] for x in past) + 100)
        f.update(z_usage_level=share(now), z_usage_l5=share(past[:5]), z_usage_last=share(past[:1]),
                 z_usage_posg=float(r['pos'] == 'G'), z_usage_posc=float(r['pos'] == 'C'))
        for tag, z in (('own', mine), ('opp', theirs)):
            t = z[-20:]
            f.update({f'z_pace_{tag}': mean([x['pace'] for x in t]), f'z_pace_{tag}5': mean([x['pace'] for x in t[-5:]]),
                      f'z_pace_{tag}off': mean([x['off'] for x in t]), f'z_pace_{tag}def': mean([x['def'] for x in t]),
                      f'z_pace_{tag}net': mean([x['net'] for x in t]), f'z_pace_{tag}abs': mean([abs(x['net']) for x in t]),
                      f'z_rest_{tag}days': gap(z), f'z_rest_{tag}g7': sum((D - date.fromisoformat(x['date'])).days <= 7 for x in z[-6:])})
        f.update(z_pace_league=avg['poss'], z_rest_home=float(r['home']), z_rest_player=gap(logs[r['athlete_id']], 30),
                 z_rest_playoff=float(r['season_type'] == 3), z_rest_day=(D - date.fromisoformat(opening)).days)
        # JSON 安全：浮點仍係浮點、整數仍係整數（捨入規則靠呢個分，見 nba_engine/new_base.model_value）
        f = {c: (float(v) if isinstance(v, (float, np.floating)) else int(v)) for c, v in f.items()}
        bad = next((c for c, v in f.items() if isinstance(v, float) and not math.isfinite(v)), None)
        return (None, f'missing_feature:{bad}') if bad else (f, None)


def walk(records, year: int, career: dict, days, candidates_of):
    """逐個 game_day（升序）：先收齊之前嘅日子，再計當日候選人。yield (day, {key: (features, 原因)})。"""
    h = History(year, career)
    rows = sorted(records, key=_order)
    by_day = [(d, list(g)) for d, g in itertools.groupby(rows, key=lambda r: r["date"])]
    i = 0
    for day in sorted(days):
        while i < len(by_day) and by_day[i][0] < day:
            h.add_day(*by_day[i])
            i += 1
        yield day, {key: h.features(day, cand) for key, cand in candidates_of(day, h).items()}


# ── 凍結往季檔（2025-26 逐場 + 2002–2025 場數 + 30 隊 id）─────────────────────────
ROW_INT = ("game_id", "season_type", "athlete_id", "team_id", "opponent_team_id")


def prior_arrays(rows: list[dict], career: dict, teams: dict, meta: dict) -> dict:
    """freeze_prior.py 用：rows（已 normalize）→ npz 陣列（純數字／字串，唔使 pickle）。"""
    out = {k: np.array([r[k] for r in rows], dtype=np.int64) for k in ROW_INT}
    out.update(date=np.array([r["date"] for r in rows], dtype="U10"), team=np.array([r["team_abbreviation"] for r in rows], dtype="U4"),
               pos=np.array([r["pos"] for r in rows], dtype="U1"), home=np.array([r["home"] for r in rows], dtype=bool),
               starter=np.array([_starter(r["starter"]) for r in rows], dtype=np.float64),
               **{f"num_{k}": np.array([r[k] for r in rows], dtype=np.float64) for k in NUM},
               career_id=np.array(list(career), dtype=np.int64), career_n=np.array(list(career.values()), dtype=np.int64),
               team_abbr=np.array(list(teams), dtype="U4"), team_id_map=np.array(list(teams.values()), dtype=np.int64),
               meta=np.array(json.dumps(meta, sort_keys=True)))
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_prior(path: Path | None = None):
    """(rows, career, teams, meta)。sha 要同 repo 入面 nba_engine/new_base_model.json 一樣，唔啱就拋 ValueError。"""
    from nba_engine import new_base
    entry = new_base.manifest().get(PRIOR_FILE_KEY) or {}
    path = Path(path) if path else new_base.data_dir() / str(entry.get("file") or "")
    if not entry.get("sha256"):
        raise ValueError("prior_manifest_unset")
    if not path.is_file():
        raise ValueError("prior_file_missing")
    if _sha256(path) != entry["sha256"]:
        raise ValueError("prior_sha_mismatch")
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        season = int(meta["season"])
        cols = {k: z[k] for k in z.files}
    n = len(cols["game_id"])
    rows = [dict(game_id=int(cols["game_id"][i]), season=season, season_type=int(cols["season_type"][i]), date=str(cols["date"][i]),
                 athlete_id=int(cols["athlete_id"][i]), team_id=int(cols["team_id"][i]), team_abbreviation=str(cols["team"][i]),
                 opponent_team_id=int(cols["opponent_team_id"][i]), starter=float(cols["starter"][i]), home=bool(cols["home"][i]),
                 pos=str(cols["pos"][i]), **{k: float(cols[f"num_{k}"][i]) for k in NUM}) for i in range(n)]
    career = dict(zip((int(x) for x in cols["career_id"]), (int(x) for x in cols["career_n"])))
    teams = dict(zip((str(x) for x in cols["team_abbr"]), (int(x) for x in cols["team_id_map"])))
    return rows, career, teams, meta


# ── 生產資料源：ESPN 已完場 box（nba_espn_league）＋ summary 入面嘅主客／球隊 id／首發／位置 ─────
def parse_meta(summary) -> dict | None:
    try:
        comp = ((summary.get("header") or {}).get("competitions") or [{}])[0]
        teams = {}
        for c in comp.get("competitors") or []:
            t = c.get("team") or {}
            teams[canonical_team_abbr(t.get("abbreviation"))] = {"id": int(t["id"]), "home": c.get("homeAway") == "home"}
        players = {}
        for side in (summary.get("boxscore") or {}).get("players") or []:
            for a in ((side.get("statistics") or [{}])[0].get("athletes") or []):
                person = a.get("athlete") or {}
                pid = str(person.get("id") or "")
                if pid:
                    players[pid] = {"starter": a["starter"] if isinstance(a.get("starter"), bool) else None,
                                    "pos": str((person.get("position") or {}).get("abbreviation") or "")}
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None
    return {"teams": teams, "players": players} if len(teams) == 2 and players else None


def _meta(event_id, day: date, *, offline: bool):
    import nba_espn_league
    path = nba_espn_league.cache_root() / "new_base_meta" / f"{event_id}.json"
    try:
        hit = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(hit, dict) and len(hit.get("teams") or {}) == 2 and hit.get("players"):
            return hit
    except (OSError, ValueError):
        pass
    if offline:                                   # 只讀：淨係攞已快取嘅 summary，唔上網、唔寫檔
        import nba_espn_http
        url = f"{nba_espn_league.SITE}/summary?event={event_id}"
        return parse_meta(nba_espn_http.cached(url, datetime(1970, 1, 1, tzinfo=timezone.utc)) or {})
    import nba_espn_lineups
    meta = parse_meta(nba_espn_lineups.fetch_summary(str(event_id), day))
    if meta is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".tmp{id(meta)}")
            tmp.write_text(json.dumps(meta), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass                                  # 快取寫唔到唔影響計
    return meta


def espn_records(season: str, date_to: str, *, get=None, offline: bool = False):
    """(未篩嘅內部行, 來源統計)。season '2026-27'；date_to 'MM/DD/YYYY'（= history_date_to，game_day 前一日）。"""
    import nba_espn_league
    missing_games = []
    games = nba_espn_league.season_games(season, date_to, get=get, missing_games=missing_games,
                                         season_types=(nba_espn_league.REGULAR_SEASON, nba_espn_league.POSTSEASON),
                                         offline=offline)
    records, no_meta = [], 0
    for g in games:
        meta = _meta(g["event_id"], date.fromisoformat(g["date"]), offline=offline)
        if meta is None or set(meta["teams"]) != set(g["teams"]):
            no_meta += 1
            continue
        for p in g["players"]:
            if not p.get("espn_id") or p["team"] not in meta["teams"]:
                continue
            mine = meta["teams"][p["team"]]
            other = next(v for k, v in meta["teams"].items() if k != p["team"])
            info = meta["players"].get(str(p["espn_id"])) or {}
            records.append(dict(game_id=int(g["event_id"]), season_type=int(g["season_type"]), date=g["date"],
                                athlete_id=int(p["espn_id"]), team_id=mine["id"], team_abbreviation=p["team"],
                                opponent_team_id=other["id"], starter=info.get("starter"), home=mine["home"],
                                pos=info.get("pos"), **{k: p.get(k) for k in NUM}))
    return records, {"games": len(games), "games_without_meta": no_meta, "games_missing_box": len(missing_games)}


def game_context(season: str, date_to: str, game_day: date, game_info: dict, players: dict, *,
                 get=None, prior_path=None, offline: bool = False) -> dict:
    """package["new_base"]：兩隊名單球員嘅 102 欄（未捨入；捨入喺計分時同訓練一樣做）。

    冇特徵嘅球員寫低原因。有計分盤口嘅球員缺欄，或者往季檔／某場 summary 缺漏，成場退舊。
    """
    day = game_day.isoformat()
    year = int(str(season)[:4]) + 1
    head = {"status": "available", "contract": CONTRACT, "exp": EXP, "season": season, "history_date_to": date_to, "game_day": day}
    kind = int((game_info.get("season") or {}).get("type") or 0)
    if kind not in PLAYABLE:                      # 季前／附加賽：訓練冇呢類場
        return {**head, "status": f"unsupported_season_type:{kind}"}
    try:
        sides = {canonical_team_abbr(game_info[s]["abbreviation"]): (int(game_info[s]["id"]), s == "home") for s in ("away", "home")}
        (a, (ta, ha)), (b, (tb, hb)) = sides.items()
    except (KeyError, TypeError, ValueError):
        return {**head, "status": "team_id_unknown"}
    if date_to != (game_day - timedelta(days=1)).strftime("%m/%d/%Y"):
        return {**head, "status": "history_cutoff_mismatch"}
    try:
        prior, career, teams, meta = load_prior(prior_path)
    except (OSError, ValueError, KeyError) as exc:
        return {**head, "status": f"prior_unavailable:{exc}"}
    if int(meta["season"]) != year - 1:
        return {**head, "status": "prior_season_mismatch"}
    raw, source = espn_records(season, date_to, get=get, offline=offline)
    if source["games_without_meta"] or source.get("games_missing_box", 0):
        return {**head, "status": "history_incomplete", "source": source}
    current = [r for r in normalize(raw, year, team_ids=teams.values()) if r["date"] < day]

    def candidates(_, h):
        out = {}
        for team, tid, opp, home in ((a, ta, tb, ha), (b, tb, ta, hb)):
            for p in players.get(team) or []:
                try:
                    pid = int(p.get("player_id"))
                except (TypeError, ValueError):
                    continue
                pos = POS.get(str(p.get("position") or "").upper()) or h.last_pos(pid) or 'F'
                out[team, str(pid)] = dict(athlete_id=pid, team_id=tid, team_abbreviation=team, opponent_team_id=opp,
                                           home=home, season_type=kind, pos=pos)
        return out
    (_, result), = walk(prior + current, year, career, [day], candidates)
    features, missing = {a: {}, b: {}}, {a: {}, b: {}}
    for (team, pid), (f, why) in result.items():
        if f is None:
            missing[team][pid] = why
        else:
            features[team][pid] = f
    return {**head, "source": {**source, "current_rows": len(current), "prior_rows": len(prior)},
            "features": features, "missing": missing}
