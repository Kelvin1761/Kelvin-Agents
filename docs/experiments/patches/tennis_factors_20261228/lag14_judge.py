"""EXP-20261229-01 疲勞組敏感度（結果出之前寫死）：14 日口徑下 add_fatigue − A，
95% 上界 <0 而且四段最少三段負先算「仍然成立」。lag14_judge.py <factors.json> --ref=<alone.json>"""
import json
import os
import runpy
import sys
from pathlib import Path

ROOT = Path(os.environ.get('WC_REPO_ROOT') or Path(__file__).resolve().parents[4])
J = runpy.run_path(str(ROOT / 'docs/experiments/patches/tennis_factors_20261228/judge.py'), run_name='factor_judge')
paths = [a for a in sys.argv[1:] if not a.startswith('--')]
ref = json.loads(Path(next(a[6:] for a in sys.argv if a.startswith('--ref='))).read_text(encoding='utf-8'))
r = J['load'](paths, ref, ('add_fatigue',))
x = J['stat'](r, 'add_fatigue', 'A')
ok = x['hi'] < 0 and sum(v < 0 for v in x['parts']) >= 3
print(f"疲勞（前一站早 14 日或以上）{x['delta']:+.5f} [{x['lo']:+.5f},{x['hi']:+.5f}] 四段 {sum(v < 0 for v in x['parts'])}/4 負｜場數 {sum(r['n'])}")
print('覆蓋：' + ' '.join(f'{c}:{v:.1%}' for c, v in r['coverage']['add_fatigue'].items()))
print('判決：' + ('仍然成立，可以準備上線流程重播' if ok else '唔成立，當未證實，唔上線'))
