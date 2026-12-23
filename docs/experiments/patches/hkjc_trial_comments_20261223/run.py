"""Pre-outcome eligibility and coverage gate for EXP-20261223-05.

This entry point intentionally stops after the preregistered power gate: the
outcome analysis has not yet been implemented. It never reads result files.
"""
import argparse
import collections
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'
import numpy as np
import parse

W = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222')
ROOT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/raw/trials')
CUTOFF = '2024-07-31'


def season(day):
    d = dt.date.fromisoformat(day)
    return d.year if d.month >= 8 else d.year - 1


def previous_seasons(target, dates):
    return np.array([season(d) < target for d in dates], dtype=bool)


def choose_trial(rows, race_day, last_day=None, min_days=3):
    race = dt.date.fromisoformat(race_day)
    previous = dt.date.fromisoformat(last_day) if last_day else None
    valid = [r for r in rows if min_days <= (race - dt.date.fromisoformat(r['day'])).days <= 45
             and (previous is None or dt.date.fromisoformat(r['day']) > previous)]
    # Multiple rows on the same day are ambiguous; do not select a random row.
    if not valid:
        return None
    latest = max(r['day'] for r in valid)
    matches = [r for r in valid if r['day'] == latest]
    return matches[0] if len(matches) == 1 else None


def adjusted_raw(raw, trial, delta):
    return raw if trial is None else raw + delta


def racecard(path):
    text = path.read_text(encoding='utf-8')
    result = {}
    for block in re.split(r'(?m)^馬號:\s*', text)[1:]:
        n = re.match(r'(\d+)', block)
        name = re.search(r'(?m)^馬名:\s*(.*?)\s*$', block)
        code = re.search(r'(?m)^烙號:\s*([A-Z]\d{3})\s*$', block)
        days = re.search(r'(?m)^上賽距今日數:\s*(.*?)\s*$', block)
        if n:
            result[int(n.group(1))] = (name.group(1) if name else None,
                                        code.group(1) if code else None,
                                        days.group(1) if days else None)
    return result


def run():
    out = W / 'trialtxt'
    out.mkdir(parents=True, exist_ok=True)
    rows = parse.load(str(ROOT), CUTOFF)
    with (out / 'trials.jsonl').open('w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    trials = collections.defaultdict(list)
    for row in rows:
        trials[row['code']].append(row)
    counts = collections.defaultdict(collections.Counter)
    identity = collections.Counter()
    reasons = collections.Counter()
    with (W / 'v4/base.jsonl').open() as f:
        for line in f:
            race = json.loads(line)
            day = race['date']
            if day > CUTOFF:
                raise ValueError('baseline contains a prohibited date')
            folder = W / 'pack3/corpus/replay' / race['meeting']
            cards = list(folder.glob(f'* Race {race["race"]} 排位表.md'))
            logic_path = folder / f'Race_{race["race"]}_Logic.json'
            card = racecard(cards[0]) if len(cards) == 1 else {}
            logic = json.loads(logic_path.read_text(encoding='utf-8'))['horses'] if logic_path.exists() else {}
            for horse in race['horses']:
                identity['total'] += 1
                n = int(horse['n'])
                name, code, days = card.get(n, (None, None, None))
                lhorse = logic.get(str(n), {})
                if not code or not name or lhorse.get('horse_name') != name:
                    reasons['missing_or_mismatched_code_name'] += 1
                    continue
                identity['matched'] += 1
                debut = bool(horse['debut'])
                last_day = None
                if not debut:
                    if not days or not days.isdigit() or int(days) <= 0:
                        reasons['nondebut_missing_last_date'] += 1
                        last_day = day  # fail closed: no trial can qualify
                    else:
                        last_day = (dt.date.fromisoformat(day) - dt.timedelta(days=int(days))).isoformat()
                trial = choose_trial(trials[code], day, last_day)
                for key in ('all', 'debut' if debut else 'nondebut'):
                    for group in ('all', str(season(day))):
                        c = counts[(group, key)]
                        c['total'] += 1
                        c['comment'] += bool(trial and trial['comment'].strip())
    print('試閘 cache 條數:', len(rows), flush=True)
    print('身份配對:', dict(identity), 'ratio:', identity['matched'] / identity['total'] if identity['total'] else 0, flush=True)
    print('原因:', dict(reasons), flush=True)
    print('時間核對: 封存檔修改時間只反映事後下載，並非官方首次發布；未找到可驗證首次發布紀錄。保守使用賽前至少3日，不能證明當年準時發布。', flush=True)
    for (group, key), c in sorted(counts.items()):
        print('評語覆蓋', group, key, dict(c), 'ratio:', c['comment'] / c['total'] if c['total'] else 0, flush=True)
    if not identity['total'] or identity['matched'] / identity['total'] < .99:
        print('身份配對低於99%，停止。', flush=True)
        return 2
    # Coverage uses all baseline runners, including unmatched identities as no comment.
    coverage = counts[('all', 'all')]['comment'] / identity['total']
    print('功效估算 coverage:', coverage, flush=True)
    precheck = Path('.agents/skills/shared_racing/scripts/power_precheck.py')
    cmd = [sys.executable, str(precheck), '--platform', 'hkjc', str(W / 'v4/base.jsonl'), '--gap-pp', '4', '--coverage', str(coverage), '--window', 'dev']
    print('功效命令:', ' '.join(cmd), flush=True)
    result = subprocess.run(cmd, text=True, capture_output=True, env=dict(os.environ, TMPDIR=str(out)))
    print(result.stdout, end='', flush=True)
    print(result.stderr, end='', file=sys.stderr, flush=True)
    print('功效命令退出碼:', result.returncode, flush=True)
    print('停止：功效後嘅 T1/T2、反證、比較器及附加描述尚未實作。', flush=True)
    return 3


if __name__ == '__main__':
    raise SystemExit(run())
