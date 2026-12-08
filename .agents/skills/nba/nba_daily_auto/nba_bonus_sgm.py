"""Bet Return paper SGM: frozen production inputs, real quotes, no model changes."""
from __future__ import annotations

import fcntl
import hashlib
import itertools
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

from nba_engine.banker import STRICT, FALLBACK, allowed, pool
from nba_engine.books import MIN_SGM_PRICE, ODDS_KEY, bettable, reprice
from nba_engine.legs import MARKET, build_legs
from nba_identity import cross_book_key
from nba_sgm_quote import quote_combo
from nba_daily_auto import nba_ladbrokes, nba_market_ledger

RULE = 'bet_return_sgm_v1'
# Shared data root keeps frozen cards visible across scheduler and dashboard checkouts.
RECORDS = nba_market_ledger.read_root() / 'bet_return_sgm_records.jsonl'


def probabilities(ps, odds):
    if not ps or any(not isinstance(p, (int, float)) or isinstance(p, bool) or not math.isfinite(p) or not 0 <= p <= 1 for p in ps):
        raise ValueError('invalid probability')
    win = math.prod(ps)
    one = sum((1 - p) * math.prod(ps[:i] + ps[i + 1:]) for i, p in enumerate(ps))
    return {'p_win': win, 'p_one_miss': one, 'ev_bonus': win * odds - 1 + .7 * one,
            'ev_cash': win * odds - 1 + one}


def choose(legs, n, phase=None, frozen=None):
    """Highest-p compatible combination, strict pool first then fallback."""
    frozen = frozen or {}
    for rule in (STRICT, FALLBACK):
        candidates = pool(legs, rule, phase)
        def probability(leg):
            return frozen.get((leg.player, MARKET[leg.stat], leg.line), leg.p_final)
        candidates = [l for l in candidates if probability(l) is not None and 0 <= probability(l) <= 1]
        candidates.sort(key=lambda l: (-probability(l), l.player, l.stat, l.line))
        # The first compatible tuple in lexicographic rank is the highest ranked set.
        for combo in itertools.combinations(candidates, n):
            if allowed(combo):
                return list(combo)
    return []


def _payload(combo, frozen, platform, price_for):
    result = []
    for l in combo:
        p = frozen[(l.player, MARKET[l.stat], l.line)]
        price = price_for(l)
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not math.isfinite(price) or price <= 1:
            price = None
        result.append({'player': l.player, 'team': l.team, 'market': MARKET[l.stat], 'line': l.line,
                       'side': 'over', 'price': price, 'leg_price': price, 'price_book': platform,
                       'leg_edge': p - 1 / price if price is not None else None, 'p_final': p})
    return result


