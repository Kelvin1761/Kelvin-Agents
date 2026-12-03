"""EXP-20261203-01 — NBA main-player absence/return scenario matrix (measurement only, no live code).

Re-run from repo root:
  PATH="/usr/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_m3_study/study.py
Outputs under .scratch/m3_study/: cells.csv, summary.md, results.json.
Reads ESPN closed-game caches (~/.cache/wongchoi) and the market ledger read-only. Never opens holdout
scoreboards (2026-02-09 .. 2026-09-30); dev = 2025-10-01..2026-02-08; this season (explore) = 2026-10-01 onward.
Spec (frozen): docs/experiments/EXP-20261203-01-nba-absence-return-scenario-study.md (original + rev 1 + rev 2).
Every operational choice the spec left open is listed in ASSUMPTIONS (written to summary.md).
"""
from __future__ import annotations

import bisect
import csv
import hashlib
import json
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
HOME = Path.home()
BOX = HOME / '.cache/wongchoi/espn_box'
RESPONSES = HOME / '.cache/wongchoi/espn_http/responses'
LEDGER = HOME / 'WongChoiData/NBA_Market_Eval/ledger'
OUT = ROOT / '.scratch/m3_study'
URL = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event='

DEV_START, DEV_END = date(2025, 10, 1), date(2026, 2, 8)
EXPLORE_START = date(2026, 10, 1)
BOOT_REPS, SEED = 2000, 20261203
MAIN_AVG, MAIN_N, MAIN_WINDOW = 28.0, 5, 10
MID_INJURY_RATIO = 0.70
SPREAD_TOL = 4.0
MAX_CONTROLS = 5
MIN_SPELLS = 10
STEADY_BACK = 3
RETURN_WINDOW = 10            # games after a return that still get a return-phase label
CONTROL_RETURN_EXCLUDE = 3    # games right after any main's return are never controls
STATS = ('pts', 'reb', 'ast', 'fg3m', 'fga', 'fg3a')
NOMINATE_METRICS = ('min', 'pts', 'reb', 'ast', 'fg3m')
ALL_METRICS = ('min',) + STATS
ROLE_TAKEOVER, ROLE_STARTER, ROLE_BENCH = '接手人', '原正選', '板凳'


# ----------------------------------------------------------------------------- pure helpers (unit tested)

def in_dev(day):
    return DEV_START <= day <= DEV_END


def in_explore(day):
    return day >= EXPLORE_START


def classify_dnp(reason):
    """'rest' = rest, 'cd' = coach's decision / unknown (ambiguous), 'inj' = anything else (absence proxy)."""
    text = (reason or '').upper()
    if 'REST' in text or '休息' in text:
        return 'rest'
    if 'COACH' in text or not text.strip():
        return 'cd'
    return 'inj'


def rest_bucket(days_since_prev):
    """0 (back-to-back) / 1 / 2 (= 2+). First game of a season has no previous game -> 2."""
    if days_since_prev is None:
        return 2
    return max(0, min(2, days_since_prev - 1))


def is_main(prior_minutes):
    """Main player: last 10 appearances before the event average >= 28 min, with >= 5 appearances."""
    last = list(prior_minutes)[-MAIN_WINDOW:]
    return len(last) >= MAIN_N and sum(last) / len(last) >= MAIN_AVG


def started_majority(prior_starters):
    """Started more than half of the last 5 appearances (needs >= 3 appearances)."""
    last = list(prior_starters)[-5:]
    return len(last) >= 3 and sum(1 for s in last if s) > len(last) / 2


def mid_game_injury(prev_minutes, minutes_before_prev):
    """Last game before the absence <= 70% of the pre-injury (last 10 appearances before it) average."""
    last = list(minutes_before_prev)[-MAIN_WINDOW:]
    if prev_minutes is None or not last:
        return False
    return prev_minutes <= MID_INJURY_RATIO * (sum(last) / len(last))


def name_key(name):
    text = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower()
    return re.sub('[^a-z]', '', text)


def phase_abs(index_in_spell):
    return str(index_in_spell) if index_in_spell <= 2 else '3+'


def phase_ret(games_since_return):
    return '1' if games_since_return == 1 else ('2-3' if games_since_return <= 3 else '4+')


def pick_controls(candidates, event_day, event_bucket, event_spread):
    """candidates: dicts(day, bucket, spread, ...). Same rest bucket, |spread diff| <= 4, up to 5 nearest in
    time (ties: earlier day first). Event and control both need a spread; the event's own day is excluded."""
    if event_spread is None:
        return []
    ok = [c for c in candidates if c['day'] != event_day and c['spread'] is not None
          and c['bucket'] == event_bucket and abs(c['spread'] - event_spread) <= SPREAD_TOL]
    ok.sort(key=lambda c: (abs((c['day'] - event_day).days), c['day']))
    return ok[:MAX_CONTROLS]


# ----------------------------------------------------------------------------- data loading

def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _split(value):
    try:
        made, att = str(value).split('-')
        return float(made), float(att)
    except (TypeError, ValueError):
        return 0.0, 0.0


