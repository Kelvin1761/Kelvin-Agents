"""I554 唯讀核數。分開用 market / history，各自印出 Markdown。"""
from collections import Counter, defaultdict, deque
import csv
from datetime import date, timedelta
from functools import lru_cache
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import sys

for variable in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS',
                 'VECLIB_MAXIMUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[variable] = '1'

import numpy as np
from scipy.stats import nct, t

HERE = Path(__file__).resolve().parent
NBA = HERE.parents[3] / '.agents/skills/nba'
sys.path[:0] = [str(NBA), str(NBA / 'nba_daily_auto'), str(HERE.parent / 'nba_absence_share_20261231')]
from judge import EXPECT, HOLD, STATS, file_sha, holm
from nba_engine import model, new_base
from nba_engine.slips.probability import milestone, side_probability
from nba_identity import ROSTER_ALIASES, availability_name_key, player_name_key
import nba_market_ledger as ledger
from nba_schedule import SYDNEY, canonical_game_tag, canonical_team_abbr

PROFIT = Path.home() / 'wt/logs/nbaabs/profit3'
CONTROL = Path.home() / 'WongChoiData/WongChoiControl'
HISTORY = CONTROL / 'colab_queue/results/nba-absence-p1-20261231/attempt-1/pred.csv.gz'
FIRST, LAST = date(2026, 11, 12), date(2026, 11, 30)
ONE = timedelta(days=1)
STAT_BOX = dict(PTS='points', REB='rebounds', AST='assists', FG3M='three_point_field_goals_made')
LABEL = {'REB': '籃板', 'PTS': '得分', 'AST': '助攻', 'FG3M': '三分'}
MIN_LABEL = dict(up='升 ≥5', down='跌 ≥5', stable='中間', unknown='未夠三仗')


def market_day(day):
    return FIRST.isoformat() <= day <= LAST.isoformat() and day not in HOLD


@lru_cache(maxsize=4096)
def history_day(us, season):
    d = date.fromisoformat(us)
    syd = d + ONE
    return (season in EXPECT and d.year + (d.month >= 9) == season
            and syd.month != 12 and syd.isoformat() not in HOLD)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def confidence(p):
    if p >= .60:
        return 'high'
    if p >= .55:
        return 'ref'
    return None


def change_band(delta):
    if delta >= 5:
        return 'up'
    return 'down' if delta <= -5 else 'stable'


def prior_change(today, expected, history):
    if len(history) != 3 or history[-1][0] >= today or (today - history[0][0]).days > 21:
        return 'unknown'
    return change_band(expected - sum(v for _, v in history) / 3)


def low(actual, threshold, p_over):
    return side_probability(p_over, 'under'), int(actual < threshold)


class Groups:
    """每組只留每日合計，用返行數做分母。"""
    def __init__(self):
        self.data = defaultdict(dict)

    def add(self, key, day, p, hit, q=None, price=None):
        values = [hit, p, p - hit]
        if q is not None:
            ll_diff = math.log(q / p if hit else (1 - q) / (1 - p))
            values.extend([q, hit - q, hit * price - 1, ll_diff])
        days = self.data[key]
        if day not in days:
            days[day] = np.zeros(len(values) + 1)
        days[day] += [1, *values]


def summary(days):
    a = np.array(list(days.values()))
    sizes = a[:, 0]
    n, d = sizes.sum(), len(sizes)
    mean = a[:, 1:].sum(axis=0) / n
    se = np.full_like(mean, np.nan)
    if d > 1:
        residual = a[:, 1:] - sizes[:, None] * mean
        se = np.sqrt(d / (d - 1) * (residual ** 2).sum(axis=0)) / n
    margin = t.ppf(.975, max(1, d - 1)) * se
    return dict(n=int(n), d=d, hits=int(a[:, 1].sum()), mean=mean, se=se,
                lo=mean-margin, hi=mean+margin, sizes=sizes)


def primary_p(v):
    if v is None or v['d'] < 8 or not v['se'][2] > 1e-12:
        return 1.
    return float(2 * t.sf(abs(v['mean'][2] / v['se'][2]), v['d'] - 1))


def power(v, effect):
    sizes, n, df = v['sizes'], v['n'], v['d'] - 1
    if df < 1:
        return float('nan')
    effective = n*n / (n + .05 * sum(sizes * (sizes - 1)))
    cutoff = t.ppf(1 - .05/8, df)
    nc = 2 * effect * math.sqrt(effective)
    return nct.sf(cutoff, df, nc) + nct.cdf(-cutoff, df, nc)


