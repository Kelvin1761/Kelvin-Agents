"""Evaluate only independently verified HKJC Benter shadow evidence."""
import hashlib
import json
import math
import random
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import hkjc_benter_stage2 as stage

PASS_MARGIN = 1e-9  # 下界要實質大過 0；浮點噪音唔算優勢（Astra r4）


def evaluate(root, since='2026-12-16', minimum=60, code_version=stage.WIN_CODE_VERSION):
    from wongchoi_paths import SnapshotArchiveOffline, prediction_snapshot_dir
    _shared = str(Path(__file__).resolve().parents[2] / 'shared_wong_choi')
    if _shared not in sys.path:
        sys.path.insert(0, _shared)  # tracker 唔會預先加呢條路徑（Astra 12-17 審計：生產 ModuleNotFoundError）
    from learning_racing_time import sealed_race_times
    if code_version == stage.WIN_CODE_VERSION:
        since = max(since, stage.HKJC_WIN_V2_SWITCH_DAY)
    path = Path(root) / 'HKJC_Benter_Stage2.jsonl'
    rows = stage._read_records(path)
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/shared_racing/scripts'))
    import model_probability as model
    versions = {r.get('model_version') for r in rows if r.get('kind') == 'seal'
                and r.get('code_version') == code_version and r.get('date', '') >= since}
    prior_cache = {}
    grouped = defaultdict(list)
    for row in rows:
        if (row.get('kind') in ('seal', 'result', 'void', 'settle_error')
                and (row.get('kind') != 'seal' or row.get('code_version') == code_version)):
            grouped[(row.get('date'), row.get('venue'), str(row.get('race')))].append(row)
    days = defaultdict(list)
    rejected = []
    for key, events in sorted(grouped.items(), key=lambda x: str(x[0])):
        seals = [x for x in events if x.get('kind') == 'seal']
        results = [x for x in events if x.get('kind') == 'result']
        if not results or not seals:
            continue
        try:
            day, venue, number = key
            if date.fromisoformat(day).isoformat() < since:
                continue
            if any(x.get('kind') in ('void', 'settle_error') for x in events):
                raise ValueError('conflicting settlement events')
            if len(seals) != 1 or len(results) != 1 or not venue or '/' in venue or '..' in venue:
                raise ValueError('duplicate or missing evidence')
            seal, result = seals[0], results[0]
            winner = stage.verify_win_settlement(root, seal, result)
            if len(versions) != 1 or not seal.get('model_version'):
                raise ValueError('mixed or missing model version')
            meeting = Path(root) / f'{day}_{venue}'
            snap = prediction_snapshot_dir(meeting, 'Prediction_Snapshots') / Path(seal['snapshot_path']).name
            raw_manifest = (snap / 'manifest.json').read_bytes()
            if hashlib.sha256(raw_manifest).hexdigest() != seal['snapshot_sha256']:
                raise ValueError('manifest hash mismatch')
            manifest = json.loads(raw_manifest)
            if manifest.get('immutable_prediction_snapshot') is not True:
                raise ValueError('snapshot not immutable')
            created = stage.timestamp(manifest['created_at'])
            if created != stage.timestamp(seal['snapshot_ts']):
                raise ValueError('snapshot timestamp mismatch')
            entries = {x['name']: x['sha256'] for x in manifest['files']}
            for name in ('Race_Start_Times.sealed.json', f'Race_{int(number)}_Logic.json'):
                raw = (snap / name).read_bytes()
                if hashlib.sha256(raw).hexdigest() != entries[name]:
                    raise ValueError('snapshot file hash mismatch')
                if name == 'Race_Start_Times.sealed.json':
                    times = sealed_race_times(raw, manifest['created_at'], int(number))
            start = stage.timestamp(seal['post_time'])
            if not times or times[0] != start or start.astimezone(stage.HK).date().isoformat() != day:
                raise ValueError('start time mismatch')
            quote = stage.verify_quote(meeting / 'HKJC_Odds_History.json', int(number), start, seal['quote_ts'], seal['quote_sha256'], venue=venue)
            if created > stage.timestamp(seal['quote_ts']) or created > start - timedelta(minutes=10):
                raise ValueError('snapshot chronology')
            runners = seal['runners']
            names = {str(x['no']): x['name'] for x in runners}
            if len(names) != len(runners) or len(set(names.values())) != len(names):
                raise ValueError('duplicate runner')
            scored = model._hkjc_logic_rows(snap, int(number))
            if (set(map(str, scored)) != set(names) or any(
                    x['model_id'] != seal['model_version'] or
                    stage.normalize_horse_name(x['name']) != stage.normalize_horse_name(names[str(n)])
                    for n, x in scored.items())):
                raise ValueError('snapshot model version or runner mismatch')
            if day not in prior_cache:
                prior_cache[day], _ = model.collect('hkjc', Path(root), until=day, fail_offline=True)
            f = stage.model_probabilities(model, [r for r in prior_cache[day] if r['date'] < day],
                                          day, seal['model_version'],
                                          {str(n): x['ability'] for n, x in scored.items()})
            pi = stage.market_probs(quote['pool'], list(names))
            probs = {k: {str(x['no']): float(x[k]) for x in runners} for k in ('f', 'pi', 'p')}
            if any(not math.isfinite(v) or not 0 < v <= 1 for values in probs.values() for v in values.values()) or any(abs(sum(v.values()) - 1) > 1e-6 for v in probs.values()):
                raise ValueError('invalid probabilities')
            if any(abs(f[n] - probs['f'][n]) > 1e-9 for n in names):
                raise ValueError('fundamental probability mismatch')
            if any(abs(pi[n] - probs['pi'][n]) > 1e-9 for n in names):
                raise ValueError('market probability mismatch')
            coef = stage.fit_alpha_beta(rows, day, seal['model_version'], root, code_version)
            alpha, beta = float(seal['alpha']), float(seal['beta'])
            if (not math.isfinite(alpha) or not math.isfinite(beta) or
                    abs(alpha - coef['alpha']) > 1e-6 or abs(beta - coef['beta']) > 1e-6):
                raise ValueError('coefficient mismatch')
            expected = stage.combine(f, pi, coef['alpha'], coef['beta'])
            if any(abs(expected[n] - probs['p'][n]) > 1e-9 for n in names):
                raise ValueError('model probability mismatch')
            days[day].append(math.log(expected[winner]) - math.log(pi[winner]))
        except (SnapshotArchiveOffline, OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError) as exc:
            rejected.append({'date': key[0], 'venue': key[1], 'race': key[2], 'reason': str(exc)})
    output = {'count': len(days), 'rejected_evidence': rejected}
    if len(days) >= minimum:
        selected = sorted(days)[:minimum]
        groups = [days[d] for d in selected]
        rng = random.Random(20261216)
        samples = []
        for _ in range(2000):
            sample = [groups[rng.randrange(len(groups))] for _ in groups]
            samples.append(sum(map(sum, sample)) / sum(map(len, sample)))
        samples.sort()
        lower = samples[49]
        output.update(days=selected, mean=sum(map(sum, groups))/sum(map(len, groups)), lower_95=lower,
                      bootstrap=2000, seed=20261216, verdict='PASS' if lower > PASS_MARGIN else 'FAIL')
    return output
