"""Closing-price comparison (CLV) for frozen 大細盤精選 picks — display only, never a bet or a score.

The one live definition of featured-pick CLV (AGENTS.md: one standard per concept). The research
script docs/experiments/patches/nba_featured_clv/clv.py (EXP-20261124-71) is the frozen record it was
checked against: our side's proportional de-vigged probability at the last pre-tip quote of the same
O/U line captured after publication, minus `p_fair` at the pick; if that line is gone, where the most
balanced line closed."""
import math
import logging
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from nba_market_ledger import _pre_tip

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'))
from ledger_io import atomic_write_text


def _time(value):
    dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def day_quotes(path):
    latest = {}
    captures = {}
    try:
        with Path(path).open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if row.get('row_type') not in ('price_obs', 'ou_two_way') or not _pre_tip(row) or not row.get('tip_off'):
                        continue
                    captured = _time(row['captured_at'])
                    if captured >= _time(row['tip_off']):
                        continue
                    game = row['game_tag']
                    if not isinstance(game, str) or not game:
                        continue
                    captures[game] = max(captures.get(game, captured), captured)
                    if row.get('price_source') != 'ou_two_way' and row.get('row_type') != 'ou_two_way':
                        continue
                    side = row['side']
                    if side not in ('over', 'under'):
                        continue
                    over, under = (row['price'], row['complement_price']) if side == 'over' else (row['complement_price'], row['price'])
                    over, under = float(over), float(under)
                    if over <= 1 or under <= 1:
                        continue
                    value = row.get('ou_line') if row.get('ou_line') is not None else row.get('line')
                    key = (row['game_tag'], row['player'], row['market'], float(value))
                    if key not in latest or captured > latest[key][0]:
                        latest[key] = (captured, over, under)
                except (ValueError, TypeError, KeyError, OverflowError):
                    continue
    except FileNotFoundError:
        return {}
    result = {json.dumps(key): [value[0].isoformat(), value[1], value[2]] for key, value in latest.items()}
    for game, captured in captures.items():
        result[json.dumps((game, '', '', None))] = [captured.isoformat(), None, None]
    return result


def quotes(ledger_root, days, cache_dir, *, on_unavailable=None):
    cache_path = Path(cache_dir) / 'nba-featured-clv-cache.json'
    cache_readable = True
    try:
        cache = json.loads(cache_path.read_text(encoding='utf-8'))
        if not isinstance(cache, dict):
            raise ValueError('invalid CLV cache')
    except FileNotFoundError:
        cache = {}
    except (OSError, ValueError, UnicodeError) as exc:
        logging.getLogger(__name__).error('CLV cache unavailable: %s', exc)
        cache = {}
        cache_readable = False
    fresh = dict(cache)
    result = {}
    for day in set(days):
        path = Path(ledger_root) / (day + '.jsonl')
        try:
            stat = path.stat()
            signature = [stat.st_size, stat.st_mtime_ns]
        except OSError:
            signature = None
        entry = cache.get(day)
        if not isinstance(entry, dict) or entry.get('signature') != signature or entry.get('version') != 2 or 'quotes' not in entry:
            try:
                entry = {'signature': signature, 'version': 2, 'quotes': day_quotes(path)}
            except OSError as exc:
                if on_unavailable is None:
                    raise
                on_unavailable(day, exc)
                continue
        fresh[day] = entry
        result[day] = entry['quotes']
    if cache_readable and fresh != cache:
        try:
            atomic_write_text(cache_path, json.dumps(fresh))
        except OSError as exc:
            logging.getLogger(__name__).error('CLV cache write failed: %s', exc)
    return result


