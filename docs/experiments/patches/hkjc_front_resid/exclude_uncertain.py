"""Make a dev-only outcome roster; no contaminated scores are carried forward."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARC = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
BASE = ARC / 'scratch/hkjc-1213-fix-20261216/colab/results/base.jsonl'
OUT = ARC / 'scratch/hkjc-front-residual-301/filtered_outcome_roster.jsonl'
audit = json.loads((ROOT / 'identity_audit.json').read_text())
excluded = {(x['date'], int(x['race'])) for x in audit['exceptions']}
assert len(excluded) == 7 and len(audit['exceptions']) == 13
OUT.parent.mkdir(parents=True, exist_ok=True)
counts = {'input_races': 0, 'input_horses': 0, 'excluded_races': 0, 'excluded_horses': 0, 'retained_races': 0, 'retained_horses': 0}
seen = set()
with BASE.open() as src, OUT.open('w') as out:
    for line in src:
        row = json.loads(line)
        if 'horses' not in row:
            raise ValueError('unexpected non-race record')
        assert '2020-09-01' <= row['date'] <= '2024-07-31'
        key = (row['date'], int(row['race']))
        if key in seen: raise ValueError(f'duplicate race {key}')
        seen.add(key)
        n = len(row['horses'])
        counts['input_races'] += 1; counts['input_horses'] += n
        if key in excluded:
            counts['excluded_races'] += 1; counts['excluded_horses'] += n
            continue
        counts['retained_races'] += 1; counts['retained_horses'] += n
        # Outcome roster only. A missing verified pre-race weight is never
        # filled from the result, nor are the old contaminated scores copied.
        cleaned = {'date': row['date'], 'meeting': row['meeting'], 'race': row['race'],
                   'horses': [{'n': h['n'], 'pos': h.get('pos'), 'pre_race_weight': None} for h in row['horses']]}
        out.write(json.dumps(cleaned, ensure_ascii=False) + '\n')
assert excluded <= seen
assert (counts['input_races'], counts['input_horses'], counts['excluded_races'], counts['excluded_horses']) == (3323, 40036, 7, 80)
counts.update({'verified_pre_race_weight': 0, 'weight_coverage': 0.0, 'weight_scope': 'conservative roster: no verified source joined', 'output': str(OUT), 'sha256': hashlib.sha256(OUT.read_bytes()).hexdigest(), 'excluded_keys': sorted([list(x) for x in excluded])})
(ROOT / 'filtered_outcome_roster_manifest.json').write_text(json.dumps(counts, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(counts, ensure_ascii=False, indent=2))
