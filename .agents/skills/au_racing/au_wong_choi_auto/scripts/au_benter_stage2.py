"""AU Benter stage 2 post-race shadow; predictions and results are separate."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_SHARED = Path(__file__).resolve().parents[3] / 'shared_racing' / 'scripts'
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
import devig
import model_probability
from engine_score import engine_races, engine_score, require_complete_delta
from au_recorder_book import RecorderBook



# 入位 arm 代碼版本：改計算邏輯就要升（tracker 混版本唔判，Astra r3）
CODE_VERSIONS = {'bf_place_t10': 'place-code-v1', 'sb_place_early': 'place-code-v2',
                 'sb_early': 'au-sb-win-code-v2'}
SYD = ZoneInfo('Australia/Sydney')
SB_V2_SWITCH_DAY = '2026-12-18'


def sb_training_identity_matches(row, arm, model_version):
    return bool(model_version and row.get('arm') == arm
                and row.get('code_version') == CODE_VERSIONS[arm]
                and row.get('day', '') >= SB_V2_SWITCH_DAY
                and row.get('model_version') == model_version)


def load_sb_evidence(path):
    """Read the odds document once; all hashes and values share these bytes."""
    raw = Path(path).read_bytes()
    document = json.loads(raw)
    if not isinstance(document, dict) or not isinstance(document.get('snapshots'), list):
        raise ValueError('invalid Sportsbet evidence')
    return {'path': str(path), 'document': document, 'sha256': hashlib.sha256(raw).hexdigest(),
            'bytes': len(raw)}


def select_sb_quote(evidence, *, race_start, meeting_day, now=None, diagnostic=None):
    """Select one unambiguous snapshot, before examining its race prices."""
    try:
        day = date.fromisoformat(meeting_day) if isinstance(meeting_day, str) else meeting_day
        if (not isinstance(race_start, datetime) or race_start.tzinfo is None
                or race_start.utcoffset() is None or race_start.astimezone(SYD).date() != day
                or (now is not None and (now.tzinfo is None or now.utcoffset() is None))):
            return None
        cutoff = datetime.combine(day, datetime.min.time(), SYD).replace(hour=10, minute=30)
        candidates = []
        invalid_clock = False
        for snapshot in evidence['document']['snapshots']:
            try:
                captured = _time(snapshot['captured_at'])
                if (captured.astimezone(SYD).date() == day and captured < cutoff
                        and captured <= race_start - timedelta(minutes=10)
                        and (now is None or captured <= now)):
                    candidates.append((captured, snapshot))
            except (ValueError, TypeError, KeyError, AttributeError):
                invalid_clock = True
        if diagnostic is not None:
            if invalid_clock or not evidence['document']['snapshots']:
                diagnostic['reason'] = 'no_unique_early_quote'
            elif not candidates:
                diagnostic['reason'] = 'no_eligible_early_quote'
        if not candidates:
            return None
        latest = max(t for t, _ in candidates)
        chosen = [s for t, s in candidates if t == latest]
        if len(chosen) != 1:
            return None
        snapshot = chosen[0]
        canonical = json.dumps({k: v for k, v in snapshot.items() if k != 'field'}, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        return {'captured_at': latest, 'races': snapshot.get('races'),
                'field': snapshot.get('field'),
                'sb_snapshot_sha256': hashlib.sha256(canonical).hexdigest()}
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return None


def sb_meeting_matches(evidence, day, venue):
    doc = evidence['document']
    return doc.get('date') == day and normalise_name(str(doc.get('venue') or '')) == normalise_name(venue)


def sb_field_issue(quote, race, rows):
    """Explain a rejected field only. Never remove scratched runners to manufacture a match."""
    races = quote.get('races')
    prices = races.get(str(race)) if isinstance(races, dict) else None
    if not isinstance(prices, dict) or not prices:
        return 'invalid_prices'
    scored = {str(row['horse_no']) for row in rows}
    if scored == prices.keys():
        return None
    fields = quote.get('field')
    field = fields.get(str(race)) if isinstance(fields, dict) else None
    if isinstance(field, dict):
        declared, scratched = field.get('runners'), field.get('scratched')
        if all(isinstance(items, list) and all(type(n) is int and n > 0 for n in items)
               and len(set(items)) == len(items) for items in (declared, scratched)):
            declared, scratched = set(map(str, declared)), set(map(str, scratched))
            if (scratched <= declared and declared - scratched == prices.keys()
                    and prices.keys() < scored <= declared):
                return 'scratched_field_mismatch'
    return 'runner_mismatch'


def select_sb_race_score(disk, cutoff, race, start, evidence, day, venue, *, now=None, check_field=False):
    """Use the same quote and scoring cutoff for both arms and the timing audit."""
    if evidence is None:
        return None, 'missing_odds_file'
    if not sb_meeting_matches(evidence, day, venue):
        return None, 'odds_meeting_mismatch'
    diagnostic = {}
    quote = select_sb_quote(evidence, race_start=start, meeting_day=day, now=now, diagnostic=diagnostic)
    if quote is None:
        return None, diagnostic.get('reason', 'no_unique_early_quote')
    at = quote['captured_at']
    selected = _select_race_snapshot(disk, race, min(at, start - timedelta(minutes=10)), strict_lt=cutoff)
    if selected:
        issue = sb_field_issue(quote, race, selected[1]) if check_field else None
        return selected, issue or 'timing_match_only'
    if diagnostic:
        return None, diagnostic['reason']
    times = [created for created, rows in disk.values() if race in rows]
    return None, 'score_after_quote' if times and min(times) > at else 'no_unique_eligible_score'


def matching_win(catalogues, day, venue, race):
    """A single matching WIN catalogue is required, even for equal starts."""
    try:
        matches = [c for c in catalogues if c.get('type') == 'WIN'
                   and normalise_name(c.get('venue', '')) == normalise_name(venue)
                   and re.match(r'^R' + str(int(race)) + r'\b', c.get('name', ''), re.I)]
        if len(matches) != 1:
            return None
        start = _time(matches[0]['start'])
        return matches[0] if start.astimezone(SYD).date().isoformat() == day else None
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return None


def sb_race_start(catalogues, day, venue, race):
    win = matching_win(catalogues, day, venue, race)
    return _time(win['start']) if win else None


def select_sb_scoring_snapshot(core, meeting, quote_at, cutoff):
    """Latest valid pre-race scoring snapshot no later than the selected quote."""
    from wongchoi_paths import is_snapshot_staging_dir, prediction_snapshot_dir
    candidates = []
    # Names come from the reflector core; the resolver's default covers AU when a core omits them.
    dirs = [prediction_snapshot_dir(meeting, n) for n in getattr(core, 'SNAPSHOT_DIRS', ())] or [prediction_snapshot_dir(meeting)]
    for snap_root in dirs:
        for manifest in snap_root.glob('*/manifest.json'):
            if is_snapshot_staging_dir(manifest.parent):
                continue
            try:
                created = _time(json.loads(manifest.read_text(encoding='utf-8'))['created_at'])
                if created <= quote_at and created < cutoff and list(manifest.parent.glob('Race_*_Auto_Scoring.csv')):
                    candidates.append((created, manifest.parent))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    if not candidates:
        return None
    latest = max(c[0] for c in candidates)
    chosen = [p for t, p in candidates if t == latest]
    if len(chosen) != 1:
        return None
    return chosen[0], latest, core.load_prediction_rows(chosen[0], 'au')

def _meeting_snapshot_pool(core, meeting: Path, now: datetime):
    """Collect valid non-symlink prediction snapshots created no later than `now`."""
    from wongchoi_paths import is_snapshot_staging_dir, prediction_snapshot_dir

    disk_pool: dict[Path, tuple[datetime, dict]] = {}
    dirs = ([prediction_snapshot_dir(meeting, n) for n in getattr(core, 'SNAPSHOT_DIRS', ())]
            or [prediction_snapshot_dir(meeting)])
    for snap_root in dirs:
        if snap_root.is_symlink() or not snap_root.is_dir():
            continue
        for manifest in snap_root.glob('*/manifest.json'):
            if manifest.is_symlink() or manifest.parent.is_symlink() or is_snapshot_staging_dir(manifest.parent):
                continue
            try:
                created = _time(json.loads(manifest.read_text(encoding='utf-8'))['created_at'])
                if created.tzinfo is None or created.utcoffset() is None or created > now:
                    continue
                if (not list(manifest.parent.glob('Race_*_Auto_Scoring.csv'))
                        and not (manifest.parent / 'Meeting_Auto_Scoring.csv').is_file()):
                    continue
                resolved = manifest.parent.resolve()
                if resolved in disk_pool:
                    continue
                disk_pool[resolved] = (created, core.load_prediction_rows(manifest.parent, 'au'))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    pool = dict(disk_pool)
    base_snap, base_created, base_cutoff = core.select_prerace_snapshot(meeting, 'au')
    if base_snap is not None and base_created is not None and base_created <= now:
        resolved = Path(base_snap).resolve()
        if resolved not in pool:
            try:
                pool[resolved] = (base_created, core.load_prediction_rows(Path(base_snap), 'au'))
            except (OSError, ValueError, TypeError):
                pass
    return pool, disk_pool, base_cutoff


def _select_race_snapshot(pool: dict, race: int, max_created: datetime, *, strict_lt: datetime | None = None):
    """Return latest unique (created, rows) containing `race` within its cutoff."""
    candidates = []
    for snap_path, (created, races_map) in pool.items():
        if race not in races_map or created > max_created:
            continue
        if strict_lt is not None and created >= strict_lt:
            continue
        candidates.append((created, snap_path, races_map[race]))
    if not candidates:
        return None
    latest = max(c[0] for c in candidates)
    chosen = [c for c in candidates if c[0] == latest]
    if len(chosen) != 1:
        return None
    return chosen[0][0], chosen[0][2]


def normalise_name(name: str) -> str:
    """Matching only; reject duplicate normalized names rather than guessing."""
    name = re.sub(r'\s*\([A-Za-z]{2,3}\)\s*$', '', name.strip())
    return ''.join(c for c in name.casefold() if c.isalnum())


def valid_scoring_rows(rows):
    try:
        names = [normalise_name(x['horse_name']) for x in rows]
        numbers = [str(x['horse_no']) for x in rows]
        return (len(rows) >= 2 and all(names) and len(set(names)) == len(rows)
                and len(set(numbers)) == len(rows)
                and all(x.get('ability_score') is not None for x in rows))
    except (KeyError, TypeError, AttributeError):
        return False


class RecorderChangedDuringRead(OSError):
    pass


def _read_recorder(recorder, path, markets, **kwargs):
    book = recorder or RecorderBook()
    for attempt in range(3):
        try:
            return book.read(path, markets, **kwargs)
        except OSError as exc:
            if str(exc) not in ('recorder changed during read', 'recorder length changed'):
                raise
            if attempt == 2:
                raise RecorderChangedDuringRead(str(exc)) from exc
            time.sleep(0.2)


def betfair_files(log_root: Path, race_day: str, venue: str, race: int, names: list[str], now=None, *, recorder=None) -> dict:
    """Read a recorder day's immutable prefix once, including its SHA-256.

    No file is created when the archive is unavailable. The caller owns retry
    policy and must persist an offline status separately from the sealed rows.
    """
    folder = Path(log_root) / race_day
    if not Path(log_root).is_dir():
        return {'status': 'offline'}
    try:
        cat_hash = hashlib.sha256()
        cat_bytes = 0
        candidates = []
        with (folder / 'catalogue.jsonl').open('rb') as fh:
            for line in fh:
                cat_hash.update(line)
                cat_bytes += len(line)
                row = json.loads(line)
                if (row.get('type') == 'WIN' and
                    normalise_name(row.get('venue', '')) == normalise_name(venue) and
                    re.match(r'^R' + str(int(race)) + r'\b', row.get('name', ''), re.I) and
                    _time(row['start']).astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() == race_day):
                    candidates.append(row)
        if len(candidates) != 1:
            return {'status': 'no_match'}
        catalogue = candidates[0]
        matching, file_hash, file_bytes = _read_recorder(recorder,
            folder / 'snapshots.jsonl', [catalogue['market']])
        result = betfair_quote(catalogue, matching, names, now=now)
        result['catalogue_path'] = str(folder / 'catalogue.jsonl')
        result['snapshots_path'] = str(folder / 'snapshots.jsonl')
        result['catalogue_sha256'] = cat_hash.hexdigest()
        result['snapshots_sha256'] = file_hash
        result['catalogue_bytes'] = cat_bytes
        result['snapshots_bytes'] = file_bytes
        return result
    except RecorderChangedDuringRead:
        return {'status': 'recorder_changed_during_read'}
    except FileNotFoundError:
        return {'status': 'no_quote'}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return {'status': 'no_match'}


def betfair_quote(catalogue: dict, snapshots: list[dict], names: list[str], now=None) -> dict:
    """Reconstruct the registered WIN T-10 quote for a pre-race field.

    Caller must identify the market unambiguously and seal source file hashes.
    Results must never be supplied as the field.
    """
    if catalogue.get('type') != 'WIN':
        return {'status': 'no_match'}
    try:
        start = _time(catalogue['start'])
        cutoff = min(start - timedelta(minutes=10), now).timestamp() * 1000 if now is not None else (start - timedelta(minutes=10)).timestamp() * 1000
        eligible = [s for s in snapshots if s.get('market') == catalogue['market']
                    and _time(s['start']) == start and isinstance(s['ts'], (int, float))
                    and s['ts'] <= cutoff and s.get('status') == 'OPEN'
                    and s.get('inplay') is False]
        if not eligible:
            return {'status': 'no_quote'}
        latest = max(s['ts'] for s in eligible)
        chosen = [s for s in eligible if s['ts'] == latest]
        if len(chosen) != 1:
            return {'status': 'no_quote'}
        snap = chosen[0]
        cat = catalogue['runners']
        key_names = [normalise_name(n) for n in names]
        cat_names = [normalise_name(r['name']) for r in cat]
        if (not all(key_names) or len(set(key_names)) != len(key_names)
                or len(set(cat_names)) != len(cat_names)
                or len({r['id'] for r in cat}) != len(cat)
                or not set(key_names).issubset(cat_names)):
            return {'status': 'no_match'}
        ids = {normalise_name(r['name']): r['id'] for r in cat}
        runners = snap['runners']
        by_id = {r['id']: r for r in runners}
        if len(by_id) != len(runners) or any(ids[k] not in by_id for k in key_names):
            return {'status': 'no_match'}
        if set(by_id) != {r['id'] for r in cat}:
            return {'status': 'no_match'}
        if any(r.get('status') not in ('ACTIVE', 'REMOVED', 'REMOVED_VACANT') for r in runners):
            return {'status': 'unknown_status'}
        if any(r.get('status') == 'ACTIVE' and r['id'] not in {ids[k] for k in key_names}
               for r in runners):
            return {'status': 'no_match'}
        active = [(n, by_id[ids[k]]) for n, k in zip(names, key_names)
                  if by_id[ids[k]].get('status') == 'ACTIVE']
        if len(active) < 2:
            return {'status': 'no_quote'}
        prices = {}
        for name, runner in active:
            back, lay, ltp = (runner.get(k) for k in ('back', 'lay', 'ltp'))
            def valid(v):
                return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 1
            price = (back + lay) / 2 if (valid(back) and valid(lay) and back <= lay
                                          and lay / back <= 1.5) else ltp
            if not valid(price):
                return {'status': 'no_quote'}
            prices[name] = price
        probabilities = devig.power(list(prices.values()), allow_underround=True).probabilities
        return {'status': 'ok', 'market': catalogue['market'], 'start': start.isoformat(), 'ts': snap['ts'],
                'delayed': snap.get('delayed'), 'prices': prices,
                'pi': dict(zip(prices, probabilities))}
    except (KeyError, TypeError, ValueError, OverflowError):
        return {'status': 'no_match'}


def _time(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('timestamp must include timezone')
    return result


def select_quote(snapshots: list[dict], race: str, start: datetime, now: datetime):
    """Last race quote at or before T-10; only usable between cutoff and start."""
    if start.tzinfo is None or now.tzinfo is None:
        raise ValueError('timezone required')
    cutoff = start - timedelta(minutes=10)
    if not cutoff <= now < start:
        raise ValueError('decision must be made from cutoff until start')
    choices = []
    for snap in snapshots:
        try:
            at = _time(snap['captured_at'])
            runners = snap['races'][str(race)]
            if at <= cutoff and isinstance(runners, dict) and runners:
                choices.append((at, snap))
        except (KeyError, TypeError, ValueError):
            continue
    if not choices:
        return None
    # Ambiguous equal-time snapshots are not safely ordered.
    latest = max(t for t, _ in choices)
    candidates = [s for t, s in choices if t == latest]
    if len(candidates) != 1:
        raise ValueError('ambiguous snapshots')
    snap = candidates[0]
    body = json.dumps(snap, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()
    return {'captured_at': snap['captured_at'], 'sha256': hashlib.sha256(body).hexdigest(),
            'runners': snap['races'][str(race)]}


def market_probs(quote: dict, runners: list[str]) -> dict[str, float]:
    if len(runners) != len(set(runners)) or set(quote) != set(runners):
        raise ValueError('quote and sealed field must match exactly')
    prices = [quote[n]['Sportsbet-FixedWin'] for n in runners]
    result = devig.power(prices)
    return dict(zip(runners, result.probabilities))


def fundamental_probs(abilities: dict[str, float], calibration: dict, race_day: str):
    """Only use a calibration fitted before race day; insufficient yields None."""
    if calibration.get('status') != 'ok':
        return None
    if date.fromisoformat(calibration['fit_until']) >= date.fromisoformat(race_day):
        raise ValueError('calibration is not strictly prior')
    runners = list(abilities)
    if len(runners) < 2 or any(not math.isfinite(float(v)) for v in abilities.values()):
        raise ValueError('invalid abilities')
    probs = model_probability.win_probs([abilities[n] for n in runners], calibration['beta_win'])
    if not all(math.isfinite(float(x)) and x > 0 for x in probs):
        raise ValueError('invalid calibration')
    return {n: float(p) for n, p in zip(runners, probs)}


def combine(f: dict[str, float] | None, market: dict[str, float], alpha: float, beta: float):
    if f is None:
        return None
    if set(f) != set(market) or len(f) < 2 or not all(math.isfinite(x) for x in (alpha, beta)):
        raise ValueError('invalid field or coefficients')
    nums = list(market)
    if any(not math.isfinite(float(p)) or p <= 0 for p in [*f.values(), *market.values()]):
        raise ValueError('invalid probability')
    logits = [alpha * math.log(f[n]) + beta * math.log(market[n]) for n in nums]
    m = max(logits)
    weights = [math.exp(x - m) for x in logits]
    total = sum(weights)
    return {n: x / total for n, x in zip(nums, weights)}


def place_market_probs(prices: dict[str, float], k: int) -> dict[str, float]:
    if isinstance(k, bool) or k not in (2, 3) or len(prices) <= k:
        raise ValueError('invalid number of places')
    result = devig.odds_ratio(list(prices.values()), target_sum=k, allow_underround=True)
    return dict(zip(prices, result.probabilities))


def place_combine(f: dict[str, float], market: dict[str, float], alpha: float, beta: float, k: int):
    """Binary logits with a race intercept forcing the expected number of places to K."""
    if (set(f) != set(market) or isinstance(k, bool) or k not in (2, 3)
            or len(f) <= k or not all(math.isfinite(x) for x in (alpha, beta))):
        raise ValueError('invalid field, places or coefficients')
    if any(not math.isfinite(float(v)) or not 0 < float(v) < 1 for d in (f, market) for v in d.values()):
        raise ValueError('invalid probabilities')
    if abs(sum(market.values()) - k) > 1e-6:
        raise ValueError('market does not sum to places')
    if alpha == 0 and beta == 1:
        return dict(market)
    names = list(market)
    z = [alpha * math.log(f[n] / (1 - f[n])) + beta * math.log(market[n] / (1 - market[n])) for n in names]
    def sigmoid(x):
        return 1 / (1 + math.exp(-max(-700, min(700, x))))
    lo, hi = -max(z) - 100, -min(z) + 100
    for _ in range(100):
        mid = (lo + hi) / 2
        if sum(sigmoid(x + mid) for x in z) < k:
            lo = mid
        else:
            hi = mid
    return {n: sigmoid(x + (lo + hi) / 2) for n, x in zip(names, z)}


def betfair_place_quote(win: dict, places: list[dict], snapshots: list[dict], names: list[str], now=None) -> dict:
    """Pair an unambiguous WIN event and start with its PLACE catalogue."""
    try:
        if win.get('type') != 'WIN' or not win.get('event_id'):
            return {'status': 'no_match'}
        found = [p for p in places if p.get('type') == 'PLACE'
                 and p.get('event_id') == win['event_id'] and _time(p['start']) == _time(win['start'])]
        if len(found) != 1:
            return {'status': 'no_match'}
        place = found[0]
        # The WIN quote matcher performs identical field, cutoff and price checks.
        quote = betfair_quote({**place, 'type': 'WIN'}, snapshots, names, now=now)
        if quote['status'] == 'ok':
            selected = [s for s in snapshots if s.get('market') == place['market'] and s.get('ts') == quote['ts']]
            if len(selected) != 1:
                return {'status': 'no_match'}
            k = selected[0].get('winners')
            if isinstance(k, bool) or k not in (2, 3):
                return {'status': 'no_match'}
            quote['pi'] = place_market_probs(quote['prices'], k)
            quote['k'] = k
        return quote
    except (KeyError, TypeError, ValueError, OverflowError):
        return {'status': 'no_match'}


def place_coefficients(history: list[dict], prior_days: list[str], target_day: str):
    """Fit race-mean binary log-loss, retaining the WIN arm's seven-day cadence."""
    days = sorted(set(prior_days))
    target = date.fromisoformat(target_day)
    if any(date.fromisoformat(d) >= target for d in days):
        raise ValueError('calendar must be strictly prior')
    warmup = {'alpha': 0.0, 'beta': 1.0, 'version': 'warmup', 'fit_until': None}
    if len(days) < 20:
        return warmup
    count = 20 + ((len(days) - 20) // 7) * 7
    fit_until = days[count - 1]
    train = [r for r in history if r.get('day') in days[:count]]
    if not train:
        return {**warmup, 'version': 'insufficient_fit', 'fit_until': fit_until}
    from scipy.optimize import minimize
    def loss(x):
        total = 0.0
        for row in train:
            p = place_combine(row['f'], row['pi'], float(x[0]), float(x[1]), row['k'])
            placed = row['placed']
            if len(set(placed)) < row['k'] or not set(placed).issubset(p):
                raise ValueError('ambiguous placement')
            total -= sum(math.log(max(1e-15, v if n in placed else 1 - v))
                         for n, v in p.items()) / len(p)
        return total / len(train)
    result = minimize(loss, [0.0, 1.0], method='BFGS')
    if not result.success or not all(math.isfinite(float(v)) for v in result.x):
        raise ValueError('MLE did not converge')
    return {'alpha': float(result.x[0]), 'beta': float(result.x[1]),
            'version': f'mle-{fit_until}', 'fit_until': fit_until}


def coefficients(history: list[dict], prior_days: list[str], target_day: str):
    """Refit every seven race days, using only outcomes before the refit day.

    history entries have day, f, pi and winner; prior_days is the complete
    observed racing calendar, including days with no usable paired races.
    """
    days = sorted(set(prior_days))
    target = date.fromisoformat(target_day)
    if any(date.fromisoformat(d) >= target for d in days):
        raise ValueError('calendar must be strictly prior')
    if len(days) < 20:
        return {'alpha': 0.0, 'beta': 1.0, 'version': 'warmup', 'fit_until': None}
    # At 20 prior days use those 20; at 21–26 reuse the exact same fit.
    count = 20 + ((len(days) - 20) // 7) * 7
    fit_until = days[count - 1]
    train = [r for r in history if r['day'] <= fit_until and r['day'] in days[:count]]
    if not train:
        return {'alpha': 0.0, 'beta': 1.0, 'version': 'insufficient_fit', 'fit_until': fit_until}
    from scipy.optimize import minimize
    def loss(x):
        total = 0.0
        for r in train:
            p = combine(r['f'], r['pi'], float(x[0]), float(x[1]))
            if p is None or r['winner'] not in p or p[r['winner']] <= 0:
                raise ValueError('invalid training race')
            total -= math.log(p[r['winner']])
        return total
    result = minimize(loss, [0.0, 1.0], method='BFGS')
    if not result.success or not all(math.isfinite(float(v)) for v in result.x):
        raise ValueError('MLE did not converge')
    return {'alpha': float(result.x[0]), 'beta': float(result.x[1]),
            'version': f'mle-{fit_until}', 'fit_until': fit_until}


def append_once(path: Path, record: dict) -> bool:
    """Lock, check the event key, and append exactly once; never rewrite history."""
    import fcntl
    if not record.get('meeting') or not record.get('race'):
        raise ValueError('missing event key')
    data = (json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False,
                       separators=(',', ':')) + '\n').encode()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        for line in fh:
            old = json.loads(line)
            if (old.get('meeting'), str(old.get('race')), old.get('arm')) == (record['meeting'], str(record['race']), record.get('arm')):
                return False
        fh.seek(0, 2)
        fh.write(data)
        fh.flush()
        import os
        os.fsync(fh.fileno())
    return True


def _read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding='utf-8') as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _status(root: Path, day: str, status: str, arms=None, missing_start=None, *, pending_results=False) -> None:
    path = root / 'AU_Benter_Stage2_Status.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as fh:
        row = {'day': day, 'status': status, 'arms': arms or _arm_counts()}
        if pending_results:
            row['settlement_status'] = 'pending_results'
        if missing_start:
            row['missing_start'] = missing_start
        fh.write(json.dumps(row, sort_keys=True) + '\n')


