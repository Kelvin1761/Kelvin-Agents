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
import hkjc_benter_place as place

PASS_MARGIN = 1e-9  # 下界要實質大過 0；浮點噪音唔算優勢（Astra r4）


def _readable(path):
    rows = []
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines() if path.exists() else ():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def recheck(root, saved, since, minimum):
    """已判決之後點核對：(原證據結果, 原證據離線, 截點後異常)。原證據完整就唔受之後嘅壞資料影響。"""
    # 壞行唔跳出：如果壞嘅係原證據，佢嘅摘要會唔見，一樣捉到。
    frozen = evaluate(root, since, minimum, lambda day: isinstance(day, str) and day in saved, saved)
    now = frozen.get('evidence', {})
    lost = {day for day, hashes in saved.items() if not set(hashes) <= set(now.get(day, []))}
    non_offline_rejected = [r for r in frozen.get('rejected_evidence', []) if not r.get('offline')]
    offline_hashes = {r.get('evidence_hash') for r in frozen.get('rejected_evidence', []) if r.get('offline')}
    missing_hashes = {h for day, hashes in saved.items() for h in hashes if h not in now.get(day, [])}
    if len(saved) < minimum or missing_hashes - offline_hashes:
        return {**frozen, 'error': frozen.get('error') or 'evidence_missing'}, False, ''
    try:
        late = evaluate(root, since, minimum, lambda day: isinstance(day, str) and day not in saved)
        rejected = late.get('rejected_evidence') or []
        issue = late.get('error') or (f'拒絕 {len(rejected)} 場' if rejected else '')
        same_day = evaluate(root, since, minimum, lambda day: isinstance(day, str) and day in saved, saved, other_evidence=True)
        rejected = same_day.get('rejected_evidence') or []
        if rejected:
            issue = issue or f'凍結日其他資料異常 {len(rejected)} 場'
        path = Path(root) / 'HKJC_Benter_Stage2.jsonl'
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines() if path.exists() else []
        if len(_readable(path)) != len(lines) or any(not isinstance(r.get('date'), str) for r in _readable(path)):
            issue = issue or '資料行格式損壞'
        if non_offline_rejected:
            issue = issue or f'凍結日其他資料異常 {len(non_offline_rejected)} 場'
    except Exception as exc:  # noqa: BLE001 - 新資料讀唔到唔可以推翻舊判決
        issue = f'評估失敗：{type(exc).__name__}'
    frozen.pop('error', None)
    return frozen, bool(lost), issue


