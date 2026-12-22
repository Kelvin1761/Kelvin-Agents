"""大細高緩衝 SGM（v2 規則）嘅 Ladbrokes 紙上版（EXP-20261222-08）。

模型機率、篩選、分組、入選同普通損益全部用 nba_ou_sgm；條線、兩邊價同真 SGM 報價全部用 Ladbrokes 自己嘅。
match_legs 只用喺 cross_quote：Sportsbet 已出嘅單喺 Ladbrokes 同線同腳值幾多。
Ladbrokes 三分大細盤唔可以入 SGM（12-22 實測 POR@BKN、SAC@ORL 任何夾三分組合都冇報價），所以唔攞嚟砌組。
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time
from zoneinfo import ZoneInfo

from nba_daily_auto import nba_ou_sgm as ou
from nba_daily_auto import nba_ladbrokes
from nba_daily_auto.nba_sgm_edge import _atomic_rows
from nba_engine.featured import CATEGORY
from nba_engine.legs import MARKET
from nba_identity import cross_book_key
from nba_sgm_quote import legs_identity

ARM = 'nba-ou-sgm-buffer-ladbrokes-v1'
START = '2026-12-24'
FILE = 'ou_sgm_buffer_ladbrokes_v1.jsonl'
LOCK = '.ou_sgm_buffer_ladbrokes_v1.lock'
SYDNEY = ZoneInfo('Australia/Sydney')
NO_SGM_MARKETS = ('fg3m',)
MARKETS = {'pts': 'points', 'reb': 'rebounds', 'ast': 'assists', 'fg3m': 'threes_made'}
CATEGORIES = {MARKET[stat]: category for category, stat in CATEGORY.items()}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def own_line_legs(book, sidecar, sportsbet):
    """用 Ladbrokes 自己條線、自己兩邊價砌合資格腳；模型機率同篩選規則照用 nba_ou_sgm。

    球員名轉返 sidecar 寫法（結算帳用嗰個）；任何一邊撞名就唔用。
    """
    names = {}
    for row in sidecar.get('legs') or []:
        if row.get('player'):
            names.setdefault(cross_book_key(row['player']), set()).add(row['player'])
    counts, two_way, ids = Counter(), {}, {}
    book_names = {}  # 同 match_legs 一樣跨盤種查撞名
    for players in (book.get('two_way') or {}).values():
        for name in players:
            book_names.setdefault(cross_book_key(name), set()).add(name)
    for market, lb_market in MARKETS.items():
        players = (book.get('two_way') or {}).get(lb_market) or {}
        for name, item in players.items():
            key = cross_book_key(name)
            if market in NO_SGM_MARKETS:
                counts['sgm_not_offered'] += 1
            elif not key or len(book_names[key]) > 1 or len(names.get(key, ())) != 1:
                counts['ambiguous_or_unknown_player'] += 1
            elif not all((item.get(side) or {}).get('market_id') and item[side].get('entrant_id') for side in ('over', 'under')):
                counts['missing_side_or_price'] += 1
            else:
                player = next(iter(names[key]))
                two_way.setdefault(CATEGORIES[market], {})[player] = {str(item['line']): {side: item[side].get('price') for side in ('over', 'under')}}
                ids[(player, market)] = item
    legs = []
    for leg in ou.legs_for_arm({'player_props_two_way': two_way}, sidecar, ou.BUFFER):
        selection = ids[(leg['player'], leg['market'])][leg['side']]
        lines = ((sportsbet.get('player_props_two_way') or {}).get(CATEGORIES[leg['market']]) or {}).get(leg['player']) or {}
        legs.append(dict(leg, market_id=selection['market_id'], entrant_id=selection['entrant_id'],
                         sportsbet_lines=sorted(str(line) for line in lines)))
        same = any(_number(line) == float(leg['ou_line']) for line in lines)
        counts['same_line' if same else 'own_line_only'] += 1
    counts['matched'] = len(legs)
    return legs, counts


def match_legs(legs, book):
    """Match exact player/stat/line/side; exclude ambiguous names in either source."""
    index = {}
    names = {}
    for stat, players in (book.get('two_way') or {}).items():
        for name, value in players.items():
            key = cross_book_key(name)
            names.setdefault(key, set()).add(name)
            index[(stat, key)] = value
    sb_names = {}
    for leg in legs:
        key = cross_book_key(leg['player'])
        sb_names.setdefault(key, set()).add(leg['player'])
    matched, counts = [], Counter()
    for leg in legs:
        key = cross_book_key(leg['player'])
        if leg['market'] in NO_SGM_MARKETS:
            counts['sgm_not_offered'] += 1
            continue
        if not key or len(names.get(key, ())) > 1 or len(sb_names[key]) > 1:
            counts['ambiguous_player'] += 1
            continue
        item = index.get((MARKETS.get(leg['market']), key))
        if not item:
            counts['missing_player_or_market'] += 1
            continue
        try:
            line = float(item['line'])
            if not math.isfinite(line) or line != float(leg['ou_line']):
                counts['line_mismatch'] += 1
                continue
            selection = item[leg['side']]
            price = selection['price']
            if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 1 or not selection.get('market_id') or not selection.get('entrant_id'):
                raise ValueError('invalid price or identifiers')
        except (KeyError, TypeError, ValueError):
            counts['missing_side_or_price'] += 1
            continue
        result = dict(leg)
        result['sportsbet_price'] = result['price']
        # p_fair／edge 照留 Sportsbet 去水口徑（Ladbrokes 未必雙邊有價）；EV 只用模型機率同 Ladbrokes 真報價。
        result.update(price=price, market_id=selection['market_id'], entrant_id=selection['entrant_id'])
        matched.append(result)
        counts['matched'] += 1
    return matched, counts


def _instant(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.utcoffset() is None:
        raise ValueError('naive_time')
    return dt


def _sealed(snapshot, entries, name):
    data = (snapshot / name).read_bytes()
    e = entries[name]
    if len(data) != e['bytes'] or hashlib.sha256(data).hexdigest() != e['sha256']:
        raise ValueError('snapshot_integrity_failed')
    return json.loads(data)


def _valid_book(book, day, tag, created, tip):
    captured = _instant(book['captured_at'])
    if book.get('target_date') != day or book.get('tag') != tag or not book.get('ladbrokes_event_id'):
        raise ValueError('book_event_mismatch')
    if abs((captured - created).total_seconds()) > 7200 or captured >= tip:
        raise ValueError('invalid_capture_time')
    return captured


def quote_groups(groups, event_id, deadline, tip, *, quote=None, clock=time.monotonic, now=None):
    """One request per group; network timeout bounded by remaining shared budget."""
    now = now or (lambda: datetime.now(timezone.utc))
    if quote is None:
        def quote(event, combos, *, timeout):
            return nba_ladbrokes.quote_sgm(event, combos, get=lambda url, timeout=20: nba_ladbrokes._get(url, timeout=min(timeout, max(0.001, deadline - clock()))))
    results = []
    for group in groups:
        remaining = deadline - clock()
        result = {'legs': group, 'price': None}
        if remaining <= 0:
            result['status'] = 'quote_timeout'
        elif now() >= tip:
            result['status'] = 'late_quote'
        else:
            try:
                selections = [{'market_id': x['market_id'], 'entrant_id': x['entrant_id']} for x in group]
                values = quote(event_id, [selections], timeout=min(20, remaining))
                price = values[0] if len(values) == 1 else None
                at = now()
                if clock() >= deadline:
                    result['status'] = 'quote_timeout'
                elif at >= tip:
                    result['status'] = 'late_quote'
                elif isinstance(price, bool) or not isinstance(price, (float, int)) or not math.isfinite(price) or price <= 1:
                    result['status'] = 'no_quote'
                else:
                    result.update(status='quoted', price=price, quote={'decimal_odds': price, 'captured_at': at.isoformat()})
            except Exception as exc:
                result['status'] = 'quote_timeout' if clock() >= deadline else 'quote_error:' + type(exc).__name__
        results.append(result)
    return results


def _sportsbet_rows(path):
    """只供 cross_quote 描述比較：Sportsbet 檔有壞行就跳過，唔可以阻住 Ladbrokes 自己記錄。"""
    rows = []
    try:
        lines = path.read_text().splitlines() if path.exists() else []
    except (OSError, ValueError):
        return rows
    for line in lines:
        try:
            row = json.loads(line)
            json.dumps(row, allow_nan=False)  # NaN／無限大會令成批寫入失敗
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def record(day, snapshot, folder, root, *, now=None, quote=None):
    snapshot, folder, root = Path(snapshot), Path(folder), Path(root)
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    created = _instant(manifest['created_at'])
    current = now or datetime.now(timezone.utc)
    local = created.astimezone(SYDNEY)
    if (day < START or manifest.get('snapshot_role') != 'production' or manifest.get('target_date') != day
        or local.date() != datetime.fromisoformat(day).date() - timedelta(days=1) or local.hour != 21
        or current.utcoffset() is None or current < created or current.astimezone(SYDNEY).date() != local.date()
        or current.astimezone(SYDNEY).hour != 21):
        return 'ineligible_snapshot'
    entries = {e['name']: e for e in manifest.get('files', [])}
    path = root / 'forward' / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / LOCK).open('a') as lock:
        if not ou._acquire_lock(lock):
            return 'lock_timeout'
        existing = [json.loads(s) for s in path.read_text().splitlines() if s.strip()] if path.exists() else []
        if any(r.get('row_type') == 'snapshot' and r.get('day') == day for r in existing):
            return 'already_recorded'
        rows = [dict(row_type='snapshot', arm=ARM, book='ladbrokes', day=day, snapshot_id=snapshot.name, snapshot_at=created.isoformat(), independence_assumption=True)]
        sb_path = root / 'forward' / ou.FILES[ou.BUFFER]
        sb = _sportsbet_rows(sb_path)
        selected_pool = []
        tags = manifest.get('game_tags') or []
        for decision in sb:
            if (decision.get('row_type') == 'decision' and decision.get('status') == 'selected'
                    and decision.get('day') == day and decision.get('game_tag') not in tags):
                rows.append(dict(row_type='cross_quote', arm=ARM, book='ladbrokes', day=day,
                                 game_tag=decision.get('game_tag'), ticket_id=decision.get('ticket_id'),
                                 sportsbet_price=decision.get('price'), ladbrokes_price=None,
                                 status='unmatched', reason='game_not_in_snapshot'))
        for tag in tags:
            common = dict(arm=ARM, book='ladbrokes', day=day, game_tag=tag, snapshot_id=snapshot.name)
            sb_decisions = [r for r in sb if r.get('row_type') == 'decision' and r.get('status') == 'selected' and r.get('day') == day and r.get('game_tag') == tag]
            try:
                if tag in (manifest.get('blocked_game_tags') or []):
                    raise ValueError('blocked_game')
                sidecar = _sealed(snapshot, entries, f'Game_{tag}_Full_Analysis.md.market_legs.json')
                odds = _sealed(snapshot, entries, f'Sportsbet_Odds_{tag}.json')
                tip = _instant(odds['event_start_time'])
                if tip <= created:
                    raise ValueError('invalid_tip')
                book = json.loads((folder / f'Ladbrokes_Odds_{tag}.json').read_text())
                captured = _valid_book(book, day, tag, created, tip)
                common.update(ladbrokes_event_id=book['ladbrokes_event_id'], event_name=book.get('event_name'), captured_at=captured.isoformat(), start_time_utc=tip.isoformat(), independence_assumption=True)
                legs, counts = own_line_legs(book, sidecar, odds)
                rows.append(dict(row_type='coverage', **common, counts=dict(counts), total=len(legs)))
                deadline = time.monotonic() + ou.QUOTE_BUDGET_SECONDS
                quote_end = min(tip, local.replace(hour=22, minute=0, second=0, microsecond=0))
                attempts = quote_groups(ou.ranked_groups(legs, ou.BUFFER), book['ladbrokes_event_id'], deadline, quote_end, quote=quote)
                for item in attempts:
                    item.update(common, ticket_id=legs_identity(item['legs']))
                    rows.append(dict(row_type='quote_attempt', **item))
                    if item['status'] == 'quoted':
                        selected_pool.append(item)
                for decision in sb_decisions:
                    matched, reasons = match_legs(decision.get('legs') or [], book)
                    cross = dict(row_type='cross_quote', **common, ticket_id=decision.get('ticket_id'), sportsbet_price=decision.get('price'), ladbrokes_price=None)
                    if decision.get('snapshot_id') != snapshot.name:
                        cross.update(status='unmatched', reason='snapshot_mismatch')
                    elif len(matched) != 3 or len(decision.get('legs') or []) != 3:
                        cross.update(status='unmatched', reason=dict(reasons))
                    else:
                        result = quote_groups([matched], book['ladbrokes_event_id'], deadline, quote_end, quote=quote)[0]
                        cross.update(status=result['status'], legs=matched, ladbrokes_price=result['price'], quote=result.get('quote'))
                        price = decision.get('price')
                        if result['status'] == 'quoted' and isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price):
                            cross['higher_book'] = 'ladbrokes' if result['price'] > price else 'sportsbet' if price > result['price'] else 'equal'
                    rows.append(cross)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                reason = str(exc)
                rows.append(dict(row_type='skipped', **common, reason=reason))
                for decision in sb_decisions:
                    rows.append(dict(row_type='cross_quote', **common, ticket_id=decision.get('ticket_id'), sportsbet_price=decision.get('price'), ladbrokes_price=None, status='unmatched', reason=reason))
        selected = ou.select_quoted(selected_pool, ou.BUFFER)
        rows.extend(dict(row_type='decision', **{**item, 'status': 'selected'}) for item in selected)
        _atomic_rows(path, existing + rows)
    return 'recorded' if selected else 'no_selections'


def settle(day, root, ledger):
    from nba_daily_auto import nba_market_ledger
    backend = Path(__file__).resolve().parents[4] / 'Horse_Racing_Dashboard' / 'backend'
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from services.nba_tracking import _verified_settlement
    path = Path(root) / 'forward' / FILE
    if not path.exists():
        return 0
    with (path.parent / LOCK).open('a') as lock:
        if not ou._acquire_lock(lock):
            return 'lock_timeout'
        rows = [json.loads(s) for s in path.read_text().splitlines() if s.strip()]
        existing = {(r.get('day'), r.get('ticket_id')) for r in rows if r.get('row_type') == 'settlement'}
        by_stat = ou._verified_actuals_by_stat(nba_market_ledger.read_rows(Path(ledger), day), day, _verified_settlement)
        new = []
        for decision in rows:
            key = (day, decision.get('ticket_id'))
            if decision.get('row_type') != 'decision' or decision.get('day') != day or decision.get('status') != 'selected' or key in existing:
                continue
            legs = decision.get('legs') or []
            if len(legs) != 3:
                continue
            verified = [by_stat.get((day, decision['game_tag'], leg['player'], leg['market']), {}) for leg in legs]
            state, pnl = ou.settle_verified(decision.get('price'), legs, verified)
            if state == 'pending':
                continue
            leg_outcomes = [{'outcome': ou._leg_state(leg, v), 'actual': v.get('actual') if ou._leg_state(leg, v) in ('won', 'lost') else None} for leg, v in zip(legs, verified)]
            ticket_state = 'one_miss' if state == 'lost' and sum(x['outcome'] == 'lost' for x in leg_outcomes) == 1 else state
            new.append(dict(row_type='settlement', arm=ARM, book='ladbrokes', day=day, game_tag=decision['game_tag'], ticket_id=key[1], outcome={'won': 'hit', 'lost': 'miss', 'void': 'void'}[state], ticket_state=ticket_state, pnl=round(float(pnl), 4) if state != 'void' else None, leg_outcomes=leg_outcomes, results_sha256=sorted({sha for v in verified for sha in v.get('results_sha256', [])}), settled_at=datetime.now(timezone.utc).isoformat()))
            existing.add(key)
        if new:
            _atomic_rows(path, rows + new)
        return len(new)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    rec = sub.add_parser('record')
    for flag in ('day', 'snapshot', 'folder', 'root'):
        rec.add_argument('--' + flag, required=True)
    st = sub.add_parser('settle')
    for flag in ('day', 'root', 'ledger'):
        st.add_argument('--' + flag, required=True)
    args = vars(parser.parse_args(argv))
    action = args.pop('action')
    print(record(**args) if action == 'record' else settle(**args))


if __name__ == '__main__':
    main()