def clv_for(pick, day_q, now_utc):
    if _time(pick['start_time_utc']) > _time(now_utc):
        return {'status': 'pending'}
    line = float(pick['ou_line'])
    # Only quotes captured after the pick was published can be its close: when a line is pulled
    # after 21:00, its last pre-tip quote is the 21:00 one itself, which would read as a 0pp CLV.
    after = _time(pick['published_at']) if pick.get('published_at') else None
    game_quotes = []
    for key, value in day_q.items():
        decoded = None
        try:
            decoded = json.loads(key)
            if decoded[0] != pick['game_tag']:
                continue
            captured = _time(value[0])
            if after is None or captured > after:
                game_quotes.append((decoded, value, captured))
        except (ValueError, TypeError, IndexError, KeyError):
            if isinstance(decoded, list) and decoded[1:3] == [pick['player'], pick['market']]:
                raise
            continue
    latest_capture = max((q[2] for q in game_quotes), default=None)
    matches = [key + value for key, value, captured in game_quotes
               if key[1:3] == [pick['player'], pick['market']] and captured == latest_capture]
    same = next((q for q in matches if q[3] == line), None)
    if same:
        over, under = same[5:7]
        fair_over = (1 / over) / (1 / over + 1 / under)
        fair_close = fair_over if pick['side'] == 'over' else 1 - fair_over
        fair_pick = float(pick['p_fair'])
        return {'status': 'same_line', 'close_over': over, 'close_under': under,
                'fair_close': fair_close, 'fair_pick': fair_pick, 'pp': 100 * (fair_close - fair_pick)}
    if matches:
        close = min(matches, key=lambda q: (abs(1 / q[5] - 1 / q[6]), q[3]))
        move = close[3] - line
        return {'status': 'line_moved', 'close_line': close[3], 'line_move': move,
                'our_way': move < 0 if pick['side'] == 'under' else move > 0}
    return {'status': 'unavailable'}


def _day_index(day_q):
    """Index only canonical JSON keys; otherwise preserve the original full scan."""
    if type(day_q) is not dict:
        return None
    index = {}
    try:
        for key, value in day_q.items():
            if type(key) is not str:
                return None
            decoded = json.loads(key)
            if (type(decoded) is not list or len(decoded) != 4
                    or any(type(part) is not str for part in decoded[:3])):
                return None
            index.setdefault(decoded[0], {})[key] = value
    except Exception:
        # A malformed key must still fail in clv_for at its original position.
        return None
    return index


def annotate(records, ledger_root, cache_dir, now_utc=None):
    try:
        def unavailable(day, exc):
            logging.getLogger(__name__).error('CLV ledger unavailable for %s: %s', day, exc)
        by_day = quotes(ledger_root, {r['day'] for r in records if r.get('day')},
                        cache_dir, on_unavailable=unavailable)
        now = now_utc or datetime.now(timezone.utc)
        indexes = {}  # Only this invocation's already-read quotes; never across exports.
        for record in records:
            try:
                pick = {**record, **record['legs'][0]}
                day = record['day']
                if day not in by_day:
                    continue
                day_q = by_day[day]
                group = pick.get('game_tag')
                if type(group) is str:
                    cached = indexes.get(day)
                    if cached is None or cached[0] is not day_q:
                        cached = (day_q, _day_index(day_q))
                        indexes[day] = cached
                    if cached[1] is not None:
                        day_q = cached[1].get(group, {})
                record['clv'] = clv_for(pick, day_q, now)
            except Exception:
                continue
    except Exception:
        logging.getLogger(__name__).exception("CLV ledger unavailable")


def summary(records):
    items = [r.get('clv') if isinstance(r.get('clv'), dict) else {} for r in records]
    same = [c['pp'] for c in items if c.get('status') == 'same_line' and isinstance(c.get('pp'), (int, float)) and not isinstance(c['pp'], bool) and math.isfinite(c['pp'])]
    moved = [c for c in items if c.get('status') == 'line_moved' and isinstance(c.get('our_way'), bool)]
    return {'n': len(same), 'mean_pp': sum(same) / len(same) if same else None,
            'our_way': sum(bool(c['our_way']) for c in moved),
            'against': sum(not c['our_way'] for c in moved),
            'unavailable': sum(c.get('status') == 'unavailable' for c in items),
            'pending': sum(c.get('status') == 'pending' for c in items)}