def evaluate(root, since='2026-12-16', minimum=60, include=None, frozen_evidence=None, other_evidence=False):
    from wongchoi_paths import SnapshotArchiveOffline, prediction_snapshot_dir
    _shared = str(Path(__file__).resolve().parents[2] / 'shared_wong_choi')
    if _shared not in sys.path:
        sys.path.insert(0, _shared)  # tracker 唔會預先加呢條路徑（Astra 12-17 審計：生產 ModuleNotFoundError）
    from learning_racing_time import sealed_race_times
    since = max(since, place.PLACE_V2_SWITCH_DAY)
    path = Path(root) / 'HKJC_Benter_Stage2.jsonl'
    rows = stage._read_records(path) if include is None else _readable(path)
    if include is not None:
        rows = [row for row in rows if isinstance(row.get('date'), str)]
    include = include or (lambda _day: True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/shared_racing/scripts'))
    import model_probability as model
    versions = {(r.get('protocol'), r.get('code_version'), r.get('model_version')) for r in rows if include(r.get('date')) and r.get('kind') == 'place_seal' and r.get('arm') == 'hkjc_pla_t10' and r.get('date', '') >= since}
    evidence = defaultdict(list)
    settle_errors = 0
    prior_cache = {}
    grouped = defaultdict(list)
    for row in rows:
        if include(row.get('date')) and row.get('arm') == 'hkjc_pla_t10' and row.get('kind') in ('place_seal', 'place_result', 'place_void', 'place_settle_error'):
            grouped[(row.get('date'), row.get('venue'), str(row.get('race')))].append(row)
    if frozen_evidence is not None:
        versions = set()
        selected_groups = {}
        for key, events in grouped.items():
            seals = [r for r in events if r.get('kind') == 'place_seal']
            results = [r for r in events if r.get('kind') == 'place_result']
            selected = False
            if len(seals) == len(results) == 1:
                try:
                    raw = json.dumps([seals[0], results[0]], sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
                    selected = hashlib.sha256(raw).hexdigest() in frozen_evidence.get(key[0], [])
                except (TypeError, ValueError):
                    pass
            if selected != other_evidence:
                versions.update(tuple(seal.get(k) for k in ('protocol', 'code_version', 'model_version')) for seal in seals)
                selected_groups[key] = events
        grouped = selected_groups
    days = defaultdict(list)
    rejected = []
    offline = set()
    for key, events in sorted(grouped.items(), key=lambda x: str(x[0])):
        seals = [x for x in events if x.get('kind') == 'place_seal']
        results = [x for x in events if x.get('kind') == 'place_result']
        if not results:
            continue
        try:
            day, venue, number = key
            if date.fromisoformat(day).isoformat() < since:
                continue
            if stage.settlement_conflict(events, 'place_'):
                raise ValueError('conflicting settlement events')
            if len(seals) != 1 or len(results) != 1 or not venue or '/' in venue or '..' in venue:
                raise ValueError('duplicate or missing evidence')
            seal, result = seals[0], results[0]
            try:
                numbers = place.verify_settlement(root, seal, result)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                settle_errors += 1
                raise ValueError(f'place_settle_error: {exc}') from exc
            if len(versions) != 1 or not all(isinstance(x, str) and x for x in next(iter(versions))) or seal.get('protocol') != place.PROTOCOL or seal.get('code_version') != place.CODE_VERSION:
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
            f = place.model_probabilities(model, [r for r in prior_cache[day] if r['date'] < day],
                                          day, seal['model_version'],
                                          {str(n): x['ability'] for n, x in scored.items()})
            if quote['pool'].get('place_status') != 'START_SELL':
                raise ValueError('place market closed')
            pi = place.market_probs(quote['pool'], list(names))
            probs = {k: {str(x['no']): float(x[k]) for x in runners} for k in ('f', 'pi', 'p')}
            k = place.places(len(names))
            if type(seal['k']) is not int or seal['k'] != k:
                raise ValueError('invalid places')
            if any(not math.isfinite(v) or not 0 < v < 1 for values in probs.values() for v in values.values()) or abs(sum(probs['pi'].values()) - k) > 1e-6:
                raise ValueError('invalid probabilities')
            if any(abs(f[n] - probs['f'][n]) > 1e-9 or abs(pi[n] - probs['pi'][n]) > 1e-9 for n in names):
                raise ValueError('fundamental or market probability mismatch')
            prior_rows = [r for r in rows if isinstance(r.get('date'), str) and r['date'] < day]
            coef = place.fit_records(prior_rows, day, seal['model_version'], root)
            fit_until = seal.get('fit_until')
            if not fit_until or date.fromisoformat(fit_until) >= date.fromisoformat(day):
                raise ValueError('invalid fit_until')
            if seal.get('version') == 'warmup' and (seal.get('alpha') != 0 or seal.get('beta') != 1):
                raise ValueError('invalid warmup')
            if any(seal.get(x) != coef[x] for x in ('version', 'fit_until')) or any(abs(float(seal[x]) - coef[x]) > 1e-6 or not math.isfinite(float(seal[x])) for x in ('alpha', 'beta')):
                raise ValueError('coefficient mismatch')
            expected = place.combine(f, pi, coef['alpha'], coef['beta'], k)
            if any(abs(expected[n] - probs['p'][n]) > 1e-9 for n in names):
                settle_errors += 1
                raise ValueError('settle_error: model probability mismatch')
            delta = sum((math.log(expected[n]) - math.log(pi[n])) if n in numbers else (math.log1p(-expected[n]) - math.log1p(-pi[n])) for n in names) / len(names)
            days[day].append(delta)
            evidence[day].append(hashlib.sha256(json.dumps([seal, result], sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()).hexdigest())
        except (SnapshotArchiveOffline, OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError) as exc:
            if isinstance(exc, SnapshotArchiveOffline):
                offline.add(key[0])
            rejected_row = {'date': key[0], 'venue': key[1], 'race': key[2], 'reason': str(exc), 'offline': isinstance(exc, SnapshotArchiveOffline)}
            if len(seals) == 1 and len(results) == 1:
                try:
                    raw = json.dumps([seals[0], results[0]], sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
                    rejected_row['evidence_hash'] = hashlib.sha256(raw).hexdigest()
                except (TypeError, ValueError):
                    pass  # 格式損毀嘅證據唔可以當作離線
            rejected.append(rejected_row)
    output = {'count': len(days), 'rejected_evidence': rejected, 'evidence': {d: sorted(v) for d, v in evidence.items()}}
    if offline:
        output['offline_days'] = sorted(offline)
    if settle_errors:
        output['error'] = 'settle_error'
    elif len(versions) > 1:
        output['error'] = 'mixed_versions'
    if len(days) >= minimum and not rejected and not output.get('error'):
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
