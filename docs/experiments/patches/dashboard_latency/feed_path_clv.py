"""Synthetic feed-path CLV cost/equivalence probe; never touches live data."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import socket
import time
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'Horse_Racing_Dashboard/backend'))
sys.path.insert(0, str(REPO / '.agents/skills/nba/nba_daily_auto'))
import services.multisport_exporter as feed
import services.nba_tracking as tracking
import nba_featured_clv as clv

DAY = '2026-12-01'
NOW = datetime(2026,12,2,tzinfo=timezone.utc)


def fixtures(players=40, lines=12, picks=240):
    quotes = {}
    for p in range(players):
        for line in range(lines):
            key = json.dumps([f'game-{p//5}',f'player-{p}', 'points', 10.5+line])
            quotes[key] = ['2026-12-01T21:00:00+00:00', 1.9, 2.0]
    rows = []
    for i in range(picks):
        p = i % players
        rows.append({'day':DAY, 'legs':[{'game_tag':f'game-{p//5}','player':f'player-{p}',
                        'market':'points', 'ou_line':10.5+(i%lines), 'side':'over', 'p_fair':0.51,
                        'start_time_utc':'2026-12-02T00:00:00+00:00',
                        'published_at':'2026-12-01T20:00:00+00:00'}]})
    return rows, {DAY:quotes}


def index_day(day_q):
    """Benchmark-only index; bad or unusual keys force canonical full scan."""
    index = {}
    try:
        for key, value in day_q.items():
            parsed = json.loads(key)
            if not isinstance(parsed,list) or len(parsed) < 3:
                return None
            group = tuple(parsed[:3])
            hash(group)
            index.setdefault(group,{})[key] = value
    except Exception:
        return None
    return index


def indexed_annotate(records, by_day, now):
    indexes = {day:index_day(q) for day,q in by_day.items()}
    for record in records:
        try:
            pick = {**record, **record['legs'][0]}
            full = by_day.get(record['day'], {})
            idx = indexes.get(record['day'])
            group = (pick['game_tag'], pick['player'], pick['market'])
            try:
                hash(group)
                narrowed = full if idx is None else idx.get(group, {})
            except TypeError:
                narrowed = full
            record['clv'] = clv.clv_for(pick, narrowed, now)
        except Exception:
            continue


def run_once(rows, quotes, indexed):
    data = copy.deepcopy(rows)
    original_loads = json.loads
    counts = {'json_loads':0}
    def counted(*a, **kw):
        counts['json_loads'] += 1
        return original_loads(*a, **kw)
    def export(_root):
        if indexed:
            indexed_annotate(data, quotes, NOW)
        else:
            with patch.object(clv, 'quotes', return_value=quotes):
                clv.annotate(data, '/synthetic/ledger', '/synthetic/cache', NOW)
        return {'records': data, 'summary': clv.summary(data)}
    t0=time.perf_counter()
    with patch.object(feed, '_utc_now', return_value='synthetic'), \
         patch.object(feed, '_nba_archive_root', return_value=Path('/synthetic/archive')), \
         patch.object(feed, 'export_nba_snapshot', return_value={'status':'valid'}), \
         patch.object(feed, 'export_tennis_snapshot', return_value={'status':'valid'}), \
         patch.object(feed, 'validate_multisport_feed', return_value=[]), \
         patch.object(tracking, 'export_tracking', side_effect=export), \
         patch.object(socket.socket, 'connect', side_effect=AssertionError('network disabled')), \
         patch.object(json, 'loads', side_effect=counted):
        result = feed.build_multisport_feed(Path('/synthetic'), tennis_db_path=Path('/synthetic/tennis'))
    return result, {'seconds':time.perf_counter()-t0, **counts}


def benchmark():
    rows, quotes=fixtures()
    before, b=run_once(rows, quotes, False)
    after, a=run_once(rows, quotes, True)
    return {'synthetic_quote_keys':len(quotes[DAY]),'synthetic_picks':len(rows),
            'equal_feed': before==after, 'baseline':b,'indexed':a,
            'summary':before['sports']['nba']['tracking']['summary']}


if __name__ == '__main__':
    print(json.dumps(benchmark(), indent=2, sort_keys=True))
