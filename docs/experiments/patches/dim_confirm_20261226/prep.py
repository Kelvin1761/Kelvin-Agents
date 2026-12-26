"""砌 Colab 單：prep.py <patch 資料夾> <輸出>"""
import glob, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1]); import compose
O = Path(sys.argv[2]); D = {'hkjc': '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/hkjc-dimension-table-20261224', 'au': O / 'au', 'nba': O / 'nba', 'tennis': O / 'tennis2'}
J = {'nba-rate': [['rate', 'unused']], 'nba-usage': [['usage', 'unused']], 'nba-fast': [['pace', 'weight'], ['minutes', 'shape']],
     'tennis-a': [['form', 'unused'], ['round', 'unused']], 'tennis-b': [['level', 'unused'], ['rating', 'unused']], 'tennis-c': [['rank', 'unused'], ['serve', 'weight'], ['rating', 'weight']],
     'au-a': [['preparation', 'shape'], ['preparation', 'unused']], 'au-b': [['stability', 'unused'], ['pace_perf', 'unused']], 'hkjc': [['race_shape', 'unused'], ['trainer_signal', 'unused']]}
out = O / 'jobs'; out.mkdir(exist_ok=True)
for n, clues in J.items():
    dom = n.split('-')[0]; script = out / f'{n}.py'
    script.write_text(compose.compose(dom, dict(domain=dom, clues=clues, alt={'au': 'aumix', 'nba': 'z_rate_alt'}.get(dom, ''), nulls=200)))
    (out / f'{n}.json').write_text(json.dumps(dict(domain='' if dom == 'hkjc' else dom, gpu='none', script=str(script), input=sorted(glob.glob(f'{D[dom]}/{dom}*.csv*')), output=['/content/confirm.json'], pip=['lightgbm'], timeout=14000,
        title=f'維度線索確認 {n}', workdir='/content/repo', holdout_after='2024-07-31' if dom == 'hkjc' else '2026-11-23' if dom == 'au' else '2026-11-30', holdout_dates=['2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'] if dom == 'nba' else []), ensure_ascii=False))
