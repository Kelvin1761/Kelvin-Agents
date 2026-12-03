"""EXP-20261203-41：Ladbrokes 對 Sportsbet（NBA）—— 預先登記、凍結嘅評估（Kelvin 2026-12-03）。

協議：docs/experiments/EXP-20261203-41-nba-ladbrokes-cross-book-forward.md。開測之後唔准改判決規則、門檻、樣本點。

數據（全部 21:00 production，賽前）：
  * Sportsbet：production 快照嘅 Sportsbet_Odds／sidecar（`nba_ms2_profit.production_games` 揀嘅第一份已核實賽前發佈）。
  * Ladbrokes：同日資料夾 `Ladbrokes_Odds_<TAG>.json`（21:00 一次寫入，captured_at 要早過開波、同發佈時間相差 ≤ 2 個鐘）、
    `Ladbrokes_SGM_<TAG>.json`（規則 banker-c-ms2-ladbrokes-v1）。
  * 結果：NBA_Market_Eval ledger 已核實 settlement（同 tracking 一樣嘅驗證）。開波後嘅價一律唔用。

五個測試（START = 2026-12-04；按日 bootstrap 2,000 次，GAP 按場 bootstrap；seed 20261203）：
  LS   Ladbrokes SGM 絕對 ROI。夠數 ≥30 個有注日＋≥100 注。95% CI 下限 >0 = profitable；上限 <0 = losing；跨零 = undecided。
       （只追蹤；入唔入 ROI 板、落唔落真錢係 Kelvin 決定。）
  以下係研究測試，Bonferroni：用 98.75% CI（0.05／4，12-04 加 SBE 時由 98.33% 收緊）。
  BP   精選大細盤「揀兩邊較高價」嘅 ROI 提升：同一球員、項目、線、方向 Ladbrokes 有價嘅精選，
       uplift = mean(max(SB,LB)×贏 −1) − mean(SB×贏 −1)。夠數 ≥30 日＋≥150 注。CI 下限 > +1pp = worth（值得兩邊比價）；否則 not_worth。
  GAP  價差係咪訊號（milestone 腿，兩邊同一級都有價，SB 價 1.20–5.00）：G+ = LB ≥ SB×1.10，G− = LB ≤ SB/1.10；
       D = mean(y − p_final | G+) − mean(y − p_final | G−)。夠數 ≥30 日＋≥150 場。CI 唔包 0 = signal（D<0 即 Ladbrokes 較準）；包 0 = no_signal。
  LBE  模型喺 Ladbrokes 有冇 edge：milestone 腿 p_final×LB −1 ≥ 0.05、LB 價 1.20–5.00，每腿平注 1u 用 LB 價。
       夠數 ≥30 日＋≥600 腿。CI 下限 >0 = supported；上限 <0 = rejected；跨零 = undecided。
  SBE  （2026-12-04 加，Kelvin「兩邊都要睇有冇 value bet」；首日未結算、未見任何結果）同 LBE 一樣規則，用 Sportsbet 價：
       milestone 腿 p_final×SB −1 ≥ 0.05、SB 價 1.20–5.00、Ladbrokes 有同一級價（同 LBE 同一候選池，各自按本莊價篩，入選腿可以唔同），每腿平注 1u 用 SB 價。
       夠數／判決同 LBE。
"""
import argparse
import importlib.util
import json
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/nba'))
from nba_identity import cross_book_key  # noqa: E402

_spec = importlib.util.spec_from_file_location('nba_ms2_profit_helpers', HERE.parents[1] / 'nba_ms2_profit' / 'evaluate.py')
helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(helpers)

EXPERIMENT = 'EXP-20261203-41'
START = '2026-12-04'
SEED = 20261203
DRAWS = 2000
LB_RULE = 'banker-c-ms2-ladbrokes-v1'
STAT = {'pts': 'points', 'reb': 'rebounds', 'ast': 'assists', 'fg3m': 'threes_made'}
CHECKPOINTS = {'LS': {'days': 30, 'n': 100}, 'BP': {'days': 30, 'n': 150},
               'GAP': {'days': 30, 'n': 150}, 'LBE': {'days': 30, 'n': 600}, 'SBE': {'days': 30, 'n': 600}}
RESEARCH_Q = (0.05 / 4) / 2          # 98.75% two-sided（BP／GAP／LBE／SBE；12-04 由 /3 收緊，未見任何結果）
GAP_RATIO, PRICE_LO, PRICE_HI, EDGE_MIN = 1.10, 1.20, 5.00, 0.05
MAX_CAPTURE_LAG = timedelta(hours=2)
GAP_MIN_SIDE = 300
TESTS = ('LS', 'BP', 'GAP', 'LBE', 'SBE')


