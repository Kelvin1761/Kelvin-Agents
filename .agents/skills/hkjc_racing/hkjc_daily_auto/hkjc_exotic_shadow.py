"""Pure HKJC exotic probability calculations; no scoring or betting side effects.

Caller must supply the same calibrated probabilities as the dashboard and a
lambda fit trained solely on races strictly before the Hong Kong meeting date.
"""
from __future__ import annotations

import itertools
import math
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np

_SHARED = Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
from hkjc_scratch_status import classify
from hkjc_result_position import result_position, is_confirmed_race, reserve_substitution_field, is_unsealed_withdrawal  # noqa: E402
from hkjc_benter_stage2 import normalize_horse_name
from hkjc_verified_results import NO_RESULTS as _NO_RESULTS
_RESULTS_SCRIPTS = Path(__file__).resolve().parents[1] / 'hkjc_reflector' / 'scripts'
if str(_RESULTS_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_RESULTS_SCRIPTS))

SKIPPED_NAME = 'HKJC_Exotic_Shadow_Skipped.json'


def probabilities(horse_numbers, win, top3, fit, meeting_date):
    """Return unordered Q, QP and trio distributions from a pre-day fit.

    fit_until is the latest Hong Kong racing date included in the fit. Reject
    missing provenance rather than silently use a default or a same-day fit.
    """
    # Live quote verification imports this module without fitting or running SciPy.
    from hkjc_exotic_probability import ipf, joint, project_top3
    day = date.fromisoformat(meeting_date)
    if date.fromisoformat(fit['fit_until']) >= day:
        raise ValueError('lambda fit must be strictly before meeting date')
    numbers = list(horse_numbers)
    f = np.asarray(win, dtype=float)
    top = np.asarray(top3, dtype=float)
    n = len(numbers)
    if (n < 4 or len(set(numbers)) != n or f.shape != (n,) or top.shape != (n,)
            or not np.all(np.isfinite(f)) or not np.all(np.isfinite(top))
            or np.any(f <= 0) or np.any(top < 0) or np.any(top > 1)
            or not math.isclose(float(f.sum()), 1., abs_tol=1e-9)):
        raise ValueError('invalid field or calibrated probabilities')
    g2, g3 = float(fit['lambda2']), float(fit['lambda3'])
    if not all(math.isfinite(g) and 0 <= g <= 2 for g in (g2, g3)):
        raise ValueError('invalid lambda fit')
    target = project_top3(top, f)
    order, base = joint(f, g2, g3)
    p = ipf(order, base, f, target)
    pairs = itertools.combinations(range(n), 2)
    q, qp = {}, {}
    for a, b in pairs:
        key = tuple(sorted((numbers[a], numbers[b])))
        q[key] = float(p[((order[:, 0] == a) & (order[:, 1] == b)) |
                         ((order[:, 0] == b) & (order[:, 1] == a))].sum())
        qp[key] = float(p[np.any(order == a, axis=1) & np.any(order == b, axis=1)].sum())
    trio = {}
    for a, b, c in itertools.combinations(range(n), 3):
        key = tuple(sorted((numbers[a], numbers[b], numbers[c])))
        trio[key] = float(p[np.all(np.isin(order, (a, b, c)), axis=1)].sum())
    return {'Q': q, 'QP': qp, 'TRIO': trio}


def priced_top_five(distribution, odds, pool):
    """Rank by model probability; expose market fields only for a complete book.

    odds maps horse-number tuples to decimal odds including stake. No late
    snapshot selection is performed here: the caller must enforce the cutoff.
    """
    if pool not in ('Q', 'QP'):
        raise ValueError('unsupported pool')
    book = {}
    for key, value in odds.items():
        try:
            number = float(value)
            if math.isfinite(number) and number > 1:
                book[tuple(sorted(key))] = number
        except (TypeError, ValueError):
            continue
    # An incomplete book cannot support a reliable pool-wide normalization.
    complete = set(book) == set(distribution)
    inverse_total = sum(1 / v for v in book.values()) if complete else 0
    multiplier = 1 if pool == 'Q' else 3
    rows = []
    for key, probability in sorted(distribution.items(), key=lambda item: (-item[1], item[0]))[:5]:
        price = book.get(key)
        rows.append({'combination': key, 'model_probability': probability,
                     'market_probability': (multiplier / price / inverse_total
                                            if complete and price else None),
                     'odds': price,
                     'ev': probability * price - 1 if price else None})
    return rows


