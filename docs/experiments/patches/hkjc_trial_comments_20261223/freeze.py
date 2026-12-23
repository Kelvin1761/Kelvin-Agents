"""凍結 R2：用全部 dev 四季擬合一次，寫 frozen_r2.json（holdout／forward 只准讀呢份）。"""
import hashlib, json
from pathlib import Path
import fit
from fit import W, pack, usable
from placing import matrix
from rank_vs_text import TB, figures

rows, _ = fit.load(); xs = matrix(rows, figures(json.loads(TB.read_text())['trials']))
ok = [i for i, r in enumerate(rows) if usable(r)]
beta = float(fit.fit(pack(rows, xs, ok))[0]); w = fit.fit(pack(rows, xs, ok, beta))
out = {'columns': ['名次', '時間', '有試閘', '名次×初出', '時間×初出', '有試閘×初出'], 'points': [round(float(v / beta), 6) for v in w], 'beta': beta,
       'races': len(ok), 'base_sha256': hashlib.sha256((W / 'v4/base.jsonl').read_bytes()).hexdigest()}
Path(__file__).with_name('frozen_r2.json').write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n'); print(out)
