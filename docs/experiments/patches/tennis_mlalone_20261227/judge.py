"""EXP-20261227-02 判決（跑之前寫死）：judge.py <alone.json…> --ref=<EXP-20261226-11 main tree.json>"""
import hashlib, json, os, runpy, sys
from math import sqrt
from pathlib import Path
from statistics import NormalDist
ROOT = Path(os.environ.get('WC_REPO_ROOT') or Path(__file__).resolve().parents[4])      # 封存判決會抄走呢個檔，唔可以靠自己位置
DEPENDENCY = ROOT / 'docs/experiments/patches/dim_confirm_20261226/judge.py'
if hashlib.sha256(DEPENDENCY.read_bytes()).hexdigest() != 'f3866ef37b9c3400ba6e8632dc0da058b452b787a36cadc80dbd33070fc14705':
    raise SystemExit('判決依賴已改變：唔判')
holm = runpy.run_path(str(DEPENDENCY))['holm']

BASE_6FOLD = 0.6419944689441873      # EXP-20261226-10 網球 confirm.json 嘅 base_loss：接線核對
ARMS, GRID, MARGIN = ('V', 'M', 'A', 'S'), (150, 300, 600, 1200), .0010
FAMILY = (('A', 'V'), ('A', 'M'), ('S', 'M'))                         # Holm 分母 3
NAME = dict(V='V（v2 底）', M='M（合併修正）', A='A（單獨用）', S='S（v2 做輸入）')


def load(paths, ref):
    docs = [json.loads(Path(p).read_text(encoding='utf-8')) for p in paths]
    got = [a for d in docs for a in d['job']['arms'][1:]]
    if sorted(got) != sorted(ARMS[1:]) or any(d['job']['arms'][0] != 'V' for d in docs):
        raise SystemExit('臂唔齊或者重複：唔判')
    one = docs[0]
    for d in docs:
        if any(len(d['sums'].get(a, [])) != len(d['days']) for a in d['job']['arms']) or len(d['n']) != len(d['days']) or len(d['part']) != len(d['days']):
            raise SystemExit('每日總和或場數缺行：唔判')
        if (d['days'], d['n'], d['part'], d['sums']['V'], d['columns']['M']) != (one['days'], one['n'], one['part'], one['sums']['V'], one['columns']['M']):
            raise SystemExit('幾張單唔係同一批場次、同一個底：唔判')
        if abs(d['wiring_base_loss_6fold'] - BASE_6FOLD) > 1e-9:
            raise SystemExit('接線核對唔過（六折底同 -10 唔同）：唔判')
        if any(d['rounds'][a] not in GRID for a in d['job']['arms'] if a in ('A', 'S')):
            raise SystemExit('樹數唔喺登記名單：唔判')
    r = dict(one, sums={k: v for d in docs for k, v in d['sums'].items()}, report={k: v for d in docs for k, v in d['report'].items()},
             rounds={k: v for d in docs for k, v in d['rounds'].items()})
    mv, rows = stat(r, 'M', 'V'), sum(r['n'])
    if ref['job'].get('drop') or ref['columns'] != r['columns']['M'] or ref['rows'] != rows or abs(mv['delta'] - ref['primary']['delta']) > 1e-9 \
            or abs(sum(r['sums']['V']) / rows - ref['base_loss']) > 1e-9:
        raise SystemExit('M／V 同 EXP-20261226-11 主單唔一致：唔判')
    return r


def stat(r, a, b):
    """a 減 b；標準誤按開始日聚類（同 -11 summary()）；四段同 -11 stat()。"""
    s = [x - y for x, y in zip(r['sums'][a], r['sums'][b])]
    n, k = sum(r['n']), len(s)
    m = sum(s) / n
    se = sqrt(sum((x - m * c) ** 2 for x, c in zip(s, r['n'])) * k / (k - 1)) / n
    parts = [sum(x for x, q in zip(s, r['part']) if q == j) / sum(c for c, q in zip(r['n'], r['part']) if q == j) for j in range(4)]
    return dict(delta=m, se=se, lo=m - 1.96 * se, hi=m + 1.96 * se, p=NormalDist().cdf(m / se), parts=parts)