def load_game(eid):
    path = RESPONSES / (hashlib.sha256((URL + eid).encode()).hexdigest() + '.json')
    if not path.exists():
        return None
    payload = json.loads(path.read_text()).get('payload') or {}
    sides = (payload.get('boxscore') or {}).get('players') or []
    if len(sides) != 2:
        return None
    comp = (payload.get('header') or {}).get('competitions', [{}])[0]
    homeaway = {str(c['team']['id']): c.get('homeAway') for c in comp.get('competitors', [])}
    spread = None
    for pc in payload.get('pickcenter') or []:
        if isinstance(pc.get('spread'), (int, float)):
            spread = float(pc['spread'])  # ESPN: home-team line (home favourite -> negative)
            break
    teams = {}
    for side in sides:
        tid = str(side['team']['id'])
        players = {}
        for block in side.get('statistics') or []:
            keys = block.get('keys') or []
            for a in block.get('athletes') or []:
                ath = a.get('athlete') or {}
                pid = str(ath.get('id'))
                vals = dict(zip(keys, a.get('stats') or []))
                row = {'name': ath.get('displayName'), 'pos': (ath.get('position') or {}).get('abbreviation') or 'NA',
                       'starter': bool(a.get('starter'))}
                minutes = _num(vals.get('minutes'))
                if a.get('didNotPlay') or not minutes:
                    row.update(status=classify_dnp(a.get('reason')), reason=a.get('reason'), min=0.0)
                else:
                    fg = _split(vals.get('fieldGoalsMade-fieldGoalsAttempted'))
                    tp = _split(vals.get('threePointFieldGoalsMade-threePointFieldGoalsAttempted'))
                    ft = _split(vals.get('freeThrowsMade-freeThrowsAttempted'))
                    row.update(status='played', min=minutes, pts=_num(vals.get('points')) or 0.0,
                               reb=_num(vals.get('rebounds')) or 0.0, ast=_num(vals.get('assists')) or 0.0,
                               fga=fg[1], fg3m=tp[0], fg3a=tp[1], fgm=fg[0], ftm=ft[0], fta=ft[1])
                players[pid] = row
        teams[tid] = {'abbr': side['team']['abbreviation'], 'home': homeaway.get(tid) == 'home', 'players': players}
    if set(teams) != set(homeaway) or len(teams) != 2:
        return None
    return {'eid': eid, 'teams': teams, 'spread_home': spread}


def list_games(day_filter):
    out = []
    for file in sorted((BOX / 'scoreboard').glob('*.json')):
        try:
            day = date.fromisoformat(file.stem)
        except ValueError:
            continue
        if not day_filter(day):  # holdout files are never opened
            continue
        for ev in json.loads(file.read_text()):
            if ev.get('season_type') == 2 and ev.get('final'):
                out.append((day, str(ev['id'])))
    return out


# ----------------------------------------------------------------------------- timeline model