def _arm_counts():
    return {arm: {'candidates': 0, 'written': 0, 'skipped': 0, 'skip_reasons': {}}
            for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')}


def _skipped(counts, arm, reason, detail=None):
    item = counts[arm]
    item['skipped'] += 1
    item['skip_reasons'][reason] = item['skip_reasons'].get(reason, 0) + 1
    if arm in ('bf_t10', 'bf_place_t10') and reason == 'no_probability':
        details = item.setdefault('no_probability_details', {})
        detail = detail if detail in ('no_match', 'no_quote', 'unknown_status', 'scoring_after_quote', 'calibration_unavailable', 'recorder_changed_during_read') else 'unknown'
        details[detail] = details.get(detail, 0) + 1


def _unsettled_days(root: Path, days: set[str]) -> set[str]:
    results = {(r['day'], r['meeting'], str(r['race']), r.get('arm'))
               for r in _read_rows(root / 'AU_Benter_Stage2_Results.jsonl') if r.get('day') in days}
    pending = set()
    for seal in _read_rows(root / 'AU_Benter_Stage2.jsonl'):
        if seal.get('day') not in days:
            continue
        # Both WIN arms share the same result. PLACE outcomes are arm-specific.
        arm = seal['arm'] if seal['arm'] in ('bf_place_t10', 'sb_place_early') else None
        if (seal['day'], seal['meeting'], str(seal['race']), arm) not in results:
            pending.add(seal['day'])
    return pending


def retry_days(root: Path, day: date) -> list[date]:
    """最近 7 日離線、等賽程或者封咗預測但未有結算嘅日子；有賽果但完全冇 status（run 中途被停）都補跑。"""
    latest_rows = {r['day']: r for r in _read_rows(root / 'AU_Benter_Stage2_Status.jsonl')}
    latest = {day: row['status'] for day, row in latest_rows.items()}
    candidates = [day - timedelta(days=i) for i in range(1, 8)]
    retry = {d for d in candidates if latest.get(d.isoformat()) in ('offline', 'pending_catalogue')}
    retry.update(date.fromisoformat(d) for d in _unsettled_days(root, {d.isoformat() for d in candidates}))
    epoch = model_probability.au_model_epoch()
    try:
        switch_day = max(date.fromisoformat(SB_V2_SWITCH_DAY),
                         datetime.fromisoformat(epoch).astimezone(SYD).date()) if epoch else None
    except ValueError:
        switch_day = None
    # 冇 status 嘅日子只喺現行模型同 SB v2 生效之後先補；舊有離線重試唔受呢個下限影響。
    missing = {d for d in candidates if switch_day and d >= switch_day and d.isoformat() not in latest}
    if missing:
        core = model_probability._core()
        for meeting in model_probability.meeting_list('au', root):
            try:
                meeting_day = date.fromisoformat(meeting.name[:10])
            except ValueError:
                continue
            if meeting_day in missing and core.find_existing_results_file('au', meeting):
                retry.add(meeting_day)
    return sorted(retry | {day})


def betfair_place_files(log_root: Path, race_day: str, venue: str, race: int, names: list[str], now=None, *, recorder=None) -> dict:
    """Read and hash the exact recorder prefixes used to pair WIN and PLACE."""
    folder = Path(log_root) / race_day
    try:
        cat_raw = (folder / 'catalogue.jsonl').read_bytes()
        cats = [json.loads(line) for line in cat_raw.splitlines() if line.strip()]
        wins = [c for c in cats if c.get('type') == 'WIN'
                and normalise_name(c.get('venue', '')) == normalise_name(venue)
                and re.match(r'^R' + str(int(race)) + r'\b', c.get('name', ''), re.I)
                and _time(c['start']).astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() == race_day]
        if len(wins) != 1:
            return {'status': 'no_match'}
        # Restrict decoding by event only. The existing matcher still enforces
        # the exact start, unique PLACE market, runner identities and cutoff.
        markets = [c.get('market') for c in cats if c.get('type') == 'PLACE'
                   and c.get('event_id') == wins[0].get('event_id')]
        snaps, snap_hash, snap_bytes = _read_recorder(recorder,
            folder / 'snapshots.jsonl', markets, skip_blank=True)
        result = betfair_place_quote(wins[0], cats, snaps, names, now=now)
        result.update(catalogue_path=str(folder / 'catalogue.jsonl'),
                      snapshots_path=str(folder / 'snapshots.jsonl'),
                      catalogue_sha256=hashlib.sha256(cat_raw).hexdigest(),
                      snapshots_sha256=snap_hash,
                      catalogue_bytes=len(cat_raw), snapshots_bytes=snap_bytes)
        return result
    except RecorderChangedDuringRead:
        return {'status': 'recorder_changed_during_read'}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
        return {'status': 'no_match'}


def compute_stage2(arm, meeting, race, cutoff, *, preview_books=None, diagnostic=None):
    """Select and calculate the same observable market for preview and sealing."""
    from au_racing_engine.market_reference import places_paid
    day_s = meeting['day']
    rows = race['rows']
    try:
        require_complete_delta(rows)
    except (ValueError, TypeError):
        return {'source': {'skip_reason': 'invalid_engine_scores'}, 'pi': None, 'p': None}
    if arm in ('sb_early', 'sb_place_early') and not valid_scoring_rows(rows):
        return {'source': {'skip_reason': 'duplicate_or_invalid_scoring_runners'}, 'pi': None, 'p': None}
    names = [x['horse_name'] for x in rows]
    created = race['created']
    if arm in ('bf_t10', 'bf_place_t10'):
        if preview_books is None:
            # Sealing always reads and hashes the original recorder files.
            reader = betfair_files if arm == 'bf_t10' else betfair_place_files
            source = reader(meeting['log_root'], day_s, race['venue'], race['number'], names, now=cutoff,
                            recorder=meeting.get('_recorder'))
        else:
            try:
                catalogues, snapshots = preview_books
                win = matching_win(catalogues, day_s, race['venue'], race['number'])
                if win is None:
                    source = {'status': 'no_match'}
                elif arm == 'bf_t10':
                    source = betfair_quote(win, snapshots, names, now=cutoff)
                else:
                    source = betfair_place_quote(win, catalogues, snapshots, names, now=cutoff)
                if not isinstance(source, dict):
                    source = {'status': 'no_match'}
            except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
                source = {'status': 'no_match'}
        if source.get('status') != 'ok':
            if diagnostic is not None:
                diagnostic['reason'] = source.get('status')
            return {'source': source, 'pi': None, 'p': None}
        ts = source.get('ts')
        if (isinstance(ts, bool) or not isinstance(ts, (int, float))
                or not math.isfinite(ts) or not isinstance(source.get('pi'), dict)):
            return {'source': {'status': 'no_match'}, 'pi': None, 'p': None}
        if created.timestamp() * 1000 > ts:
            if diagnostic is not None:
                diagnostic['reason'] = 'scoring_after_quote'
            return {'source': source, 'pi': None, 'p': None}
        pi, k = source['pi'], source.get('k')
    else:
        evidence = race.get('sb_evidence')
        if day_s < SB_V2_SWITCH_DAY:
            evidence = None
        if evidence and not sb_meeting_matches(evidence, day_s, race['venue']):
            return {'source': {'skip_reason': 'odds_meeting_mismatch'}, 'pi': None, 'p': None}
        k = places_paid(len(rows)) if arm == 'sb_place_early' else None
        quote = select_sb_quote(evidence, race_start=race.get('race_start'), meeting_day=day_s,
                                now=race.get('now')) if evidence else None
        if not quote or created > quote['captured_at'] or (arm == 'sb_place_early' and not k):
            return {'source': {'skip_reason': 'no_eligible_quote_or_snapshot'}, 'pi': None, 'p': None}
        market = 'Sportsbet-FixedPlace' if k else 'Sportsbet-FixedWin'
        try:
            issue = sb_field_issue(quote, race['number'], rows)
            if issue:
                return {'source': {'skip_reason': issue}, 'pi': None, 'p': None}
            runners = quote['races'][str(race['number'])]
            sp = {}
            for x in rows:
                item = runners[str(x['horse_no'])]
                value = item[market]
                if isinstance(value, bool):
                    raise ValueError('invalid price')
                value = float(value)
                if not math.isfinite(value) or value <= 1:
                    raise ValueError('invalid price')
                sp[x['horse_name']] = value
            pi = place_market_probs(sp, k) if k else dict(zip(sp, devig.power(list(sp.values())).probabilities))
            source = {'prices': sp, 'captured_at': quote['captured_at'].isoformat(), 'odds_path': evidence['path'],
                      'odds_sha256': evidence['sha256'], 'odds_file_sha256': evidence['sha256'],
                      'odds_file_bytes': evidence['bytes'], 'sb_snapshot_sha256': quote['sb_snapshot_sha256'],
                      'race_start': race['race_start'].isoformat()}
            source.update(race.get('start_evidence') or {})
        except (ValueError, TypeError, OverflowError, KeyError, AttributeError):
            return {'source': {'skip_reason': 'invalid_prices'}, 'pi': None, 'p': None}
    prior = meeting['prior']
    old_predictions, old_results = meeting['predictions'], meeting['results']
    by_name = {x['horse_name']: x for x in rows}
    abilities = {n: engine_score(by_name[n]) for n in pi}
    if arm in ('bf_place_t10', 'sb_place_early'):
        cached_params = meeting.get('_place_params')
        if cached_params is not None and k in cached_params:
            calibration = cached_params[k]
        else:
            calibration = (model_probability.top2_params_before(prior, day_s, 'au', warmup=20)
                           if k == 2 else model_probability.params_before(prior, day_s, 'au', warmup=20))
            if cached_params is not None:
                cached_params[k] = calibration
        if calibration.get('status') != 'ok':
            if diagnostic is not None:
                diagnostic['reason'] = 'calibration_unavailable'
            return {'source': source, 'pi': pi, 'k': k, 'p': None}
        if not calibration.get('fit_until') or calibration['fit_until'] >= day_s:
            raise ValueError('place calibration is not strictly prior')
        values = list(abilities.values())
        if not all(math.isfinite(v) for v in values):
            return {'source': source, 'pi': pi, 'k': k, 'p': None}
        probs = (model_probability.top2_probs(values, calibration) if k == 2
                 else model_probability.top3_probs(values, calibration, 'au'))
        f = dict(zip(abilities, map(float, probs)))
        settled = {(r['meeting'], str(r['race']), r.get('arm')): r for r in old_results
                   if r.get('day', '') < day_s and r.get('status') == 'matched'}
        train = []
        for old in old_predictions:
            result = settled.get((old.get('meeting'), str(old.get('race')), arm))
            if (old.get('arm') == arm and old.get('day', '') < day_s and result
                    and (arm != 'sb_place_early' or sb_training_identity_matches(old, arm, meeting.get('model_version')))):
                train.append({'day': old['day'], 'f': old['f'], 'pi': old['pi'],
                              'k': old['k'], 'placed': result['placed']})
        coef = place_coefficients(train, sorted({r['day'] for r in train}), day_s)
        if coef['version'] == 'warmup' and not coef['fit_until']:
            coef['fit_until'] = calibration['fit_until']
        p = place_combine(f, pi, coef['alpha'], coef['beta'], k)
        n = next(iter(p))
        delta = (math.log(p[n] / (1 - p[n])) - coef['alpha'] * math.log(f[n] / (1 - f[n]))
                 - coef['beta'] * math.log(pi[n] / (1 - pi[n])))
        return {'source': source, 'pi': pi, 'k': k, 'f': f, 'p': p, 'abilities': abilities, 'params': calibration,
                'coefficients': {**coef, 'delta': delta}}
    params = meeting['params']
    f = fundamental_probs(abilities, params, day_s)
    if f is None:
        if diagnostic is not None:
            diagnostic['reason'] = 'calibration_unavailable'
        return {'source': source, 'pi': pi, 'k': k, 'p': None}
    settled = {(r['meeting'], str(r['race'])): r for r in old_results
               if r.get('day', '') < day_s and r.get('status') == 'matched' and not r.get('arm')}
    train = []
    for old in old_predictions:
        result = settled.get((old.get('meeting'), str(old.get('race'))))
        if (old.get('arm') == arm and old.get('day', '') < day_s and result
                and (arm != 'sb_early' or sb_training_identity_matches(old, arm, meeting.get('model_version')))
                and result.get('winner') in old.get('pi', {})):
            train.append({'day': old['day'], 'f': old['f'], 'pi': old['pi'], 'winner': result['winner']})
    coef = coefficients(train, sorted({r['day'] for r in train}), day_s)
    return {'source': source, 'pi': pi, 'k': k, 'f': f, 'p': combine(f, pi, coef['alpha'], coef['beta']),
            'abilities': abilities, 'params': params, 'coefficients': coef}


def _place_predictions(day_s, meeting, race, rows, snap, created, hashes, prior,
                       sb_evidence, race_start, start_evidence, log_root, old_predictions, old_results, predictions,
                       *, sb_bundle, sb_skip_reason, counts=None, recorder=None, place_params=None):
    venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting.name[11:], flags=re.I)
    written = 0
    for arm in ('bf_place_t10', 'sb_place_early'):
        if counts is not None:
            counts[arm]['candidates'] += 1
        if arm == 'sb_place_early':
            if sb_bundle is None:
                if counts is not None:
                    _skipped(counts, arm, sb_skip_reason)
                continue
            rows, snap, created, hashes = sb_bundle
        diagnostic = {} if arm == 'bf_place_t10' else None
        computed = compute_stage2(arm, {'day': day_s, 'prior': prior, 'predictions': old_predictions,
                                        'results': old_results, 'log_root': log_root,
                                        '_recorder': recorder, '_place_params': place_params,
                                        'model_version': model_probability.model_id('au')},
                                  {'rows': rows, 'number': race, 'venue': venue, 'created': created,
                                   'sb_evidence': sb_evidence, 'race_start': race_start,
                                   'start_evidence': start_evidence}, None, diagnostic=diagnostic)
        if not computed or not computed.get('p'):
            if counts is not None:
                _skipped(counts, arm, (computed or {}).get('source', {}).get('skip_reason', 'no_probability'),
                         (diagnostic or {}).get('reason'))
            continue
        pi, k, source = (computed[x] for x in ('pi', 'k', 'source'))
        if computed is None:
            continue
        f, p, abilities, calibration, coef = (computed[x] for x in ('f', 'p', 'abilities', 'params', 'coefficients'))
        record = {'day': day_s, 'meeting': meeting.name, 'race': race, 'arm': arm, 'k': k,
                  'protocol': 'benter-place-v1', 'code_version': CODE_VERSIONS[arm],
                  'f': f, 'pi': pi, 'p': p, 'abilities': abilities, 'params': calibration,
                  'field': {str(x['horse_no']): x['horse_name'] for x in rows},
                  'coefficients': coef, 'snapshot': str(snap),
                  'snapshot_created_at': created.isoformat(), 'snapshot_sha256': hashes, 'source': source}
        if arm == 'sb_place_early':
            record.update(sb_snapshot_sha256=source['sb_snapshot_sha256'], odds_file_sha256=source['odds_file_sha256'],
                          model_version=model_probability.model_id('au'))
        added = append_once(predictions, record)
        written += added
        if counts is not None:
            if added:
                counts[arm]['written'] += 1
            else:
                _skipped(counts, arm, 'already_sealed')
    return written


