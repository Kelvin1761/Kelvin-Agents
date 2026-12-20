"""Point-in-time AU exotic shadow; successful races are immutable."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sys
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPTS = Path(__file__).resolve().parent.parent / 'au_wong_choi_auto' / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import au_exotic_probability as exotic


def _first_topn(evidence, race_no, now, start, result):
    """Record only the first race snapshot, never a later substitute."""
    from au_racing_engine.market_reference import places_paid
    sydney = ZoneInfo('Australia/Sydney')
    if any(t.tzinfo is None or t.utcoffset() is None for t in (now, start)):
        return None
    now, start = now.astimezone(sydney), start.astimezone(sydney)
    candidates = []
    for snap in evidence['document']['snapshots']:
        try:
            at = datetime.fromisoformat(snap['captured_at'])
            if at.tzinfo is None or at.utcoffset() is None:
                continue
            at = at.astimezone(sydney)
            if (at.date() == start.date() and at <= now and at < start
                    and str(race_no) in (snap.get('races') or {})):
                candidates.append((at, snap))
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    if not candidates:
        return None
    first = min(at for at, _ in candidates)
    matches = [snap for at, snap in candidates if at == first]
    if len(matches) != 1:
        return None
    prices = (matches[0].get('topn') or {}).get(str(race_no))
    if not isinstance(prices, dict) or not prices:
        return None
    # The price time is when Sportsbet quoted it, not when the snapshot file was written.
    try:
        price_at = datetime.fromisoformat((matches[0].get('topn_captured_at') or {})[str(race_no)])
        if price_at.tzinfo is None or price_at.utcoffset() is None or price_at.astimezone(sydney) >= start:
            return None
        price_at = price_at.astimezone(sydney)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    runners = {str(r.get('no')): r for r in result.get('runners', [])}
    try:
        probability_at = datetime.fromisoformat(result['quote_captured_at'])
        if probability_at.tzinfo is None or probability_at.utcoffset() is None:
            raise ValueError('naive probability timestamp')
        probability_at = probability_at.astimezone(sydney)
    except (KeyError, TypeError, ValueError):
        probability_at = None
    k = places_paid(len(runners)) if runners else None
    entries = {}
    for number, markets in prices.items():
        if not isinstance(markets, dict):
            continue
        for label, price in markets.items():
            if label not in ('top2', 'top3', 'top4') or not exotic._valid_price(price):
                continue
            item = {'odds': float(price), 'ev': None}
            runner = runners.get(str(number), {})
            p = runner.get('p_place') if label == f'top{k}' else None
            if probability_at is None:
                item['ev_reason'] = 'probability_time_unavailable'
            elif probability_at > price_at:
                item['ev_reason'] = 'probability_after_price'
            elif result.get('field_source') not in ('sb_status', 'quote_only'):
                # Racecard state may have been read after the quote; its timestamp is not sealed.
                item['ev_reason'] = 'field_time_unavailable'
            elif isinstance(p, (int, float)) and 0 <= p <= 1:
                item.update(p=float(p), p_source=f"{result.get('source')}_projected_place", ev=float(p) * float(price) - 1)
            else:
                item['ev_reason'] = 'probability_unavailable'
            entries.setdefault(str(number), {})[label] = item
    return {'captured_at': price_at.isoformat(), 'snapshot_at': first.isoformat(), 'runners': entries} if entries else None


def _price_combinations(result, meeting, race_no, start, clock, reserve=None):
    """Quote selected combinations once, without changing their ranking."""
    selected = [(label, combo) for i in range(5) for label in ('Q', 'Exacta', 'Trifecta')
                for combo in (result.get(label) or [])[i:i + 1] if combo.get('price') is None]
    if not selected:
        return
    try:
        if clock() >= start:
            for _, combo in selected:
                combo['price_reason'] = 'after_jump'
            return
        probability_at = datetime.fromisoformat(result['sealed_at'])
        scripts_root = str(Path(__file__).resolve().parent.parent)
        if scripts_root not in sys.path:
            sys.path.insert(0, scripts_root)
        import sb_exotic_price as sb
        # Kelvin's cap is 3 price quotes per race, across every supplement round (persisted);
        # the 2 discovery GETs are budgeted separately. Check before any network call.
        remaining = 3 - int(result.get('quote_attempts') or 0)
        if remaining <= 0:
            for _, combo in selected:
                combo['price_reason'] = 'request_limit'
            return
        venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting.name[11:], flags=re.I)
        requests = sb.RaceRequests(clock=clock, start=start)
        card = sb.racecard(meeting.name[:10], venue, race_no, clock=clock, start=start, request=requests)
        quoter = sb.Quoter(card, clock=clock, start=start, request=requests, max_requests=remaining)
        for label, combo in selected:
            before = quoter.count
            # Stop before the durable reservation, even when more combinations
            # are available. A crash must never leave a fourth attempt on disk.
            if before >= remaining:
                combo['price_reason'] = 'request_limit'
                combo['ev_reason'] = 'price_unavailable'
                continue
            # Reserve the attempt on disk before the POST, so a killed worker cannot under-count.
            result['quote_attempts'] = int(result.get('quote_attempts') or 0) + 1
            if reserve is not None:
                reserve()
            quote, reason = quoter.quote(label, combo['combo'])
            if quoter.count == before:  # no POST was sent: refund the reservation
                result['quote_attempts'] -= 1
            if quote and not datetime.fromisoformat(quote['price_captured_at']) < start:
                quote, reason = None, 'after_jump'  # a price is only valid if quoted before the jump
            if not quote:
                if quoter.count > before:
                    # Subsequent passes can report request_limit or after_jump.
                    # Preserve the reason returned by the actual request.
                    combo['last_quote_failure'] = reason
                combo['price_reason'] = reason
                combo['ev_reason'] = 'price_unavailable'
                continue
            combo.update(quote)
            if label == 'Q' and 'fixed_q_evidence' not in result:
                pair = sb.fixed_q_evidence(card, combo['combo'], quote, sealed=probability_at, start=start,
                                           request_body=getattr(quoter, 'last_request', None))
                if pair:
                    # Local-only research evidence. Do not publish the raw book,
                    # change selections, or revise the original probability seal.
                    result['fixed_q_evidence'] = pair
            combo.pop('price_reason', None)
            combo.pop('last_quote_failure', None)
            combo.pop('ev_reason', None)
            combo['ev'] = None
            try:
                source_at = datetime.fromisoformat(result['quote_captured_at'])
                price_at = datetime.fromisoformat(quote['price_captured_at'])
                if source_at.tzinfo is None or source_at.utcoffset() is None:
                    raise ValueError('naive time')
                if probability_at.tzinfo is None or probability_at.utcoffset() is None:
                    raise ValueError('naive time')
                if max(source_at, probability_at) > price_at:
                    combo['ev_reason'] = 'probability_after_price'
                elif result.get('field_source') not in ('sb_status', 'quote_only'):
                    combo['ev_reason'] = 'field_time_unavailable'
                elif not isinstance(combo.get('p'), (int, float)) or not 0 <= combo['p'] <= 1:
                    combo['ev_reason'] = 'probability_unavailable'
                else:
                    combo['ev'] = combo['p'] * combo['price'] - 1
                    combo['bonus_conversion'] = combo['p'] * (combo['price'] - 1)
            except (KeyError, ValueError, TypeError):
                combo['ev_reason'] = 'probability_time_unavailable'
    except Exception as exc:  # quotation is optional
        for _, combo in selected:
            if combo.get('price') is None:
                combo['price_reason'] = 'after_jump' if clock() >= start else f'{type(exc).__name__}: {exc}'
                combo['ev_reason'] = 'price_unavailable'


def _count_outcome(outcome, result):
    if outcome is not None:
        outcome['sealed'] += bool(result.get('sealed_at'))
        outcome['failed'] |= (result.get('status') in {'error', 'unavailable'}
                              and result.get('reason') not in {'already_sealed', 'after_jump'})


def run_for_meeting(meeting_dir, now, lock_timeout=30, *, clock=None, outcome=None):
    meeting = Path(meeting_dir)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now must be timezone-aware')
    clock = clock or (lambda: datetime.now(now.tzinfo))
    path = meeting / 'AU_Exotic_Shadow.json'
    # The lock covers reading, calculating and atomic replacement across scheduler runs.
    with (meeting / '.au_exotic_shadow.lock').open('a') as lock:
        deadline = time.monotonic() + lock_timeout
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f'AU exotic shadow lock timeout: {meeting.name}')
                time.sleep(min(.1, max(0, deadline - time.monotonic())))
        if path.exists():
            doc = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(doc, dict) or not isinstance(doc.get('races'), dict):
                raise ValueError('invalid existing shadow file')
        else:
            doc = {'races': {}}
        odds_path = exotic.early.odds_index(exotic.model_probability.default_root('au'), meeting.name).get(meeting.name)
        race_numbers = set()
        match = re.search(r'Race\s+(\d+)-(\d+)', meeting.name, re.I)
        if match:
            race_numbers.update(range(int(match.group(1)), int(match.group(2)) + 1))
        evidence = None
        if odds_path:
            evidence = exotic._odds_evidence(odds_path)
            for snap in evidence['document']['snapshots']:
                race_numbers.update(int(n) for n in (snap.get('races') or {}) if str(n).isdigit())
        code_sha = hashlib.sha256(Path(exotic.__file__).read_bytes() + Path(__file__).read_bytes()).hexdigest()
        pending = [n for n in sorted(race_numbers)
                   if not doc['races'].get(str(n), {}).get('sealed_at')]
        for no in pending:
            key = str(no)
            try:
                now = clock()
                result = exotic.race_exotics(meeting, no, now)
                for label in ('Q', 'Duet', 'Exacta', 'Trifecta', 'First4'):
                    for combo in result.get(label) or []:
                        combo['price'] = None
                if result.get('status') == 'ok':
                    if not result.get('odds_sha256') or not result.get('quote_captured_at'):
                        raise ValueError('successful race lacks quote evidence')
                    start = datetime.fromisoformat(result['race_start'])
                    if start.tzinfo is None or start.utcoffset() is None:
                        raise ValueError('successful race lacks timezone-aware start')
                    now = clock()
                    if now >= start:
                        result = {'status': 'unavailable', 'reason': 'after_jump'}
                    else:
                        # Recording is optional and cannot affect sealing. Only use the
                        # same immutable odds evidence used by the probability calculation.
                        try:
                            if evidence and evidence.get('sha256') == result['odds_sha256']:
                                topn = _first_topn(evidence, no, now, start, result)
                                if topn:
                                    result['topn'] = topn
                        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                            pass
                        result['sealed_at'] = now.isoformat()
                    result['code_sha256'] = code_sha
                json.dumps(result, allow_nan=False)
            except Exception as exc:  # noqa: BLE001 - isolate each race
                result = {'status': 'error', 'detail': f'{type(exc).__name__}: {exc}'}
            # Retry every unsealed race, including newly opened markets. Avoid
            # re-syncing identical waiting rows. Always commit the last attempt
            # as a heartbeat and every change, seal or error immediately.
            if (no != pending[-1] and not result.get('sealed_at')
                    and result.get('status') in ('unavailable', 'incomplete_prices')
                    and doc.get('code_sha256') == code_sha
                    and json.dumps(doc['races'].get(key), sort_keys=True) ==
                    json.dumps(result, sort_keys=True)):
                _count_outcome(outcome, result)
                continue
            doc['races'][key] = result
            doc['generated_at'] = now.isoformat()
            doc['code_sha256'] = code_sha
            fd, name = tempfile.mkstemp(prefix='.au-exotic-', suffix='.tmp', dir=meeting)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as out:
                    json.dump(doc, out, ensure_ascii=False, indent=2, allow_nan=False)
                    out.flush()
                    os.fsync(out.fileno())
                if result.get('sealed_at') and clock() >= start:
                    result = {'status': 'unavailable', 'reason': 'after_jump'}
                    doc['races'][key] = result
                    with open(name, 'w', encoding='utf-8') as out:
                        json.dump(doc, out, ensure_ascii=False, indent=2, allow_nan=False)
                        out.flush()
                        os.fsync(out.fileno())
                os.replace(name, path)
                _count_outcome(outcome, result)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
        return doc


def supplement_prices(meetings, *, clock=None, budget=55):
    """Update only quote fields on existing sealed races, under the seal lock."""
    clock = clock or (lambda: datetime.now(ZoneInfo('Australia/Sydney')))
    deadline = time.monotonic() + budget
    for meeting in meetings:
        meeting = Path(meeting)
        path = meeting / 'AU_Exotic_Shadow.json'
        if not path.exists() or time.monotonic() >= deadline:
            continue
        with (meeting / '.au_exotic_shadow.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            doc = json.loads(path.read_text(encoding='utf-8'))
            for no, result in doc.get('races', {}).items():
                if time.monotonic() >= deadline:
                    return
                if not result.get('sealed_at') or not result.get('race_start'):
                    continue
                start = datetime.fromisoformat(result['race_start'])
                def write(doc=doc, meeting=meeting, path=path):
                    fd, name = tempfile.mkstemp(prefix='.au-exotic-', suffix='.tmp', dir=meeting)
                    try:
                        with os.fdopen(fd, 'w', encoding='utf-8') as out:
                            json.dump(doc, out, ensure_ascii=False, indent=2, allow_nan=False)
                            out.flush()
                            os.fsync(out.fileno())
                        os.replace(name, path)
                    finally:
                        if os.path.exists(name):
                            os.unlink(name)
                _price_combinations(result, meeting, no, start, clock, reserve=write)
                write()


def worker(root=None, now=None, interval=120):
    """Run beside the Benter preview, at most once per interval across processes."""
    worker_started = time.monotonic()
    now = now or datetime.now(ZoneInfo('Australia/Sydney'))
    from fixed_q_evidence import AU_EXOTIC_START_HM
    if (now.hour, now.minute) < AU_EXOTIC_START_HM:
        return 'skipped_before_cutoff'
    root = Path(root) if root is not None else exotic.model_probability.default_root('au')
    with (root / '.au-exotic-shadow-worker.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'skipped_busy'
        lock.seek(0)
        try:
            last = float(lock.read())
        except ValueError:
            last = 0
        current = time.time()
        if 0 <= current - last < interval:
            return 'skipped_throttled'
        failed = False
        outcome = {'sealed': 0, 'failed': False}
        for meeting in sorted(root.glob(f'{now.date().isoformat()} * Race *-*')):
            if meeting.is_dir():
                try:
                    run_for_meeting(meeting, now, outcome=outcome)
                except Exception as exc:  # noqa: BLE001
                    print(f'AU exotic shadow {meeting.name}: {type(exc).__name__}: {exc}', file=sys.stderr)
                    failed = True
        meetings = sorted(root.glob(f'{now.date().isoformat()} * Race *-*'))
        remaining = min(60, 110 - (time.monotonic() - worker_started))
        if remaining > 0 and any((meeting / 'AU_Exotic_Shadow.json').exists() for meeting in meetings):
            try:
                subprocess.run([sys.executable, str(Path(__file__).resolve()), '--supplement',
                                str(root), now.date().isoformat()], timeout=remaining, check=False)
            except (subprocess.TimeoutExpired, OSError) as exc:
                print(f'AU exotic price supplementation: {exc}', file=sys.stderr)
        if failed or outcome['failed']:
            return 'failed'
        if not outcome['sealed']:
            return 'skipped_no_seal'
        lock.seek(0)
        lock.truncate()
        lock.write(str(time.time()))
        lock.flush()
        return 'sealed'


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--supplement':
        supplement_prices(sorted(Path(sys.argv[2]).glob(f'{sys.argv[3]} * Race *-*')))
        sys.exit(0)
    status = worker()
    print(json.dumps({'status': status}))
    sys.exit(1 if status == 'failed' else 0)