def interval(v, i):
    factor, digits = (1, 4) if i == 6 else (100, 1)
    x, lo, hi = (v[key][i]*factor for key in ('mean', 'lo', 'hi'))
    return (f'{x:.{digits}f} [{lo:.{digits}f}, {hi:.{digits}f}]' if math.isfinite(lo)
            else f'{x:.{digits}f} [—]')


def settle(actual, minutes, observed):
    if observed == 'void':
        return None, '作廢'
    if not finite(minutes) or minutes <= 0:
        return None, '冇有效上陣分鐘'
    if not finite(actual) or actual < 0 or not float(actual).is_integer():
        return None, '缺 box 數值'
    if observed is None:
        return actual, 'box'
    return (actual, 'ledger+box') if observed == actual else (None, '結算同 box 矛盾')


def _observation(r):
    actual, outcome = r.get('actual'), r.get('outcome')
    if outcome == 'void' and r.get('y') is None:
        return 'void'
    if finite(actual) and actual >= 0 and float(actual).is_integer() and finite(r.get('line')):
        cleared = int(side_probability(int(actual >= r['line']), r['side']))
        if r.get('y') == cleared and outcome == ('hit' if cleared else 'miss'):
            return actual
    return 'invalid'


def locked_lines(day, rows, count):
    if not market_day(day):
        raise ValueError('帳本日期超出研究窗')
    eve = date.fromisoformat(day) - ONE
    snaps, models, caps, quotes, results = (defaultdict(set) for _ in range(5))
    excluded, games = set(), set()
    for r in rows:
        if r.get('target_date') != day:
            count['其他日期列'] += 1
            continue
        typ, game = r.get('row_type'), r.get('game_tag')
        if typ == 'no_prediction':
            excluded.update(ledger.no_prediction_exclusions([r]))
            continue
        if not game:
            continue
        games.add(game)
        key = (r.get('player'), (r.get('market') or '').upper())
        if typ == 'settlement':
            if r.get('side') in ('over', 'under') and key[1] in STATS:
                results[game, key].add(_observation(r))
            continue
        if any(r.get(k) is not False for k in ('post_tip', 'tip_unknown', 'late_write')):
            continue
        tip = ledger._aware(r.get('tip_off'))
        if not tip:
            continue
        cap = ledger._aware(r.get('captured_at'))
        if typ == 'price_obs' and r.get('price_source') == 'ou_two_way' and r.get('side') == 'over':
            if not cap or cap >= tip or key[1] not in STATS:
                continue
            line = r.get('ou_line')
            if not finite(line) or line < .5 or line % 1 != .5:
                count['無有效 ou_line（報價列）'] += 1
                continue
            pair = (r.get('price'), r.get('complement_price'))
            valid = r.get('line') == milestone(line) and all(finite(v) and v > 1 for v in pair)
            quotes[game, cap, key, line].add(pair if valid else None)
            continue
        at = ledger._aware(r.get('snapshot_created_at'))
        if not at or at >= tip or r.get('snapshot_role') != ledger.BET_ROLE:
            continue
        local = at.astimezone(SYDNEY)
        if local.date() != eve or local.hour != 21 or not r.get('snapshot_id'):
            continue
        sid = (game, at, r['snapshot_id'])
        snaps[game].add(sid)
        if typ == 'model_obs':
            cap = ledger._aware(r.get('odds_captured_at'))
            caps[sid].add(cap if cap and cap <= at else None)
            if r.get('side') == 'over' and key[1] in STATS:
                models[sid, key, r.get('line')].add(r.get('price_at_model'))

    out = []
    for game in sorted(games):
        if ledger._excluded(dict(target_date=day, game_tag=game), excluded):
            count['no_prediction 場'] += 1
            continue
        if not snaps[game]:
            count['冇合資格 21 時場'] += 1
            continue
        first = min(s[1] for s in snaps[game])
        choices = [s for s in snaps[game] if s[1] == first]
        if len(choices) != 1 or len(caps[choices[0]]) != 1 or None in caps[choices[0]]:
            count['最早快照或報價時點不明場'] += 1
            continue
        sid = choices[0]
        cap = next(iter(caps[sid]))
        count['鎖定快照場'] += 1
        exact = [(key, line, prices) for (g, c, key, line), prices in quotes.items() if (g, c) == (game, cap)]
        if not exact:
            count['同時點冇雙邊價場'] += 1
        for key, line, prices in sorted(exact):
            count['同時點雙邊線'] += 1
            mp = models[sid, key, milestone(line)]
            if len(prices) != 1 or None in prices:
                count['壞價／報價矛盾線'] += 1
                continue
            if len(mp) != 1 or not all(finite(v) and v > 1 for v in mp):
                count['快照冇同門檻有效單邊價線'] += 1
                continue
            actual = results[game, key]
            if len(actual) > 1 or 'invalid' in actual:
                count['結算矛盾線'] += 1
                continue
            o, u = next(iter(prices))
            out.append((game, *key, line, next(iter(mp)), o, u, next(iter(actual), None)))
    return out


