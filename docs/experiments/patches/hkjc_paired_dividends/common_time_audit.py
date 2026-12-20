"""Read-only single-meeting, single-time coverage; never outputs selections."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto'),
                str(ROOT / '.agents/skills/shared_wong_choi')]
import hkjc_benter_stage2 as stage
from learning_racing_time import sealed_race_times

MEETING = '2026-12-20_ShaTin'
MAX_BYTES = 32 * 1024 * 1024


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('missing_or_linked_file')
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('oversized_file')
    return raw


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _snapshot(path):
    raw = _read(path / 'manifest.json')
    m = _json(raw)
    if (m.get('immutable_prediction_snapshot') is not True or m.get('meeting') != MEETING
            or m.get('platform') != 'hkjc'):
        raise ValueError('invalid_manifest_identity')
    created = stage.timestamp(m['created_at'])
    mapping = {}
    for entry in m['files']:
        name, sha = entry['name'], entry['sha256']
        if name in mapping:
            raise ValueError('duplicate_manifest_file')
        mapping[name] = sha
    times = _read(path / 'Race_Start_Times.sealed.json')
    if _sha(times) != mapping.get('Race_Start_Times.sealed.json'):
        raise ValueError('time_hash_mismatch')
    races = _json(times).get('races')
    if not isinstance(races, dict) or not races or any(not str(k).isdigit() for k in races):
        raise ValueError('invalid_race_schedule')
    starts = {}
    for key in races:
        pair = sealed_race_times(times, m['created_at'], int(key))
        if pair is None:
            raise ValueError('invalid_sealed_time')
        starts[str(int(key))] = pair[0]
    if len(starts) != len(races):
        raise ValueError('duplicate_race_number')
    return {'path': path, 'created': created, 'manifest_hash': _sha(raw),
            'mapping': mapping, 'starts': starts, 'times_hash': _sha(times)}


def audit(meeting, *, as_of):
    meeting = Path(meeting)
    if not meeting.is_absolute() or meeting.name != MEETING or meeting.is_symlink():
        raise ValueError('only_current_meeting_allowed')
    at = stage.timestamp(as_of)
    if at > datetime.now(timezone.utc):
        raise ValueError('future_as_of')
    if at.astimezone(stage.HK).date().isoformat() != '2026-12-20':
        raise ValueError('as_of_not_meeting_day')
    root = meeting / 'Prediction_Snapshots'
    if root.is_symlink() or not root.is_dir():
        raise ValueError('missing_snapshot_directory')
    candidates, invalid = [], 0
    for folder in sorted(root.iterdir()):
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            item = _snapshot(folder)
            if item['created'] <= at:
                candidates.append(item)
        except (ValueError, KeyError, TypeError, OSError):
            invalid += 1
    if invalid:
        raise ValueError('invalid_scoring_snapshot')
    if not candidates:
        raise ValueError('no_valid_scoring_snapshot')
    candidates.sort(key=lambda x: x['created'])
    if len({x['created'] for x in candidates}) != len(candidates):
        raise ValueError('duplicate_scoring_time')
    reference = candidates[-1]
    if any(x['starts'] != reference['starts'] for x in candidates):
        raise ValueError('conflicting_sealed_schedule')
    first = min(reference['starts'].values())
    if at >= first:
        raise ValueError('as_of_not_before_first_start')
    raw = _read(meeting / 'HKJC_Odds_History.json')
    history = _json(raw)
    stage.validate_history(history, '2026-12-20', 'ShaTin')
    quotes = []
    for quote in history['snapshots']:
        try:
            stamp = stage.timestamp(quote['captured_at'])
        except (ValueError, KeyError, TypeError):
            continue
        if stamp.astimezone(stage.HK).date().isoformat() == '2026-12-20' and stamp <= at and stamp < first:
            quotes.append((stamp, quote))
    if not quotes:
        raise ValueError('no_common_quote')
    if len({stamp for stamp, _ in quotes}) != len(quotes):
        raise ValueError('duplicate_quote_time')
    latest = max(item[0] for item in quotes)
    selected = [q for stamp, q in quotes if stamp == latest]
    if len(selected) != 1:
        raise ValueError('duplicate_quote_time')
    quote = selected[0]
    eligible = [x for x in candidates if x['created'] <= latest]
    if not eligible:
        raise ValueError('no_scoring_before_quote')
    scoring = eligible[-1]
    if scoring['starts'] != reference['starts']:
        raise ValueError('conflicting_sealed_schedule')
    reasons, counts = Counter(), Counter()
    for race in scoring['starts']:
        counts['scheduled_races'] += 1
        try:
            name = f'Race_{race}_Logic.json'
            logic_raw = _read(scoring['path'] / name)
            if _sha(logic_raw) != scoring['mapping'].get(name):
                raise ValueError('logic_hash_mismatch')
            horses = _json(logic_raw).get('horses')
            if not isinstance(horses, dict) or len(horses) < 2:
                raise ValueError('invalid_scoring_field')
            score = {}
            for number, horse in horses.items():
                if not str(number).isdigit() or not isinstance(horse, dict):
                    raise ValueError('invalid_scoring_field')
                ability = (horse.get('python_auto') or {}).get('ability_score_raw')
                if type(ability) not in (int, float) or not math.isfinite(ability):
                    raise ValueError('missing_scoring_ability')
                score[str(int(number))] = horse
            if len(score) != len(horses):
                raise ValueError('duplicate_runner_identity')
            pool = quote['races'][race]
            if not isinstance(pool, dict) or pool.get('pre_race') is not True or pool.get('win_status') != 'START_SELL' or pool.get('place_status') != 'START_SELL':
                raise ValueError('pool_not_selling')
            if not isinstance(pool.get('scratched'), list):
                raise ValueError('unknown_scratches')
            if pool['scratched']:
                raise ValueError('scratches_present')
            runners = pool.get('runners')
            if not isinstance(runners, dict) or set(score) != set(runners):
                raise ValueError('runner_number_mismatch')
            if any(not isinstance(v, dict) or not stage.valid_price(v.get('win')) or not stage.valid_price(v.get('place')) for v in runners.values()):
                raise ValueError('missing_or_invalid_prices')
            verified = True
            for number, horse in score.items():
                a, b = horse.get('horse_name'), runners[number].get('name')
                if not isinstance(a, str) or not a.strip() or not isinstance(b, str) or not b.strip():
                    verified = False
                    continue
                if stage.normalize_horse_name(a) != stage.normalize_horse_name(b):
                    raise ValueError('runner_name_mismatch')
            counts['number_price_complete_races'] += 1
            counts['number_price_complete_runners'] += len(score)
            if verified:
                counts['name_verified_races'] += 1
            else:
                reasons['name_unavailable'] += 1
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            known = {'logic_hash_mismatch', 'invalid_scoring_field', 'missing_scoring_ability',
                     'duplicate_runner_identity', 'pool_not_selling', 'scratches_present', 'unknown_scratches',
                     'runner_number_mismatch', 'missing_or_invalid_prices', 'runner_name_mismatch'}
            reasons[str(exc) if isinstance(exc, ValueError) and str(exc) in known else 'unavailable_or_invalid_race'] += 1
    return {'scope': 'current_meeting_read_only_coverage', 'as_of': at.isoformat(),
            'first_start': first.isoformat(), 'scoring_at': scoring['created'].isoformat(),
            'quote_at': latest.isoformat(), 'invalid_snapshot_count': invalid,
            'counts': dict(sorted(counts.items())), 'reasons': dict(sorted(reasons.items())),
            'sha256': {'manifest': scoring['manifest_hash'], 'sealed_times': scoring['times_hash'],
                       'odds_history': _sha(raw), 'common_quote': stage.quote_digest(quote)},
            'limitations': ['no_independent_historical_clock_witness', 'prices_can_change',
                            'not_a_bet_or_profit_analysis', 'multi_leg_market_not_verified']}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--meeting', required=True)
    parser.add_argument('--as-of', required=True)
    args = parser.parse_args()
    try:
        result = audit(args.meeting, as_of=args.as_of)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        allowed = {'only_current_meeting_allowed', 'future_as_of', 'as_of_not_meeting_day',
                   'missing_snapshot_directory', 'no_valid_scoring_snapshot', 'invalid_scoring_snapshot', 'duplicate_scoring_time',
                   'as_of_not_before_first_start', 'no_common_quote', 'duplicate_quote_time',
                   'no_scoring_before_quote', 'conflicting_sealed_schedule'}
        reason = str(exc) if isinstance(exc, ValueError) and str(exc) in allowed else 'invalid_or_unavailable_source'
        print(json.dumps({'status': 'unavailable', 'reason': reason}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
