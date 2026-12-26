"""EXP-20261202-03：NBA 大細盤精選「避開」紙上 shadow（DS／AV_H1／AV_H3／AV_H4）＋ SGM_AV 次要。凍結判決腳本。

只判已發佈嘅精選（dashboard tracking `featured_records`，由 2026-12-03 起）；唔重建、唔改 live 精選。
每注精選借用 milestone 腿 ceil(ou_line)+（over），用 market ledger 開波前 production 紀錄標記：
  DS     |p_s2 − 1/價| ≥ 0.15
  AV_H1  賽前近 3 場平均分鐘 − 近 10 場 ≥ 6 或比例 ≥ 1.25（近 10 場 ≥ 6 場；只用目標日之前 settlement 分鐘）
  AV_H3  REB 注；同隊有 21:00 production ESPN Out、賽前籃板平均 ≥ 7（≥ 5 場）嘅隊友
  AV_H4  球員本人或者隊友係「復出主力」（近 10 場有上場平均 ≥ 28 分鐘、球隊上一場冇上場、今日唔係 Out）
被標記 = 「被剔走」；主指標 = 被剔走注 $1 平注 ROI（21:00 價、ledger 結算、void 唔計）。
要嘅欄位攞唔到 → 該 arm 對呢注標 None（unknown，唔猜、唔當剔走），status() 數晒。

測試名（`nba_forward_tracker` 用）：
  DS／AV_H1／AV_H3／AV_H4   各自被剔走注滿 150 注判一次（四個一齊 Holm，單邊，方向 = ROI < 0）
  DS_I／AV_H1_I／AV_H3_I／AV_H4_I   被剔走注滿 60 注中期（只報，永遠唔判決）
  SGM_AV   SGM 次要：EXP-20261202-01 夠數嗰陣，「含避開腿」對「乾淨」兩組 ROI＋CI（只報）
Holm：未判決／未凍結嘅 arm p 當 1（statistics.holm）；只引用已凍結結果嘅 p，唔用其他 arm 嘅中期數字（避免偷睇）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import multiprocessing
import queue
import threading
import time
import warnings
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
EXPERIMENT = 'EXP-20261202-03'
START = '2026-12-03'
DEADLINE = '2027-06-30'
LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
REPORTS = Path.home() / 'WongChoiData/NBA_Market_Eval/reports'
ARMS = ('DS', 'AV_H1', 'AV_H3', 'AV_H4')
# EXP-20261223-06：Kelvin 停。唔再凍結新結果；Holm 家族仍然係四個，停咗嘅當 p = 1（只會更嚴）。
STOPPED = ('AV_H1', 'AV_H3', 'AV_H4')
FINAL, INTERIM = 150, 60
DS_GAP = 0.15
STAT = {'pts': 'pts', 'reb': 'reb', 'ast': 'ast', 'fg3m': 'fg3m', '3pm': 'fg3m', 'threes': 'fg3m'}


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stats = _module('nba_featured_disagree_statistics', HERE / 'statistics.py')


def _backend():
    backend = REPO / 'Horse_Racing_Dashboard/backend'
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from services import nba_tracking
    return nba_tracking


# --------------------------------------------------------------------------------------- ledger

def _minutes(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        mm, ss = str(value).split(':')
        return int(mm) + int(ss) / 60
    except (ValueError, AttributeError):
        return None


def _teams(tag):
    return [t for t in str(tag or '').split('_') if t]


def _eligible(row):
    # Ledger flags are derived from capture and write times against a known tip.
    return (row.get('snapshot_role') == 'production' and row.get('tip_unknown') is False
            and row.get('post_tip') is False and row.get('late_write') is False)


def load_ledger(ledger=None):
    """One pass over the ledger → pure lookup tables. Nothing here is indexed by 'today'."""
    verified = _backend()._verified_settlement
    ledger = Path(ledger or LEDGER)
    obs, minutes, rebs = {}, defaultdict(dict), defaultdict(dict)
    avail = defaultdict(dict)        # (day, game_tag) -> {snapshot: (recorded_at, [(team, player, status)])}
    team_days = defaultdict(lambda: defaultdict(list))  # team -> day -> observation timestamps
    unsafe_model_games = set()
    player_team = {}                 # (day, player) -> team
    for path in sorted(ledger.glob('*.jsonl')):
        day = path.stem
        for line in path.open(encoding='utf-8'):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get('target_date') != day:
                continue
            t = r.get('row_type')
            if t == 'settlement':
                if r.get('outcome') in ('hit', 'miss', 'void') and verified(r):
                    for team in _teams(r.get('game_tag')):
                        team_days[team][day].append(r.get('settled_at'))
                    mins = _minutes(r.get('minutes'))
                    if mins is not None and r.get('player'):
                        minutes[r['player']].setdefault(day, []).append((r.get('settled_at'), mins))
                    m = STAT.get(str(r.get('market')).lower())
                    if m == 'reb' and isinstance(r.get('actual'), (int, float)) and not isinstance(r.get('actual'), bool):
                        rebs[r['player']][day] = float(r['actual'])
            elif t == 'availability_obs':
                if _eligible(r):
                    slot = avail[(day, r.get('game_tag'))].setdefault(r.get('snapshot_id'), [str(r.get('recorded_at')), []])
                    slot[0] = min(slot[0], str(r.get('recorded_at')))
                    slot[1].append((r.get('team'), r.get('player'), r.get('espn_status')))
            elif t == 'model_obs':
                if not _eligible(r):
                    unsafe_model_games.add((day, r.get('game_tag')))
                if _eligible(r):
                    for team in _teams(r.get('game_tag')):
                        team_days[team][day].append(r.get('recorded_at'))
                    if r.get('team') and r.get('player'):
                        player_team[(day, r['player'])] = r['team']
                    m = STAT.get(str(r.get('market')).lower())
                    if m is None:
                        continue
                    try:
                        key = (day, r.get('game_tag'), r.get('player'), m, float(r.get('line')), r.get('side') or 'over')
                    except (TypeError, ValueError):
                        continue
                    prev = obs.get(key)
                    if prev is None or str(r.get('recorded_at')) < str(prev.get('recorded_at')):
                        obs[key] = r
    return {'obs': obs, 'minutes': minutes, 'rebs': rebs, 'avail': avail,
            'team_days': team_days, 'player_team': player_team, 'unsafe_model_games': unsafe_model_games}


def _out_set(data, day, game_tag):
    """21:00 production Out names: the earliest production snapshot for that game. None = no availability rows at all."""
    snaps = data['avail'].get((day, game_tag))
    if not snaps:
        return None
    first = min(snaps.values(), key=lambda s: s[0])
    return {(team, player) for team, player, status in first[1] if status == 'Out'}


def _out_by_team(data, day, tag, team):
    outs = _out_set(data, day, tag)
    return None if outs is None else {p for t, p in outs if t == team}


def _history(series, day, n=None):
    xs = [v for d, v in sorted(series.items()) if d < day]
    return xs if n is None else xs[-n:]


# --------------------------------------------------------------------------------------- tags

def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def _known_minutes(data, player, cutoff):
    cutoff = _timestamp(cutoff)
    if cutoff is None:
        return {}
    known = {}
    for day, records in data['minutes'].get(player, {}).items():
        candidates = [(_timestamp(ts), value) for ts, value in records]
        candidates = [(ts, value) for ts, value in candidates if ts is not None and ts <= cutoff]
        if candidates:
            known[day] = max(candidates, key=lambda item: item[0])[1]
    return known


def _h1(data, player, day, cutoff):
    played = _known_minutes(data, player, cutoff)
    l10, l3 = _history(played, day, 10), _history(played, day, 3)
    if len(l10) < 6 or len(l3) < 3:
        return None
    a3, a10 = sum(l3) / 3, sum(l10) / len(l10)
    return (a3 - a10 >= 6) or (a10 > 0 and a3 / a10 >= 1.25)


def _h3(data, day, tag, team, player, market):
    if market != 'reb':
        return False
    outs = _out_by_team(data, day, tag, team)
    if outs is None or not team:
        return None
    for mate in outs - {player}:
        games = _history(data['rebs'].get(mate, {}), day)
        if len(games) >= 5 and sum(games) / len(games) >= 7:
            return True
    return False


def _returning_core(data, player, team, day, out_today, cutoff):
    """復出主力 → True／False；history 唔夠（< 6 場有上場）→ None。"""
    known = _known_minutes(data, player, cutoff)
    played = [m for m in _history(known, day) if m > 0][-10:]
    if not played:
        return None
    if sum(played) / len(played) < 28:
        return False
    if player in out_today:
        return False
    observed_at = _timestamp(cutoff)
    prev_days = [d for d, timestamps in data['team_days'].get(team, {}).items()
                 if d < day and any((ts := _timestamp(value)) is not None and ts <= observed_at
                                    for value in timestamps)]
    if not prev_days:
        return None
    prev = max(prev_days)
    mins_prev = known.get(prev)
    sat_out = mins_prev is not None and mins_prev <= 0
    if not sat_out:
        for (d, tg) in [k for k in data['avail'] if k[0] == prev]:
            outs = _out_by_team(data, prev, tg, team)
            if outs and player in outs:
                sat_out = True
    return sat_out


def _h4(data, day, tag, team, player, cutoff):
    out_today = _out_by_team(data, day, tag, team)
    if out_today is None or not team or _timestamp(cutoff) is None:
        return None
    mates = {p for (d, p), t in data['player_team'].items() if d == day and t == team}
    for who in sorted({player} | mates):
        if _returning_core(data, who, team, day, out_today, cutoff) is True:
            return True   # history 唔夠嘅球員唔係「復出主力」，唔算 unknown
    if (day, tag) in data.get('unsafe_model_games', set()):
        return None
    return False


def tag_leg(data, day, tag, player, team, market, milestone_line, price=None, side='over'):
    """Arm tags for one (borrowed milestone) leg. True = would be removed, False = kept, None = unknown."""
    market = STAT.get(str(market).lower())
    out = {arm: None for arm in ARMS}
    if market is None or not player:
        return out
    obs = data['obs'].get((day, tag, player, market, float(milestone_line), 'over'))
    if obs is not None:
        try:
            p_s2, q = float(obs.get('p_s2')), float(obs.get('price_at_model'))
            if q > 1 and 0 < p_s2 < 1:
                out['DS'] = abs(p_s2 - 1 / q) >= DS_GAP
        except (TypeError, ValueError):
            pass
    cutoff = obs.get('recorded_at') if obs else None
    out['AV_H1'] = _h1(data, player, day, cutoff)
    out['AV_H3'] = _h3(data, day, tag, team, player, market)
    out['AV_H4'] = _h4(data, day, tag, team, player, cutoff)
    return out


def tag_pick(data, rec):
    leg = rec['legs'][0]
    return tag_leg(data, rec['day'], rec.get('game_tag'), leg.get('player'), leg.get('team'),
                   leg.get('market'), math.ceil(float(leg['ou_line'])))


# --------------------------------------------------------------------------------------- picks

def _cache():
    return sys.modules.setdefault('_nba_featured_disagree_cache', type(sys)('_cache')).__dict__


def _export_worker(repo, conn):
    try:
        conn.send((True, _backend().export_tracking(repo)))
    except Exception as exc:
        conn.send((False, f'{type(exc).__name__}: {exc}'))
    finally:
        conn.close()


def _export_with_timeout(repo, timeout=900):
    ctx = multiprocessing.get_context('fork')
    parent, child = ctx.Pipe(False)
    process = ctx.Process(target=_export_worker, args=(repo, child), daemon=True)
    process.start()
    child.close()
    deadline = time.monotonic() + timeout
    messages = queue.Queue(maxsize=1)

    def receive():
        try:
            messages.put((True, parent.recv()))
        except Exception as exc:
            messages.put((False, exc))

    try:
        if not parent.poll(timeout):
            raise TimeoutError('export_tracking timeout')
        threading.Thread(target=receive, daemon=True).start()
        try:
            received, payload = messages.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError('export_tracking receive timeout') from None
        if not received:
            raise payload
        ok, result = payload
        if not ok:
            raise RuntimeError(result)
        process.join(max(0, deadline - time.monotonic()))
        if process.is_alive():
            raise TimeoutError('export_tracking join timeout')
        return result
    finally:
        if process.is_alive():
            warnings.warn('export_tracking worker terminated after timeout or error', RuntimeWarning)
            process.terminate()
            process.join(2)
            if process.is_alive():
                process.kill()
                process.join(2)
        parent.close()


def featured_records(repo: Path = REPO):
    cache = _cache()
    if 'records' not in cache:
        tracking = _export_with_timeout(repo)
        if tracking.get('status') not in ('valid', 'stale'):
            raise RuntimeError(f"tracking_{tracking.get('status')}")
        cache['records'] = [r for r in tracking.get('featured_records') or []
                            if r.get('day', '') >= START and r.get('tracking_kind') == 'featured']
    return cache['records']


def pnl(rec):
    return (rec['odds'] - 1) if rec['state'] == 'won' else -1.0


def build_rows(data, records):
    """One row per featured pick (settled or pending; void is dropped)."""
    rows = []
    for rec in sorted(records, key=lambda r: (r['day'], r['id'])):
        if rec.get('state') not in ('won', 'lost', 'pending') or not isinstance(rec.get('odds'), (int, float)):
            continue
        row = {'id': rec['id'], 'day': rec['day'], 'state': rec['state'], 'tags': tag_pick(data, rec), 'stat': STAT.get(str(rec['legs'][0].get('market')).lower(), 'unknown')}
        if rec['state'] != 'pending':
            row['pnl'] = pnl(rec)
        rows.append(row)
    return rows


def arm_rows(rows, arm):
    removed = [r for r in rows if r['state'] != 'pending' and r['tags'][arm] is True][:FINAL]
    return removed


def _counts(rows, arm):
    done = [r for r in rows if r['state'] != 'pending']
    return {'removed': sum(r['tags'][arm] is True for r in done),
            'kept': sum(r['tags'][arm] is False for r in done),
            'unknown': sum(r['tags'][arm] is None for r in done),
            'pending_removed': sum(r['state'] == 'pending' and r['tags'][arm] is True for r in rows)}


def _final_rows(rows):
    """Final checkpoint counts only games through the registered deadline."""
    return [r for r in rows if r['day'] <= DEADLINE]


def status(ledger=None, analysis=None, *, rows=None, sgm_days=None):
    if rows is None:
        rows = build_rows(load_ledger(ledger), featured_records())
    out = {}
    final_rows = _final_rows(rows)
    for arm in ARMS:
        c = _counts(final_rows, arm)
        base = {'bets': c['removed'], 'removed': c['removed'], 'kept': c['kept'], 'unknown': c['unknown'],
                'pending_removed': c['pending_removed'], 'picks': len([r for r in final_rows if r['state'] != 'pending']),
                'days': len({r['day'] for r in final_rows if r['state'] != 'pending'}), 'start': START}
        out[arm] = {**base, 'checkpoint': {'bets': FINAL}, 'ready': c['removed'] >= FINAL}
        # Interim retains its existing all-rows checkpoint semantics.
        interim = _counts(rows, arm)
        interim_base = {**base, **interim, 'bets': interim['removed'],
                        'picks': sum(r['state'] != 'pending' for r in rows),
                        'days': len({r['day'] for r in rows if r['state'] != 'pending'})}
        out[arm + '_I'] = {**interim_base, 'checkpoint': {'bets': INTERIM}, 'ready': interim['removed'] >= INTERIM}
    out['SGM_AV'] = _sgm_status(ledger, analysis, sgm_days)
    return out


# --------------------------------------------------------------------------------------- SGM_AV

def _sgm_return():
    return _module('nba_sgm_return_eval', REPO / 'docs/experiments/patches/nba_sgm_return/evaluate.py')


def _sgm_days(ledger, analysis):
    return _sgm_return()._days(ledger, analysis)


def _sgm_status(ledger, analysis, days):
    try:
        sr = _sgm_return()
        days = _sgm_days(ledger, analysis) if days is None else days
        counts = lambda part: {k: v for k, v in sr.progress(part).items() if k in ('days', 'bets', 'checkpoint', 'ready')}  # noqa: E731
        return sr.base.helpers.segment_status(sr.base.split(days), counts, {})
    except Exception as exc:  # noqa: BLE001 — secondary report must not hide the main arms
        return {'error': f'{type(exc).__name__}: {exc}', 'ready': False, 'checkpoint': {'days': 30, 'bets': 100}}


def _slip_tags(data, day, slip):
    flags, unknown = set(), False
    for leg in slip.get('legs') or []:
        try:
            tags = tag_leg(data, day, slip.get('tag'), leg.get('player'), leg.get('team'),
                           leg.get('market') or leg.get('category'), float(leg['line']))
        except (TypeError, ValueError, KeyError):
            unknown = True
            continue
        for arm, v in tags.items():
            if v is True:
                flags.add(arm)
            elif v is None:
                unknown = True
    return flags, unknown


def sgm_av(data, days):
    sr = _sgm_return()
    used = [day for day in days if day['live']][:sr.progress(days)['days']]
    groups = {'avoid': [], 'clean': []}
    unknown = 0
    for d in used:
        for slip in d['live']:
            flags, unk = _slip_tags(data, d['day'], slip)
            if flags:
                groups['avoid'].append({'day': d['day'], 'pnl': slip['pnl'], 'win': slip['win'], 'arms': sorted(flags)})
            elif unk:
                unknown += 1            # 冇確認腿含避開、但有腿標唔到 → 兩組都唔計（唔猜）
            else:
                groups['clean'].append({'day': d['day'], 'pnl': slip['pnl'], 'win': slip['win']})
    out = {'unknown_slips': unknown}
    for name, rows in groups.items():
        r = stats.cluster_roi(rows)
        out[name] = {'n_bets': r['n'], 'roi': r['roi'], 'ci95': r['ci95'],
                     'hit_rate': sum(x['win'] for x in rows) / len(rows) if rows else None}
    a, c = out['avoid'], out['clean']
    out['roi_diff_avoid_minus_clean'] = None if a['roi'] is None or c['roi'] is None else a['roi'] - c['roi']
    # 預先登記判讀：含避開腿組 ROI CI 上限 < 0 而且差過乾淨組 → 建議 SGM 揀腿加避開規則（另開 RULE 版本＋forward）
    out['verdict'] = ('recommend_avoid_rule' if a['ci95'][1] is not None and a['ci95'][1] < 0
                      and out['roi_diff_avoid_minus_clean'] is not None and out['roi_diff_avoid_minus_clean'] < 0
                      else 'no_rule_change')
    return out


# --------------------------------------------------------------------------------------- judging

def _write(path: Path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(path)


def _arm_result(rows, arm, limit=FINAL):
    removed = arm_rows(rows, arm)[:limit]
    cutoff = rows.index(removed[-1]) + 1 if removed else 0
    rows = rows[:cutoff]
    done = [r for r in rows if r['state'] != 'pending']
    kept = [r for r in done if r['tags'][arm] is False]
    summary = stats.cluster_roi([{'day': r['day'], 'pnl': r['pnl']} for r in removed])
    return {'n_bets': summary['n'], 'roi': summary['roi'], 'ci95': summary['ci95'], 'p_one_sided': summary['p_one_sided'],
            'hit_rate': sum(r['state'] == 'won' for r in removed) / len(removed) if removed else None,
            'days': len({r['day'] for r in removed}),
            'by_stat': {stat: {'n_bets': len(group), 'roi': sum(r['pnl'] for r in group) / len(group)}
                        for stat in sorted({r.get('stat', 'unknown') for r in removed})
                        if (group := [r for r in removed if r.get('stat', 'unknown') == stat])},
            'kept_roi': stats.cluster_roi([{'day': r['day'], 'pnl': r['pnl']} for r in kept])['roi'],
            'all_roi': stats.cluster_roi([{'day': r['day'], 'pnl': r['pnl']} for r in done])['roi'],
            **{k: v for k, v in _counts(rows, arm).items() if k != 'pending_removed'}}


def _verdict(holm_p, lo, hi):
    if lo is None:
        return 'undecided'
    if holm_p < 0.05 and hi < 0:
        return 'recommend'      # 剔走嘅真係蝕（建議上線；Kelvin 決定）
    if lo > 0:
        return 'reject'         # 剔走咗會賺嘅注
    return 'undecided'


def evaluate(ledger=None, analysis=None, out_dir=None, *, force=False, only=None, rows=None, sgm_days=None, data=None, stopped=(), version=None):
    """version 只係 SGM_AV 用（冇畀 = 現役模型版本）；其他 arm 唔關模型版本事。"""
    out_dir = Path(out_dir or REPORTS)
    names = list(ARMS) + [a + '_I' for a in ARMS] + ['SGM_AV']
    wanted = [n for n in names if not only or n == only]
    if not wanted:
        return {}

    def frozen(name):
        path = out_dir / f'{EXPERIMENT}-{name}-result.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None

    results, todo = {}, []
    for name in wanted:
        cached = frozen(name)
        if force and cached is not None:
            raise ValueError(f'{name} is frozen; delete its frozen result file manually to recalculate')
        if cached is not None:
            results[name] = cached
        elif name.removesuffix('_I') in stopped:
            results[name] = {'status': 'stopped'}
        else:
            todo.append(name)
    data = data if data is not None else (load_ledger(ledger) if todo else None)
    if rows is None and any(n != 'SGM_AV' for n in todo):
        rows = build_rows(data, featured_records())
    now = datetime.now(timezone.utc).isoformat()
    for name in todo:
        try:
            if name == 'SGM_AV':
                days = _sgm_days(ledger, analysis) if sgm_days is None else sgm_days
                state = _sgm_status(ledger, analysis, days)
                model = version or state.get('probability_model_id')
                days = dict(_sgm_return().base.split(days)).get(model, [])
                path = _sgm_return().base.helpers.segment_path(out_dir, EXPERIMENT, name, model) if model else None
                if path is not None and path.is_file():
                    results[name] = json.loads(path.read_text(encoding='utf-8'))
                    continue
                state = (state.get('versions') or {}).get(model) or state
                if not state.get('ready'):
                    results[name] = {'status': 'not_ready', 'progress': state}
                    continue
                results[name] = {'experiment': EXPERIMENT, 'test': name, 'probability_model_id': model, 'evaluated_at': now, 'progress': state, **sgm_av(data, days)}
                _write(path, results[name])
                continue
            elif name.endswith('_I'):
                arm = name[:-2]
                if sum(r['tags'][arm] is True for r in rows if r['state'] != 'pending') < INTERIM:
                    results[name] = {'status': 'not_ready', 'bets': _counts(rows, arm)['removed'], 'checkpoint': INTERIM}
                    continue
                results[name] = {'experiment': EXPERIMENT, 'test': name, 'evaluated_at': now, 'interim': True,
                                 'verdict': 'report_only', **_arm_result(rows, arm, INTERIM)}
            else:
                # Freeze raw p from games through the registered deadline, even on a later retry.
                final_rows = _final_rows(rows)
                if _counts(final_rows, name)['removed'] < FINAL:
                    results[name] = {'status': 'not_ready', 'bets': _counts(final_rows, name)['removed'], 'checkpoint': FINAL}
                    continue
                res = _arm_result(final_rows, name)
                results[name] = {'experiment': EXPERIMENT, 'test': name, 'evaluated_at': now,
                                 'holm_p': None, 'verdict': 'holm_pending', **res}
            _write(out_dir / f'{EXPERIMENT}-{name}-result.json', results[name])
        except Exception as exc:
            results[name] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
    # Single-arm tracker calls freeze raw results only; family judging requires a full batch.
    if only:
        return results
    return _judge_family(out_dir, results, now, stopped)


def _judge_family(out_dir, results, now, stopped=()):
    def frozen(name):
        path = out_dir / f'{EXPERIMENT}-{name}-result.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None

    family_path = out_dir / f'{EXPERIMENT}-holm-result.json'
    family = json.loads(family_path.read_text(encoding='utf-8')) if family_path.is_file() else None
    raw = {a: None if a in stopped else frozen(a) for a in ARMS}   # 停咗嘅一律當 p = 1，舊檔都唔計
    errors = any(results.get(a, {}).get("status") == "error" for a in ARMS)
    if family is None and not errors and (all(raw[a] for a in ARMS if a not in stopped) or datetime.now(timezone.utc).date().isoformat() >= DEADLINE):
        adjusted = stats.holm({a: (raw[a] or {}).get('p_one_sided') for a in ARMS})
        family = {'adjusted': adjusted, 'frozen_at': now, 'eligible': [a for a in ARMS if raw[a]]}
        _write(family_path, family)
    if family:
        for a in ARMS:
            if a in results and raw[a] and a in family['eligible']:
                hp = family['adjusted'][a]
                results[a] = {**results[a], 'holm_p': hp,
                              'verdict': _verdict(hp, *results[a]['ci95'])}
    return results


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=('status', 'evaluate'))
    ap.add_argument('--out', type=Path, default=None)
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args(argv)
    print(json.dumps(status() if a.mode == 'status' else evaluate(out_dir=a.out, force=a.force, stopped=STOPPED), ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
