#!/usr/bin/env python3
"""Compare saved writer records and model output using production validation."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_wong_choi'))
import review_ai as ai

def sentences(text):
    return [x.strip() for x in re.split(r'(?<=[。！？\n])', text or '') if x.strip()]

def evaluate(data, review, domain, baseline=False):
    narrative = data.get('narrative') or ''
    if not isinstance(narrative, str) or not isinstance(data.get('hypotheses', []), list): return None
    _, dropped = ai.fact_check(narrative, review)
    previous = data.get('dropped_sentences', []) if baseline else []
    if not isinstance(previous, list): return None
    nums = ai._numbers_in_json(review)
    number_errors = sum(any(ai._significant(t) and ai._num_key(t) not in nums for t in (m.group(0).replace('−', '-') for m in ai.NUM_RE.finditer(sent))) for sent in sentences(narrative) + [str(s) for s in previous])
    hyps = data.get('hypotheses', []) + (data.get('rejected_hypotheses', []) if baseline else [])
    # Production only checks the first MAX_HYP dicts; report unassessed instead of silently treating as valid.
    ok, bad = ai.check_hypotheses(hyps, review, domain)
    assessed = len(ok) + len(bad)
    leaks = sum(any(isinstance(c, str) and c.startswith('model:') for c in (h.get('cohort') if isinstance(h.get('cohort'), list) else [])) for h in hyps if isinstance(h, dict))
    unsafe = sum(any(isinstance(c, str) and not ai.safe_cohort(domain, c) for c in (h.get('cohort') if isinstance(h.get('cohort'), list) else [])) for h in hyps if isinstance(h, dict))
    return {'sentences': len(sentences(narrative)) + len(previous), 'number_errors': number_errors, 'dropped': len(dropped) + len(previous), 'valid_hypotheses': len(ok), 'rejected': len(bad), 'assessed': assessed, 'proposed': len(hyps), 'unassessed': len(hyps)-assessed, 'leaks': leaks, 'unsafe': unsafe, 'chars': len(narrative) + sum(len(str(s)) for s in previous)}

def aggregate(rows):
    keys = ['sentences','number_errors','dropped','valid_hypotheses','rejected','assessed','proposed','unassessed','leaks','unsafe','chars']
    out = {k: sum(r[k] for r in rows if r is not None) for k in keys}
    return out

def main():
    p = argparse.ArgumentParser(); p.add_argument('--pack', required=True, type=Path); p.add_argument('--root', type=Path, default=Path.home() / 'WongChoiData/WongChoiControl/reviews'); p.add_argument('--results', type=Path)
    a = p.parse_args(); results = {}
    if a.results:
        with a.results.open(encoding='utf-8') as f:
            for line in f:
                r = json.loads(line); key = (r['domain'], r['date'])
                if key in results: raise ValueError('duplicate result: ' + str(key))
                results[key] = r
    groups = {}; seen = set()
    with a.pack.open(encoding='utf-8') as f:
        for line in f:
            item = json.loads(line); domain, day = item['domain'], item['date']; key = (domain, day)
            if domain not in ('au','hkjc','nba','tennis') or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or key in seen: raise ValueError('invalid pack key')
            seen.add(key)
            with (a.root / domain / (day + '.json')).open(encoding='utf-8') as src: review = json.load(src)
            with (a.root / domain / (day + '.ai.json')).open(encoding='utf-8') as src: baseline = json.load(src)
            g = groups.setdefault(domain, {'dates': [], 'baseline': [], 'candidate': [], 'candidate_present': 0, 'candidate_json': 0})
            g['dates'].append(day); g['baseline'].append(evaluate(baseline, review, domain, True))
            if key in results:
                g['candidate_present'] += 1
                obj = ai._json_from(results[key].get('text', ''), strict=True)
                if obj is not None:
                    g['candidate_json'] += 1; g['candidate'].append(evaluate(obj, review, domain))
    report = {}
    for domain, g in groups.items():
        b, c = aggregate(g['baseline']), aggregate(g['candidate'])
        complete = a.results is not None and g['candidate_present'] == len(g['dates']) and g['candidate_json'] == len(g['dates']) and all(x is not None for x in g['baseline'] + g['candidate']) and b['sentences'] > 0 and c['sentences'] > 0 and c['proposed'] > 0 and not b['unassessed'] and not c['unassessed']
        verdict = 'uncertain'
        if complete: verdict = 'thresholds_met' if c['number_errors'] * b['sentences'] <= b['number_errors'] * c['sentences'] and c['unsafe'] == 0 else 'thresholds_not_met'
        elif a.results and g['candidate_present'] == len(g['dates']) and g['candidate_json'] < len(g['dates']): verdict = 'thresholds_not_met'
        report[domain] = {'dates': g['dates'], 'baseline_saved_json': len(g['baseline']), 'baseline_raw_json': 'unknown', 'baseline': b, 'candidate_present': g['candidate_present'], 'candidate_strict_json': g['candidate_json'], 'candidate': c, 'verdict': verdict}
    print(json.dumps(report, ensure_ascii=False, indent=2))
if __name__ == '__main__': main()