def fit_before(races, meeting_date, params, model_id=None):
    """Fit research lambdas on prior races of the current scoring version only.

    Each race has date, model_id, x, n and order in the research format. A
    version mismatch is an error, not an invitation to silently mix models.
    """
    import model_probability as mp
    from hkjc_exotic_probability import fit_lambdas

    day = date.fromisoformat(meeting_date)
    model_id = model_id or mp.model_id('hkjc')
    if model_id not in mp.known_model_ids('hkjc') or params.get('status') != 'ok' or params.get('model_id') != model_id:
        raise ValueError('invalid calibration status or model version')
    if date.fromisoformat(params['fit_until']) >= day:
        raise ValueError('calibration fit must be strictly before meeting date')
    train = []
    for race in races:
        race_day = date.fromisoformat(race['date'])
        if race_day >= day:
            continue
        if race.get('model_id') != model_id:
            raise ValueError('training model version mismatch')
        train.append(race)
    if len({r['date'] for r in train}) < mp.WARMUP_DAYS:
        raise ValueError('insufficient prior training days')
    beta = float(params['beta_win'])
    if not math.isfinite(beta) or beta <= 0:
        raise ValueError('invalid calibration beta')
    g2, g3 = fit_lambdas(train, beta)
    return {'fit_until': max(r['date'] for r in train), 'model_id': model_id,
            'calibration_fit_until': params['fit_until'], 'n_races': len(train),
            'lambda2': g2, 'lambda3': g3}


def select_snapshot(snapshots, meeting_date, start_at, pool_of):
    """Select a selling pool snapshot in the HK race-day, six-hour window.

    pool_of(snapshot) is the caller's schema adapter and returns a mapping with
    status and odds; no guessed external file layout is accepted here. Return
    the whole snapshot with its canonical SHA-256 so it can be stored and
    independently verified, not merely a hash of a mutable history file.
    """
    import hashlib
    import json
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    hk = ZoneInfo('Asia/Hong_Kong')
    day = date.fromisoformat(meeting_date)
    if start_at.tzinfo is None or start_at.utcoffset() is None:
        raise ValueError('start time must include timezone')
    start = start_at.astimezone(hk)
    if start.date() != day:
        raise ValueError('start time is not on meeting date')
    candidates = []
    for snapshot in snapshots:
        try:
            at = datetime.fromisoformat(snapshot['captured_at'].replace('Z', '+00:00'))
            if at.tzinfo is None or at.utcoffset() is None:
                continue
            at = at.astimezone(hk)
            try:
                pool = pool_of(snapshot)
            except (KeyError, TypeError, ValueError):
                continue
            if (at.date() != day or not start - timedelta(hours=6) < at
                    or at > start - timedelta(minutes=10)):
                continue
            raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')
            candidates.append((at, raw, pool))
        except (ValueError, TypeError, KeyError):
            continue
    if not candidates:
        return None
    at, raw, pool = max(candidates, key=lambda item: (item[0], item[1]))
    if (not isinstance(pool, dict) or pool.get('status') != 'START_SELL'
            or not isinstance(pool.get('odds'), dict) or not pool['odds']):
        return None
    return {'captured_at': at.isoformat(), 'sha256': hashlib.sha256(raw).hexdigest(),
            'snapshot': json.loads(raw)}


