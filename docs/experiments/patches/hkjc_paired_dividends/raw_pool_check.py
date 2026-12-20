"""Strict in-memory validation of one caller-authenticated HKJC pool response.

No network, JSON decoding, timestamp witnessing, identity mapping or source
verification is performed here. The caller must reject duplicate JSON keys
before decoding, authenticate response provenance, and bracket the quote with
independently checked lineups before using its number-only prices.
"""
from datetime import date
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts'),
                str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto')]
import hkjc_odds_capture as capture
import hkjc_benter_stage2 as stage


def _timestamp(value, day):
    try:
        t = stage.timestamp(value)
        if t.astimezone(stage.HK).date().isoformat() != day:
            raise ValueError('time_wrong_day')
        return t
    except (TypeError, AttributeError, OverflowError) as exc:
        raise ValueError('invalid_time') from exc


def validate_meeting_ref(ref, *, day, venue):
    """Require caller's independent race meeting ID, never infer it from the odds."""
    if (not isinstance(ref, dict) or set(ref) != {'day', 'venue', 'id'}
            or venue not in ('ShaTin', 'HappyValley') or ref['venue'] != venue
            or ref['day'] != day or not isinstance(ref['id'], str)
            or not re.fullmatch(r'MTG_' + day.replace('-', '') + r'_[0-9]{4}', ref['id'])):
        raise ValueError('invalid_meeting_ref')
    return ref['id']


def inspect_pools(payload, *, day, venue, meeting_ref, schedule, captured_at):
    """Return race mapping accepted by lineup_link.diagnose, or raise ValueError.

    `schedule` is the full-day {'1': ISO start,...} map. The output contains
    only numbers and prices; it is not evidence of names, source or execution.
    """
    if not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',day):
        raise ValueError('invalid_day')
    date.fromisoformat(day)
    meeting_id = validate_meeting_ref(meeting_ref, day=day, venue=venue)
    prefix, fields = _response(payload, day, schedule, captured_at)
    if prefix != meeting_id:
        raise ValueError('meeting_id_mismatch')
    return {n: dict(row, meeting_id=meeting_id, venue=venue) for n, row in fields.items()}