class Timeline:
    """One sample window. Every main/role decision for team-game k uses only appearances with index < k."""

    def __init__(self, games):
        self.teams = defaultdict(list)
        for day, g in sorted(games, key=lambda x: (x[0], x[1]['eid'])):
            ids = list(g['teams'])
            for i, tid in enumerate(ids):
                t, o = g['teams'][tid], g['teams'][ids[1 - i]]
                sp = g['spread_home']
                sp_team = None if sp is None else (sp if t['home'] else -sp)
                self.teams[t['abbr']].append({'day': day, 'eid': g['eid'], 'abbr': t['abbr'], 'opp': o['abbr'],
                                              'spread': sp_team, 'players': t['players']})
        self.apps, self.app_ks, self.M, self.spells = {}, {}, {}, {}
        for abbr, gs in self.teams.items():
            apps, ks, mains, names = defaultdict(list), defaultdict(list), [], {}
            self.names = getattr(self, 'names', {})
            self.names[abbr] = names
            for k, g in enumerate(gs):
                g['k'] = k
                g['bucket'] = rest_bucket(None if k == 0 else (g['day'] - gs[k - 1]['day']).days)
                mains.append(tuple(sorted(p for p in apps if is_main([a[1] for a in apps[p]]))))
                for pid, row in g['players'].items():
                    if row['status'] == 'played':
                        apps[pid].append((k, row['min'], row['starter'], row['pos']))
                        ks[pid].append(k)
                        names[pid] = row['name']
            self.apps[abbr], self.app_ks[abbr], self.M[abbr] = apps, ks, mains
        for abbr, gs in self.teams.items():
            for g in gs:
                g['opp_k'] = next((o['k'] for o in self.teams[g['opp']] if o['eid'] == g['eid']), None)
                self._fill_unlisted(abbr, g)
                self._annotate(abbr, g)
            self.spells[abbr] = self._find_spells(abbr)
            for g in gs:
                g['recent_return'] = False
            for sp in self.spells[abbr]:
                if sp['typ'] == 'inj':
                    for kk in range(sp['e'] + 1, min(len(gs), sp['e'] + 1 + CONTROL_RETURN_EXCLUDE)):
                        gs[kk]['recent_return'] = True

    def prior(self, abbr, pid, k):
        """Appearances of pid for this team strictly before team-game index k."""
        ks = self.app_ks[abbr].get(pid, [])
        return self.apps[abbr][pid][:bisect.bisect_left(ks, k)] if ks else []

    def _fill_unlisted(self, abbr, g):
        """ESPN omits inactive players from the box score. A player with appearances for this team both before
        and after this game, but no row in it, is treated as an absence (status 'inj', reason UNLISTED). One who never
        comes back (traded/waived/season-ending) stays unlisted -> the game is ambiguous for them (conservative)."""
        for pid, ks in self.app_ks[abbr].items():
            if pid not in g['players'] and ks[0] < g['k'] < ks[-1]:
                g['players'][pid] = {'name': self.names[abbr].get(pid), 'pos': self.apps[abbr][pid][-1][3], 'starter': False,
                                     'status': 'inj', 'reason': 'UNLISTED', 'min': 0.0}

    def _annotate(self, abbr, g):
        absent, ambiguous = [], False
        for pid in self.M[abbr][g['k']]:
            row = g['players'].get(pid)
            if row is None or row['status'] == 'cd':
                ambiguous = True
            elif row['status'] in ('inj', 'rest'):
                absent.append(pid)
        g['ambiguous'], g['absent'] = ambiguous, tuple(absent)
        g['clean'] = not ambiguous and not absent

    def _find_spells(self, abbr):
        gs, out = self.teams[abbr], []
        for m in sorted({p for g in gs for p in g['absent']}):
            k = 0
            while k < len(gs):
                row = gs[k]['players'].get(m)
                if m in gs[k]['absent'] and row is not None:
                    typ, e = row['status'], k
                    while (e + 1 < len(gs) and m in gs[e + 1]['absent']
                           and gs[e + 1]['players'][m]['status'] == typ):
                        e += 1
                    out.append({'m': m, 's': k, 'e': e, 'typ': typ})
                    k = e + 1
                else:
                    k += 1
        return out

    def steady(self, abbr, k):
        """All current mains played in this game and the previous STEADY_BACK team games (controls only)."""
        gs = self.teams[abbr]
        if k < STEADY_BACK:
            return False
        for kk in range(k - STEADY_BACK, k + 1):
            for pid in self.M[abbr][k]:
                row = gs[kk]['players'].get(pid)
                if row is None or row['status'] != 'played':
                    return False
        return True

    @staticmethod
    def _pos_prior(prior):
        return prior[-1][3] if prior else 'NA'

    def lock_roles(self, abbr, m, s):
        """Roles for the absence of main `m` that starts at team-game s. Uses only games < s (plus the fact that
        the other mains absent at s are Out, which is 21:00-knowable)."""
        gs = self.teams[abbr]
        pos_m = self._pos_prior(self.prior(abbr, m, s))
        absent_now = set(gs[s]['absent'])
        cands = {}
        for pid in self.apps[abbr]:
            if pid == m or pid in absent_now:
                continue
            prior = self.prior(abbr, pid, s)
            if len(prior) >= 5 and any(a[0] >= s - 3 for a in prior):
                cands[pid] = prior
        rises = Counter()
        for gk in range(s):
            row = gs[gk]['players'].get(m)
            if row is None or row['status'] not in ('inj', 'rest'):
                continue
            best, best_rise = None, 0.0
            for pid in cands:
                r = gs[gk]['players'].get(pid)
                before = self.prior(abbr, pid, gk)[-MAIN_WINDOW:]
                if r is None or r['status'] != 'played' or not before:
                    continue
                rise = r['min'] - sum(a[1] for a in before) / len(before)
                if rise > best_rise:
                    best, best_rise = pid, rise
            if best is not None:
                rises[best] += 1

        def avg10(p):
            last = cands[p][-MAIN_WINDOW:]
            return sum(a[1] for a in last) / len(last)

        ranked = sorted(cands, key=lambda p: (-rises[p], -(self._pos_prior(cands[p]) == pos_m), -avg10(p), p))
        starters = {p for p, pr in cands.items() if started_majority([a[2] for a in pr])}
        return {'m': m, 's': s, 'takeover': ranked[0] if ranked else None, 'starters': starters, 'ranked': ranked}

    @staticmethod
    def role_of(lock, pid):
        if pid == lock['takeover']:
            return ROLE_TAKEOVER
        return ROLE_STARTER if pid in lock['starters'] else ROLE_BENCH


# ----------------------------------------------------------------------------- events -> treated rows

def _control_pool(tl, abbr, pid, mode):
    """Steady games where pid played and had >= 5 prior appearances on the team (not just after a return)."""
    pool = []
    for gk in tl.app_ks[abbr].get(pid, []):
        if len(tl.prior(abbr, pid, gk)) < 5:
            continue
        g = tl.teams[abbr][gk]
        if not (g['clean'] and not g['recent_return'] and tl.steady(abbr, gk)):
            continue
        if mode == 'opp':
            ok = g['opp_k']
            if ok is None:
                continue
            og = tl.teams[g['opp']][ok]
            if not (og['clean'] and not og['recent_return'] and tl.steady(g['opp'], ok)):
                continue
        pool.append({'day': g['day'], 'bucket': g['bucket'], 'spread': g['spread'], 'row': g['players'][pid]})
    return pool