def load_box(path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    cols = ['game_date', 'game_id', 'athlete_id', 'athlete_display_name', 'team_abbreviation',
            'opponent_team_abbreviation', 'home_away', 'minutes', *STAT_BOX.values()]
    table = pq.read_table(path, columns=cols, use_threads=False, pre_buffer=False,
                          filters=[('game_date', '>=', FIRST-ONE), ('game_date', '<', LAST)])
    box = defaultdict(list)
    for row in table.to_pylist():
        us = row['game_date']
        if not market_day((us + ONE).isoformat()):
            raise ValueError('box 日期錯')
        own, other = (canonical_team_abbr(row[k]) for k in ('team_abbreviation', 'opponent_team_abbreviation'))
        if row['home_away'] not in ('home', 'away'):
            raise ValueError('box 主客不明')
        game = f'{own}_{other}' if row['home_away'] == 'away' else f'{other}_{own}'
        name = row['athlete_display_name']
        names = {availability_name_key(name)}
        for alias, (full, player_id) in ROSTER_ALIASES.items():
            if (player_name_key(name), str(row['athlete_id'])) == (full, player_id):
                names.add(availability_name_key(alias))
        for key in names:
            box[us, game, key].append(row)
    return box


def ledger_rows(path, digest):
    day_hash = hashlib.sha256()
    with path.open('rb') as stream:
        for line in stream:
            day_hash.update(line)
            yield json.loads(line)
    digest.update(f'{path.name} {day_hash.hexdigest()}\n'.encode())


def discovery_key(day, game, name, stat):
    # 排除集刻意包含可能別名；日期、場次同項目仍要一致。
    alias = ROSTER_ALIASES.get(player_name_key(name))
    full = alias[0] if alias else name
    return day, canonical_game_tag(game), availability_name_key(full), stat


def discovery_keys(identities):
    return {discovery_key(r['day'], r['tag'], r['pl'], r['s'])
            for r in identities if market_day(r['day'])}


def original_sample():
    import pyarrow.csv as pcsv

    path = Path.home() / 'wt/logs/nbaadv/miss.csv'
    cols = ['day', 'tag', 'pl', 's', 'side']
    table = pcsv.read_csv(path, read_options=pcsv.ReadOptions(use_threads=False),
                          convert_options=pcsv.ConvertOptions(include_columns=cols, column_types={'day': 'string'}))
    rows = table.to_pylist()
    if len(rows) != 171 or sum(r['s'] == 'REB' and r['side'] == 'under' for r in rows) != 41:
        raise ValueError('原研究身份數量唔符 171／41，停止')
    return discovery_keys(rows)


def market():
    manifest = json.loads((PROFIT / 'manifest.json').read_text())
    rec = json.loads((PROFIT / 'run.json').read_text())
    npz = PROFIT / 'pred27_L.npz'
    if rec['status'] != 'ok' or file_sha(npz) != rec['outputs'][npz.name]:
        raise ValueError('NPZ 同原 run 唔吻合')
    box = load_box(manifest['files']['player_box']['path'])
    with np.load(npz, allow_pickle=False) as z:
        valid = [i for i, d in enumerate(z['date']) if (FIRST-ONE).isoformat() <= d < LAST.isoformat()]
        ids = [(str(d), int(g), int(p)) for d, g, p in zip(z['date'][valid], z['game_id'][valid], z['player_id'][valid])]
        idx = {key:i for i, key in enumerate(ids)}
        pmfs = {s:z[s][valid] for s in STATS}
    if len(idx) != len(ids) or any(not np.isfinite(arr).all() or (arr < 0).any()
                                  or not np.allclose(arr.sum(axis=1), 1., atol=1e-5) for arr in pmfs.values()):
        raise ValueError('重複模型行或無效 PMF')
    cfg = model.config()
    excluded = original_sample()
    groups, count, digest = Groups(), Counter(), hashlib.sha256()
    missing, by_date = [], []
    for offset in range((LAST-FIRST).days + 1):
        today = FIRST + offset*ONE
        day, us = today.isoformat(), today-ONE
        path = ledger.read_root() / 'ledger' / f'{day}.jsonl'
        if not path.is_file():
            missing.append(day)
            continue
        seen, rows = set(), []
        for game, name, stat, line, mp, over, under, observed in locked_lines(day, ledger_rows(path, digest), count):
            people = box.get((us, canonical_game_tag(game), availability_name_key(name)), [])
            if len(people) != 1:
                count['冇唯一同場 box 身分線'] += 1
                continue
            person = people[0]
            ident = (us.isoformat(), person['game_id'], person['athlete_id'])
            key = (ident, stat, line)
            if key in seen:
                raise ValueError(f'同一球員同線重複身分：{day}/{key}')
            seen.add(key)
            actual, reason = settle(person[STAT_BOX[stat]], person['minutes'], observed)
            if actual is None:
                count[reason+'線'] += 1
                continue
            if ident not in idx:
                count['冇對應 L 分佈線'] += 1
                continue
            m = new_base.tail(pmfs[stat][idx[ident]], milestone(line))
            if m is None:
                count['模型範圍外線'] += 1
                continue
            p = side_probability(model.ms2_prob(stat, mp, m, cfg), 'under')
            q = ledger.devig_two_way_proportional(under, over)
            hit = int(actual < line)
            count['已配對線'] += 1
            count['來源 '+reason] += 1
            band = confidence(p)
            if discovery_key(day, game, name, stat) in excluded:
                count['剔原研究同人同項線'] += 1
                if band == 'high':
                    count['剔原研究 ≥60% '+LABEL[stat]] += 1
                continue
            count['可用非原研究線'] += 1
            if band is not None:
                groups.add((stat, band), day, p, hit, q, under)
                rows.append((stat, band))
        by_date.append((day, rows.count(('REB', 'high'))))
    print('## 11 月真盤\n')
    print(f'固定窗 {FIRST} 至 {LAST}。缺檔 {", ".join(missing) or "無"}。')
    print('日檔名字及內容 SHA256 合併指紋', digest.hexdigest(), '。NPZ SHA256', rec['outputs'][npz.name], '。')
    key_hash = hashlib.sha256(json.dumps(sorted(excluded)).encode()).hexdigest()
    print(f'允許日原研究防重疊身份 {len(excluded)} 組，身份清單 SHA256 {key_hash}。')
    print('\n核對計數：'+'、'.join(f'{k} {v:,}' for k, v in sorted(count.items()))+'。')
    print('\n籃板主組每日注數（有日檔） '+', '.join(f'{d[-2:]}日 {n}' for d,n in by_date)+'。\n')
    raw = {}
    for stat in STATS:
        days = groups.data.get((stat,'high'))
        raw[stat] = primary_p(summary(days) if days else None)
    adjusted = holm(raw)
    print('各欄為 % 或百分點及日群聚 95% CI。ΔLL 以每注自然對數計，正數係模型較差。\n')
    print('|段／項目|中／注／日|預計細|實中|估−實|去水細|實−市場|紙上 ROI|ΔLL|Holm p|功效 13.9／5pp|')
    print('|---|---|---|---|---|---|---|---|---|---|---|')
    for band in ('high', 'ref'):
        for stat in LABEL:
            days = groups.data.get((stat,band))
            label = ('≥60%' if band=='high' else '55–<60%')+' '+LABEL[stat]
            if not days:
                print(f'|{label}|0／0／0|' + '—|'*9)
                continue
            v = summary(days)
            cols = [interval(v, i) for i in (1,0,2,3,4,5,6)]
            pwr = '／'.join(f'{power(v,e):.1%}' for e in (.139,.05))
            print('|'+ '|'.join([label, f"{v['hits']}／{v['n']}／{v['d']}", *cols,
                        f'{adjusted[stat]:.4f}' if band=='high' else '—', pwr if band=='high' else '—'])+'|')


def history():
    groups, seasons, seen, skipped = Groups(), defaultdict(list), set(), Counter()
    with gzip.open(HISTORY, 'rt') as fh:
        for r in csv.DictReader(fh):
            if r['stat'] != 'REB':
                continue
            season = int(r['season'])
            if season not in EXPECT:
                raise ValueError('歷史檔含意外季號')
            if not history_day(r['date'], season):
                skipped[season] += 1
                continue
            key = (r['game_id'], r['player_id'])
            if key in seen:
                raise ValueError('歷史 REB 球員場次重複')
            seen.add(key)
            minutes, em, vac = int(r['MIN']), float(r['em_L']), int(r['vac'])
            actual = int(r['y'])
            if minutes <= 0 or not math.isfinite(em) or not 0 < em or vac not in (0,1) or actual < 0:
                raise ValueError('歷史必要欄位矛盾')
            us = date.fromisoformat(r['date'])
            day = (us + ONE).isoformat()
            thresholds = [int(r[f'l{i}']) for i in range(3)]
            probs = [float(r[f'p{i}_L']) for i in range(3)]
            if not (1 <= min(thresholds) and thresholds == sorted(thresholds)
                    and all(0 <= p <= 1 for p in probs) and probs == sorted(probs, reverse=True)):
                raise ValueError('歷史線或機率矛盾')
            for i, (line, p_over) in enumerate(zip(thresholds, probs)):
                p, hit = low(actual, line, p_over)
                groups.add(f'l{i}', day, p, hit)
            seasons[season].append((us, r['player_id'], minutes, em, vac, p, hit))
    for season in EXPECT:
        if len(seasons[season]) + skipped[season] != EXPECT[season]:
            raise ValueError(f'{season} 歷史行數同封存不符')
        previous = defaultdict(lambda: deque(maxlen=3))
        for us, pid, minutes, em, vac, p, hit in sorted(seasons[season]):
            hist = previous[pid]
            if hist and hist[-1][0] == us:
                raise ValueError('球員同日多場')
            before = prior_change(us, em, hist)
            hist.append((us, minutes))
            if confidence(p) != 'high':
                continue
            diff = change_band(minutes-em)
            for cohort in ('high', str(season), f'vac{vac}', f'err-{diff}', f'prior-{before}', f'{vac}/{diff}'):
                groups.add(cohort, (us + ONE).isoformat(), p, hit)
    print('## 五季歷史模型\n')
    print('來源 pred.csv.gz SHA256', file_sha(HISTORY), '。\n')
    print('原檔每季 REB 人次 '+str(EXPECT)+'。按日期守門排除 '+str(dict(sorted(skipped.items())))+'。')
    print('無雙邊盤口，市場差同 ROI 不適用。各機率／差以 %／pp 列出，括號係按日 95% CI。\n')
    print('|線／分層|中／人次／日|模型買細|實中|估−實|')
    print('|---|---|---|---|---|')
    labels = dict(l0='低門檻 l0', l1='中門檻 l1', l2='高門檻 l2', high='l2 且估細 ≥60%')
    labels.update((str(s), f'　季末 {s}') for s in EXPECT)
    labels.update((f'vac{v}', '　預計空出 '+('≥12' if v else '<12')+' 分鐘') for v in (0,1))
    for b in ('down','stable','up','unknown'):
        if b != 'unknown':
            labels[f'err-{b}'] = '　實際−估計分鐘 '+MIN_LABEL[b]
        labels[f'prior-{b}'] = '　賽前變動 '+MIN_LABEL[b]
    for v in (0,1):
        for b in ('down','stable','up'):
            labels[f'{v}/{b}'] = f'　vac={v}，實際−估計分鐘 '+MIN_LABEL[b]
    for key, name in labels.items():
        days = groups.data.get(key)
        if not days:
            print(f'|{name}|0／0／0|—|—|—|')
            continue
        v = summary(days)
        print(f"|{name}|{v['hits']:,}／{v['n']:,}／{v['d']}|"+'|'.join(interval(v,i) for i in (1,0,2))+'|')


if __name__ == '__main__':
    if sys.argv[1:] == ['market']:
        market()
    elif sys.argv[1:] == ['history']:
        history()
    else:
        sys.exit('用法：audit.py market 或 history')