def judge(paths, ref):
    r = load(paths, ref)
    st = {f'{a}-{b}': stat(r, a, b) for a, b in (*FAMILY, ('S', 'A'), ('M', 'V'))}
    adj = holm({k: st[k]['p'] for k in ('A-V', 'A-M', 'S-M')})
    good = {k: st[k]['hi'] < 0 and adj[k] < .05 and sum(v < 0 for v in st[k]['parts']) >= 3 for k in adj}
    cross = lambda k: st[k]['lo'] <= 0 <= st[k]['hi']  # noqa: E731
    if good['S-M'] and st['S-A']['hi'] < 0:
        best, why = 'S', 'S−M 過關而且 S 好過 A'
    elif good['A-V'] and good['A-M']:
        best, why = 'A', 'A−V、A−M 都過關'
    elif (cross('A-M') or cross('S-M')) and good['A-V'] and st['A-M']['hi'] < MARGIN:
        best, why = 'A', f'分唔開；A−V 過關而且 A−M 上界 < +{MARGIN:.4f}（不劣），用較簡單、唔使再依賴 v2 嘅 A'
    else:
        best, why = 'M', '未符合選用 A 或 S 嘅全部條件'
        why += '；S−M ' + ('過關' if good['S-M'] else '未過關')
        if good['S-M']:
            why += '，但 S−A 信賴區間上界未低於零'
        why += '；A−V ' + ('過關' if good['A-V'] else '未過關')
        why += '，A−M ' + ('過關' if good['A-M'] else '未過關')
        why += f'，不劣上界 < +{MARGIN:.4f} ' + ('符合' if st['A-M']['hi'] < MARGIN else '未符合')
    return dict(r=r, st=st, adj=adj, good=good, best=best, why=why)


def line(name, x, q=None):
    return f"{name} {x['delta']:+.5f} se={x['se']:.5f} [{x['lo']:+.5f},{x['hi']:+.5f}] 四段 {sum(v < 0 for v in x['parts'])}/4 負" + (f' 校正 p={q:.2g}' if q is not None else '')


def main(args):
    ref = next((a[6:] for a in args if a.startswith('--ref=')), None)
    if not ref:
        raise SystemExit('要 --ref=<EXP-20261226-11 main tree.json>')
    v = judge([a for a in args if not a.startswith('--ref=')], json.loads(Path(ref).read_text(encoding='utf-8')))
    r = v['r']
    print('接線六折底', r['wiring_base_loss_6fold'], '樹數', r['rounds'], '場數', sum(r['n']), '開始日', len(r['days']))
    for k in ARMS:
        x = r['report'][k]
        print(f"{NAME[k]} log-loss {x['loss']:.5f} AUC {x['auc']:.4f}",
              '分組', ' '.join(f"{g} {y['loss']:.5f}（{y['n']}）" for g, y in x['groups'].items()),
              '校準', ' '.join(f"{c['bin']}:{c['p']:.3f}/{c['y']:.3f}" for c in x['calib']))
    for k in ('A-V', 'A-M', 'S-M'):
        print(line(k, v['st'][k], v['adj'][k]), '✅' if v['good'][k] else '❌')
    print(line('S-A（S 好過 A 嗰關）', v['st']['S-A']), '｜', line('M-V（同 -11 主單一致）', v['st']['M-V']))
    print(v['why'])
    means = {k: sum(r['sums'][k]) / sum(r['n']) for k in ARMS}
    lowest = min(means.values())
    leaders = '、'.join(NAME[k] for k in ARMS if abs(means[k] - lowest) < 1e-12)
    print(f'最低平均 log-loss：{leaders}（樣本平均；統計比較見上）')
    print(f"按規則選用：{NAME[v['best']]}")
    print(f"判決：{'PASS' if v['best'] in ('A', 'S') else 'FAIL'}")


if __name__ == '__main__':
    main(sys.argv[1:])