def make_row(abbr, pid, g, ctrls, keys, spell, extra):
    t = g['players'][pid]
    total_min = sum(c['row']['min'] for c in ctrls)
    row = {'day': g['day'], 'eid': g['eid'], 'k': g['k'], 'pid': pid, 'abbr': abbr, 'spell': spell, 'keys': keys, 'pos': t['pos'],
           'b2b': g['bucket'] == 0, 'min': t['min'], 'cmin': total_min / len(ctrls), 'n_ctrl': len(ctrls),
           'rate': {s: sum(c['row'][s] for c in ctrls) / total_min for s in STATS}}
    for stat in STATS:
        row[stat] = t[stat]
    row.update(extra)
    return row


def build_rows(tl):
    rows, excl, cache = [], Counter(), {}

    def add(abbr, pid, g, keys, spell, extra, mode='std'):
        if g['spread'] is None:
            excl['no_spread'] += 1
            return
        key = (abbr, pid, mode)
        if key not in cache:
            cache[key] = _control_pool(tl, abbr, pid, mode)
        ctrls = pick_controls(cache[key], g['day'], g['bucket'], g['spread'])
        if not ctrls:
            excl['no_control'] += 1
            return
        rows.append(make_row(abbr, pid, g, ctrls, keys, spell, extra))

    def eligible(abbr, g, k, pid, prow):
        return prow['status'] == 'played' and pid not in g['absent'] and len(tl.prior(abbr, pid, k)) >= 5

    for abbr, gs in tl.teams.items():
        for sp in tl.spells[abbr]:
            m, s, e, typ = sp['m'], sp['s'], sp['e'], sp['typ']
            lock = tl.lock_roles(abbr, m, s)
            spell = (abbr, m, s, typ)
            mid = None
            if typ == 'inj' and s >= 1:
                prow = gs[s - 1]['players'].get(m)
                mid = bool(prow and prow['status'] == 'played' and mid_game_injury(
                    prow['min'], [a[1] for a in tl.prior(abbr, m, s - 1)]))
            fam = 'abs_inj' if typ == 'inj' else 'abs_rest'
            for k in range(s, e + 1):
                g = gs[k]
                if g['ambiguous']:
                    excl['abs_game_ambiguous'] += 1
                    continue
                if len(g['absent']) != 1:
                    continue  # >= 2 absent mains -> multi cells below
                phase = phase_abs(k - s + 1)
                for pid, prow in g['players'].items():
                    if not eligible(abbr, g, k, pid, prow):
                        continue
                    role = tl.role_of(lock, pid)
                    keys = [(fam, role, phase)]
                    if typ == 'inj':
                        keys.append(('abs_inj_single_pooled', role, 'all'))
                    add(abbr, pid, g, keys, spell, {'mid': mid if phase == '1' else None})
            if typ != 'inj':
                continue
            # ---- return after this injury spell
            length = e - s + 1
            for k in range(e + 1, min(len(gs), e + 1 + RETURN_WINDOW)):
                g = gs[k]
                mrow = g['players'].get(m)
                if mrow is None or mrow['status'] != 'played':
                    break
                if not g['clean']:
                    excl['ret_other_absent_or_ambiguous'] += 1
                    continue
                rspell = (abbr, m, s, 'ret')
                phase = phase_ret(k - e)
                extra = {'mid': None, 'len': 'len<=2' if length <= 2 else 'len3+'}
                if len(tl.prior(abbr, m, k)) >= 5:
                    add(abbr, m, g, [('ret', '本人', phase)], rspell, extra)
                for pid, prow in g['players'].items():
                    if pid == m or not eligible(abbr, g, k, pid, prow):
                        continue
                    if pid == lock['takeover']:
                        add(abbr, pid, g, [('ret', '前接手人', phase)], rspell, extra)
                    elif pid in lock['starters']:
                        add(abbr, pid, g, [('ret', ROLE_STARTER, phase)], rspell, extra)
        # ---- multi-absent games (>= 2 mains absent): best role across the absentees
        spell_of = {}
        for sp in tl.spells[abbr]:
            for k in range(sp['s'], sp['e'] + 1):
                spell_of[(sp['m'], k)] = sp
        for k, g in enumerate(gs):
            if g['ambiguous'] or len(g['absent']) < 2:
                continue
            locks, spells = [], []
            for m in g['absent']:
                sp = spell_of[(m, k)]
                locks.append(tl.lock_roles(abbr, m, sp['s']))
                spells.append((abbr, m, sp['s'], sp['typ']))
            for pid, prow in g['players'].items():
                if not eligible(abbr, g, k, pid, prow):
                    continue
                roles = {tl.role_of(l, pid) for l in locks}
                role = ROLE_TAKEOVER if ROLE_TAKEOVER in roles else (ROLE_STARTER if ROLE_STARTER in roles else ROLE_BENCH)
                add(abbr, pid, g, [('multi_abs', role, 'all')], tuple(spells), {'mid': None})
        # ---- opponent missing exactly one main (this team has all mains)
        for k, g in enumerate(gs):
            if not g['clean'] or g['opp_k'] is None:
                continue
            og = tl.teams[g['opp']][g['opp_k']]
            if og['ambiguous'] or len(og['absent']) != 1:
                continue
            m = og['absent'][0]
            osp = next(sp for sp in tl.spells[g['opp']] if sp['m'] == m and sp['s'] <= og['k'] <= sp['e'])
            for pid in tl.M[abbr][k]:
                if g['players'][pid]['status'] == 'played' and len(tl.prior(abbr, pid, k)) >= 5:
                    add(abbr, pid, g, [('opp_missing_main', '主力', 'all')], (g['opp'], m, osp['s'], osp['typ']),
                        {'mid': None}, mode='opp')
    return rows, dict(excl)


