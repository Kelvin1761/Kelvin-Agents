"""砌兩張 Colab 單同功效預估用嘅底：prep.py <EXP-10 輸入根目錄（入面有 au/）> <輸出資料夾>
輸入直接用 EXP-20261226-10 嗰 8 份 au／aumix 表，先對 SHA256SUMS，唔重砌。"""
import hashlib, json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT, CONFIRM = HERE.parents[3], HERE.parent / 'dim_confirm_20261226'
SHARED = ROOT / '.agents/skills/shared_wong_choi'
sys.path.insert(0, str(CONFIRM))
from compose import body  # noqa: E402  同 EXP-10 一樣攞程式本體
MODULES = dict(eval_metrics=ROOT / '.agents/skills/shared_racing/eval_metrics.py',
               au_logloss_ruler=ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts/au_logloss_ruler.py')
LOADER = """
import sys as _sys, types as _types
for _name, _src in MODULE_SOURCES.items():                     # 正式尺原檔照搬
    _m = _types.ModuleType(_name)
    _m.__file__ = f'/content/_m/a/b/{_name}.py'                 # 正式尺用 parents[3] 加 sys.path，咁樣唔會出界
    _sys.modules[_name] = _m
    exec(compile(_src, f'{_name}.py', 'exec'), _m.__dict__)
"""
EXPECT = dict(main=dict(stability=[-0.00168, -0.00235], preparation=[-0.00245, -0.00479]),   # EXP-10 印出嚟嘅原問題、對底
              aumix=dict(stability=[None, -0.00208], preparation=[None, -0.00142]))


def program(job):
    src = {k: p.read_text(encoding='utf-8') for k, p in MODULES.items()}
    return '\n\n'.join([body(SHARED / 'dimension_deep_remote.py'), body(SHARED / 'dimension_deep_au.py'), f'MODULE_SOURCES = {src!r}', LOADER,
                        f'JOB_DIMPIT = json.loads({json.dumps(json.dumps(job, ensure_ascii=False))})', (HERE / 'arms.py').read_text(encoding='utf-8')])


def inputs(root):
    sums = {n: h for h, n in (l.split() for l in (CONFIRM / 'SHA256SUMS').read_text().splitlines() if l.strip())}
    files = sorted(Path(root, 'au').glob('*.csv'))
    names = [f'au/{f.name}' for f in files]
    assert names == sorted(k for k in sums if k.startswith('au/')) and len(files) <= 20, '輸入要同 EXP-10 一模一樣（8 份）'
    for f, n in zip(files, names):
        assert hashlib.sha256(f.read_bytes()).hexdigest() == sums[n], f'{n} 指紋唔對'
        assert f.stat().st_size <= 10 * 1024 * 1024, f'{n} 大過 10MB'
    return [str(f) for f in files]


if __name__ == '__main__':
    files, out = inputs(sys.argv[1]), Path(sys.argv[2])
    (out / 'jobs').mkdir(parents=True)
    for dim in ('stability', 'preparation'):
        script = out / 'jobs' / f'au-dimpit-{dim}.py'
        script.write_text(program(dict(dims=[dim], nnull=200, expect=EXPECT)), encoding='utf-8')
        (out / 'jobs' / f'au-dimpit-{dim}.json').write_text(json.dumps(dict(
            domain='au', gpu='none', script=str(script), input=files, output=['/content/dimpit.json'], pip=['lightgbm'], timeout=5400,
            title=f'澳洲未用資料正式尺 {dim}', workdir='/content/repo', holdout_after='2026-11-23', holdout_dates=[]), ensure_ascii=False))
    env = {'__name__': 'dimpit_local'}
    exec(compile(program(dict(dims=[], nnull=0, expect=EXPECT)), 'dimpit.py', 'exec'), env)
    env['base_dumps'](str(Path(sys.argv[1], 'au')), str(out))
    print('單同 base_main.json／base_aumix.json 寫好')
