"""唯讀比較賽前新版、退回對照及去水市場。"""
from __future__ import annotations

import json
import math
import random

from tennis_wc.store.results import conflicting_result_matches

EXPERIMENT = "EXP-20261224-38"
MILESTONES = (600, 1500)  # 上線前寫死；每個只判一次，用開波次序最早嗰批
MIN_DAYS = 20


def verdict(result) -> str | None:
    """新版減舊版 log-loss 成個 95% 區間喺 0 以上（確定差咗）先建議退回。"""
    if result.get('days', 0) < MIN_DAYS:
        return None
    return "建議退回" if result["rollback"]["ci"][0] > 0 else "維持"


def v2_pair(model):
    """(新版, 舊版) 球員 A 勝率；唔係 v2 就 None。正式勝率換咗機器學習（EXP-20261227-02）嗰陣，
    「新版」照用 v2 公式嗰個數（ml_alone.formula_probability），呢個監察嘅意思唔變。"""
    if model.get('elo_version') != 'v2':
        return None
    ml = model.get('ml_alone') or {}
    p = ml['formula_probability'] if ml.get('used') else model['player_a_probability']
    return float(p), float(model['rollback']['player_a_probability'])


def comparison(conn, since, limit=None, pick=v2_pair):
    conflicts = conflicting_result_matches(conn)
    rows = conn.execute('''SELECT m.id, m.match_date, m.player_a_id, m.player_b_id,
        m.market_event_id, m.start_time_utc, r.winner_player_id,
        p.created_at, p.pricing_json FROM matches m JOIN match_results r ON r.id=(
          SELECT MIN(id) FROM match_results WHERE match_id=m.id)
        JOIN predictions p ON p.match_id=m.id
        WHERE m.match_date>=? AND julianday(p.created_at)>=julianday(?)
        ORDER BY julianday(m.start_time_utc), m.id,
          julianday(p.created_at) DESC, p.id DESC''', (since, since)).fetchall()          # 之前做嘅預測唔計，改期都帶唔到入嚟
    pair_of = lambda r: (r['match_date'], *sorted((r['player_a_id'], r['player_b_id'])))
    # 同一場可以有幾個編號：任何一個（包括冇預測嗰個）先入咗賽果，或者勝方／有爭議對唔上，成場都要跟。
    first, winners, disputed = {}, {}, set()
    results = conn.execute('''SELECT m.id, m.match_date, m.player_a_id, m.player_b_id, m.market_event_id,
        r.winner_player_id, julianday(r.created_at) AS first_result
        FROM match_results r JOIN matches m ON m.id=r.match_id WHERE m.match_date>=date(?, '-7 day')''', (since,)).fetchall()     # 同場編號可以差一日
    for row in results:
        for key in filter(None, (row['market_event_id'], pair_of(row))):
            if row['first_result'] is not None:
                first[key] = min(first.get(key, row['first_result']), row['first_result'])
            winners.setdefault(key, set()).add(row['winner_player_id'])
            if row['id'] in conflicts:
                disputed.add(key)
    selected, events, pairs, matches = [], set(), set(), set()
    for row in rows:
        keys = [key for key in (row['market_event_id'], pair_of(row)) if key]
        if row['id'] in matches or any(key in disputed or len(winners[key]) > 1 for key in keys):
            continue
        first_result = min((first[key] for key in keys if key in first), default=None)
        try:
            payload = json.loads(row['pricing_json'])
            pricing, fixture = payload['pricing'], payload['fixture_at_prediction']
            # SQLite understands offsets and rejects malformed dates as NULL.
            valid = conn.execute('''SELECT julianday(?) < julianday(?) AND
                julianday(?) < julianday(?) AND julianday(?) < ?''',
                (row['created_at'], row['start_time_utc'], row['created_at'],
                 fixture['start_time_utc'], row['created_at'], first_result)).fetchone()[0]
            if not valid or fixture['id'] != row['id'] or fixture['player_a_id'] != row['player_a_id'] or fixture['player_b_id'] != row['player_b_id']:
                continue
            pair = pick(pricing['model'])
            if pair is None:
                matches.add(row['id'])
                continue
            p, old = pair
            if not all(0 < x < 1 for x in (p, old)) or row['winner_player_id'] not in (row['player_a_id'], row['player_b_id']):
                continue
            event = row['market_event_id']
            pair = pair_of(row)
            if (event and event in events) or pair in pairs:
                matches.add(row['id'])
                continue
            won = row['winner_player_id'] == row['player_a_id']
            loss = lambda x: -math.log(x if won else 1-x)
            market_delta = None
            try:
                market = float(pricing['no_vig_market_probability'])
                if pricing['selection_side'] == 'player_b':
                    market = 1 - market
                elif pricing['selection_side'] != 'player_a':
                    raise ValueError('unknown side')
                if 0 < market < 1:
                    market_delta = loss(p) - loss(market)
            except (KeyError, TypeError, ValueError):
                pass
            selected.append((row['match_date'], loss(p)-loss(old), market_delta))
            matches.add(row['id']); pairs.add(pair)
            if event:
                events.add(event)
            # 夠場數又夠賽日先凍結；日子未夠就順住時間再收，唔會卡死。
            if limit is not None and len(selected) >= limit and len({s[0] for s in selected}) >= MIN_DAYS:
                break
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    days = {}
    for day, rollback, market in selected:
        days.setdefault(day, []).append((rollback, market))
    out = {'n': len(selected), 'days': len(days), 'market_n': sum(x[2] is not None for x in selected)}
    if not selected:
        return out
    groups = list(days.values())
    def stats(index):
        def mean(sample):
            values = [x[index] for group in sample for x in group if x[index] is not None]
            return sum(values) / len(values) if values else None
        point = mean(groups)
        if point is None:
            return {'delta': None, 'ci': None}
        rng = random.Random(20260826)
        draws = [mean(rng.choices(groups, k=len(groups))) for _ in range(10000)]
        draws = sorted(x for x in draws if x is not None)
        return {'delta': point, 'ci': [draws[int(len(draws)*.025)], draws[int(len(draws)*.975)]]}
    out['rollback'], out['market'] = stats(0), stats(1)
    return out
