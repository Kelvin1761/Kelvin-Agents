"""HKJC Benter stage 2 shadow, independent of the scoring engine."""
from __future__ import annotations

import hashlib
import json
import logging
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from hkjc_result_position import result_position, is_dead_heat, normalize_horse_name, is_confirmed_race, is_unsealed_withdrawal, is_numbered_withdrawal, settlement_conflict

HK = ZoneInfo("Asia/Hong_Kong")
WIN_CODE_VERSION = 'hkjc-win-code-v2'
POST_TIME_SWITCH_DAY = '2026-12-31'  # I529：官方推遲開跑就用最後時間，唔再成場剔
HKJC_WIN_V2_SWITCH_DAY = '2026-12-20'
SCRATCH_CODES = frozenset({'WV', 'WV-A', 'WX', 'WX-A', 'SCR'})


def result_status(pos: str) -> str:
    code = str(pos).strip().upper()
    if code in SCRATCH_CODES:
        return 'scratched'
    if str(pos).strip().isdigit() and int(str(pos).strip()) > 0:
        return 'finished'
    return 'unknown'


class UnsettledRace(ValueError):
    """No official winner yet; retry without recording a permanent event."""


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None:
        raise ValueError('timestamp requires a timezone')
    return parsed


def quote_digest(snapshot: dict) -> str:
    # A bad price in one pool must not prevent the other pool being sealed.
    # Python's JSON reader accepts NaN/Infinity; preserve them in the digest.
    body = json.dumps(snapshot, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), allow_nan=True).encode('utf-8')
    return hashlib.sha256(body).hexdigest()


def validate_history(history: dict, day: str, venue: str) -> None:
    if (not isinstance(history, dict) or history.get('platform') != 'hkjc'
            or history.get('source') != 'bet.hkjc.com GraphQL sp4e_racing_pmPool (WIN, PLA)'
            or history.get('date') != day or history.get('venue') != venue
            or not isinstance(history.get('snapshots'), list)):
        raise ValueError('odds history metadata mismatch')


def select_quote(history: dict, race: int, start: datetime, *, cutoff: datetime | None = None) -> dict | None:
    """Last unambiguous official WIN snapshot at or before T-10.

    The caller must establish the identity and provenance of the start time
    and the history document before using this result.
    """
    if start.utcoffset() is None:
        raise ValueError('start requires a timezone')
    if cutoff is not None and cutoff.utcoffset() is None:
        raise ValueError('cutoff requires a timezone')
    limit = min(start - timedelta(minutes=10), cutoff) if cutoff is not None else start - timedelta(minutes=10)
    candidates = []
    for snapshot in history.get('snapshots', []):
        try:
            at = timestamp(snapshot['captured_at'])
            pool = snapshot['races'][str(race)]
            if (at.astimezone(HK).date() == start.astimezone(HK).date() and
                    start - timedelta(hours=6) < at <= limit and
                    pool.get('pre_race') is True and pool.get('win_status') == 'START_SELL'):
                candidates.append((at, snapshot, pool))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if not candidates:
        return None
    latest = max(item[0] for item in candidates)
    chosen = [item for item in candidates if item[0] == latest]
    if len(chosen) != 1:
        raise ValueError('ambiguous latest quote')
    _, snapshot, pool = chosen[0]
    return {'captured_at': snapshot['captured_at'], 'sha256': quote_digest(snapshot),
            'pool': pool}


def select_scoring_snapshot(snapshots, quote):
    """Select the latest verified scoring snapshot no later than the quote."""
    if not quote:
        return None
    at = timestamp(quote['captured_at'])
    eligible = [item for item in snapshots if item[0] <= at]
    return max(eligible, key=lambda item: item[0]) if eligible else None


def valid_price(price) -> bool:
    """Shared HKJC WIN/PLA price boundary, including missing values."""
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        return False
    try:
        return math.isfinite(price) and 1 < price < 999
    except OverflowError:
        return False


def market_probs(pool: dict, runners: list[str]) -> dict[str, float]:
    """HKJC market_ruler convention: normalize reciprocals of WIN prices."""
    if len(runners) < 2 or len(set(runners)) != len(runners):
        raise ValueError('invalid runner field')
    quotes = pool.get('runners')
    if not isinstance(quotes, dict) or set(quotes) != set(runners):
        raise ValueError('missing_or_invalid_win_price')
    inverse = []
    for runner in runners:
        entry = quotes[runner]
        price = entry.get('win') if isinstance(entry, dict) else None
        if not valid_price(price):
            raise ValueError('missing_or_invalid_win_price')
        inverse.append(1.0 / price)
    total = sum(inverse)
    return dict(zip(runners, (x / total for x in inverse)))


