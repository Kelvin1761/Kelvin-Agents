"""砌 Colab 單：prep.py <輸出資料夾> <tennis2 表資料夾> [剷走,逗號分隔]"""
import hashlib, json, shlex, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'dim_confirm_20261226'))
import compose as C  # noqa: E402

out, table = Path(sys.argv[1]), Path(sys.argv[2])
drop = [x for x in (sys.argv[3] if len(sys.argv) > 3 else '').split(',') if x]
sums = {p: h for h, p in (line.split('  ') for line in (HERE.parent / 'dim_confirm_20261226/SHA256SUMS').read_text().splitlines())}
inputs = sorted(table.glob('tennis.*.csv'))
assert 0 < len(inputs) <= 20 and all(p.stat().st_size <= 10_000_000 for p in inputs), '每單最多 20 檔、每檔 10MB'
assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs} == {k.split('/')[1]: v for k, v in sums.items() if k.startswith('tennis2/')}, '輸入表同 EXP-20261226-10 唔一樣'
body = '\n\n'.join(C.body(C.SHARED / f) for f in ('dimension_deep_remote.py', 'dimension_deep_tennis.py'))
tail = (HERE / 'remote.py').read_text(encoding='utf-8')
jobs = {'main': dict(part='main', drop=drop), **{f'null{k:02d}': dict(part='null', drop=drop, nulls=[20 * k, 20 * k + 20]) for k in range(10)}}
out.mkdir(parents=True, exist_ok=True)
for name, job in jobs.items():
    script = out / f'{name}.py'
    script.write_text(f'{body}\n\nJOB_TREE = json.loads({json.dumps(json.dumps(job))})\n{tail}', encoding='utf-8')
    (out / f'{name}.json').write_text(json.dumps(dict(domain='tennis', gpu='none', script=str(script), input=[str(p) for p in inputs], output=['/content/tree.json'],
        pip=['lightgbm==4.6.0'], timeout=14000, title=f'網球樹修正 {"-".join(drop) or "全"} {name}', workdir='/content/repo',
        holdout_after='2026-11-30', holdout_dates=[]), ensure_ascii=False))
    print(f'python3 .agents/scripts/colab_queue.py add --job-json {shlex.quote(str(out / name) + ".json")} --title "網球樹修正 {name}" --est-cu 0.33')
