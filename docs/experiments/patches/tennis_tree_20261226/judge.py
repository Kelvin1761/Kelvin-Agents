"""EXP-20261226-11 判決（跑之前寫死）：judge.py <全模型 tree.json…> [--reduced <簡化版 tree.json…>] [--save=上線檔.json]"""
import hashlib, json, os, runpy, sys
from pathlib import Path
ROOT = Path(os.environ.get('WC_REPO_ROOT') or Path(__file__).resolve().parents[4])      # 封存判決會抄走呢個檔，唔可以靠自己位置
DEPENDENCY = ROOT / 'docs/experiments/patches/dim_confirm_20261226/judge.py'
if hashlib.sha256(DEPENDENCY.read_bytes()).hexdigest() != 'f3866ef37b9c3400ba6e8632dc0da058b452b787a36cadc80dbd33070fc14705':
    raise SystemExit('判決依賴已改變：唔判')
holm = runpy.run_path(str(DEPENDENCY))['holm']

BASE_6FOLD = 0.6419944689441873      # EXP-20261226-10 網球 confirm.json 嘅 base_loss：接線核對
NULLS, ARMS = 200, ('round', 'form', 'rating', 'level', 'rank', 'serve')


def load(paths):
    docs = [json.loads(Path(p).read_text(encoding='utf-8')) for p in paths]
    main = [d for d in docs if d['job']['part'] == 'main']
    fake = [(int(i), v) for d in docs for i, v in d.get('nulls', {}).items()]
    if (len(main) != 1 or sorted(i for i, _ in fake) != list(range(NULLS))
            or len({(tuple(d['job'].get('drop', [])), d['base_loss'], tuple(d['columns'])) for d in docs}) != 1):
        raise SystemExit('唔齊、重複，或者唔係同一份表同一個版本：唔判')
    if abs(main[0]['wiring_base_loss_6fold'] - BASE_6FOLD) > 1e-9:
        raise SystemExit('接線核對唔過（六折底同 -10 唔同）：唔判')
    return main[0], [v for _, v in fake]


def gates(r, fake):
    p, s, c = r['primary'], r['ship'], r['check']
    return {'對底範圍': p['hi'] < 0, '打亂對照': (1 + sum(f <= p['delta'] for f in fake)) / (1 + NULLS) <= .05,
            '時間分段': sum(v < 0 for v in p['parts']) >= 3, '上線形式對現行 v2': s['hi'] < 0 and sum(v < 0 for v in s['parts']) >= 3,
            '可重現': c['same_as_walk_forward'] < 1e-9 and c['python_vs_lightgbm'] < 1e-9}


def judge(full_paths, reduced_paths=()):
    r, fake = load(full_paths)
    if r['job'].get('drop'):
        raise SystemExit('第一組一定要係全模型')
    adj = holm({'primary': r['primary']['p'], **{k: r['ablation'][k]['p'] for k in ARMS}})
    fails = [k for k, ok in gates(r, fake).items() if not ok] + ([] if adj['primary'] < .05 else ['Holm'])
    weak = [k for k in ARMS if not (r['ablation'][k]['hi'] < 0 and adj[k] < .05 and sum(v < 0 for v in r['ablation'][k]['parts']) >= 3)]
    out = dict(full=r, adj=adj, weak=weak)
    if fails:
        return dict(out, verdict='放低', why='全模型唔過：' + '、'.join(fails))
    if not weak:
        return dict(out, verdict='過關：全模型', model=r['frozen'])
    if len(weak) == len(ARMS):
        return dict(out, verdict='放低', why='六條都拆唔出貢獻（分唔開）')
    if set(weak) >= set(ARMS) - {'serve'}:
        return dict(out, verdict='放低', why='五條樹線索都拆唔出貢獻；淨係發球唔使用樹，要另開單')
    if not reduced_paths:
        return dict(out, verdict='等簡化版', drop=weak)
    q, qfake = load(reduced_paths)
    if q['base_loss'] != r['base_loss']:
        raise SystemExit('簡化版同全模型唔係同一個底：唔判')
    if sorted(q['job']['drop']) != sorted(weak):
        raise SystemExit(f'簡化版剷錯：應該剷 {weak}')
    qf = [k for k, ok in gates(q, qfake).items() if not ok]
    return dict(out, reduced=q, verdict='放低' if qf else '過關：簡化版', **({'why': '簡化版唔過：' + '、'.join(qf)} if qf else {'model': q['frozen']}))


def line(name, x):
    return f"{name} {x['delta']:+.5f} [{x['lo']:+.5f},{x['hi']:+.5f}] 四段 {sum(v < 0 for v in x['parts'])}/4 負"


def main(args):
    save = next((a[7:] for a in args if a.startswith('--save=')), None)
    args = [a for a in args if not a.startswith('--save=')]
    cut = args.index('--reduced') if '--reduced' in args else len(args)
    v = judge(args[:cut], args[cut + 1:])
    r = v['full']
    print('接線六折底', r['wiring_base_loss_6fold'])
    print(line('全模型對校準 v2', r['primary']), f"校正 p={v['adj']['primary']:.2g}")
    print(line('上線形式對現行 v2', r['ship']))
    for k in ARMS:
        print(line(f'拆走 {k}', r['ablation'][k]), f"校正 p={v['adj'][k]:.2g}", '❌' if k in v['weak'] else '✅')
    label = {'過關：全模型': 'PASS（全模型）', '過關：簡化版': 'PASS（簡化版）', '放低': 'FAIL（放低）'}.get(v['verdict'], v['verdict'])
    print('判決：', label)
    print(v.get('why', ''), ('剷走：' + '、'.join(v['drop'])) if 'drop' in v else '')
    if save and 'model' in v:
        text = json.dumps(v['model'], ensure_ascii=False, sort_keys=True, allow_nan=False)
        Path(save).write_text(text, encoding='utf-8')
        print('上線檔', save, hashlib.sha256(text.encode()).hexdigest())


if __name__ == '__main__':
    main(sys.argv[1:])