def combine(f: dict[str, float], pi: dict[str, float], alpha: float, beta: float) -> dict[str, float]:
    if len(f) < 2 or set(f) != set(pi) or not all(math.isfinite(x) for x in (alpha, beta)):
        raise ValueError('invalid probabilities or coefficients')
    if any(not math.isfinite(x) or x <= 0 for x in (*f.values(), *pi.values())):
        raise ValueError('probabilities must be positive and finite')
    if alpha == 0 and beta == 1:  # warmup：p 就係 π，避免浮點誤差製造假優勢（Astra r4）
        return dict(pi)
    logits = [alpha * math.log(f[n]) + beta * math.log(pi[n]) for n in pi]
    weights = [math.exp(x - max(logits)) for x in logits]
    total = sum(weights)
    return dict(zip(pi, (x / total for x in weights)))


def coefficients(history: list[dict], prior_days: list[str], target_day: str) -> dict:
    """Use only strictly earlier days; refit after 20 and every 7 days."""
    target = date.fromisoformat(target_day)
    days = sorted(set(prior_days))
    if any(date.fromisoformat(day) >= target for day in days):
        raise ValueError('calendar must be strictly prior')
    if len(days) < 20:
        return {'alpha': 0.0, 'beta': 1.0, 'version': 'warmup', 'fit_until': None}
    count = 20 + ((len(days) - 20) // 7) * 7
    fit_until = days[count - 1]
    train = [r for r in history if r['day'] in days[:count]]
    if len({r['day'] for r in train}) < 20:
        return {'alpha': 0.0, 'beta': 1.0, 'version': 'insufficient_fit', 'fit_until': fit_until}
    from scipy.optimize import minimize
    def loss(x):
        return -sum(math.log(combine(r['f'], r['pi'], float(x[0]), float(x[1]))[r['winner']]) for r in train)
    result = minimize(loss, [0.0, 1.0], method='BFGS')
    if not result.success or not all(math.isfinite(float(x)) for x in result.x):
        raise ValueError('MLE did not converge')
    return {'alpha': float(result.x[0]), 'beta': float(result.x[1]),
            'version': f'mle-{fit_until}', 'fit_until': fit_until}


def verify_quote(history_path: Path, race: int, start: datetime, captured_at: str, sha256: str, *, venue: str | None = None) -> dict:
    """Re-read original history; reject a false digest, timestamp, or cutoff."""
    at = timestamp(captured_at)
    if (at.astimezone(HK).date() != start.astimezone(HK).date() or
            not start - timedelta(hours=6) < at <= start - timedelta(minutes=10)):
        raise ValueError('quote outside cutoff')
    history = json.loads(Path(history_path).read_bytes())
    if venue is not None:
        validate_history(history, start.astimezone(HK).date().isoformat(), venue)
    quote = select_quote(history, race, start)
    if quote is None or quote['captured_at'] != captured_at or quote['sha256'] != sha256:
        raise ValueError('quote evidence does not match')
    return quote


def model_probabilities(model, races: list[dict], target_day: str, model_id: str,
                        abilities: dict[str, float]) -> dict[str, float]:
    """Only same-contract races strictly before the target can calibrate f."""
    date.fromisoformat(target_day)
    current = model.current_model_races(races, 'hkjc', model_id, None)
    params = model.params_before(current, target_day, 'hkjc')
    if params.get('status') != 'ok' or params.get('n_days', 0) < 20:
        raise ValueError('insufficient same-model training days')
    if not params.get('fit_until') or params['fit_until'] >= target_day:
        raise ValueError('invalid training cutoff')
    if len(abilities) < 2 or any(not math.isfinite(float(v)) for v in abilities.values()):
        raise ValueError('invalid ability scores')
    probs = model.win_probs(list(abilities.values()), params['beta_win'])
    return dict(zip(abilities, map(float, probs)))


class DeadHeatWinner(ValueError):
    """Officially confirmed dead heat for first; a single-winner rule cannot score it."""


def match_result(runners: dict[str, str], results: list[dict]) -> str | None:
    """Validate the complete field; return None for an official scratch."""
    if len(runners) < 2 or any(not str(n).isdigit() or not isinstance(name, str) or not name.strip()
                               for n, name in runners.items()):
        raise ValueError('invalid runner identities')
    matched = {}
    for row in results:
        number, name, status = str(row.get('number', '')), row.get('name'), row.get('status')
        if status not in ('finished', 'scratched'):
            raise ValueError('unknown runner status')
        if number in matched or number not in runners or not isinstance(name, str) or normalize_horse_name(name) != normalize_horse_name(runners[number]):
            raise ValueError('runner identity mismatch')
        matched[number] = row
    if set(matched) != set(runners):
        raise ValueError('runner field changed')
    winners = [n for n, row in matched.items() if row.get('placing') == 1]
    if len(winners) == 1 and matched[winners[0]].get('dead_heat') is True:
        raise ValueError('incomplete dead heat')
    if not winners and any(r['status'] == 'scratched' for r in matched.values()):
        raise UnsettledRace('missing winner')
    if len(winners) > 1 and all(matched[n].get('dead_heat') is True for n in winners):
        raise DeadHeatWinner('dead_heat_winner')
    if len(winners) != 1:
        raise ValueError('missing or ambiguous winner')
    if any(r['status'] == 'scratched' for r in matched.values()):
        return None
    return winners[0]


def official_result_file(root, day, venue):
    """Select exactly one official result file for a valid meeting identity."""
    if (not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
            or not isinstance(venue, str) or not venue or '/' in venue
            or '\\' in venue or '..' in venue):
        raise ValueError('settle_error: invalid meeting identity')
    files = sorted((Path(root) / f'{day}_{venue}').glob('*全日賽果.json'))
    if len(files) != 1:
        raise ValueError('settle_error: missing or ambiguous official results')
    return files[0]


def official_rows(race, sealed_names):
    """Normalise one official race once for settlement and later verification."""
    normalized = []
    for row in race.get('results', []):
        if is_unsealed_withdrawal(row, sealed_names):
            continue
        pos = str(row.get('pos', '')).strip()
        placing = result_position(pos)
        normalized.append({'number': str(row.get('horse_no', '')).strip(),
                           'name': row.get('horse_name'),
                           'status': 'finished' if placing is not None else (
                               'scratched' if is_numbered_withdrawal(row) else result_status(pos)),
                           'placing': placing,
                           'dead_heat': is_dead_heat(pos)})
    return normalized


def official_field(root, seal):
    """Re-read one confirmed race and the distinct identities in its seal."""
    day, venue, number = seal['date'], seal['venue'], seal['race']
    race = json.loads(official_result_file(root, day, venue).read_text(encoding='utf-8')).get(str(number))
    return confirmed_field(race, seal)


def confirmed_field(race, seal):
    if not is_confirmed_race(race, seal['date'], seal['venue'], seal['race']):
        raise ValueError('unconfirmed official race')
    names = {str(x['no']): x['name'] for x in seal['runners']}
    if len(names) != len(seal['runners']):
        raise ValueError('settle_error: duplicate sealed runners')
    return names, official_rows(race, names.values())


def verify_dead_heat(root, seal):
    """True only if the official file still proves a full-field dead heat for first."""
    try:
        match_result(*official_field(root, seal))
    except DeadHeatWinner:
        return True
    except (KeyError, TypeError, ValueError):
        return False
    return False


def verified_scratch_void(root, events, prefix=''):
    """An old error is resolved only by a single subsequent, independently verified void."""
    kinds = {prefix + kind for kind in ('seal', 'result', 'void', 'settle_error')}
    relevant = [r for r in events if r.get('kind') in kinds]
    seals = [r for r in relevant if r['kind'] == prefix + 'seal']
    decisions = [r for r in relevant if r['kind'] in (prefix + 'void', prefix + 'result')]
    if (len(seals) != 1 or len(decisions) != 1 or relevant[-1] is not decisions[0]
            or decisions[0]['kind'] != prefix + 'void' or decisions[0].get('reason') != 'scratched_after_seal'):
        return False
    try:
        names, rows = official_field(root, seals[0])
        if prefix == 'place_':
            from hkjc_benter_place import match_result as match_place
            return (all(r.get('arm') == 'hkjc_pla_t10' for r in relevant)
                    and match_place(names, rows, seals[0]['k']) is None)
        return match_result(names, rows) is None
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return False


def verify_win_settlement(root, seal, result):
    """Re-read the official meeting and reject ambiguous or inconsistent wins."""
    names, normalized = official_field(root, seal)
    if sum(row['placing'] == 1 for row in normalized) > 1:
        raise ValueError('settle_error: dead_heat_winner')
    winner = match_result(names, normalized)
    if winner is None:
        raise ValueError('settle_error: official scratch')
    if (str(result['winner_no']) != winner or
            normalize_horse_name(result['winner_name']) != normalize_horse_name(names[winner])):
        raise ValueError('official_mismatch: recorded winner differs from official result')
    return winner


def append_once(path: Path, record: dict) -> bool:
    """Append a keyed immutable record once; conflicting retries fail closed."""
    import fcntl
    import os
    key = tuple(record.get(k) for k in ('day', 'meeting', 'race'))
    if any(v is None or v == '' for v in key):
        raise ValueError('missing record identity')
    date.fromisoformat(str(key[0]))
    line = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+', encoding='utf-8') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            handle.seek(0)
            found = []
            for raw in handle:
                if not raw.strip():
                    continue
                old = json.loads(raw)
                if tuple(old.get(k) for k in ('day', 'meeting', 'race')) == key:
                    found.append(old)
            if found:
                if len(found) != 1 or found[0] != record:
                    raise ValueError('conflicting sealed record')
                return False
            handle.seek(0, os.SEEK_END)
            handle.write(line + '\n')
            handle.flush()
            os.fsync(handle.fileno())
            return True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _read_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding='utf-8') as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _append_event(path: Path, record: dict) -> bool:
    import fcntl
    import os
    key = tuple(str(record[k]) for k in ('date', 'venue', 'race', 'kind'))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+', encoding='utf-8') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            handle.seek(0)
            duplicate = False
            for line in handle:
                if line.strip():
                    old = json.loads(line)
                    old_key = tuple(str(old.get(k)) for k in ('date', 'venue', 'race', 'kind'))
                    if old_key == key:
                        duplicate = True
                    elif (key[3].endswith('settle_error') and old_key[:3] == key[:3]
                          and (old_key[3] == key[3].replace('settle_error', 'result')
                               or old_key[3] == key[3].replace('settle_error', 'void'))):
                        # 已有結果或者平頭剔出之後再出錯＝新事件，一定要記低，唔可以當舊錯誤去重。
                        duplicate = False
            if duplicate:
                return False
            handle.seek(0, os.SEEK_END)
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n')
            handle.flush()
            os.fsync(handle.fileno())
            return True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def fit_alpha_beta(records: list[dict], target_day: str, model_version: str, root: Path,
                   code_version=WIN_CODE_VERSION) -> dict:
    date.fromisoformat(target_day)
    keys = {(r['date'], r['venue'], str(r['race'])) for r in records
            if r.get('kind') in ('void', 'settle_error')}
    conflicts = {key for key in keys if settlement_conflict(
        [r for r in records if (r.get('date'), r.get('venue'), str(r.get('race'))) == key])}
    results = {(r['date'], r['venue'], str(r['race'])): r for r in records
               if r.get('kind') == 'result' and r.get('date', '') < target_day
               and (r['date'], r['venue'], str(r['race'])) not in conflicts}
    train = []
    for row in records:
        if (row.get('kind') != 'seal' or row.get('model_version') != model_version
                or row.get('code_version') != code_version or row.get('date', '') >= target_day
                or (code_version == WIN_CODE_VERSION and row.get('date', '') < HKJC_WIN_V2_SWITCH_DAY)):
            continue
        result = results.get((row['date'], row['venue'], str(row['race'])))
        if not result:
            continue
        try:
            winner = verify_win_settlement(root, row, result)
            runners = row['runners']
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logging.getLogger(__name__).warning('WIN fit rejected %s %s R%s: %s',
                                               row.get('date'), row.get('venue'), row.get('race'), exc)
            continue
        train.append({'day': row['date'], 'winner': winner,
                      'f': {str(x['no']): x['f'] for x in runners},
                      'pi': {str(x['no']): x['pi'] for x in runners}})
    if len({r['day'] for r in train}) < 20:
        return {'alpha': 0.0, 'beta': 1.0, 'calibration': 'warmup'}
    from scipy.optimize import minimize
    def loss(x):
        return -sum(math.log(combine(r['f'], r['pi'], float(x[0]), float(x[1]))[r['winner']]) for r in train)
    result = minimize(loss, [0.0, 1.0], method='BFGS')
    if not result.success or not all(math.isfinite(float(x)) for x in result.x):
        raise ValueError('MLE did not converge')
    return {'alpha': float(result.x[0]), 'beta': float(result.x[1]), 'calibration': 'mle'}


