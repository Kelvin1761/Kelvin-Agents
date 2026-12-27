"""砌 Colab 單（照 EXP-20261226-11 prep.py 方式）：prep.py <輸出資料夾> <tennis2 表資料夾>
程式 = 共用計法 ＋ 網球輸入 ＋ -11 remote.py（setup／calibrated／trees 原封不動）＋ 呢度 remote.py。"""
import hashlib, json, shlex, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'dim_confirm_20261226'))
import compose as C  # noqa: E402

JOBS = dict(a=dict(arms=['V', 'M', 'A']), s=dict(arms=['V', 'S']))      # 最長每張約 7,500 秒（見登記第 9 節）


def script(job):
    body = '\n\n'.join(C.body(p) for p in (C.SHARED / 'dimension_deep_remote.py', C.SHARED / 'dimension_deep_tennis.py', HERE.parent / 'tennis_tree_20261226/remote.py'))
    return f'{body}\n\nJOB_ALONE = json.loads({json.dumps(json.dumps(job))})\n{(HERE / "remote.py").read_text(encoding="utf-8")}'


if __name__ == '__main__':
    out, table = Path(sys.argv[1]), Path(sys.argv[2])
    sums = {p: h for h, p in (line.split('  ') for line in (HERE.parent / 'dim_confirm_20261226/SHA256SUMS').read_text().splitlines())}
    inputs = sorted(table.glob('tennis.*.csv'))
    assert 0 < len(inputs) <= 20 and all(p.stat().st_size <= 10_000_000 for p in inputs), '每單最多 20 檔、每檔 10MB'
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs} == {k.split('/')[1]: v for k, v in sums.items() if k.startswith('tennis2/')}, '輸入表同 EXP-20261226-10／-11 唔一樣'
    out.mkdir(parents=True, exist_ok=True)
    for name, job in JOBS.items():
        path = out / f'{name}.py'
        path.write_text(script(job), encoding='utf-8')
        (out / f'{name}.json').write_text(json.dumps(dict(domain='tennis', gpu='none', script=str(path), input=[str(p) for p in inputs], output=['/content/alone.json'],
            pip=['lightgbm==4.6.0'], timeout=14000, title=f'網球單獨用 {name}', workdir='/content/repo',
            holdout_after='2026-11-30', holdout_dates=[]), ensure_ascii=False))
        print(f'python3 .agents/scripts/colab_queue.py add --job-json {shlex.quote(str(out / name) + ".json")} --title "網球單獨用 {name}" --est-cu 0.33')
