"""Read-only trial model display, based on the sealed forward-monitoring inputs."""
import argparse
from datetime import date, datetime
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo

import hkjc_model_blend_forward as forward
from hkjc_result_position import normalize_horse_name
from hkjc_forward_tracker import _meetings, _results_races
from wongchoi_paths import HK_RACING, SnapshotArchiveOffline, control_state_root

_SHARED = Path(__file__).resolve().parents[2] / 'shared_racing/scripts'
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

from score_identity import score_key  # noqa: E402

KEYS = ('gold', 'good_positional', 'top2_any_hit', 'champion')
ARMS = ('new', 'current', 'blend')


def _number(n):
    n = str(n)
    return (0, int(n), n) if n.isdigit() else (1, n, n)


def rankings(logic):
    try:
        if (logic.get('python_auto_model_blend') or {}).get('applied') is not True:
            return None
        rows = []
        for no, horse in logic['horses'].items():
            auto = horse['python_auto']
            if any(isinstance(auto[k], bool) for k in ('ability_score_raw', 'model_blend_delta', 'model_blend_p')):
                return None
            raw, delta, p = (float(auto[k]) for k in ('ability_score_raw', 'model_blend_delta', 'model_blend_p'))
            if not all(math.isfinite(x) for x in (raw, delta, p)) or not 0 <= p <= 1:
                return None
            row = dict(no=str(no), name=str(horse.get('horse_name') or ''), p=p,
                       current_raw=forward.current_score(auto), blend_raw=raw)
            # 試閘分由 barrier_trial.py 寫低，混合之後先足額加（model_blend.py）；照抄俾頁面解釋名次，唔另計
            trial = auto.get('trial_score_delta')
            if trial is not None:
                if isinstance(trial, bool) or not math.isfinite(float(trial)):
                    return None
                row['trial_score_delta'] = float(trial)
            rows.append(row)
        if not rows:
            return None
        top = {}
        for arm, field in (('new', 'p'), ('current', 'current_raw'), ('blend', 'blend_raw')):
            by_no = {r['no']: r for r in rows}
            ordered = [by_no[n] for n in forward.ranking_order({n: r[field] for n, r in by_no.items()})]
            for rank, row in enumerate(ordered, 1):
                row['rank_' + arm] = rank
            top[arm] = [row['no'] for row in ordered[:4]]
        return {'horses': sorted(rows, key=lambda r: r['rank_new']), 'top4': top,
                'agree_top1': top['new'][:1] == top['current'][:1],
                'agree_top2': set(top['new'][:2]) == set(top['current'][:2])}
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return None


def _sealed(candidates, number):
    options = candidates.get(str(number), [])
    if not options or len({x[1] for x in options}) != 1:
        return None
    latest = max(options, key=lambda x: x[0])
    if latest[2] is None or sum(x[0] == latest[0] for x in options) != 1:
        return None
    try:
        return json.loads(latest[2])
    except (ValueError, TypeError):
        return None


def _positions_and_starters(logic, result):
    positions = forward._positions(result['results'], logic['horses'])
    withdrawn = {n for n, p in positions.items() if p in {'退出', 'W'} or p.startswith(('WV', 'WX'))}
    return positions, set(positions) - withdrawn


def _outcome(logic, result):
    # _race owns completeness, withdrawal, dead heat and scoring definitions.
    paired = forward._race(logic, result)
    positions, starters = _positions_and_starters(logic, result)
    numeric = {n: p for n in starters if (p := forward.result_position(positions[n])) is not None}
    picks = sorted(starters, key=lambda n: (-float(logic['horses'][n]['python_auto']['model_blend_p']), _number(n)))
    m = forward.race_metrics(picks, [n for n, pos in numeric.items() if pos <= 3], actual_pos=numeric)
    # Reuse _race's NLL definition: its uniform old arm has NLL log(field size).
    uniform = {'horses': {n: {'horse_name': h['horse_name'], 'python_auto': {'ability_score_raw': h['python_auto']['ability_score_raw'],
                                               'model_blend_delta': h['python_auto']['ability_score_raw']}}
                          for n, h in logic['horses'].items()}}
    blend_nll = math.log(len(starters)) - forward._race(uniform, result)['delta']
    return {'new': {k: m[k] for k in KEYS},
            'current': {**paired['metrics']['old'], 'nll': blend_nll + paired['delta']},
            'blend': {**paired['metrics']['new'], 'nll': blend_nll}}


