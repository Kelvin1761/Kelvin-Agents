"""Read-only AU Benter shadow preview, separate from the sealed evidence."""
from __future__ import annotations

import json
import hashlib
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import au_benter_stage2 as b
import au_early_prices
from au_bsp import LOG_ROOT
from au_racing_engine.market_reference import places_paid

SYD = ZoneInfo('Australia/Sydney')


def build_preview(now, *, data_root=None, log_root=None):
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('timezone required')
    day = now.astimezone(SYD).date().isoformat()
    root = Path(data_root) if data_root is not None else b.model_probability.default_root('au')
    logs = Path(log_root) if log_root is not None else LOG_ROOT
    history, _ = b.model_probability.collect('au', root, until=day, fail_offline=True)
    prior = [r for r in history if r['date'] < day]
    prior = b.model_probability.current_model_races(prior, 'au', b.model_probability.model_id('au'),
                                                   b.model_probability.au_model_epoch())
    context = {'day': day, 'prior': prior,
               'params': b.model_probability.params_before(prior, day, 'au', warmup=20),
               'predictions': b._read_rows(root / 'AU_Benter_Stage2.jsonl'),
               'results': b._read_rows(root / 'AU_Benter_Stage2_Results.jsonl'), 'log_root': logs}
    core = b.model_probability._core()
    try:
        catalogues = b._read_rows(logs / day / 'catalogue.jsonl')
    except (OSError, ValueError):
        catalogues = []
    output = []
    odds_index = au_early_prices.odds_index(root)
    for meeting in b.model_probability.meeting_list('au', root):
        if meeting.name[:10] != day:
            continue
        snap, created, cutoff = core.select_prerace_snapshot(meeting, 'au')
        if snap is None or created is None or cutoff is None or created > now:
            continue
        races = core.load_prediction_rows(Path(snap), 'au')
        early_path = odds_index.get(meeting.name)
        snapshots = []
        odds_hash = None
        if early_path:
            try:
                raw = early_path.read_bytes()
                odds_hash = hashlib.sha256(raw).hexdigest()
                for item in json.loads(raw).get('snapshots', []):
                    try:
                        t = datetime.fromisoformat(item['captured_at'])
                        if t.tzinfo is None:
                            t = t.replace(tzinfo=SYD)
                        if au_early_prices.before_cutoff(t, day):
                            snapshots.append((t, item.get('races') or {}))
                    except (KeyError, TypeError, ValueError):
                        continue
            except (OSError, ValueError, TypeError, AttributeError):
                early_path = None
        venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting.name[11:], flags=re.I)
        for race, rows in sorted(races.items()):
            if (len(rows) < 2 or any(x.get('ability_score') is None or not x.get('horse_name') for x in rows)
                    or len({x['horse_name'] for x in rows}) != len(rows)
                    or len({x['horse_no'] for x in rows}) != len(rows)):
                continue
            names = [x['horse_name'] for x in rows]
            cats = [c for c in catalogues if c.get('type') == 'WIN'
                    and b.normalise_name(c.get('venue', '')) == b.normalise_name(venue)
                    and re.match(r'^R' + str(int(race)) + r'\b', c.get('name', ''), re.I)]
            try:
                start = b._time(cats[0]['start']) if len(cats) == 1 else None
                if start and start.astimezone(SYD).date().isoformat() != day:
                    start = None
            except (KeyError, ValueError, TypeError):
                start = None
            if start is None or now >= start:
                continue  # 冇唯一開跑時間就唔預覽，免得截點退返 now（Astra r3）
            effective_cutoff = min(now, start - timedelta(minutes=10))
            candidates = [(t, prices) for t, prices in snapshots if t <= effective_cutoff]
            early_time, best = max(candidates, key=lambda item: item[0]) if candidates else (None, {})
            prices = {}
            for race_no, runners in best.items():
                prices[str(race_no)] = {}
                for number, quotes in (runners or {}).items():
                    try:
                        value = float((quotes or {}).get('Sportsbet-FixedPlace'))
                        if value > 1:
                            prices[str(race_no)][str(number)] = value
                    except (TypeError, ValueError):
                        continue
            preview_odds = {'prices': prices, 'sha256': odds_hash} if odds_hash else None
            for arm in ('bf_t10', 'bf_place_t10', 'sb_place_early'):
                computed = b.compute_stage2(arm, context, {'rows': rows, 'number': race,
                                            'venue': venue, 'created': created,
                                            'early_path': early_path, 'early_time': early_time,
                                            'preview_odds': preview_odds}, effective_cutoff)
                quote = computed['source']
                pi = computed.get('pi')
                k = computed.get('k') or (places_paid(len(rows)) if arm != 'bf_t10' else None)
                valid = bool(pi)
                f = computed.get('f')
                if f is None and not pi:
                    abilities = {x['horse_name']: float(x['ability_score']) for x in rows}
                    if arm == 'bf_t10':
                        f = b.fundamental_probs(abilities, context['params'], day)
                    elif k in (2, 3):
                        params = (b.model_probability.top2_params_before(prior, day, 'au', warmup=20)
                                  if k == 2 else context['params'])
                        if params.get('status') == 'ok' and params.get('fit_until') and params['fit_until'] < day:
                            values = list(abilities.values())
                            probs = (b.model_probability.top2_probs(values, params) if k == 2
                                     else b.model_probability.top3_probs(values, params, 'au'))
                            f = dict(zip(abilities, map(float, probs)))
                # The market remains displayable even during calibration warmup.
                p = computed.get('p')
                if pi and computed is None:
                    p = None
                output.append({'meeting': meeting.name, 'race': race, 'arm': arm,
                               'quote_at': (datetime.fromtimestamp(quote['ts'] / 1000, SYD).isoformat() if valid and 'ts' in quote else quote.get('captured_at') if valid else None),
                               'locked': (bool(start and now >= start - timedelta(minutes=10))
                                          or (arm == 'sb_place_early' and not au_early_prices.before_cutoff(now, day))),
                               'k': k, 'warmup': computed['coefficients']['version'] if computed.get('coefficients') else 'calibration_insufficient',
                               'runners': [{'no': x['horse_no'], 'name': x['horse_name'],
                                            'f': f.get(x['horse_name']) if f else None,
                                            'pi': pi.get(x['horse_name']) if pi else None,
                                            'p': p.get(x['horse_name']) if p else None} for x in rows]})
    return {'day': day, 'generated_at': now.isoformat(), 'label': 'Shadow・未驗證', 'races': output}