def _settle_places(day_s, meeting, races, results, predictions, results_path):
    for prediction in _read_rows(predictions):
        if prediction.get('day') != day_s or prediction.get('meeting') != meeting.name or prediction.get('arm') not in ('bf_place_t10', 'sb_place_early'):
            continue
        race = prediction['race']
        try:
            coef = prediction['coefficients']
            expected = place_combine(prediction['f'], prediction['pi'], float(coef['alpha']),
                                     float(coef['beta']), prediction['k'])
            sealed_p = prediction['p']
            if (set(sealed_p) != set(expected) or any(
                    not math.isfinite(float(sealed_p[n])) or abs(float(sealed_p[n]) - expected[n]) > 1e-9
                    for n in expected)):
                raise ValueError('sealed probability mismatch')
        except (KeyError, TypeError, ValueError, OverflowError):
            append_once(results_path, {'day': day_s, 'meeting': meeting.name, 'race': race,
                                      'arm': prediction['arm'], 'k': prediction.get('k'),
                                      'status': 'settle_error'})
            continue
        result = results.get(race, results.get(str(race)))
        if result is None:
            continue  # No result for this race yet. Leave its append-only key available.
        rows = result.get('results', [])
        field = prediction.get('field') or {}
        sealed = set(prediction['pi'])
        scratches = {str(n) for n in result.get('scratched_horse_numbers', [])}
        scratched_names = {normalise_name(str(n)) for n in result.get('scratched_horse_names', [])}
        if not rows and not scratches and not scratched_names:
            continue  # A result header alone cannot settle a sealed field.
        void = any(str(n) in scratches or normalise_name(name) in scratched_names
                   for n, name in field.items() if name in sealed)
        matches = {str(n): [row for row in rows if str(row.get('horse_no')) == str(n)]
                   for n, name in field.items() if name in sealed}
        valid_field = (len(field) == len(sealed) and set(field.values()) == sealed
                       and all(len(matches[str(n)]) == 1
                               and normalise_name(str(matches[str(n)][0].get('horse_name') or '')) == normalise_name(name)
                               for n, name in field.items()))
        if void or not valid_field:
            append_once(results_path, {'day': day_s, 'meeting': meeting.name, 'race': race,
                                      'arm': prediction['arm'], 'k': prediction['k'],
                                      'status': 'void' if void else 'settle_error'})
            continue
        placed = []
        valid = True
        for row in rows:
            pos = row.get('placing')
            if not isinstance(pos, int) or isinstance(pos, bool) or pos < 1 or pos > prediction['k']:
                continue
            name = field.get(str(row.get('horse_no')))
            if not name or name not in prediction['pi'] or normalise_name(str(row.get('horse_name') or '')) != normalise_name(name) or name in placed:
                valid = False
                break
            placed.append(name)
        if valid and len(placed) >= prediction['k']:
            append_once(results_path, {'day': day_s, 'meeting': meeting.name, 'race': race,
                                      'arm': prediction['arm'], 'k': prediction['k'],
                                      'status': 'matched', 'placed': placed})
        else:
            append_once(results_path, {'day': day_s, 'meeting': meeting.name, 'race': race,
                                      'arm': prediction['arm'], 'k': prediction['k'],
                                      'status': 'settle_error'})