def meeting_feed(meeting, today=None):
    meeting = Path(meeting)
    today = str(today or datetime.now(ZoneInfo('Asia/Hong_Kong')).date())
    day = meeting.name[:10]
    try:
        candidates = forward._candidates(meeting)
        results = _results_races(meeting)
        current = {p.name.split('_')[1]: p for p in meeting.glob('Race_*_Logic.json')}
        numbers = set(candidates) if day < today else set(current)
        races = []
        for number in sorted(numbers, key=_number):
            sealed = _sealed(candidates, number)
            try:
                if day < today:
                    logic = sealed
                else:
                    logic = json.loads(current[number].read_text(encoding='utf-8'))
                rank = rankings(logic)
                if rank is None:
                    continue
                # dashboard 只認原始分一樣嘅賽卡做同一版（唔出街）；舊賽日讀封存，唔同賽卡並排
                key = score_key({h['no']: h['blend_raw'] for h in rank['horses']}) if day >= today else None
                row = {'race': number, **rank, **({'score_key': key} if key else {})}
                # Results always evaluated against the sealed pre-race prediction.
                sealed_rank = rankings(sealed)
                if day <= today and number in results and sealed_rank is not None:
                    try:
                        metrics = _outcome(sealed, results[number])
                        # 場次顯示必須同賽果採用同一個完整排名；累計仍計封存結果。
                        row['_sealed_metrics'] = metrics
                        _, starters = _positions_and_starters(sealed, results[number])
                        if (starters == {h['no'] for h in rank['horses']} and all([(h['no'], h['name']) for h in sorted(rank['horses'], key=lambda h: h['rank_' + arm])]
                               == [(h['no'], h['name']) for h in sorted(sealed_rank['horses'], key=lambda h: h['rank_' + arm])]
                               for arm in ARMS)):
                            row['metrics'] = metrics
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                        pass   # 名次唔齊或者馬名唔夾 = 唔計分；夾得到嗰啲馬照顯示名次
                    try:
                        if any(str(r['pos']).strip() == '' for r in results[number]['results']):
                            raise ValueError('missing result')   # 賽果未齊：成場唔顯示名次
                        result_rows = {str(r['horse_no']): r for r in results[number]['results']}
                        sealed_horses = sealed['horses']
                        for horse in row['horses']:
                            no = horse['no']
                            result = result_rows.get(no, {})
                            name = result.get('horse_name')
                            pos = result.get('pos')
                            if (no in sealed_horses and horse['name'] == str(sealed_horses[no].get('horse_name') or '')
                                    and isinstance(name, str) and normalize_horse_name(name)
                                    and normalize_horse_name(name) == normalize_horse_name(horse['name'])
                                    and pos is not None and str(pos).strip()):
                                horse['result_pos'] = str(pos).strip()
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                        pass
                races.append(row)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        return {'date': day, 'meeting': meeting.name, 'races': races}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SnapshotArchiveOffline):
        return {'date': day, 'meeting': meeting.name, 'races': []}


def build(root, today):
    today = str(today)
    meetings, evaluated = [], []
    try:
        for path in reversed(_meetings(Path(root))):
            if forward.is_excluded('hkjc', path):
                continue
            feed = meeting_feed(path, today)
            if not feed['races']:
                continue
            if len(meetings) < 6:
                meetings.append(feed)
            if forward.SINCE <= feed['date'] <= today:
                evaluated.extend(r['_sealed_metrics'] for r in feed['races'] if '_sealed_metrics' in r)
    except (OSError, ValueError, TypeError):
        pass
    n = len(evaluated)
    totals = {'races': n, **{arm: {k: sum(bool(r[arm][k]) for r in evaluated) / n if n else None
                                   for k in KEYS} for arm in ARMS}}
    return {'schema': 1, 'generated_at': datetime.now(ZoneInfo('Asia/Hong_Kong')).isoformat(),
            'meetings': meetings, 'totals': totals,
            'note': '累計由 2026-12-23 起，只計已套用及賽果完整的賽前快照；新模型不計 NLL。'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=control_state_root() / 'hkjc_trial_model.json')
    args = parser.parse_args()
    payload = build(HK_RACING, datetime.now(ZoneInfo('Asia/Hong_Kong')).date())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.out.parent, delete=False) as f:
            name = f.name
            json.dump(payload, f, ensure_ascii=False, allow_nan=False)
            f.write('\n')
        os.replace(name, args.out)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


if __name__ == '__main__':
    main()