# ----------------------------------------------------------------------------- statistics

def row_value(row, metric):
    """(numerator, denominator) per treated player-game; estimate = sum(num)/sum(den)."""
    if metric == 'min':
        return row['min'] - row['cmin'], 1.0
    return row[metric] - row['min'] * row['rate'][metric], row['min']


def estimate(rows, metric):
    num = sum(row_value(r, metric)[0] for r in rows)
    den = sum(row_value(r, metric)[1] for r in rows)
    return num / den if den else float('nan')


def residuals(rows, metric):
    if metric == 'min':
        return [r['min'] - r['cmin'] for r in rows]
    return [r[metric] / r['min'] - r['rate'][metric] for r in rows if r['min'] >= 10]


def percentile(xs, q):
    if not xs:
        return float('nan')
    xs = sorted(xs)
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def stdev(xs):
    if len(xs) < 2:
        return float('nan')
    mu = sum(xs) / len(xs)
    return (sum((x - mu) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5


def day_bootstrap(rows, metrics, rng):
    """Day-clustered bootstrap (resample game days with replacement): metric -> array of BOOT_REPS estimates."""
    import numpy as np
    days = sorted({r['day'] for r in rows})
    idx = {d: i for i, d in enumerate(days)}
    counts = rng.multinomial(len(days), [1.0 / len(days)] * len(days), size=BOOT_REPS).astype(float)
    out = {}
    for metric in metrics:
        num, den = np.zeros(len(days)), np.zeros(len(days))
        for r in rows:
            n, d = row_value(r, metric)
            num[idx[r['day']]] += n
            den[idx[r['day']]] += d
        bn, bd = counts @ num, counts @ den
        with np.errstate(divide='ignore', invalid='ignore'):
            out[metric] = np.where(bd > 0, bn / bd, np.nan)
    return out


def holm(pvalues):
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    adj, running = [None] * len(pvalues), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(pvalues) - rank) * pvalues[i]))
        adj[i] = running
    return adj


def make_folds(days):
    """First day of folds 2..4: dev game days split into 4 equal-count chronological blocks."""
    days = sorted(set(days))
    return [days[(len(days) * i) // 4] for i in range(1, 4)]


def fold_of(day, fold_edges):
    return bisect.bisect_right(fold_edges, day)


def slice_rows(rows):
    out = {('all', 'all'): rows}
    for pos in ('G', 'F', 'C'):
        out[('pos', pos)] = [r for r in rows if r['pos'] == pos]
    out[('b2b', 'yes')] = [r for r in rows if r['b2b']]
    out[('b2b', 'no')] = [r for r in rows if not r['b2b']]
    if any(r.get('mid') is not None for r in rows):
        out[('mid_injury', 'yes')] = [r for r in rows if r.get('mid') is True]
        out[('mid_injury', 'no')] = [r for r in rows if r.get('mid') is False]
    if any(r.get('len') for r in rows):
        out[('spell_len', 'len<=2')] = [r for r in rows if r.get('len') == 'len<=2']
        out[('spell_len', 'len3+')] = [r for r in rows if r.get('len') == 'len3+']
    return out


def compute_cells(rows, sample, fold_edges):
    import numpy as np
    rng = np.random.default_rng(SEED)
    cells = defaultdict(list)
    for r in rows:
        for key in r['keys']:
            cells[key].append(r)
    out = []
    for key in sorted(cells):
        for (sl, val), sub in slice_rows(cells[key]).items():
            if not sub:
                continue
            spells = {r['spell'] for r in sub}
            days = {r['day'] for r in sub}
            boot = day_bootstrap(sub, ALL_METRICS, rng) if len(days) > 1 else None
            for metric in ALL_METRICS:
                est = estimate(sub, metric)
                res = residuals(sub, metric)
                rec = {'sample': sample, 'family': key[0], 'role': key[1], 'phase': key[2], 'slice': sl,
                       'slice_value': val, 'metric': metric, 'spells': len(spells), 'days': len(days),
                       'player_games': len(sub), 'treated_minutes': round(sum(r['min'] for r in sub), 1),
                       'estimate': est, 'resid_sd': stdev(res), 'p10': percentile(res, 0.10),
                       'p90': percentile(res, 0.90), 'ci_lo': None, 'ci_hi': None, 'p_boot': None,
                       'folds_same_dir': None, 'folds_with_data': None, 'nominated': '', 'rule_pass': '',
                       'holm_p': None, 'holm_pass': ''}
                if boot is not None:
                    b = boot[metric]
                    b = b[~np.isnan(b)]
                    if len(b):
                        rec['ci_lo'], rec['ci_hi'] = float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5))
                        rec['p_boot'] = min(1.0, 2 * (min(int((b <= 0).sum()), int((b >= 0).sum())) + 1) / (len(b) + 1))
                if fold_edges is not None and est == est and est != 0:
                    same = withdata = 0
                    for f in range(4):
                        fr = [r for r in sub if fold_of(r['day'], fold_edges) == f]
                        if len(fr) >= 3:
                            withdata += 1
                            e = estimate(fr, metric)
                            same += int(e != 0 and (e > 0) == (est > 0))
                    rec['folds_same_dir'], rec['folds_with_data'] = same, withdata
                    if metric in NOMINATE_METRICS and rec['ci_lo'] is not None:
                        ok = (rec['spells'] >= MIN_SPELLS and same >= 3 and (rec['ci_lo'] > 0 or rec['ci_hi'] < 0))
                        rec['rule_pass'] = 'Y' if ok else 'N'
                        if sl == 'all':
                            rec['nominated'] = 'Y' if ok else 'N'
                out.append(rec)
    if fold_edges is not None:  # Holm reference: dev, slice=all, >= 10 spells, 5 nomination metrics
        idx = [i for i, r in enumerate(out) if r['slice'] == 'all' and r['metric'] in NOMINATE_METRICS
               and r['spells'] >= MIN_SPELLS and r['p_boot'] is not None]
        for i, a in zip(idx, holm([out[i]['p_boot'] for i in idx])):
            out[i]['holm_p'], out[i]['holm_pass'] = a, 'Y' if a < 0.05 else 'N'
    return out