def _response(payload, day, schedule, captured_at):
    """One strict parser; its unbound rows never establish venue identity."""
    at = _timestamp(captured_at,day)
    if not isinstance(schedule,dict) or not schedule or any(
            not isinstance(k,str) or not re.fullmatch(r'[1-9][0-9]*',k) for k in schedule):
        raise ValueError('invalid_schedule')
    if set(map(int,schedule)) != set(range(1,len(schedule)+1)):
        raise ValueError('invalid_schedule')
    if any(at >= _timestamp(value,day) for value in schedule.values()):
        raise ValueError('at_or_after_start')
    if not isinstance(payload,dict) or payload.get('errors'):
        raise ValueError('graphql_error')
    data = payload.get('data')
    meetings = data.get('raceMeetings') if isinstance(data,dict) else None
    if not isinstance(meetings,list) or len(meetings) != 1 or not isinstance(meetings[0],dict):
        raise ValueError('meeting_count')
    pools = meetings[0].get('pmPools')
    if not isinstance(pools,list):
        raise ValueError('missing_pools')
    expected = {(race,market) for race in schedule for market in ('WIN','PLA')}
    seen, prefix = {}, None
    for pool in pools:
        if not isinstance(pool,dict):
            raise ValueError('invalid_pool')
        kind = pool.get('oddsType')
        leg = pool.get('leg')
        if (kind not in ('WIN','PLA') or not isinstance(leg,dict)
                or type(leg.get('number')) is not int
                or not isinstance(leg.get('races'),list) or len(leg['races']) != 1
                or type(leg['races'][0]) is not int or leg['races'][0] < 1
                or leg['number'] != leg['races'][0]):
            raise ValueError('invalid_pool_leg')
        race = str(leg['races'][0]); key = (race,kind)
        if key not in expected or key in seen:
            raise ValueError('duplicate_or_unexpected_pool')
        ident = pool.get('id')
        match = re.fullmatch(r'MTG_([0-9]{8})_([0-9]{4})(WIN|PLA)([1-9][0-9]*)',ident) if isinstance(ident,str) else None
        if not match or match[1] != day.replace('-','') or match[3] != kind or match[4] != race:
            raise ValueError('pool_id_mismatch')
        if prefix is None:
            prefix = match[2]
        elif prefix != match[2]:
            raise ValueError('meeting_prefix_mismatch')
        if pool.get('status') != 'START_SELL' or pool.get('sellStatus') != 'START_SELL':
            raise ValueError('pool_not_selling')
        if pool.get('cWinSelections') != []:
            raise ValueError('unexpected_composite_selections')
        updated = pool.get('oddsLastUpdateTime')
        if not isinstance(updated,str) or _timestamp(updated,day) > at:
            raise ValueError('invalid_odds_update_time')
        nodes = pool.get('oddsNodes')
        if not isinstance(nodes,list) or len(nodes) < 2:
            raise ValueError('missing_odds_nodes')
        book = {}
        for node in nodes:
            if not isinstance(node,dict) or not isinstance(node.get('combString'),str):
                raise ValueError('invalid_combination')
            comb = node['combString']
            if not re.fullmatch(r'[0-9]{2}',comb) or int(comb) < 1:
                raise ValueError('invalid_combination')
            n = str(int(comb))
            if n in book:
                raise ValueError('duplicate_runner')
            raw = node.get('oddsValue')
            if (isinstance(raw,bool) or not isinstance(raw,(int,float,str))
                    or isinstance(raw,str) and not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?',raw)):
                raise ValueError('invalid_price')
            try:
                price = float(raw)
            except (TypeError,ValueError,OverflowError) as exc:
                raise ValueError('invalid_price') from exc
            if not stage.valid_price(price):
                raise ValueError('invalid_price')
            book[n] = price
        seen[key] = (book,updated)
    if set(seen) != expected:
        raise ValueError('incomplete_pools')
    for race in schedule:
        if set(seen[race,'WIN'][0]) != set(seen[race,'PLA'][0]):
            raise ValueError('pool_runner_mismatch')
    # The upstream parser is deliberately permissive. Only call it after all
    # its lossy cases (duplicates, missing odds timestamp, SCR) were rejected.
    parsed = capture.parse_pools(payload)
    result = {}
    for race in schedule:
        row = parsed.get(race)
        win, win_at = seen[race,'WIN']; pla, pla_at = seen[race,'PLA']
        expected_runners = {n: {'win':win[n],'place':pla[n]} for n in win}
        if (not row or row.get('runners') != expected_runners or row.get('scratched') != []
                or row.get('win_updated') != win_at or row.get('place_updated') != pla_at
                or row.get('pre_race') is not True):
            raise ValueError('parser_disagreement')
        result[race] = {'win_updated_at':win_at,'place_updated_at':pla_at,
                        'win_status':'START_SELL','place_status':'START_SELL',
                        'pre_race':True,'scratched':[],'runners':expected_runners}
    if set(parsed) != set(schedule):
        raise ValueError('parser_disagreement')
    return f"MTG_{day.replace('-', '')}_{prefix}", result


def observation_counts(payload, *, day, schedule, captured_at, observed_before,
                       observed_after, numbers, max_age_seconds):
    """Number-only structural audit. Never return runners, prices or strategy eligibility.

    No independent meeting ID or timestamp witness is assumed. Require the
    complete observation and a separate, already checked number set per race.
    Counts apply at receipt, not after the second round of runner observations.
    """
    import math
    if not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        raise ValueError('invalid_day')
    date.fromisoformat(day)
    if (type(max_age_seconds) not in (float, int) or not 0 < max_age_seconds <= 86400
            or not math.isfinite(max_age_seconds)):
        raise ValueError('invalid_max_pool_age')
    _, rows = _response(payload, day, schedule, captured_at)
    if not all(isinstance(meta, dict) and set(meta) == set(rows)
               for meta in (observed_before, observed_after, numbers)):
        raise ValueError('observation_scope')
    captured = _timestamp(captured_at, day)
    first = min(_timestamp(t, day) for t in schedule.values())
    ages = []
    updated_inside = within = both = count = 0
    for race, row in rows.items():
        prior = _timestamp(observed_before[race], day)
        later = _timestamp(observed_after[race], day)
        if not prior < captured < later < first:
            raise ValueError('observation_order')
        keys = numbers[race]
        if (not isinstance(keys, (list, tuple)) or any(not isinstance(k, str) for k in keys)
                or len(keys) != len(set(keys)) or set(keys) != set(row['runners'])):
            raise ValueError('observation_runner_mismatch')
        count += len(keys)
        qualifying = 0
        for market in ('win', 'place'):
            stamp = _timestamp(row[market + '_updated_at'], day)
            age = (captured - stamp).total_seconds()
            ages.append(age)
            updated_inside += int(stamp >= prior)
            within += int(age <= max_age_seconds)
            qualifying += int(stamp >= prior and age <= max_age_seconds)
        both += int(qualifying == 2)
    return {'status': 'unbound_number_only', 'races': len(rows), 'runners': count,
            'pools': len(ages), 'updated_since_first_card': updated_inside,
            'within_age_at_receipt': within, 'both_pools_in_window': both,
            'min_age_seconds': min(ages), 'max_age_seconds': max(ages)}