def select_day(target_date, snapshot, ladbrokes_folder, *, event_starts=None, sb_quote=quote_combo, lb_quote=nba_ladbrokes.quote_sgm, excluded_tags=(), exclude_failed_games=False):
    """Quote at the 21:00 step. Returns picks and per-arm diagnostic reasons; writes nothing."""
    snapshot, ladbrokes_folder = Path(snapshot), Path(ladbrokes_folder)
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    if manifest.get('snapshot_role') != 'production':
        raise ValueError('production snapshot required')
    candidates = {3: [], 4: []}
    diagnostics = {3: set(), 4: set()}
    details = {3: {}, 4: {}}
    for source in sorted(snapshot.glob('Sportsbet_Odds_*.json')):
        tag = source.stem.removeprefix('Sportsbet_Odds_')
        if tag in excluded_tags:
            details[3][tag] = details[4][tag] = 'ladbrokes_unavailable'
            continue
        start = (event_starts or {}).get(tag)
        if not isinstance(start, datetime) or start.tzinfo is None:
            diagnostics[3].add('missing_official_start'); diagnostics[4].add('missing_official_start')
            details[3][tag] = details[4][tag] = 'missing_official_start'
            continue
        try:
            odds = json.loads(source.read_text())
            package = json.loads((snapshot / f'nba_game_data_{tag}.json').read_text())
            report = snapshot / f'Game_{tag}_Full_Analysis.md'
            side = json.loads(Path(str(report) + '.market_legs.json').read_text())
            if hashlib.sha256(report.read_bytes()).hexdigest() != side.get('report_sha256'):
                raise ValueError('report mismatch')
            legs, _ = build_legs(odds, package)
            frozen = {(x['player'], x['market'], x['line']): x['p_final'] for x in side['legs']}
            expected = sorted((l.player, MARKET[l.stat], l.line, None if l.p_final is None else round(l.p_final, 4)) for l in legs)
            actual = sorted((l['player'], l['market'], l['line'], l.get('p_final')) for l in side['legs'])
            if expected != actual or len(frozen) != len(side['legs']):
                raise ValueError('snapshot leg mismatch')
            phase = (package.get('meta') or {}).get('season_phase')
        except (OSError, ValueError, TypeError, KeyError):
            diagnostics[3].add('invalid_snapshot'); diagnostics[4].add('invalid_snapshot')
            details[3][tag] = details[4][tag] = 'invalid_snapshot'
            continue
        try:
            lb = json.loads((ladbrokes_folder / f'Ladbrokes_Odds_{tag}.json').read_text())
            if nba_ladbrokes.match_event(odds, [lb]) is None:
                raise ValueError('Ladbrokes event mismatch')
            lookup = {}
            for stat, players in lb.get('milestones', {}).items():
                for player, lines in players.items():
                    for line, value in lines.items():
                        key = (cross_book_key(player), stat, int(line))
                        lookup[key] = None if key in lookup else value
            def lb_value(l):
                return lookup.get((cross_book_key(l.player), ODDS_KEY[l.stat], int(l.line)))
            lb_legs = reprice(legs, lambda l: (lb_value(l) or {}).get('price'))
        except (OSError, ValueError, TypeError, KeyError):
            lb, lb_legs = None, []
        for n in (4, 3):
            platforms = [('Ladbrokes', lb_legs)] if n == 4 else [('Sportsbet', legs)]
            for platform, available in platforms:
                combo = choose(available, n, phase, frozen)
                if not combo:
                    diagnostics[n].add('no_eligible_game')
                    details[n][tag] = 'no_eligible_game' if n == 3 or lb else 'ladbrokes_unavailable'
                    continue
                payload = _payload(combo, frozen, platform, (lambda l: (lb_value(l) or {}).get('price'))
                                   if platform == 'Ladbrokes' else (lambda l: l.price))
                try:
                    if platform == 'Sportsbet':
                        quote = sb_quote(odds, payload).quote
                        price = quote.get('decimal_odds')
                        if quote.get('status') != 'ok':
                            raise ValueError('quote failed')
                    else:
                        if not lb or not lb.get('ladbrokes_event_id'):
                            raise ValueError('event unmatched')
                        selections = [{'market_id': lb_value(l)['market_id'], 'entrant_id': lb_value(l)['entrant_id']} for l in combo]
                        price = lb_quote(lb['ladbrokes_event_id'], [selections])[0]
                    received = datetime.now(timezone.utc)
                    captured = received.isoformat()
                    if received >= start:
                        raise ValueError('quote received after official tipoff')
                    if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price < MIN_SGM_PRICE:
                        details[n][tag] = 'quote_below_2'
                        raise ValueError('quote below minimum')
                    if not bettable(price) or not math.isfinite(price):
                        raise ValueError('quote unavailable')
                    ps = [x['p_final'] for x in payload]
                    metrics = probabilities(ps, price)
                    candidates[n].append({'rule': RULE, 'target_date': target_date, 'game_tag': tag,
                                          'platform': platform, 'leg_count': n, 'legs': payload,
                                          'odds': price, 'quoted_at': captured, 'model_probability': metrics['p_win'],
                                          'bet_edge': metrics['p_win'] - 1 / price, **metrics})
                    break
                except Exception:  # external quote errors are diagnostics, never content
                    diagnostics[n].add('quote_failed')
                    details[n].setdefault(tag, 'quote_unavailable')
    for n in (3, 4):
        if not candidates[n] and not diagnostics[n]:
            diagnostics[n].add('no_eligible_game')
    if exclude_failed_games:
        failures = {'quote_unavailable', 'ladbrokes_unavailable', 'invalid_snapshot', 'missing_official_start'}
        failed_tags = {tag for games in details.values() for tag, reason in games.items() if reason in failures}
        candidates = {n: [pick for pick in rows if pick['game_tag'] not in failed_tags]
                      for n, rows in candidates.items()}
    picks = [max(candidates[n], key=lambda r: r['ev_bonus']) for n in (4, 3) if candidates[n]]
    return {'picks': picks, 'reasons': {str(n): sorted(diagnostics[n]) if not candidates[n] else [] for n in (4, 3)},
            'game_reasons': {str(n): details[n] for n in (4, 3)}}


