"""Paired forward evaluation from the same sealed snapshots as blend monitoring."""
import json
import math
from pathlib import Path

from hkjc_model_blend_forward import _candidates, is_excluded
from eval_metrics import race_metrics, complete_top_three
from hkjc_result_position import result_position, validate_horse_identities


def collect(root, since, delta_key, info_key):
    from hkjc_forward_tracker import _meetings, _results_races
    rows, rejected, inactive = [], [], 0
    for meeting in _meetings(Path(root), since):
        if is_excluded('hkjc', meeting):
            continue
        candidates = _candidates(meeting)
        for number, result in sorted(_results_races(meeting).items(), key=lambda item: int(item[0])):
            try:
                options = candidates[str(number)]
                if not options or len({x[1] for x in options}) != 1:
                    raise ValueError('missing or conflicting start time')
                latest = max(options, key=lambda x: x[0])
                if sum(x[0] == latest[0] for x in options) != 1 or latest[2] is None:
                    raise ValueError('ambiguous or invalid latest snapshot')
                logic = json.loads(latest[2])
                horses = logic['horses']
                results = result['results']
                validate_horse_identities(results, horses)
                positions = {str(r['horse_no']): str(r['pos']).strip().upper() for r in results}
                if len(positions) != len(results):
                    raise ValueError('duplicate result')
                withdrawn = {n for n, p in positions.items() if p in {'退出', 'W'} or p.startswith(('WV', 'WX'))}
                starters = set(positions) - withdrawn
                if not starters or starters != set(map(str, horses)) - withdrawn or any(not positions[n] for n in starters):
                    raise ValueError('incomplete field')
                numeric = {int(n): p for n in starters if (p := result_position(positions[n])) is not None}
                if not complete_top_three([{'horse_no': n, 'placing': p, 'pos_text': positions[str(n)]} for n, p in numeric.items()]):
                    raise ValueError('incomplete placing')
                scores = {}
                for n in starters:
                    auto = horses[n]['python_auto']
                    raw = float(auto['ability_score_raw'])
                    delta = float(auto.get(delta_key, 0))
                    if not math.isfinite(raw) or not math.isfinite(delta):
                        raise ValueError('invalid score')
                    scores[int(n)] = (raw, round(raw - delta, 4))      # 引擎分係 4 位小數，唔還原會假唔同分
                if not any(info_key in horses[n]['python_auto'] for n in starters):
                    inactive += 1
                    continue
                ctx = logic.get('race_analysis') or {}
                race_class = str(ctx.get('race_class') or logic.get('race_class') or '')
                arms = []
                for idx in (0, 1):
                    picks = sorted(scores, key=lambda n: (-scores[n][idx], n))
                    metrics = race_metrics(picks, [n for n, p in numeric.items() if p <= 3], actual_pos=numeric)
                    arms.append({'date': meeting.name[:10], 'meeting': meeting.name, 'race': int(number),
                                 'venue': str(ctx.get('venue') or ''), 'awt': False, 'distance': None,
                                 'picks': picks, **metrics})
                rows.append((arms[0], arms[1], race_class))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
                rejected.append(f'{meeting.name}/{number}: {exc}')
    return rows, inactive, rejected


def compare(rows, folder):
    """Use the production harness comparator, including its full-record CIs."""
    import argparse
    import contextlib
    import io
    import sys
    scripts = Path(__file__).resolve().parents[1] / 'hkjc_reflector' / 'scripts'
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import hkjc_eval_harness as harness
    folder.mkdir(parents=True, exist_ok=True)
    base, candidate, report_path = (folder / name for name in ('fwd_base.jsonl', 'fwd_candidate.jsonl', 'compare.json'))
    for index, path in enumerate((base, candidate)):
        path.write_text(''.join(json.dumps(row[index], ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')
    args = argparse.Namespace(baseline=str(base), candidate=str(candidate), exclude_dead=[],
                              leakage_audit_passed=True, stage4='fixed_rule', out=str(report_path))
    with contextlib.redirect_stdout(io.StringIO()):
        harness.compare(args)
    report = json.loads(report_path.read_text(encoding='utf-8'))
    fifth = [(b, c) for b, c, cls in rows if cls.strip() in {'第五班', '第5班', '5', 'C5', 'Class 5', 'CLASS 5'}]
    report['class_5'] = {'races': len(fifth), 'top2_any_hit_delta': (
        sum(int(c['top2_any_hit']) - int(b['top2_any_hit']) for b, c in fifth) / len(fifth) if fifth else None)}
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report, (base, candidate, report_path)