def compute_stage2(arm, meeting, race, cutoff):
    """Compute WIN from supplied evidence; never write or discover files."""
    if arm != 'hkjc_win_t10':
        raise ValueError('invalid arm')
    scored = race['scored']
    model_version = meeting['model_version']
    if len(scored) < 2 or any(x['model_id'] != model_version or not x['name'] for x in scored.values()):
        raise ValueError('invalid model field or version')
    names = {str(n): x['name'] for n, x in scored.items()}
    if len(set(names.values())) != len(names):
        raise ValueError('duplicate names')
    try:
        f = model_probabilities(meeting['model'], meeting['prior'], meeting['day'], model_version,
                                {str(n): x['ability'] for n, x in scored.items()})
    except ValueError as exc:
        if not meeting.get('allow_uncalibrated') or str(exc) != 'insufficient same-model training days':
            raise
        f = None
    quote = select_quote(meeting['history'], int(race['number']), race['post'], cutoff=cutoff)
    if quote is None or race['created'] > timestamp(quote['captured_at']):
        raise ValueError('no quote after snapshot and before cutoff')
    pi = market_probs(quote['pool'], list(names))
    coef = meeting['coef']
    p = (combine(f, pi, coef['alpha'], coef['beta']) if f is not None else
         dict(pi) if coef['alpha'] == 0 and coef['beta'] == 1 else None)
    return {'names': names, 'f': f, 'pi': pi, 'p': p, 'quote': quote}