def write_preview(now=None, *, data_root=None, log_root=None):
    now = now or datetime.now(SYD)
    root = Path(data_root) if data_root is not None else b.model_probability.default_root('au')
    payload = build_preview(now, data_root=root, log_root=log_root)
    root.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.benter-preview-', dir=root)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            fh.write('\n')
        os.replace(name, root / 'AU_Benter_Preview.json')
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return payload


def throttled_worker(root=None, timeout=20, interval=120):
    """Cross-process throttle; one worker covers all meetings, including new ones."""
    import fcntl
    import subprocess
    import sys
    import time

    root = Path(root) if root is not None else b.model_probability.default_root('au')
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.benter-preview.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'busy'
        lock.seek(0)
        try:
            last = float(lock.read())
        except ValueError:
            last = 0
        now = time.time()
        if 0 <= now - last < interval:
            return 'throttled'
        lock.seek(0)
        lock.truncate()
        lock.write(str(now))
        lock.flush()
        try:
            subprocess.run([sys.executable, __file__, '--compute', str(root)], timeout=timeout, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
            with (root / 'AU_Benter_Preview.warning.log').open('a', encoding='utf-8') as warnings:
                warnings.write(f'{datetime.now(SYD).isoformat()} Benter preview warning: {type(exc).__name__}: {exc}\n')
            return 'failed'
        return 'ok'


if __name__ == '__main__':
    import sys
    if sys.argv[1] == '--compute':
        write_preview(data_root=Path(sys.argv[2]))
    elif sys.argv[1] == '--worker':
        throttled_worker()