def verify_snapshot(sealed):
    """Recompute the digest of the stored snapshot before using a seal."""
    import hashlib
    import hmac
    import json

    try:
        raw = json.dumps(sealed['snapshot'], ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
        from datetime import datetime
        from zoneinfo import ZoneInfo
        source_time = datetime.fromisoformat(sealed['snapshot']['captured_at'].replace('Z', '+00:00'))
        if source_time.tzinfo is None or source_time.utcoffset() is None:
            return False
        return (source_time.astimezone(ZoneInfo('Asia/Hong_Kong')).isoformat() == sealed['captured_at']
                and hmac.compare_digest(hashlib.sha256(raw).hexdigest(), sealed['sha256']))
    except (KeyError, TypeError, ValueError):
        return False


def _captured_before(snapshot, cutoff):
    from datetime import datetime
    try:
        at = datetime.fromisoformat(snapshot['captured_at'].replace('Z', '+00:00'))
        return at.utcoffset() is not None and at <= cutoff
    except (KeyError, TypeError, ValueError):
        return False


def _verified_results(meeting):
    """賽果唯一入口（同排程 verified_meeting_results 一樣）：資料夾名只用嚟搵檔。"""
    import hkjc_verified_results as check
    day, venue = check.folder_request(meeting)
    try:
        return check.load_verified_results(day, venue, meeting_dir=meeting)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        # 入口本身讀檔出意外：當未齊，安全拒絕，唔拋穿影子帳
        return check.VerifiedResults(check.INCOMPLETE, str(day), str(venue), reason=f"賽果讀取出錯：{exc}")


def _dividends(meeting, day, raw):
    """Read per-HK$10 dividends from the verified payload or race-specific HTML."""
    import re

    extractor = Path(__file__).resolve().parents[1] / 'hkjc_race_extractor' / 'scripts'
    if str(extractor) not in sys.path:
        sys.path.insert(0, str(extractor))
    from hkjc_exotic_dividends import parse_html

    collected = {}
    def add(race, pools):
        if not isinstance(pools, dict):
            return
        for pool, source in (('Q', 'QIN'), ('QP', 'QPL')):
            entries = pools.get(source, pools.get(pool, []))
            if not isinstance(entries, list):
                continue
            for entry in entries:
                try:
                    pair = tuple(sorted(int(x.strip()) for x in entry['combination'].split(',')))
                    value = entry['dividend_hkd_per_10']
                    if len(pair) != 2 or len(set(pair)) != 2 or isinstance(value, bool):
                        continue
                    value = float(value)
                    if math.isfinite(value) and value > 0:
                        collected[(int(race), pool, pair)] = value
                except (KeyError, TypeError, ValueError):
                    continue

    if isinstance(raw, dict):
        for race, record in raw.items():
            if str(race).isdigit() and isinstance(record, dict):
                add(race, record.get('dividends', {}))
    # Only explicitly race-numbered filenames are safe to associate with a race.
    for path in sorted(meeting.glob('*.html')):
        match = re.fullmatch(r'(?:' + re.escape(day) + r'_|Race[_ -]?)(\d+)(?:_results?)?\.html', path.name, re.I)
        if match:
            try:
                add(match.group(1), parse_html(path.read_text(encoding='utf-8')))
            except (OSError, UnicodeError, ValueError):
                continue
    return collected


def _digest(value):
    import hashlib
    import json
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                   separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def matching_field(forecast, entries):
    """The saddlecloth is reusable. Require a full one-to-one number/name match."""
    import re
    try:
        numbers = forecast["horse_numbers"]
        names = forecast["horse_names"]
        if (not isinstance(numbers, list) or len(numbers) < 2 or not isinstance(names, dict)
                or any(type(n) is not int or n <= 0 for n in numbers)
                or len(set(numbers)) != len(numbers) or set(names) != set(map(str, numbers))):
            return False
        expected = {k: normalize_horse_name(v) for k, v in names.items()}
        if "" in expected.values() or len(set(expected.values())) != len(expected):
            return False
        actual = {}
        for number, horse in entries:
            key = str(number)
            if (not re.fullmatch(r"[1-9]\d*", key) or key in actual
                    or str(horse.get("horse_number", key)) != key
                    or any(horse.get(k) for k in ("scratched", "is_scratched", "withdrawn"))):
                return False
            actual[key] = normalize_horse_name(horse["horse_name"])
        return actual == expected
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def quote_vetoes(meeting, forecasts, *, as_of=None):
    """A live racecard can veto new prices. It cannot rewrite a sealed forecast."""
    import json
    import re

    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate key")
        return result

    from datetime import datetime, timezone
    from hkjc_benter_stage2 import HK, timestamp, validate_history
    scripts = Path(__file__).resolve().parents[1] / "hkjc_race_extractor" / "scripts"
    for module_dir in (scripts, _SHARED.parents[1]):
        if str(module_dir) not in sys.path:
            sys.path.insert(0, str(module_dir))
    from extract_trackwork import parse_racecard_horse_list
    from shared_wong_choi.immutable_snapshot import bounded_regular_read
    from shared_wong_choi.learning_racing_time import parse_hkjc_card

    vetoes = {}
    # The official WIN and PLA feed identifies withdrawals even when the
    # downloaded card still lists the reserve or original starter.
    history = meeting / "HKJC_Odds_History.json"
    if history.exists():
        data = json.loads(bounded_regular_read(history), object_pairs_hook=unique)
        validate_history(data, meeting.name[:10], meeting.name[11:])
        now = as_of or datetime.now(timezone.utc)
        for snap in data["snapshots"]:
            observed = timestamp(snap["captured_at"])
            age = (date.fromisoformat(meeting.name[:10]) - observed.astimezone(HK).date()).days
            if not 0 <= age <= 2:
                continue
            for n, market in snap["races"].items():
                if (n in forecasts and market.get("pre_race") is True and market.get("scratched")
                        and observed <= now and observed < timestamp(forecasts[n]["start_at"])):
                    vetoes[n] = "withdrawal"
    for number, forecast in forecasts.items():
        if not re.fullmatch(r"[1-9]\d*", number):
            raise ValueError("invalid race number")
        reason = "unreadable_logic"
        try:
            path = meeting / f"Race_{number}_Logic.json"
            raw = bounded_regular_read(path)
            logic = json.loads(raw, object_pairs_hook=unique)
            race = logic["race_analysis"]
            if (str(race["race_number"]) != number or race.get("abandoned")
                    or not matching_field(forecast, logic["horses"].items())):
                vetoes[number] = "changed_field"
                continue
            reason = "unreadable_card"
            cards = list(meeting.glob(f"* Race {number} 排位表.md"))
            if len(cards) != 1:
                vetoes[number] = reason
                continue
            card = bounded_regular_read(cards[0])
            start = parse_hkjc_card(card, meeting.name, int(number))
            if start != datetime.fromisoformat(forecast["start_at"].replace("Z", "+00:00")):
                vetoes[number] = "retimed"
                continue
            horses = parse_racecard_horse_list(meeting, int(number))
            if not matching_field(forecast, ((h["horse_no"], h) for h in horses)):
                vetoes[number] = "changed_card"
            if card != bounded_regular_read(cards[0]) or raw != bounded_regular_read(path):
                vetoes[number] = "changed_during_check"
        except (KeyError, OSError, TypeError, ValueError, AttributeError, OverflowError):
            vetoes[number] = reason
    return vetoes


def checked_quote_vetoes(meeting, forecasts):
    # No failure in an optional live source may prevent official settlement.
    try:
        return quote_vetoes(meeting, forecasts)
    except Exception:
        return {n: "veto_error" for n in forecasts}


def refresh_prices(doc, snapshots, now, day, *, quote_races=None):
    """Verify the immutable forecast and price seals, then rebuild the display."""
    from datetime import datetime, timedelta
    prediction = doc['prediction']
    if _digest(prediction) != doc['prediction_sha256']:
        raise ValueError('prediction digest mismatch')
    price_seals = doc.setdefault('price_seals', {})
    races = {}
    for number, forecast in prediction['races'].items():
        start = datetime.fromisoformat(forecast['start_at'])
        seals = price_seals.setdefault(number, {})
        pools = {}
        for label, kind in [('Q', 'QIN'), ('QP', 'QPL')]:
            def pool_of(s):
                return s['races'][number][kind]
            seal = seals.get(label)
            if seal is not None and (not verify_snapshot(seal) or
                    select_snapshot([seal['snapshot']], day, start, pool_of) != seal):
                raise ValueError('price digest mismatch')
            if (seal is None and now >= start - timedelta(minutes=10)
                    and (quote_races is None or number in quote_races)):
                available = [s for s in snapshots if _captured_before(s, now)]
                seal = select_snapshot(available, day, start, pool_of)
                if seal:
                    from hkjc_benter_stage2 import timestamp
                    try:
                        _check_new_price(seal, snapshots, forecast, number, kind,
                                         timestamp(doc['sealed_at']))
                    except ValueError:
                        # 單場新價唔合格（開跑後／歧義）：只係呢場唔封，唔可以拖死全日已封價嘅結算。
                        doc.setdefault('rejected_new_prices', {}).setdefault(number, {})[label] = 'invalid_new_price'
                        seal = None
                    else:
                        seals[label] = seal
            prices = {}
            if seal:
                for k, v in pool_of(seal['snapshot'])['odds'].items():
                    try:
                        pair = tuple(sorted(map(int, k.split(','))))
                        if len(pair) == 2 and len(set(pair)) == 2:
                            prices[pair] = v
                    except (ValueError, AttributeError):
                        continue
            dist = {tuple(item['combination']): item['model_probability']
                    for item in forecast['pools'][label]}
            pools[label] = {'snapshot': seal, 'rows': priced_top_five(dist, prices, label)}
        pools['TRIO'] = {'rows': forecast['pools']['TRIO'][:5]}
        races[number] = {'start_at': forecast['start_at'], 'horse_numbers': forecast['horse_numbers'],
                         'horse_names': forecast.get('horse_names'), 'pools': pools}
    doc['races'] = races


def _odds_source():
    extractor = Path(__file__).resolve().parents[1] / 'hkjc_race_extractor' / 'scripts'
    if str(extractor) not in sys.path:
        sys.path.insert(0, str(extractor))
    import hkjc_odds_capture
    return hkjc_odds_capture


def _live_window(forecasts, number, origin, now, day):
    from datetime import timedelta
    from hkjc_benter_stage2 import HK, timestamp
    start = timestamp(forecasts[number]["start_at"])
    if (start.astimezone(HK).date().isoformat() != day
            or origin >= min(timestamp(row["start_at"]) for row in forecasts.values())):
        raise ValueError("late or mismatched forecast")
    if now >= start:
        return "closed"
    if now < start - timedelta(minutes=10):
        return "early"
    return None


def _live_field(win, forecasts, number, observed, *, need_place=True):
    """Require WIN throughout. Only the WIN-only preview can omit PLA."""
    from hkjc_benter_stage2 import select_quote, timestamp
    start = timestamp(forecasts[number]["start_at"])
    quote = select_quote(win, int(number), start, cutoff=observed)
    if not quote:
        return False
    expected = {str(n) for n in forecasts[number]["horse_numbers"]}
    since = timestamp(quote["captured_at"])
    # A later snapshot cannot supply a price. It can invalidate the field.
    for item in win["snapshots"]:
        at = timestamp(item["captured_at"])
        if not since <= at <= observed:
            continue
        market = item["races"].get(number)
        if market is not None and (market.get("pre_race") is not True
                or market.get("scratched") != [] or set(market["runners"]) != expected
                or market.get("win_status") != "START_SELL"
                or (need_place and market.get("place_status") != "START_SELL")):
            return False
    return True


def _check_new_price(seal, snapshots, forecast, number, pool, origin):
    from datetime import timedelta
    from hkjc_benter_stage2 import timestamp
    at = timestamp(seal["captured_at"])
    start = timestamp(forecast["start_at"])
    if (origin > at or at > start - timedelta(minutes=10) or not verify_snapshot(seal)
            or sum(1 for s in snapshots if timestamp(s["captured_at"]) == at
                   and pool in s["races"].get(number, {})) != 1):
        raise ValueError("ambiguous or late price")
    market = seal["snapshot"]["races"][number][pool]
    # Earlier collectors truncated sub-seconds. Never add that tolerance to a precise timestamp.
    raw_clock = seal["snapshot"]["captured_at"]
    if timestamp(raw_clock) != at:
        raise ValueError("capture timestamp differs from sealed source")
    # isoformat() on the outer seal drops .000000, but the hashed original
    # retains it on the new collector. Only legacy whole-second input is coarse.
    precise = "." in raw_clock or "," in raw_clock
    resolution = timedelta(0) if precise else timedelta(microseconds=999999)
    for key in ("lastUpdateTime", "oddsLastUpdateTime"):
        if market.get(key) and timestamp(market[key]) > min(at + resolution, start - timedelta(minutes=10)):
            raise ValueError("future pool update")
    field = set(forecast["horse_numbers"])
    seen = set()
    for pair, value in market["odds"].items():
        key = frozenset(map(int, pair.split(",")))
        if (pair.count(",") != 1 or len(key) != 2 or not key <= field or key in seen
                or type(value) not in (int, float) or not math.isfinite(value) or value <= 1):
            raise ValueError("unexpected pair or price")
        seen.add(key)


def seal_live_prices(meeting, number, *, clock=None):
    """Attach only this race's T-10 quotes to an existing, unsettled prediction.

    No model fit, result lookup, settlement, network calls or waiting for a
    writer. Subsequent live ticks can retry on contention or a changing input.
    """
    import fcntl
    import json
    import os
    import re
    import tempfile
    from datetime import datetime, timezone
    from hkjc_benter_stage2 import timestamp, validate_history

    if not isinstance(number, str) or not re.fullmatch(r"[1-9]\d*", number):
        return "invalid"
    clock = clock or (lambda: datetime.now(timezone.utc))
    meeting = Path(meeting)
    output = meeting / "HKJC_Exotic_Shadow.json"
    if not output.is_file() or meeting.is_symlink():
        return "unavailable"
    source = _odds_source()
    day, venue = meeting.name.split("_", 1)
    code = {"ShaTin": "ST", "HappyValley": "HV"}[venue]
    with (meeting / ".hkjc_exotic_shadow.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        original, doc = source.read_observation(output)
        if (doc.get("meeting") != meeting.name or type(doc.get("schema_version")) is not int
                or doc["schema_version"] != 1 or "settlement" in doc or "failed_races" in doc
                or _digest(doc["prediction"]) != doc["prediction_sha256"]):
            return "invalid"
        forecasts = doc["prediction"]["races"]
        origin = timestamp(doc["sealed_at"])
        now = clock()
        window = _live_window(forecasts, number, origin, now, day)
        if window:
            return window
        old = set(doc["price_seals"].get(number, {}))
        if old == {"Q", "QP"}:
            refresh_prices(doc, [], now, day, quote_races=set())
            return "unchanged"
        win_path, ex_path = meeting / source.ODDS_HISTORY, meeting / source.EXOTIC_HISTORY
        try:
            win_raw, win = source.read_observation(win_path)
            ex_raw, ex = source.read_observation(ex_path)
        except FileNotFoundError:
            return "missing"
        validate_history(win, day, venue)
        source.check_exotic_history(ex, source.exotic_identity(day, venue, code))
        if (win.get("venue_code") != code or win.get("scoring_input") is not False
                or not _live_field(win, forecasts, number, now)
                or number in quote_vetoes(meeting, forecasts, as_of=now)):
            return "veto"
        snapshots = ex["snapshots"]
        old_races = doc.get("races", {})
        prior_numbers = set(doc["price_seals"])
        refresh_prices(doc, snapshots, now, day, quote_races={number})
        old_races[number] = doc["races"][number]
        doc["races"] = old_races
        for key in set(doc["price_seals"]) - prior_numbers - {number}:
            del doc["price_seals"][key]
        seals = doc["price_seals"][number]
        acquired = set(seals) - old
        if not acquired:
            return "missing"
        if doc.get("quote_vetoes"):
            doc["quote_vetoes"].pop(number, None)
        fd, tmp = tempfile.mkstemp(dir=meeting, prefix=".live-exotic-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(doc, handle, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            from contextlib import ExitStack
            from shared_wong_choi.immutable_snapshot import bounded_regular_read
            # Lock only for final revalidation and exchange. Card producers
            # have no common lock; their repeated checks remain best-effort.
            with ExitStack() as guards:
                for filename in (source.WIN_HISTORY_LOCK, source.EXOTIC_HISTORY_LOCK):
                    gate = guards.enter_context((meeting / filename).open("a"))
                    try:
                        fcntl.flock(gate, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return "busy"
                if (number in quote_vetoes(meeting, forecasts, as_of=clock())
                        or any(bounded_regular_read(p) != initial for p, initial in (
                            (output, original), (ex_path, ex_raw), (win_path, win_raw)))):
                    return "changed"
                final = clock()
                if final < now or _live_window(forecasts, number, origin, final, day):
                    return "closed"
                os.replace(tmp, output)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return "sealed" if len(seals) == 2 else "partial"


def capture_exotic_prices(meeting, race_date, venue_code, getter=None):
    """Use one request, parser and lock, retaining the original unpadded keys."""
    code = venue_code.upper()
    return _odds_source().capture_exotic_meeting(
        Path(meeting), race_date=race_date, venue={"ST": "ShaTin", "HV": "HappyValley"}[code],
        venue_code=code, label=None, getter=getter)


def confirmed_reserve_substitution(meeting, day, number, record, names):
    """Final result and the scored card must independently name the same new field."""
    import json
    if not is_confirmed_race(record, day, meeting.name[11:], number):
        return False
    field = reserve_substitution_field(record['results'], names)
    if field is None:
        return False
    try:
        logic = json.loads((meeting / f'Race_{int(number)}_Logic.json').read_text(encoding='utf-8'))
        return (str(logic['race_analysis']['race_number']) == str(number)
                and matching_field({'horse_numbers': [int(n) for n in field], 'horse_names': field},
                                   logic['horses'].items()))
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return False


def run_for_meeting(meeting_dir):
    """Seal a forward-only meeting forecast, then attach results when available.

    Never create a forecast after the first race; a missing or unverifiable
    snapshot, training history or timetable is reported instead of inferred.
    """
    import fcntl
    import hashlib
    import json
    import os
    import tempfile
    from datetime import datetime, timezone
    from wongchoi_paths import SnapshotArchiveOffline, prediction_snapshot_dir
    import model_probability as mp

    meeting = Path(meeting_dir)
    day = date.fromisoformat(meeting.name[:10]).isoformat()
    output = meeting / 'HKJC_Exotic_Shadow.json'
    deadline = None  # 今次新封先有；落盤前要再核對仲未開跑
    def write(doc):
        fd, tmp = tempfile.mkstemp(dir=meeting, prefix='.exotic-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(doc, f, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
                f.write('\n')
            if deadline is not None and datetime.now(timezone.utc) >= deadline:
                return False
            os.replace(tmp, output)
            return True
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def skip(reason, **detail):
        """合理嘅未封印（例如混合模型未夠 20 個賽日）要留低原因，健康檢查先分得出係咪壞咗。"""
        path = meeting / SKIPPED_NAME
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'meeting': meeting.name, 'status': reason, **detail}, ensure_ascii=False) + '\n',
                       encoding='utf-8')
        os.replace(tmp, path)
        return {'status': reason, **detail}

    with (meeting / '.hkjc_exotic_shadow.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if output.exists():
            doc = json.loads(output.read_text(encoding='utf-8'))
        else:
            try:
                root = prediction_snapshot_dir(meeting, 'Prediction_Snapshots')
                candidates = []
                for manifest_path in root.glob('*/manifest.json'):
                    try:
                        raw = manifest_path.read_bytes()
                        manifest = json.loads(raw)
                        created = datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
                        if created.utcoffset() is None or not manifest.get('immutable_prediction_snapshot'):
                            continue
                        entries = {x['name']: x['sha256'] for x in manifest['files']}
                        def checked(name):
                            data = (manifest_path.parent / name).read_bytes()
                            if hashlib.sha256(data).hexdigest() != entries[name]:
                                raise ValueError('snapshot digest mismatch')
                            return data
                        times = json.loads(checked('Race_Start_Times.sealed.json'))
                        starts = {k: datetime.fromisoformat(v.replace('Z', '+00:00')) for k, v in times['races'].items()}
                        logic_races = {m.group(1) for name in entries if (m := re.fullmatch(r'Race_(\d+)_Logic\.json', name))}
                        if times.get('missing') or set(starts) != logic_races:
                            continue
                        if not starts or any(t.utcoffset() is None for t in starts.values()):
                            continue
                        if datetime.fromisoformat(times['decision_at'].replace('Z', '+00:00')) != created:
                            continue
                        if created >= min(starts.values()):
                            continue
                        candidates.append((created, manifest_path, raw, entries, starts))
                    except FileNotFoundError:
                        continue
                    except (ValueError, KeyError, TypeError):
                        continue
                if not candidates:
                    (meeting / SKIPPED_NAME).unlink(missing_ok=True)
                    return {'status': 'no_verified_snapshot'}
                core = mp._core()
                if core.publication.requires_receipt(meeting):
                    # 切換日起只封真係上過板嗰份；較新但發佈失敗嘅快照唔算。
                    published, _, first_post = core.select_prerace_snapshot(meeting, names=('Prediction_Snapshots',))
                    candidates = [c for c in candidates if c[1].parent == published
                                  and first_post is not None and min(c[4].values()) == first_post]
                    if not candidates:
                        (meeting / SKIPPED_NAME).unlink(missing_ok=True)
                        return {'status': 'no_published_snapshot'}
                created, manifest_path, raw, entries, starts = max(candidates, key=lambda x: x[0])
                if datetime.now(timezone.utc) >= min(starts.values()):
                    return {'status': 'too_late_to_seal'}
                (meeting / SKIPPED_NAME).unlink(missing_ok=True)
                history, _ = mp.collect('hkjc', meeting.parent, until=day, fail_offline=True)
                # 有效模型：純引擎同混合各自校準；成個賽日要同一個模型先封。
                models = set()
                for number in starts:
                    name = f'Race_{int(number)}_Logic.json'
                    try:
                        logic = (manifest_path.parent / name).read_bytes()
                        if hashlib.sha256(logic).hexdigest() != entries[name]:
                            raise ValueError('snapshot digest mismatch')
                        models.add(mp.effective_model_id(json.loads(logic)))
                    except (OSError, ValueError, KeyError, TypeError, AttributeError):
                        return {'status': 'no_valid_races'}
                if not models <= set(mp.known_model_ids('hkjc')):
                    raise ValueError('unknown model version')
                if len(models) != 1:
                    return skip('mixed_model_versions', models=sorted(models))
                mid = models.pop()
                if mid not in mp.known_model_ids('hkjc'):
                    raise ValueError('unknown model version')
                history = mp.effective_model_races(history, mid)
                history = mp.eligible(history, 'hkjc')
                params = mp.params_before(history, day, 'hkjc')
                if params.get('status') == 'insufficient':
                    return skip('insufficient_calibration', models=[mid], n_days=params['n_days'])
                params.update(model_id=mid, calibration=mp.SPLIT_CALIBRATION)
                training = []
                for race in history:
                    rows = race['rows']
                    positions = [r['pos'] for r in rows]
                    if any(positions.count(p) != 1 for p in (1, 2, 3)):
                        continue
                    training.append({'date': race['date'], 'model_id': mid,
                                     'x': np.array([r['ability'] for r in rows]),
                                     'n': len(rows), 'order': [positions.index(p) for p in (1, 2, 3)]})
                fit = fit_before(training, day, params, mid)
                races = {}
                for number, start in sorted(starts.items(), key=lambda x: int(x[0])):
                    name = f'Race_{int(number)}_Logic.json'
                    path = manifest_path.parent / name
                    try:
                        logic = path.read_bytes()
                        if hashlib.sha256(logic).hexdigest() != entries[name]:
                            continue
                        horses = json.loads(logic)['horses']
                        names = {str(int(k)): v['horse_name'] for k, v in horses.items()}
                        if any(not isinstance(name, str) or not normalize_horse_name(name) for name in names.values()):
                            continue
                        records = sorted((int(k), v['python_auto']) for k, v in horses.items())
                        numbers = [n for n, _ in records]
                        ability = [float(v['ability_score_raw']) for _, v in records]
                        dist = probabilities(numbers, mp.win_probs(ability, params['beta_win']),
                                             mp.top3_probs(ability, params, 'hkjc'), fit, day)
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                    pools = {label: [{'combination': list(k), 'model_probability': v}
                                     for k, v in sorted(dist[label].items(), key=lambda x: (-x[1], x[0]))]
                             for label in ('Q', 'QP', 'TRIO')}
                    races[number] = {'start_at': start.isoformat(), 'horse_numbers': numbers, 'horse_names': names, 'pools': pools}
                if len(races) != len(starts):
                    return {'status': 'no_valid_races'}
                doc = {'schema_version': 1, 'meeting': meeting.name, 'sealed_at': datetime.now(timezone.utc).isoformat(),
                       'prediction_snapshot': str(manifest_path.parent),
                       'prediction_manifest_sha256': hashlib.sha256(raw).hexdigest(),
                       'params': params, 'fit': fit,
                       'prediction': {'races': races}, 'price_seals': {}}
                doc['prediction_sha256'] = _digest(doc['prediction'])
                deadline = min(starts.values())
            except SnapshotArchiveOffline:
                return {'status': 'snapshot_offline'}
        try:
            source = _odds_source()
            odds_path = meeting / source.EXOTIC_HISTORY
            snapshots, history_status = [], None
            try:
                _, odds_doc = source.read_observation(odds_path)
                venue = meeting.name[11:]
                code = {"ShaTin": "ST", "HappyValley": "HV"}[venue]
                source.check_exotic_history(odds_doc, source.exotic_identity(day, venue, code))
                snapshots = odds_doc['snapshots']
            except FileNotFoundError:
                pass
            except (OSError, KeyError, TypeError, ValueError):
                # A foreign or unbound file must neither generate new prices
                # nor prevent settlement of an already verified forecast.
                history_status = "unverified"
            if doc.get("meeting") != meeting.name or doc.get("schema_version") != 1:
                return {"status": "seal_error", "path": str(output)}
            vetoes = checked_quote_vetoes(meeting, doc["prediction"]["races"])
            allowed = set(doc["prediction"]["races"]) - set(vetoes)
            if vetoes:
                doc["quote_vetoes"] = vetoes
            else:
                doc.pop("quote_vetoes", None)
            refresh_prices(doc, snapshots, datetime.now(timezone.utc), day, quote_races=allowed)
        except (KeyError, TypeError, ValueError, OSError):
            return {'status': 'seal_error', 'path': str(output)}
        info = {'path': str(output), 'quote_vetoes': vetoes}
        if history_status:
            info["history"] = history_status
        verified = _verified_results(meeting)
        if not verified.complete and verified.reason == _NO_RESULTS:
            if not write(doc):
                return {'status': 'too_late_to_seal'}
            if doc.get('excluded_races'):
                # 剔出要有官方檔撐住；檔案唔見咗就報錯，檔案返嚟會重新結算。
                doc.setdefault('settlement', {'rows': []})['status'] = 'settle_error'
                if not write(doc):
                    return {'status': 'too_late_to_seal'}
            status = 'sealed' if 'settlement' not in doc else 'settled'
            if (doc.get('settlement') or {}).get('status') == 'settle_error':
                status = 'settle_error'
            return {'status': status, **info}
        doc.pop('failed_races', None)
        doc.pop('excluded_races', None)
        if not verified.complete or meeting.name != f'{day}_{meeting.name[11:]}':
            # 未齊／衝突／壞檔／多份原件：統一入口唔放行就成日唔結算（唔拋錯、唔留舊結果）
            doc['settlement'] = {'status': 'settle_error', 'rows': []}
            if not write(doc):
                return {'status': 'too_late_to_seal'}
            return {'status': 'settle_error', 'results': verified.status, **info}
        result_file, results = verified.path, verified.races
        dividends = _dividends(meeting, day, results)
        settled = []
        invalid = []
        excluded = {}
        for number, race in doc['races'].items():
            field = race['horse_numbers']
            rows, scratches, numbers = [], [], []
            try:
                names = race['horse_names']
                if any(type(n) is not int for n in field) or len(field) != len(set(field)) or set(names) != {str(n) for n in field} or any(
                        not isinstance(name, str) or not normalize_horse_name(name) for name in names.values()):
                    raise ValueError('invalid sealed runner identities')
                if any(len(row['combination']) != (3 if pool == 'TRIO' else 2)
                       or len(set(row['combination'])) != len(row['combination'])
                       or any(type(n) is not int for n in row['combination'])
                       or not set(row['combination']).issubset(field)
                       for pool, data in race['pools'].items() for row in data['rows']):
                    raise ValueError('invalid sealed combinations')
                record = results[str(number)]
                if (not isinstance(record, dict) or not isinstance(record.get("results"), list)
                        or record.get("provisional", False) is not False):
                    raise ValueError('not a confirmed result')
                if confirmed_reserve_substitution(meeting, day, number, record, names):
                    # 後備馬頂替咗封印馬嘅號碼：預測嘅陣容冇跑過，成場剔出，唔計中亦唔計錯。
                    excluded[number] = 'reserve_substitution'
                    continue
                for raw in record['results']:
                    if is_unsealed_withdrawal(raw, names.values()):
                        continue
                    placing = result_position(raw.get('pos'))
                    status = 'ran' if placing is not None else ('scratched' if classify(raw.get('pos')) == 'scratched' else 'unknown')
                    horse_no = int(raw['horse_no'])
                    if (str(horse_no) not in names or not isinstance(raw.get('horse_name'), str)
                            or not normalize_horse_name(raw['horse_name'])
                            or normalize_horse_name(raw['horse_name']) != normalize_horse_name(names[str(horse_no)])):
                        raise ValueError('runner identity mismatch')
                    numbers.append(horse_no)
                    if status == 'unknown':
                        raise ValueError('unknown result status')
                    if status == 'scratched':
                        scratches.append(horse_no)
                    else:
                        rows.append({'horse_no': horse_no, 'placing': placing})
            except (KeyError, TypeError, ValueError, AttributeError):
                numbers = []
            scratched = set(scratches)
            if (len(field) != len(set(field)) or len(numbers) != len(set(numbers))
                    or set(numbers) != set(field)):
                # A field mismatch invalidates every combination for this race.
                # Keep the original error signal, never discard other verified races.
                invalid.append(number)
                continue
            top = [r for r in rows if 1 <= r['placing'] <= 3]
            if len(top) != 3 or {r['placing'] for r in top} != {1, 2, 3}:
                continue
            top.sort(key=lambda r: r['placing'])
            winners = {'Q': set(r['horse_no'] for r in top[:2]), 'QP': set(r['horse_no'] for r in top),
                       'TRIO': set(r['horse_no'] for r in top)}
            for pool, data in race['pools'].items():
                for row in data['rows']:
                    combo = sorted(row['combination'])
                    void = bool(set(combo) & scratched)
                    hit = None if void else set(combo).issubset(winners[pool])
                    settled.append({'kind': 'result', 'date': day, 'venue': meeting.name[11:],
                                    'race': int(number), 'pool': pool, 'combo': combo,
                                    'hit': hit, 'dividend': dividends.get((int(number), pool, tuple(combo))) if hit else None,
                                    'status': 'void' if void else 'settled'})
        if excluded:
            doc['excluded_races'] = excluded
            info['excluded_races'] = excluded
        if invalid:
            doc['failed_races'] = invalid
            doc['settlement'] = {'status': 'settle_error', 'rows': settled}
            if settled:
                doc['settlement'].update(source=result_file.name, dividend_unit_hkd=10)
            if not write(doc):
                return {'status': 'too_late_to_seal'}
            return {'status': 'settle_error', 'failed_races': invalid, **info}
        if settled:
            doc['settlement'] = {'source': result_file.name, 'dividend_unit_hkd': 10, 'rows': settled}
        elif 'settlement' in doc:
            del doc['settlement']
        if not write(doc):
            return {'status': 'too_late_to_seal'}
        return {'status': 'settled' if settled else 'sealed', **info}


def main(argv=None):
    import argparse
    import json
    parser = argparse.ArgumentParser(description='HKJC exotic forward shadow')
    parser.add_argument('meeting_dir', type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(run_for_meeting(args.meeting_dir), ensure_ascii=False))


if __name__ == '__main__':
    main()