def scoring_candidates(snapshot_root, *, as_of=None, conflicts=None):
    """Return verified T-10 candidates, using each race's latest sealed post time.

    ``conflicts``（可選 set）會收到因開跑時間有衝突而成場剔走嘅場號。
    """
    from learning_racing_time import sealed_race_times
    from wongchoi_paths import is_snapshot_staging_dir

    candidates, seen = {}, {}
    for manifest_path in sorted(snapshot_root.glob('*/manifest.json')) if snapshot_root else []:
        if is_snapshot_staging_dir(manifest_path.parent):
            continue
        try:
            manifest = json.loads(manifest_path.read_bytes())
            if manifest.get('immutable_prediction_snapshot') is not True:
                continue
            created = timestamp(manifest['created_at'])
            if as_of is not None and created > as_of:
                continue
            entries = {x['name']: x['sha256'] for x in manifest['files']}
            raw = (manifest_path.parent / 'Race_Start_Times.sealed.json').read_bytes()
            if hashlib.sha256(raw).hexdigest() != entries['Race_Start_Times.sealed.json']:
                continue
            # 開跑時間證據唔靠評分檔：冇嗰場評分檔嘅快照都可以證明官方改咗時間
            for key in json.loads(raw)['races']:
                times = sealed_race_times(raw, manifest['created_at'], int(key))
                if times:
                    seen.setdefault(int(key), []).append((created, times[0]))
            for logic in manifest_path.parent.glob('Race_*_Logic.json'):
                number = int(logic.name.split('_')[1])
                logic_bytes = logic.read_bytes()
                if hashlib.sha256(logic_bytes).hexdigest() != entries[logic.name]:
                    continue
                times = sealed_race_times(raw, manifest['created_at'], number)
                if not times or created > times[0] - timedelta(minutes=10):
                    continue
                candidates.setdefault(number, []).append((created, times[0], logic, manifest_path, logic_bytes))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    kept = resolve_post_times(candidates, seen)
    if conflicts is not None:
        conflicts.update(candidates.keys() - kept.keys())
    return kept