def _ts(value):
    try:
        t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return t if t.tzinfo else None
    except (TypeError, ValueError):
        return None


def _read(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _lb_index(lb):
    """(stat, player_key) -> {'ladder': {int: price}, 'ou': (line, over, under)}."""
    out, seen = defaultdict(dict), defaultdict(int)
    for stat, players in (lb.get('milestones') or {}).items():
        for player in players:
            seen[(stat, cross_book_key(player))] += 1
    for stat, players in (lb.get('two_way') or {}).items():
        for player in players:
            seen[(stat, cross_book_key(player), 'ou')] += 1
    for stat, players in (lb.get('milestones') or {}).items():
        for player, rungs in players.items():
            ladder = {}
            for th, v in rungs.items():
                try:
                    ladder[int(float(th))] = float(v['price'])
                except (KeyError, TypeError, ValueError):
                    continue
            if seen[(stat, cross_book_key(player))] == 1:      # 兩個 Ladbrokes 名撞同一個 key = 唔配
                out[(stat, cross_book_key(player))]['ladder'] = ladder
    for stat, players in (lb.get('two_way') or {}).items():
        for player, v in players.items():
            if seen[(stat, cross_book_key(player), 'ou')] != 1:
                continue
            try:
                out[(stat, cross_book_key(player))]['ou'] = (float(v['line']), float(v['over']['price']), float(v['under']['price']))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def load(ledger=None, analysis=None, *, diagnostics=None):
    """One dict per target date >= START with rows for every test (settled rows only)."""
    diagnostics = diagnostics if diagnostics is not None else {}
    diagnostics.update(skipped=[], pending=[])
    ledger = Path(ledger or helpers.LEDGER)
    days = []
    for day, dirs in sorted(helpers.day_folders(analysis).items()):
        if day < START:
            continue
        games = helpers.production_games(dirs, day, ledger)
        if not games:
            continue
        settled = helpers.settlements(ledger, day)
        actual = {}
        for (tag, player, market, _line), row in settled.items():
            if row.get('outcome') != 'void' and row.get('actual') is not None:
                actual.setdefault((tag, player, market), row['actual'])
        late = helpers.grace_state(None, day) == 'late'
        rec = {'day': day, 'LS': [], 'BP': [], 'GAP': [], 'LBE': [], 'SBE': [], 'pending': 0}
        day_picks = []          # BP：同精選紀錄一樣，先收齊全日再套每日上限（daily_top）同撤盤作廢
        for tag, report, odds_path, published in games:
            sidecar = _read(str(report) + '.market_legs.json') or {}
            published_at = _ts(published)
            tip = _ts(sidecar.get('event_start_time'))
            lb = next((x for x in (_read(d / f'Ladbrokes_Odds_{tag}.json') for d in dirs) if x), None)
            cap = _ts((lb or {}).get('captured_at'))
            if not lb or not cap or not published_at or not tip or cap >= tip or abs(cap - published_at) > MAX_CAPTURE_LAG:
                diagnostics['skipped'].append({'day': day, 'tag': tag, 'reason': 'no_valid_ladbrokes_capture'})
                lb_idx = None
            else:
                lb_idx = _lb_index(lb)
            # LS — Ladbrokes SGM slip
            slip = next((x for x in (_read(d / f'Ladbrokes_SGM_{tag}.json') for d in dirs) if x), None)
            slip_cap = _ts((slip or {}).get('captured_at'))
            slip_ok = bool(slip and slip.get('snapshot_id') == Path(report).parent.name   # 同一份 production 快照
                           and slip_cap and tip and published_at and slip_cap < tip
                           and abs(slip_cap - published_at) <= MAX_CAPTURE_LAG)   # 報價要喺開波前、21:00 發佈附近
            if slip_ok and slip.get('rule') == LB_RULE and slip.get('decision') == 'BET' and (slip.get('odds') or 0) >= 2.0:
                states = []
                for leg in slip.get('legs') or []:
                    row = settled.get((tag, leg.get('player'), leg.get('market'), float(leg.get('line', -1))))
                    states.append(row.get('outcome') if row else None)
                if None in states:
                    rec['pending'] += 0 if late else 1
                elif 'void' not in states:
                    win = all(s == 'hit' for s in states)
                    rec['LS'].append({'tag': tag, 'win': win, 'pnl': slip['odds'] * win - 1})
            # BP — 全部精選先入池（冇 Ladbrokes 價嘅場都計入每日上限排名），之後先剔冇 LB 價
            for pick in sidecar.get('featured') or []:
                if isinstance(pick, dict) and 'edge' in pick and 'player' in pick:
                    day_picks.append((dict(pick, game_tag=tag), lb_idx))
            if lb_idx is None:
                continue
            # GAP / LBE — milestone legs priced at both books
            for leg in sidecar.get('legs') or []:
                stat = STAT.get(leg.get('market'))
                try:
                    line, sb, p = float(leg['line']), float(leg['price']), float(leg['p_final'])
                except (KeyError, TypeError, ValueError):
                    continue
                lbp = lb_idx.get((stat, cross_book_key(leg.get('player', ''))), {}).get('ladder', {}).get(int(line))
                if lbp is None or not line.is_integer():
                    continue
                row = settled.get((tag, leg.get('player'), leg.get('market'), line))
                if row is None:
                    rec['pending'] += 0 if late else 1
                    continue
                if row.get('outcome') == 'void':
                    continue
                y = 1 if row.get('outcome') == 'hit' else 0
                if PRICE_LO <= sb <= PRICE_HI and (lbp >= sb * GAP_RATIO or lbp <= sb / GAP_RATIO):
                    rec['GAP'].append({'tag': tag, 'grp': '+' if lbp > sb else '-', 'r': y - p})
                if PRICE_LO <= lbp <= PRICE_HI and p * lbp - 1 >= EDGE_MIN:
                    rec['LBE'].append({'tag': tag, 'pnl': lbp * y - 1})
                if PRICE_LO <= sb <= PRICE_HI and p * sb - 1 >= EDGE_MIN:
                    rec['SBE'].append({'tag': tag, 'pnl': sb * y - 1})
        # BP：全日精選套 daily_top（同卡／dashboard 同一個上限），撤盤作廢唔計
        availability, pulled = helpers.availability_for(analysis, day)
        ranked = helpers.featured.daily_top([p for p, _ in day_picks])
        index = {id(p): idx for p, idx in day_picks}
        for pick in ranked:
            tag, idx = pick['game_tag'], index[id(pick)]
            if idx is None or availability.matches(pulled.get(tag), pick):
                continue
            stat = STAT.get(pick.get('market'))
            got = idx.get((stat, cross_book_key(pick.get('player', ''))), {}).get('ou')
            try:
                line, side, sb = float(pick['ou_line']), pick['side'], float(pick['price'])
                mline = float(pick['milestone_line'])
            except (KeyError, TypeError, ValueError):
                continue
            if not got or got[0] != line or line.is_integer():
                continue
            row = settled.get((tag, pick.get('player'), pick.get('market'), mline))
            if row is None:
                rec['pending'] += 0 if late else 1
                continue
            if row.get('outcome') == 'void' or row.get('y') not in (0, 1):
                continue
            win = row['y'] == (1 if side == 'over' else 0)
            lbp = got[1] if side == 'over' else got[2]
            rec['BP'].append({'tag': tag, 'sb': sb * win - 1, 'best': max(sb, lbp) * win - 1})
        if rec['pending']:
            diagnostics['pending'].append({'day': day, 'rows': rec['pending']})
            break          # 整日截：未結算完嘅日同之後嘅日都未計
        days.append(rec)
    return days


def _units(test, rows):
    return len({(r['tag']) for r in rows}) if test == 'GAP' else len(rows)


def progress(days, test):
    cp, used, n, plus, minus = CHECKPOINTS[test], [], 0, 0, 0
    sides_ok = test != 'GAP'
    for d in days:
        if not d[test]:
            continue
        used.append(d)
        n += _units(test, d[test])
        if test == 'GAP':      # 兩組都要有 ≥ GAP_MIN_SIDE 腿先算夠數（喺截樣本條件入面）
            plus += sum(r['grp'] == '+' for r in d['GAP'])
            minus += sum(r['grp'] == '-' for r in d['GAP'])
            sides_ok = min(plus, minus) >= GAP_MIN_SIDE
        if len(used) >= cp['days'] and n >= cp['n'] and sides_ok:
            break
    checkpoint = {'days': cp['days'], 'bets': cp['n']}      # 'bets' = 注／腿；GAP = 場（tracker 嘅欄位名）
    return {'days': len(used), 'bets': n, 'checkpoint': checkpoint, 'ready': len(used) >= cp['days'] and n >= cp['n'] and sides_ok,
            'last_day': used[-1]['day'] if used else None}


def _stat(test, rows):
    if not rows:
        return None
    if test == 'BP':
        return sum(r['best'] - r['sb'] for r in rows) / len(rows)
    if test == 'GAP':
        plus = [r['r'] for r in rows if r['grp'] == '+']
        minus = [r['r'] for r in rows if r['grp'] == '-']
        return (sum(plus) / len(plus) - sum(minus) / len(minus)) if plus and minus else None
    return sum(r['pnl'] for r in rows) / len(rows)


def _ci(test, used, q):
    rng = random.Random(SEED)
    if test == 'GAP':          # resample games
        units = defaultdict(list)
        for d in used:
            for r in d['GAP']:
                units[(d['day'], r['tag'])].append(r)
        units = list(units.values())
    else:                      # resample days
        units = [d[test] for d in used]
    draws = []
    for _ in range(DRAWS):
        sample = [r for _u in range(len(units)) for r in rng.choice(units)]
        s = _stat(test, sample)
        if s is not None:
            draws.append(s)
    draws.sort()
    if not draws:
        return [None, None]
    return [draws[int(q * len(draws))], draws[min(len(draws) - 1, int((1 - q) * len(draws)))]]


def judge(days, test):
    state = progress(days, test)
    used = [d for d in days if d[test]][:state['days']]
    rows = [r for d in used for r in d[test]]
    value = _stat(test, rows)
    q = 0.025 if test == 'LS' else RESEARCH_Q
    lo, hi = _ci(test, used, q)
    if value is None or lo is None:
        verdict = 'insufficient'
    elif test == 'LS':
        verdict = 'profitable' if lo > 0 else 'losing' if hi < 0 else 'undecided'
    elif test == 'BP':
        verdict = 'worth' if lo > 0.01 else 'not_worth'
    elif test == 'GAP':
        verdict = 'signal' if lo > 0 or hi < 0 else 'no_signal'
    else:
        verdict = 'supported' if lo > 0 else 'rejected' if hi < 0 else 'undecided'
    out = {'test': test, 'value': value, 'ci': [lo, hi], 'ci_level': 1 - 2 * q, 'verdict': verdict,
           'days': len(used), 'n_rows': len(rows), 'progress': state}
    if test == 'LS':
        out['hit_rate'] = sum(r['win'] for r in rows) / len(rows) if rows else None
        out['profit_units'] = sum(r['pnl'] for r in rows)
    if test == 'LBE':
        sb_rows = [r for d in used for r in d['SBE']]
        # 描述：同一段日子入面 SBE 嘅腿（唔一定同 LBE 同一批腿；正式判決睇 SBE 自己）
        out['sportsbet_same_days'] = {'n': len(sb_rows), 'roi': _stat('SBE', sb_rows)}
    if test == 'GAP':
        out['n_plus'] = sum(r['grp'] == '+' for r in rows)
        out['n_minus'] = sum(r['grp'] == '-' for r in rows)
    return out


def status(ledger=None, analysis=None, *, days=None):
    details = {}
    days = load(ledger, analysis, diagnostics=details) if days is None else days
    return {t: {**progress(days, t), 'pending': details.get('pending', []), 'start': START} for t in TESTS}


def evaluate(ledger=None, analysis=None, out_dir=None, *, force=False, only=None, days=None):
    out = {}
    for test in TESTS:
        if only and only != test:
            continue
        path = Path(out_dir or helpers.REPORTS) / f'{EXPERIMENT}-{test}-result.json'
        if path.is_file() and not force:
            out[test] = json.loads(path.read_text())
            continue
        days = load(ledger, analysis) if days is None else days
        state = progress(days, test)
        if not state['ready']:
            out[test] = {'status': 'not_ready', 'progress': state}
            continue
        result = {'experiment': EXPERIMENT, 'evaluated_at': datetime.now(timezone.utc).isoformat(), 'start': START, **judge(days, test)}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1))
        try:                   # 凍結：只寫一次，已有就用已有嗰份
            os.link(tmp, path)
        except FileExistsError:
            result = json.loads(path.read_text())
        finally:
            tmp.unlink()
        out[test] = result
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('status', 'evaluate'))
    parser.add_argument('--only', choices=TESTS)
    args = parser.parse_args()
    print(json.dumps(status() if args.mode == 'status' else evaluate(only=args.only), ensure_ascii=False, indent=1, default=str))


if __name__ == '__main__':
    main()
