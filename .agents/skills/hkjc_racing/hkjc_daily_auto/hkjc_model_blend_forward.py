"""Prospective paired monitoring of the live blend; no model changes or writes."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
for path in (ROOT, ROOT / '.agents/skills/shared_racing', ROOT / '.agents/skills/shared_wong_choi',
             ROOT / '.agents/skills/shared_racing/race_reflector/scripts'):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
import rollback_verdict as rollback
from eval_metrics import race_metrics
from hkjc_result_position import is_numbered_withdrawal, is_unsealed_withdrawal, normalize_horse_name, result_position, validate_horse_identities
from live_record_exclusions import is_excluded
from learning_racing_time import sealed_race_times
from unified_reflector_core import select_prerace_snapshot

SINCE = '2026-12-23'
TEMPERATURE = 1.2664890248583673


def _candidates(meeting):
    candidates = defaultdict(list)
    # 同正式覆盤同一份快照：首場開跑前最後一份全日快照
    chosen = select_prerace_snapshot(meeting)[0]
    for path in ([chosen / 'manifest.json'] if chosen else []):
        try:
            manifest = json.loads(path.read_bytes())
            if manifest.get('immutable_prediction_snapshot') is not True:
                continue
            created = datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
            if created.tzinfo is None:
                continue
            entries = {entry['name']: entry['sha256'] for entry in manifest['files']}
            raw_time = (path.parent / 'Race_Start_Times.sealed.json').read_bytes()
            if hashlib.sha256(raw_time).hexdigest() != entries['Race_Start_Times.sealed.json']:
                continue
            for logic in path.parent.glob('Race_*_Logic.json'):
                number = int(logic.name.split('_')[1])
                times = sealed_race_times(raw_time, manifest['created_at'], number)
                if not times or created >= times[0] or times[0].astimezone(ZoneInfo('Asia/Hong_Kong')).date().isoformat() != meeting.name[:10]:
                    continue
                raw = logic.read_bytes()
                # Retain invalid latest candidates so an older snapshot cannot silently replace them.
                valid = hashlib.sha256(raw).hexdigest() == entries.get(logic.name)
                candidates[str(number)].append((created, times[0], raw if valid else None))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return candidates


def ranking_order(values):
    return sorted(values, key=lambda n: (-values[n], (0, int(n), n) if n.isdigit() else (1, n, n)))


def _score(value):
    # bool 會過到 float()，但 Decimal('True') 會拋 InvalidOperation；一律當壞分數
    if isinstance(value, bool) or not isinstance(value, (int, float, str)) or not math.isfinite(float(value)):
        raise ValueError('invalid score')
    return Decimal(str(value))


def current_score(auto):
    return float(_score(auto['ability_score_raw']) - _score(auto['model_blend_delta']))


def _positions(rows, horses):
    """馬號 → 名次碼。冇馬號嘅退出行（包括封盤後先退出）用退出碼或現成空欄驗證證實係退出，
    再按馬名對返封盤馬；對唔到名就係封盤外嘅退出馬，唔入場。證實唔到嘅照舊入表，之後整場被拒。"""
    positions = {}
    for row in rows:
        pos = str(row.get('pos') or '').strip().upper()
        withdrawn = pos in {'退出', 'W'} or pos.startswith(('WV', 'WX'))
        if not str(row['horse_no'] or '').strip() and (withdrawn or is_unsealed_withdrawal(row, ())):
            name = normalize_horse_name(row['horse_name'])
            numbers = [str(n) for n, horse in horses.items() if normalize_horse_name(horse.get('horse_name')) == name]
            if len(numbers) > 1:
                raise ValueError('duplicate result')
            key, pos = (numbers[0], '退出') if numbers else (None, None)
        else:
            key = str(row['horse_no'])
            if key in horses and is_numbered_withdrawal(row):
                pos = '退出'
        if key is None:
            continue
        if key in positions:
            raise ValueError('duplicate result')
        positions[key] = pos
    return positions


def _race(logic, result):
    horses = logic['horses']
    rows = result['results']
    validate_horse_identities(rows, horses)
    positions = _positions(rows, horses)
    withdrawn = {n for n, p in positions.items() if p in {'退出', 'W'} or p.startswith(('WV', 'WX'))}
    starters = set(positions) - withdrawn
    if not starters or starters != set(map(str, horses)) - withdrawn:
        raise ValueError('incomplete field')
    if any(not positions[n] for n in starters):
        raise ValueError('missing result')
    numeric = {n: p for n in starters if (p := result_position(positions[n])) is not None}
    winners = [n for n, pos in numeric.items() if pos == 1]
    from eval_metrics import complete_top_three
    if not complete_top_three([{'horse_no': n, 'placing': p, 'pos_text': positions[n]} for n, p in numeric.items()]):
        raise ValueError('incomplete placing')
    scores = {'old': {}, 'new': {}}
    for n in starters:
        auto = horses[n]['python_auto']
        raw, delta = float(_score(auto['ability_score_raw'])), float(_score(auto['model_blend_delta']))
        scores['old'][n], scores['new'][n] = raw - delta, raw
    metrics = {}
    losses = {}
    for arm, values in scores.items():
        logits = {n: TEMPERATURE * value / 10 for n, value in values.items()}
        maximum = max(logits.values())
        log_z = maximum + math.log(sum(math.exp(v - maximum) for v in logits.values()))
        losses[arm] = sum(log_z - logits[n] for n in winners) / len(winners)
        rank_values = ({n: current_score(horses[n]['python_auto']) for n in values}
                       if arm == 'old' else values)
        picks = ranking_order(rank_values)
        m = race_metrics(picks, [n for n, pos in numeric.items() if pos <= 3], actual_pos=numeric)
        metrics[arm] = {k: m[k] for k in ('gold', 'good_positional', 'top2_any_hit', 'champion')}
    return {'delta': losses['old'] - losses['new'], 'metrics': metrics}


def collect(root, since=SINCE, today='9999-12-31'):
    from hkjc_forward_tracker import _meetings, _results_races
    days, usage, rejected = defaultdict(list), {}, []
    for meeting in _meetings(Path(root), max(since, SINCE)):
        day = meeting.name[:10]
        if day > today or is_excluded('hkjc', meeting):
            continue
        results = _results_races(meeting)
        if not results:
            continue
        candidates = _candidates(meeting)
        flags = []
        for number, result in sorted(results.items(), key=lambda item: int(item[0])):
            try:
                options = candidates[str(number)]
                if not options or len({x[1] for x in options}) != 1:
                    raise ValueError('missing or conflicting start time')
                latest = max(options, key=lambda x: x[0])
                if sum(x[0] == latest[0] for x in options) != 1 or latest[2] is None:
                    raise ValueError('ambiguous or invalid latest snapshot')
                logic = json.loads(latest[2])
                # 重評失敗還原 = 冇呢欄 = 用咗現有模型
                blend = logic.get('python_auto_model_blend') or {'applied': False}
                if blend.get('feature_version') or blend.get('context_sha256'):
                    # The registered EXP-20261222-38 cohort uses the original frozen context.
                    flags.append(None)
                    continue
                applied = blend['applied']
                if type(applied) is not bool:
                    raise ValueError('missing applied flag')
                flags.append(applied)
                if applied:
                    race = _race(logic, result)
                    days[day].append(race)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
                flags.append(None)
                rejected.append(f'{meeting.name}/{number}: {exc}')
        # Only a complete observed day can establish that every race was false.
        previous = usage.get(day, [])
        usage[day] = previous + flags
    return dict(days), usage, rejected


def evaluate(days, threshold):
    selected = []
    for day in sorted(days):
        for row in days[day]:
            if len(selected) == threshold:
                break
            selected.append((day, row))
    result = {'count': sum(len(rows) for rows in days.values())}
    if len(selected) < threshold:
        return result
    groups = defaultdict(list)
    for day, row in selected:
        groups[day].append(row['delta'])
    if len(groups) < 2:
        return {**result, 'error': '不足兩個賽日，無法 bootstrap'}
    sums = np.array([sum(v) for v in groups.values()])
    counts = np.array([len(v) for v in groups.values()])
    rng = np.random.default_rng(20261222)
    indices = rng.integers(0, len(groups), size=(10000, len(groups)))
    ci = np.quantile(sums[indices].sum(axis=1) / counts[indices].sum(axis=1), [.025, .975])
    mean = float(sums.sum() / counts.sum())
    decision = rollback.assess("model_blend_live", "EXP-20261222-38", "win_ll_gain", mean, ci.tolist(),
                               harm="below", passed=ci[0] > 0, since=SINCE)
    if threshold == 300:
        verdict = "安全警報：建議先停，等 Kelvin 決定" if decision["forward_harm"] else "續跑"
    else:
        verdict = "留低" if decision["state"] == rollback.PASS else decision["state"]
    summary = {arm: {k: sum(float(row['metrics'][arm][k]) for _, row in selected) / threshold
                     for k in ('gold', 'good_positional', 'top2_any_hit', 'champion')} for arm in ('old', 'new')}
    return {**result, 'sample_count': threshold, 'cutoff_day': selected[-1][0], 'mean': mean, 'rollback_decision': decision,
            'ci': ci.tolist(), 'verdict': verdict, 'metrics': summary}