# ----------------------------------------------------------------------------- proxy check vs ledger 21:00 Out

ESPN_TO_LEDGER = {'GS': 'GSW', 'NY': 'NYK', 'SA': 'SAS', 'NO': 'NOP', 'UTAH': 'UTA', 'WSH': 'WAS'}


def ledger_out(day_from, day_to):
    """covered {(us_game_day, ledger_team)}, outs {(us_game_day, ledger_team): set(name_key)} from the earliest
    production (non post-tip, non late-write) snapshot of each game's availability_obs."""
    covered, outs = set(), defaultdict(set)
    if not LEDGER.exists():
        return covered, outs
    for path in sorted(LEDGER.glob('*.jsonl')):
        try:
            tdate = date.fromisoformat(path.stem)
        except ValueError:
            continue
        us_day = tdate - timedelta(days=1)  # target_date = Sydney day after the US game date
        if not (day_from <= us_day <= day_to):
            continue
        snaps = defaultdict(dict)
        for line in path.open(encoding='utf-8'):
            if '"availability_obs"' not in line:
                continue
            r = json.loads(line)
            if (r.get('row_type') != 'availability_obs' or r.get('target_date') != path.stem
                    or r.get('snapshot_role') != 'production' or r.get('post_tip') or r.get('late_write')):
                continue
            slot = snaps[r.get('game_tag')].setdefault(r.get('snapshot_id'), [str(r.get('recorded_at')), []])
            slot[0] = min(slot[0], str(r.get('recorded_at')))
            slot[1].append(r)
        for tag, by_snap in snaps.items():
            first = min(by_snap.values(), key=lambda s: s[0])
            for t in {x for x in (tag or '').split('_') if x}:
                covered.add((us_day, t))
            for r in first[1]:
                if r.get('espn_status') == 'Out':
                    outs[(us_day, r.get('team'))].add(r.get('name_key') or name_key(r.get('player')))
    return covered, outs


def proxy_check(tl):
    covered, outs = ledger_out(EXPLORE_START, date.today())
    res = Counter()
    for abbr, gs in tl.teams.items():
        lab = ESPN_TO_LEDGER.get(abbr, abbr)
        for g in gs:
            if (g['day'], lab) not in covered:
                res['team_games_not_covered'] += 1
                continue
            res['team_games_covered'] += 1
            lout = outs.get((g['day'], lab), set())
            for pid in tl.M[abbr][g['k']]:
                row = g['players'].get(pid)
                res['main_player_games'] += 1
                if row is None:
                    res['main_unlisted_skipped'] += 1
                    continue
                is_out = name_key(row['name']) in lout
                for label, absent in (('inj', row['status'] == 'inj'), ('inj_rest', row['status'] in ('inj', 'rest'))):
                    if absent and is_out:
                        res[label + '_tp'] += 1
                    elif absent:
                        res[label + '_fp'] += 1
                        if label == 'inj':
                            res['inj_fp_' + ('unlisted' if row.get('reason') == 'UNLISTED' else 'listed_dnp')] += 1
                    elif is_out:
                        res[label + '_fn'] += 1
                        if label == 'inj':
                            res['inj_fn_status_' + row['status']] += 1
                    else:
                        res[label + '_tn'] += 1
    out = dict(res)
    for label in ('inj', 'inj_rest'):
        tp, fp, fn = out.get(label + '_tp', 0), out.get(label + '_fp', 0), out.get(label + '_fn', 0)
        out[label + '_false_positive_rate_of_proxy_absent'] = fp / (tp + fp) if tp + fp else None
        out[label + '_false_negative_rate_of_ledger_out'] = fn / (tp + fn) if tp + fn else None
    return out


# ----------------------------------------------------------------------------- driver

def build_timeline(day_filter):
    games = []
    for day, eid in list_games(day_filter):
        g = load_game(eid)
        if g is not None:
            games.append((day, g))
    return games, Timeline(games)


def fmt(x, nd=3):
    return '' if x is None or x != x else f'{x:.{nd}f}'