def run_day(day: date | str, *, data_root: Path | None = None,
            output_root: Path | None = None, log_root: Path | None = None,
            history_cache: dict | None = None) -> dict:
    """Reconstruct only observable pre-cutoff inputs; never use results for the field."""
    import au_early_prices
    from au_bsp import LOG_ROOT
    from wongchoi_paths import SnapshotArchiveOffline
    day_s = day.isoformat() if isinstance(day, date) else date.fromisoformat(day).isoformat()
    root = Path(data_root) if data_root is not None else model_probability.default_root('au')
    out = Path(output_root) if output_root is not None else root
    log_root = Path(log_root) if log_root is not None else LOG_ROOT
    if not log_root.is_dir():
        _status(out, day_s, 'offline')
        return {'day': day_s, 'status': 'offline', 'written': 0}
    try:
        history, _ = model_probability.collect('au', root, until=day_s, fail_offline=True, cache=history_cache, shared_au=True)
        # The filtering is repeated here as a defence against future changes to collect.
        prior = [r for r in engine_races(history) if r['date'] < day_s]
        prior = model_probability.current_model_races(
            prior, 'au', model_probability.model_id('au'), model_probability.au_model_epoch())
        params = model_probability.params_before(prior, day_s, 'au', warmup=20)
        core = model_probability._core()
        meetings = [m for m in model_probability.meeting_list('au', root) if m.name[:10] == day_s]
        snapshots = []
        for meeting in meetings:
            pool, disk_pool, cutoff = _meeting_snapshot_pool(core, meeting, datetime.max.replace(tzinfo=timezone.utc))
            if pool:
                snapshots.append((meeting, pool, disk_pool, cutoff))
    except SnapshotArchiveOffline:
        _status(out, day_s, 'offline')
        return {'day': day_s, 'status': 'offline', 'written': 0}
    predictions = out / 'AU_Benter_Stage2.jsonl'
    results_path = out / 'AU_Benter_Stage2_Results.jsonl'
    old_predictions = _read_rows(predictions)
    old_results = _read_rows(results_path)
    settled = {(r['meeting'], str(r['race'])): r for r in old_results if r.get('day', '') < day_s and r.get('status') == 'matched' and not r.get('arm')}
    odds_index = au_early_prices.odds_index(root)
    try:
        catalogue_path = log_root / day_s / 'catalogue.jsonl'
        catalogue_raw = catalogue_path.read_bytes()
        catalogues = [json.loads(line) for line in catalogue_raw.splitlines() if line.strip()]
        start_evidence = {'catalogue_path': str(catalogue_path),
                          'catalogue_sha256': hashlib.sha256(catalogue_raw).hexdigest(),
                          'catalogue_bytes': len(catalogue_raw)}
    except (OSError, ValueError, TypeError):
        catalogues = []
        start_evidence = None
    written = 0
    pending_catalogue = False
    missing_start = []
    counts = _arm_counts()
    # The market archive and the calibration inputs are specific to this day.
    recorder = RecorderBook()
    place_params = {}
    for meeting, pool, disk_pool, cutoff in snapshots:
        race_numbers = sorted({r for _created, race_map in pool.values() for r in race_map})
        races = {}
        early_path = odds_index.get(meeting.name)
        odds_error = None
        try:
            sb_evidence = load_sb_evidence(early_path) if early_path and day_s >= SB_V2_SWITCH_DAY else None
        except FileNotFoundError:
            sb_evidence = None
        except (OSError, ValueError, TypeError):
            sb_evidence = None
            odds_error = 'invalid_odds_file'
        for race in race_numbers:
            venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting.name[11:], flags=re.I)
            race_start = sb_race_start(catalogues, day_s, venue, race)
            if race_start is None:
                pending_catalogue = True
                missing_start.append([meeting.name, race])
                continue
            effective_cutoff = race_start - timedelta(minutes=10)
            selected_race = _select_race_snapshot(pool, race, effective_cutoff)
            if selected_race is None:
                continue
            created, rows = selected_race
            races[race] = rows
            matching = [path for path, (at, mapping) in pool.items()
                        if at == created and mapping.get(race) == rows]
            if len(matching) != 1:
                continue
            snap = matching[0]
            hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in [snap / 'manifest.json', *sorted(snap.glob('*Auto_Scoring.csv'))]}
            if len(rows) < 2 or any(x.get('ability_score') is None or not x.get('horse_name') for x in rows):
                for arm in counts:
                    counts[arm]['candidates'] += 1
                    _skipped(counts, arm, 'invalid_scoring_rows')
                continue
            names = [x['horse_name'] for x in rows]
            if len(set(names)) != len(names) or len({x['horse_no'] for x in rows}) != len(rows):
                for arm in counts:
                    counts[arm]['candidates'] += 1
                    _skipped(counts, arm, 'duplicate_scoring_runners')
                continue
            sb_selected, sb_skip_reason = select_sb_race_score(disk_pool, cutoff, race, race_start, sb_evidence, day_s, venue)
            if day_s < SB_V2_SWITCH_DAY:
                sb_skip_reason = 'before_switch'
            elif odds_error:
                sb_skip_reason = odds_error
            sb_bundle = None
            if sb_selected:
                sb_created, sb_rows = sb_selected
                matches = [path for path, (at, mapping) in disk_pool.items()
                           if at == sb_created and mapping.get(race) == sb_rows]
                if len(matches) == 1:
                    sb_snap = matches[0]
                    sb_files = [sb_snap / 'manifest.json', *sorted(sb_snap.glob('*Auto_Scoring.csv'))]
                    sb_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sb_files}
                    sb_bundle = (sb_rows, sb_snap, sb_created, sb_hashes)
                else:
                    sb_skip_reason = 'no_unique_eligible_score'
            for arm in ('bf_t10', 'sb_early'):
                counts[arm]['candidates'] += 1
                arm_rows, arm_snap, arm_created, arm_hashes = rows, snap, created, hashes
                if arm == 'sb_early':
                    if sb_bundle is None:
                        _skipped(counts, arm, sb_skip_reason)
                        continue
                    arm_rows, arm_snap, arm_created, arm_hashes = sb_bundle
                diagnostic = {} if arm == 'bf_t10' else None
                computed = compute_stage2(arm, {'day': day_s, 'prior': prior, 'params': params,
                                                'predictions': old_predictions, 'results': old_results,
                                                '_recorder': recorder, 'log_root': log_root,
                                                'model_version': model_probability.model_id('au')},
                                          {'rows': arm_rows, 'number': race, 'venue': venue, 'created': arm_created,
                                           'sb_evidence': sb_evidence, 'race_start': race_start,
                                           'start_evidence': start_evidence}, None, diagnostic=diagnostic)
                if computed and computed['source'].get('status') == 'offline':
                    _skipped(counts, arm, 'offline')
                    _status(out, day_s, 'offline', counts)
                    return {'day': day_s, 'status': 'offline', 'written': written}
                if not computed or not computed.get('p'):
                    _skipped(counts, arm, (computed or {}).get('source', {}).get('skip_reason', 'no_probability'),
                             (diagnostic or {}).get('reason'))
                    continue
                pi, source = computed['pi'], computed['source']
                if computed is None:
                    continue
                f, abilities, coef = (computed[x] for x in ('f', 'abilities', 'coefficients'))
                record = {'day': day_s, 'meeting': meeting.name, 'race': race, 'arm': arm,
                          'f': f, 'pi': pi, 'p': computed['p'],
                          'abilities': abilities, 'params': params, 'coefficients': coef,
                          'snapshot': str(arm_snap), 'snapshot_created_at': arm_created.isoformat(),
                          'snapshot_sha256': arm_hashes, 'source': source}
                if arm == 'sb_early':
                    record.update(code_version=CODE_VERSIONS[arm], sb_snapshot_sha256=source['sb_snapshot_sha256'],
                                  odds_file_sha256=source['odds_file_sha256'], model_version=model_probability.model_id('au'))
                added = append_once(predictions, record)
                written += added
                if added:
                    counts[arm]['written'] += 1
                else:
                    _skipped(counts, arm, 'already_sealed')
            written += _place_predictions(day_s, meeting, race, rows, snap, created, hashes, prior,
                                          sb_evidence, race_start, start_evidence, log_root, old_predictions, old_results, predictions,
                                          sb_bundle=sb_bundle, sb_skip_reason=sb_skip_reason, counts=counts,
                                          recorder=recorder, place_params=place_params)
        # Settlement is deliberately read only after all predictions in this meeting.
        result_file = core.find_existing_results_file('au', meeting)
        if result_file:
            results = core.load_structured_results('au', result_file)
            for race, result in results.items():
                winners = [x for x in result.get('results', []) if x.get('placing') == 1]
                if len(winners) != 1:
                    continue
                row = winners[0]
                predicted = races.get(race, [])
                if not predicted:
                    continue
                matches = [x for x in predicted if x['horse_no'] == row.get('horse_no')]
                name = normalise_name(str(row.get('horse_name') or ''))
                if len(matches) == 1 and name and name == normalise_name(matches[0]['horse_name']):
                    append_once(results_path, {'day': day_s, 'meeting': meeting.name, 'race': race,
                                'status': 'matched', 'winner': matches[0]['horse_name'], 'sp': row.get('odds')})
                else:
                    append_once(results_path, {'day': day_s, 'meeting': meeting.name, 'race': race,
                                'status': 'unmatched'})
            _settle_places(day_s, meeting, races, results, predictions, results_path)
    status = 'pending_catalogue' if pending_catalogue else 'ok'
    # 開跑時間表只喺賽日即場記錄；賽日過咗、檔案讀到而仲欠嘅場次（斷網漏錄）永遠補唔返。
    # 唔再當「等緊」日日重試，缺口照寫低畀健康檢查列數；成日讀唔到檔就照舊等。
    gap = bool(pending_catalogue and catalogues and date.fromisoformat(day_s) < datetime.now(SYD).date())
    if gap:
        status = 'ok'
    pending_results = bool(_unsettled_days(out, {day_s}))
    # Keep prediction production status available to the per-arm health checks.
    _status(out, day_s, status, counts, missing_start=missing_start if gap else None,
            pending_results=pending_results)
    return {'day': day_s, 'status': 'pending_results' if pending_results and status == 'ok' else status,
            'written': written}
