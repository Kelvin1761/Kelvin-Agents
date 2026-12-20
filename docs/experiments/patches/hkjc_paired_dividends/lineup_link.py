"""Pure in-memory lineup/number-only quote consistency diagnostic.

Caller must supply authenticated sources; matching inputs cannot independently
establish source authenticity, snapshot immutability or historical clock truth.
This produces anonymous coverage only, never betting instructions or a seal.
"""
from datetime import date
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/hkjc_racing/hkjc_daily_auto'))
import hkjc_benter_stage2 as stage
from raw_pool_check import validate_meeting_ref
from extract_racecard import HKJC_HORSE_ID_RE


def _keys(obj, names):
    if not isinstance(obj, dict) or set(obj) != set(names):
        raise ValueError('invalid_schema_or_unexpected_data')


def _number(x):
    if not isinstance(x, str) or not re.fullmatch(r'[1-9][0-9]*', x):
        raise ValueError('invalid_number')
    return x


def _time(value, day):
    if not isinstance(value, str):
        raise ValueError('invalid_time')
    result = stage.timestamp(value)
    if result.astimezone(stage.HK).date().isoformat() != day:
        raise ValueError('wrong_date')
    return result


def _name(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError('missing_name')
    value = stage.normalize_horse_name(name)
    if not value:
        raise ValueError('missing_name')
    return value


def _roster(runners):
    if not isinstance(runners, list) or len(runners) < 2:
        raise ValueError('missing_roster')
    result, names, codes = {}, set(), set()
    for item in runners:
        if not isinstance(item, dict) or item.get('status') != 'active':
            raise ValueError('withdrawal_reserve_or_unknown')
        _keys(item, ('number', 'name', 'status', 'horse_code', 'hkjc_horse_id'))
        number = _number(item['number'])
        name = _name(item['name'])
        code, horse_id = item['horse_code'], item['hkjc_horse_id']
        if (not isinstance(horse_id, str) or not horse_id.isascii()
                or not HKJC_HORSE_ID_RE.fullmatch(horse_id) or horse_id != horse_id.upper()
                or horse_id.rsplit('_', 1)[1] != code):
            raise ValueError('invalid_official_identity')
        printed = re.findall(r'[（(]([A-Za-z][0-9]{3})[)）]', item['name'])
        if printed and printed != [code]:
            raise ValueError('conflicting_printed_code')
        if number in result or name in names or code in codes:
            raise ValueError('duplicate_identity')
        names.add(name)
        codes.add(code)
        result[number] = (name, code, horse_id)
    return result


def diagnose(*, day, venue, meeting_ref, schedule, model, before, quote, after, as_of, max_pool_age_seconds, provenance):
    """Compare full-day data; each source is a caller-provided in-memory dict.

    meeting_ref: independently checked {day,venue,id} from caller.
    schedule: race string -> aware ISO start; model: {day,venue,sealed_at,
    races: {race: [{number,name,status,horse_code,hkjc_horse_id}, ...]}}; before/after: {day,venue,
    races: {race:{captured_at,runners:[...]}}}; quote: {day,venue,captured_at,
    races:{race:{meeting_id,venue,win_updated_at,place_updated_at,win_status,place_status,
    pre_race,scratched,runners:{number:{win,place}}}}}.

    `provenance` consists of explicit caller attestations, not independent
    verification; callers must externally authenticate and bind each document.
    """
    if not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        raise ValueError('invalid_day')
    date.fromisoformat(day)
    if not isinstance(venue,str) or not venue.strip():
        raise ValueError('invalid_venue')
    meeting_id = validate_meeting_ref(meeting_ref, day=day, venue=venue)
    _keys(provenance, ('meeting_ref_checked','model_seal_checked','schedule_checked','before_source_checked','after_source_checked','quote_source_checked','unique_quote_time'))
    if any(v is not True for v in provenance.values()):
        raise ValueError('unverified_provenance')
    if (type(max_pool_age_seconds) not in (float, int) or not math.isfinite(max_pool_age_seconds)
            or max_pool_age_seconds < 0):
        raise ValueError('invalid_max_pool_age')
    if not isinstance(schedule, dict) or not schedule:
        raise ValueError('missing_schedule')
    for race in schedule:
        _number(race)
    if set(map(int,schedule)) != set(range(1,len(schedule)+1)):
        raise ValueError('incomplete_schedule')
    _keys(model, ('day','venue','sealed_at','races'))
    _keys(before, ('day','venue','races'))
    _keys(after, ('day','venue','races'))
    _keys(quote, ('day','venue','captured_at','races'))
    for source in (model,before,after,quote):
        if source['day'] != day or source['venue'] != venue:
            raise ValueError('meeting_mismatch')
        if not isinstance(source['races'],dict) or set(source['races']) != set(schedule):
            raise ValueError('race_inventory_mismatch')
    now = _time(as_of, day)
    quote_time = _time(quote['captured_at'], day)
    sealed = _time(model['sealed_at'],day)
    first = min(_time(x,day) for x in schedule.values())
    if not sealed <= quote_time <= now < first:
        raise ValueError('invalid_common_timing')
    seen_names, seen_codes = set(), set()
    runner_count = 0
    for race in sorted(schedule,key=int):
        early, late = before['races'][race], after['races'][race]
        _keys(early,('captured_at','runners'));_keys(late,('captured_at','runners'))
        t0, t1 = _time(early['captured_at'],day), _time(late['captured_at'],day)
        if not sealed <= t0 < quote_time < t1 <= now:
            raise ValueError('lineups_do_not_bracket_quote')
        source, prior, subsequent = _roster(model['races'][race]), _roster(early['runners']), _roster(late['runners'])
        if source != prior or prior != subsequent:
            raise ValueError('roster_changed')
        for name, code, _ in source.values():
            if name in seen_names or code in seen_codes:
                raise ValueError('duplicate_meeting_identity')
            seen_names.add(name)
            seen_codes.add(code)
        runner_count += len(source)
        pool=quote['races'][race]
        _keys(pool,('meeting_id','venue','win_updated_at','place_updated_at','win_status','place_status','pre_race','scratched','runners'))
        if pool['meeting_id'] != meeting_id or pool['venue'] != venue:
            raise ValueError('pool_meeting_mismatch')
        if pool['pre_race'] is not True or pool['win_status'] != 'START_SELL' or pool['place_status'] != 'START_SELL':
            raise ValueError('pool_not_selling')
        if pool['scratched'] != []:
            raise ValueError('withdrawal_reserve_or_unknown')
        for market in ('win','place'):
            updated = _time(pool[market+'_updated_at'],day)
            if updated < t0 or updated > quote_time or (quote_time-updated).total_seconds() > max_pool_age_seconds:
                raise ValueError('pool_time_invalid_or_stale')
        book = pool['runners']
        if not isinstance(book,dict) or set(book) != set(source):
            raise ValueError('quote_roster_mismatch')
        for price in book.values():
            _keys(price,('win','place'))
            if not stage.valid_price(price['win']) or not stage.valid_price(price['place']):
                raise ValueError('missing_or_invalid_prices')
    return {'status':'consistent_conditional_on_caller_sources','race_count':len(schedule),
            'runner_count':runner_count,'number_only_quote':True,
            'limitations':['caller_asserted_provenance_not_independently_verified',
                           'no_independent_clock_witness','no_proof_of_no_change_between_observations',
                           'not_a_forward_or_betting_signal']}