def write_outputs(results):
    OUT.mkdir(parents=True, exist_ok=True)
    cols = ['sample', 'family', 'role', 'phase', 'slice', 'slice_value', 'metric', 'spells', 'days', 'player_games',
            'treated_minutes', 'estimate', 'ci_lo', 'ci_hi', 'resid_sd', 'p10', 'p90', 'folds_same_dir',
            'folds_with_data', 'rule_pass', 'nominated', 'p_boot', 'holm_p', 'holm_pass']
    with (OUT / 'cells.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for rec in results['cells']:
            w.writerow({c: ('' if rec.get(c) is None or rec[c] != rec[c] else
                            (round(rec[c], 5) if isinstance(rec[c], float) else rec[c])) for c in cols})
    (OUT / 'results.json').write_text(json.dumps({k: v for k, v in results.items() if k != 'cells'},
                                                 indent=2, ensure_ascii=False, default=str) + '\n')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    results = {'command': 'PATH="/usr/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_m3_study/study.py',
               'commit': commit, 'data_paths': {'box_scoreboards': str(BOX / 'scoreboard'), 'espn_summary_cache': str(RESPONSES),
                                                'market_ledger': str(LEDGER)},
               'seed': SEED, 'boot_reps': BOOT_REPS, 'cells': []}
    for sample, filt in (('dev', in_dev), ('explore', in_explore)):
        games, tl = build_timeline(filt)
        rows, excl = build_rows(tl)
        edges = None
        if sample == 'dev':
            edges = make_folds([d for d, _ in games])
            results['fold_edges'] = [str(d) for d in edges]
        results['cells'] += compute_cells(rows, sample, edges)
        all_m = [m for ms in tl.M.values() for m in ms]
        results[sample] = {'games': len(games), 'games_with_spread': sum(g['spread_home'] is not None for _, g in games),
                           'treated_player_game_rows': len(rows), 'excluded': excl,
                           'avg_mains_per_team_game': round(sum(len(m) for m in all_m) / max(1, len(all_m)), 2),
                           'team_games': sum(len(gs) for gs in tl.teams.values()),
                           'ambiguous_team_games': sum(g['ambiguous'] for gs in tl.teams.values() for g in gs),
                           'spells_inj': sum(sp['typ'] == 'inj' for v in tl.spells.values() for sp in v),
                           'spells_rest': sum(sp['typ'] == 'rest' for v in tl.spells.values() for sp in v)}
        if sample == 'explore':
            results['proxy_check'] = proxy_check(tl)
    write_outputs(results)
    write_summary(results)
    print(json.dumps({k: v for k, v in results.items() if k != 'cells'}, indent=2, ensure_ascii=False, default=str))


def write_summary(results):
    dev = [c for c in results['cells'] if c['sample'] == 'dev']
    lines = ['# EXP-20261203-01 情境矩陣量度結果（dev 主分析；今季為探索）', '',
             f"- 指令：`{results['command']}`", f"- commit：{results['commit']}",
             f"- 資料：{json.dumps(results['data_paths'], ensure_ascii=False)}",
             f"- bootstrap：按日叢集、{BOOT_REPS} 次、seed {SEED}；dev fold 2–4 首日：{results.get('fold_edges')}", '',
             '## 提名（凍結規則：獨立段數 ≥10、4 個 dev fold ≥3 個同方向、CI 唔跨零；只限 slice=all 主格）', '',
             '| 格（family/role/phase） | 指標 | 段數 | 球員場次 | 估計 | 95% CI | 同向 fold | Holm p |',
             '|---|---|---|---|---|---|---|---|']
    nom = [c for c in dev if c['nominated'] == 'Y']
    for c in nom:
        lines.append(f"| {c['family']}/{c['role']}/{c['phase']} | {c['metric']} | {c['spells']} | {c['player_games']} | "
                     f"{fmt(c['estimate'])} | [{fmt(c['ci_lo'])}, {fmt(c['ci_hi'])}] | "
                     f"{c['folds_same_dir']}/{c['folds_with_data']} | {fmt(c['holm_p'])} |")
    if not nom:
        lines.append('| （冇格過關） | | | | | | | |')
    lines += ['', '## 全部主格（slice=all，dev）', '',
              '| 格 | 段數 | 場次 | 分鐘差 | CI | 每分鐘PTS差 | CI | 提名指標 |', '|---|---|---|---|---|---|---|---|']
    prim = defaultdict(dict)
    for c in dev:
        if c['slice'] == 'all':
            prim[(c['family'], c['role'], c['phase'])][c['metric']] = c
    for key, ms in prim.items():
        a, b = ms['min'], ms['pts']
        noms = ','.join(m for m in NOMINATE_METRICS if ms[m]['nominated'] == 'Y') or '-'
        lines.append(f"| {'/'.join(key)} | {a['spells']} | {a['player_games']} | {fmt(a['estimate'], 2)} | "
                     f"[{fmt(a['ci_lo'], 2)}, {fmt(a['ci_hi'], 2)}] | {fmt(b['estimate'], 3)} | "
                     f"[{fmt(b['ci_lo'], 3)}, {fmt(b['ci_hi'], 3)}] | {noms} |")
    lines += ['', '完整數字（所有指標、位置／背靠背／疑似中途傷退／缺陣長度切片、殘差 SD、P10–P90、Holm）見 `cells.csv`。',
              '', '## 樣本同剔除', '', '```',
              json.dumps({k: results[k] for k in ('dev', 'explore')}, indent=2, ensure_ascii=False), '```', '',
              '## 代理核對（今季，對 ledger 21:00 production Out；次要）', '', '```',
              json.dumps(results.get('proxy_check'), indent=2), '```', '', ASSUMPTIONS]
    (OUT / 'summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


ASSUMPTIONS = """## 假設（規格留空位，一律揀保守）

1. 缺陣代理：box score 列名而 DNP、原因唔含 COACH／REST = 缺陣（inj）；含 REST = 輪休（rest，分開）；COACH'S DECISION／原因空／分鐘 0 = 含糊（cd）。
   主力喺該場 cd 或者完全冇列名 = 該場兩邊都唔入（唔做事件、唔做對照）。
2. 主力、角色只用事件場之前同隊、同賽季（dev 同今季各自獨立，今季唔借上季或 holdout 歷史）嘅上陣紀錄；上陣 = 分鐘 > 0。
3. 接手人候選：同隊、事件前 ≥5 次上陣、事件前 3 場內有上陣、事件場唔係已知缺陣主力。排序按修訂 1：(1) 該主力以往缺陣場（事件前）候選分鐘升幅（對比候選當時近 10 次上陣平均）最大次數，(2) 位置同缺陣主力相同，(3) 事件前近 10 次平均分鐘。
   原正選 = 近 5 次上陣（≥3 次）正選過半。角色喺缺陣首場鎖定，整段缺陣同復出沿用。
4. 受試單位 = 事件場有上陣（分鐘>0）、事件前 ≥5 次上陣嘅球員；所以效應係「有上陣條件下」。冇上陣嘅比率冇入效應。復出首場「冇 Out」用「有上陣」做代理（輕微偏向分鐘較多）。
5. 單缺格 = 當場主力恰好 1 人缺陣而其餘主力全部上陣；多缺格 = ≥2 主力缺陣（階段合併，角色取任一缺陣者之下最高）。「單缺 vs ≥2」比較用 abs_inj_single_pooled（只 inj、全階段）對 multi_abs（inj／rest 混合）。
6. 對照：同球員同隊、當時主力全部上陣、之前 3 場主力亦全部上陣（穩態）、唔係任何主力傷後復出頭 10 場內、該球員上陣且事件前 ≥5 次上陣、休息日桶（0／1／2+，賽季首場當 2+）相同、|球隊讓分差| ≤4（ESPN pickcenter 首個有 spread 嘅 provider；spread = 主隊讓分，客隊取反；當作賽前價，冇驗證時間戳）、時間最近最多 5 場（前後皆可；同距離取較早）。
   冇讓分或冇對照 = 該球員場次剔除（報喺 excluded）。對手缺陣格嘅對照要求雙方都穩態。
7. 效應 = 受試場數值 減 對照平均。分鐘差 = 平均差。每分鐘差 = Σ(受試統計 − 受試分鐘×對照每分鐘率)/Σ受試分鐘（分鐘加權、已控制分鐘）。殘差 SD、P10–P90：分鐘用逐場差；每分鐘指標用逐場（統計/分鐘 − 對照率），只計分鐘 ≥10 嘅場次。FGA／3PA 只描述，唔入提名。
8. 獨立缺陣段 = (隊, 球員, 首缺陣場, 類型) 唯一；多缺／對手格用相關段集合；同一段喺唔同階段格各計一次。復出段以傷停段為單位。
9. 4 個 dev fold = dev 內有賽事日期按數量四等分；某 fold 該格 <3 球員場次 = 冇票（唔當同向）；同向 = 該 fold 估計正負號同全期一致。
10. 提名只睇 slice=all 主格；切片格只報 rule_pass 作參考。Holm：dev、slice=all、段數 ≥10 嘅格 × 5 個提名指標一個 family；p 值 = 日叢集 bootstrap 雙邊（+1 平滑），只作參考。
11. 疑似中途傷退（缺陣首場）：缺陣前一場有上陣而分鐘 ≤ 傷前平均 70%；前一場冇上陣 = 唔標。只做切片，唔另開格。
12. 今季「探索」：同一流程，冇 fold／提名／Holm（樣本細、唔係預先登記嘅樣本）。
13. 代理核對只能做今季（ledger 由 2026-10-16 起）。ledger target_date = 悉尼日 = 美國賽日 + 1；隊名縮寫用對照表。誤報主要來自「ESPN 箱面冇列名」嘅缺陣代理（見 inj_fp_unlisted）。ledger Out 只覆蓋 availability_obs 有紀錄嘅場次，唔知係咪包晒所有 Out 球員，所以「代理缺陣但 ledger 冇 Out」嘅誤報率可能高估。
14. bootstrap 只 2,000 次：p 值解像度 ≈ 1/2001，Holm 之後最細約 0.125 係解像度地板，唔係真實顯著度；Holm 欄只作參考。
15. 「同向 fold」3/3 = 只有 3 個 fold 有 ≥3 球員場次、全部同向（第 4 個冇票）；凍結規則「≥3/4」按字面接受咁嘅格。
"""


if __name__ == '__main__':
    main()