def resolve_post_times(candidates, seen):
    """每場揀一個開跑時間，只留寫住嗰個時間嘅快照，咁時間同證據一定係同一份。

    ``seen`` 係全部驗證過嘅（建立時間, 開跑時間），包括過咗截點、唔可以用嚟評分嘅快照。
    由 POST_TIME_SWITCH_DAY 起只接受官方一路推遲：用截點前最後嘅時間。任何一張將時間改早、
    或者同一刻有兩個時間，就成場剔，免得用咗已經過時嘅截點。之前嘅賽日照舊規則，唔補封舊場。
    """
    kept = {}
    for number, rows in candidates.items():
        times = {row[1] for row in rows}
        if min(times).astimezone(HK).date().isoformat() < POST_TIME_SWITCH_DAY:
            if len(times) == 1:
                kept[number] = rows
            continue
        history = sorted(set(seen[number]))
        if any(b[1] < a[1] or (b[0] == a[0] and b[1] != a[1]) for a, b in zip(history, history[1:])):
            continue
        post = max(start for created, start in history if created <= start - timedelta(minutes=10))
        rows = [row for row in rows if row[1] == post]
        if rows:   # 最後時間嗰張冇評分檔：唔退返用舊時間
            kept[number] = rows
    return kept


def run_for_meeting(meeting_dir: Path, *, data_root: Path | None = None) -> dict:
    """Seal verified pre-race evidence, then settle against official results."""
    import sys
    root = Path(__file__).resolve().parents[4]
    for directory in (root, root / '.agents/skills/shared_wong_choi', root / '.agents/skills/shared_racing/scripts'):
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
    from wongchoi_paths import SnapshotArchiveOffline, prediction_snapshot_dir
    import model_probability as model

    meeting = Path(meeting_dir)
    day = date.fromisoformat(meeting.name[:10]).isoformat()
    venue = meeting.name[11:]
    output = (Path(data_root) if data_root is not None else model.default_root('hkjc')) / 'HKJC_Benter_Stage2.jsonl'
    report = {'sealed': 0, 'settled': 0, 'skipped': []}
    records = _read_records(output)
    try:
        snapshot_root = prediction_snapshot_dir(meeting, 'Prediction_Snapshots')
    except SnapshotArchiveOffline:
        snapshot_root = None
        report['skipped'].append({'reason': 'snapshot_offline'})
    conflicts = set()
    snapshot_candidates = scoring_candidates(snapshot_root, conflicts=conflicts)
    for number in sorted(conflicts):
        report['skipped'].append({'race': number, 'reason': 'conflicting_post_times'})
    races = {str(number): max(rows, key=lambda row: row[0])
             for number, rows in snapshot_candidates.items()}
    place_races = {str(number): rows for number, rows in snapshot_candidates.items()}
    if not races and snapshot_root is not None:
        report['skipped'].append({'reason': 'no_post_time'})
    existing = {(r.get('date'), r.get('venue'), str(r.get('race'))) for r in records if r.get('kind') == 'seal'}
    todo = [(n, data) for n, data in races.items() if (day, venue, n) not in existing and day >= HKJC_WIN_V2_SWITCH_DAY]
    if todo:
        try:
            history = json.loads((meeting / 'HKJC_Odds_History.json').read_text(encoding='utf-8'))
            validate_history(history, day, venue)
            model_version = model.model_id('hkjc')
            prior, _ = model.collect('hkjc', model.default_root('hkjc') if data_root is None else Path(data_root), until=day, fail_offline=True)
            prior = [r for r in prior if r['date'] < day]
            coef = fit_alpha_beta(records, day, model_version, output.parent)
        except (OSError, ValueError, KeyError, TypeError, SnapshotArchiveOffline) as exc:
            report['skipped'].append({'reason': 'inputs_unavailable', 'detail': str(exc)})
            todo = []
    for number, (_, post, _, _, _) in todo:
        try:
            quote = select_quote(history, int(number), post)
            selected = select_scoring_snapshot(snapshot_candidates[int(number)], quote)
            if selected is None:
                raise ValueError('no scoring snapshot before quote')
            created, post, logic, manifest_path, logic_bytes = selected
            scored = model._hkjc_logic_rows(logic.parent, int(number), verified_bytes=logic_bytes)
            computed = compute_stage2('hkjc_win_t10',
                {'model': model, 'model_version': model_version, 'prior': prior, 'day': day,
                 'history': history, 'coef': coef},
                {'scored': scored, 'number': number, 'post': post, 'created': created}, post - timedelta(minutes=10))
            names, f, pi, p, quote = (computed[k] for k in ('names', 'f', 'pi', 'p', 'quote'))
            row = {'kind': 'seal', 'date': day, 'venue': venue, 'race': int(number), 'model_version': model_version,
                   'code_version': WIN_CODE_VERSION,
                   'snapshot_path': str(logic.parent.resolve()), 'snapshot_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                   'snapshot_ts': created.isoformat(), 'post_time': post.isoformat(),
                   'quote_path': str((meeting / 'HKJC_Odds_History.json').resolve()), 'quote_sha256': quote['sha256'],
                   'quote_ts': quote['captured_at'], 'runners': [{'no': n, 'name': names[n], 'f': f[n], 'pi': pi[n], 'p': p[n]} for n in names], **coef}
            report['sealed'] += int(_append_event(output, row))
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            report['skipped'].append({'race': int(number), 'arm': 'hkjc_win_t10', 'reason': str(exc)})
    records = _read_records(output)
    if any(meeting.glob('*全日賽果.json')):
        try:
            results = json.loads(official_result_file(meeting.parent, day, venue).read_text(encoding='utf-8'))
            for seal in records:
                if seal.get('kind') != 'seal' or seal.get('date') != day or seal.get('venue') != venue:
                    continue
                number = str(seal['race'])
                race = results.get(number)
                if not race:
                    _append_event(output, {'kind': 'settle_error', 'date': day, 'venue': venue, 'race': int(number), 'reason': 'missing_race'})
                    report['skipped'].append({'race': int(number), 'reason': 'settle_error'})
                    continue
                event = {'date': day, 'venue': venue, 'race': int(number)}
                try:
                    names, normalized = confirmed_field(race, seal)
                    winner_no = match_result(names, normalized)
                    if any(r.get('kind') == 'void' and r.get('reason') == 'dead_heat_winner'
                           and all(str(r.get(k)) == str(v) for k, v in event.items()) for r in records):
                        # 官方由平頭改做單一冠軍：帳只加唔改，留紅燈等人手核實，唔當已結算。
                        raise ValueError('official_result_changed_after_dead_heat')
                    if winner_no is None:
                        _append_event(output, {'kind': 'void', **event, 'reason': 'scratched_after_seal'})
                        continue
                    winner_name = next(x['name'] for x in normalized if x['number'] == winner_no)
                except DeadHeatWinner as exc:
                    if is_confirmed_race(race, day, venue, number):
                        _append_event(output, {'kind': 'void', **event, 'reason': str(exc)})
                        report['skipped'].append({'race': int(number), 'reason': str(exc)})
                    else:
                        _append_event(output, {'kind': 'settle_error', **event, 'reason': 'missing or ambiguous winner'})
                        report['skipped'].append({'race': int(number), 'reason': 'settle_error'})
                    continue
                except UnsettledRace:
                    report['skipped'].append({'race': int(number), 'reason': 'unsettled'})
                    continue
                except (ValueError, TypeError, KeyError, AttributeError) as exc:
                    _append_event(output, {'kind': 'settle_error', **event, 'reason': str(exc)})
                    report['skipped'].append({'race': int(number), 'reason': 'settle_error'})
                    continue
                report['settled'] += int(_append_event(output, {'kind': 'result', **event, 'winner_no': winner_no, 'winner_name': winner_name}))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            report['skipped'].append({'reason': 'invalid_results', 'detail': str(exc)})
    import hkjc_benter_place
    hkjc_benter_place.run_for_meeting(meeting, day, venue, output, place_races, model, data_root, report=report)
    return report


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description='Inspect HKJC Benter meeting evidence')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--meeting', type=Path)
    group.add_argument('--backfill-from', type=date.fromisoformat, metavar='YYYY-MM-DD')
    parser.add_argument('--data-root', type=Path, help='HKJC data root (default: configured root)')
    args = parser.parse_args(argv)
    if args.meeting:
        result = run_for_meeting(args.meeting, data_root=args.data_root)
    else:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/shared_racing/scripts'))
        import model_probability as model
        root = args.data_root or model.default_root('hkjc')
        today = datetime.now(HK).date()
        meetings = []
        for meeting in root.glob('????-??-??_*'):
            try:
                day = date.fromisoformat(meeting.name[:10])
            except ValueError:
                continue
            if args.backfill_from <= day <= today and any(meeting.glob('*全日賽果.json')):
                meetings.append(meeting)
        result = {meeting.name: run_for_meeting(meeting, data_root=root) for meeting in sorted(meetings)}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