def freeze(target_date, result, path=RECORDS):
    """First write wins per date, including a day with no picks; lock across processes."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+', encoding='utf-8') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        for line in f:
            row = json.loads(line)
            if row.get('target_date') == target_date and row.get('rule') == RULE:
                return row
        row = {'rule': RULE, 'target_date': target_date, **result}
        f.seek(0, 2); f.write(json.dumps(row, ensure_ascii=False) + '\n'); f.flush()
        return row


def records(path=RECORDS):
    path = Path(path)
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def settle_pick(pick, rows):
    key = nba_market_ledger._leg_key
    outcomes = {}
    for row in rows:
        if row.get('row_type') == 'settlement':
            outcomes.setdefault(key(row), row.get('outcome'))
    results = [outcomes.get(key({**leg, 'game_tag': pick['game_tag'], 'target_date': pick['target_date']}), 'unresolved') for leg in pick['legs']]
    if 'void' in results:
        return 'void_refund'
    if any(r not in ('hit', 'miss') for r in results):
        return 'pending'
    misses = results.count('miss')
    return 'won' if misses == 0 else 'one_miss' if misses == 1 else 'lost'


def verified_settlement(row):
    """Accept only dated, evidence-backed ledger results, as the dashboard does."""
    try:
        settled = datetime.fromisoformat(str(row.get('settled_at')).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return False
    actual = row.get('actual')
    return (row.get('row_type') == 'settlement' and settled.tzinfo is not None
            and settled <= datetime.now(timezone.utc)
            and re.fullmatch(r'[0-9a-f]{64}', str(row.get('results_sha256') or '')) is not None
            and (row.get('outcome') == 'void' or (isinstance(actual, (int, float))
                 and not isinstance(actual, bool) and math.isfinite(actual))))


def _postponed_for_day(day):
    import sys
    repo = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(repo / 'Horse_Racing_Dashboard' / 'backend'))
    from services.nba_tracking import _tracking_roots, _postponed
    folders = [folder for root in _tracking_roots(repo)
               for folder in root.glob(f'{day} NBA Analysis*') if folder.is_dir()]
    return _postponed(folders)


def settled_records(path=RECORDS, ledger_root=None):
    out = []
    for day in records(path):
        rows = nba_market_ledger.read_rows(ledger_root or nba_market_ledger.read_root(), day['target_date'])
        rows = [row for row in rows if verified_settlement(row)]
        postponed = _postponed_for_day(day['target_date'])
        for pick in day.get('picks', []):
            state = settle_pick(pick, rows)
            if state == 'pending' and pick.get('game_tag') in postponed:
                state = 'void_refund'
            out.append({**pick, 'state': state})
    return out


def roi(rows):
    buckets = {}
    for row in rows:
        if row['state'] not in ('won', 'one_miss', 'lost'):
            continue
        key = f"{row['leg_count']}_{row['platform']}"
        b = buckets.setdefault(key, {'bets': 0, 'pure': 0., 'cash': 0., 'bonus': 0.})
        b['bets'] += 1
        profit = row['odds'] - 1 if row['state'] == 'won' else -1
        b['pure'] += profit; b['cash'] += profit + (row['state'] == 'one_miss'); b['bonus'] += profit + .7 * (row['state'] == 'one_miss')
    for b in buckets.values():
        for k in ('pure', 'cash', 'bonus'):
            b[k] /= b['bets']
    return buckets


def card(target_date, picks, reasons=None, game_reasons=None):
    lines = [f'🎁 Bet Return SGM（紙上盤）｜{target_date}',
             '有 Bet Return promo 先落；只係失一腳先退注碼（bonus bet）。']
    for p in picks:
        lines.append(f"{p['platform']} {p['leg_count']} 腿｜{p['game_tag']}｜報價 @{p['odds']:.2f}")
        lines.extend(f"  {l['player']} {l['market']} 大 {l['line']:g}+ " + (f"@{l['price']:g}" if l['price'] is not None else '未有腿價') for l in p['legs'])
        lines.append(f"模型全中 {p['p_win']:.1%}｜失一腳 {p['p_one_miss']:.1%}｜注單 edge {p['bet_edge']:+.1%}｜EV（c=0.70）{p['ev_bonus']:+.1%}｜EV（c=1.0）{p['ev_cash']:+.1%}")
    for n in (4, 3):
        if not any(p['leg_count'] == n for p in picks):
            lines.append(f'{n} 腿：今日冇合資格組合')
    lines.append('機率按獨立假設計算；同場相關性可能令估算偏差。')
    return '\n'.join(lines)


def postgame_text(target_date, path=RECORDS, ledger_root=None):
    rows = [r for r in settled_records(path, ledger_root) if r['target_date'] == target_date]
    if not rows or any(r['state'] == 'pending' for r in rows):
        return None
    labels = {'won': '全中', 'one_miss': '失一腳退注碼', 'lost': '失兩腳或以上', 'void_refund': '作廢退款', 'pending': '待結算'}
    return '\n'.join([f'🏀 NBA Bet Return 紙上覆盤｜{target_date}'] + [f"{r['platform']} {r['leg_count']} 腿 {r['game_tag']}：{labels[r['state']]}" for r in rows])
