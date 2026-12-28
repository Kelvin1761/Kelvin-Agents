"""網球單獨用 A 逐組因素判決（跑之前寫死）：
    judge.py <factors.json…> --ref=<EXP-20261227-02 a/alone.json> [--phase=1|2] [--extra-groups=switch,fatigue,extra]
統一方向（負 = 嗰組因素有幫助）：
  - drop_k：計 A − drop_k（負 = 拎走 k 之後變差）
  - add_k ：計 add_k − A（負 = 加上 k 之後變好）
"""
import hashlib
import json
import os
import runpy
import sys
from math import sqrt
from pathlib import Path
from statistics import NormalDist

ROOT = Path(os.environ.get('WC_REPO_ROOT') or Path(__file__).resolve().parents[4])
DEPENDENCY = ROOT / 'docs/experiments/patches/dim_confirm_20261226/judge.py'
if hashlib.sha256(DEPENDENCY.read_bytes()).hexdigest() != 'f3866ef37b9c3400ba6e8632dc0da058b452b787a36cadc80dbd33070fc14705':
    raise SystemExit('判決依賴已改變：唔判')
holm = runpy.run_path(str(DEPENDENCY))['holm']

BASE_6FOLD = 0.6419944689441873
GRID = (150, 300, 600, 1200)
DROP_ARMS = ('drop_serve', 'drop_rating', 'drop_form', 'drop_rank', 'drop_level', 'drop_round')
ADD_PHASE1 = ('add_h2h', 'add_pressure')
VALID_EXTRA = ('switch', 'fatigue', 'extra')
LABELS = {
    'drop_serve': '發球（拎走）',
    'drop_rating': '評分（拎走，留共用欄）',
    'drop_form': '近況（拎走，留共用欄）',
    'drop_rank': '排名（拎走，留共用欄）',
    'drop_level': '級別（拎走）',
    'drop_round': '輪次（拎走，留共用欄）',
    'add_h2h': '對賽（加入 z_h2h_edge）',
    'add_pressure': '壓力（加入）',
    'add_switch': '場地轉換（加入）',
    'add_fatigue': '跨週疲勞／休息代理（加入）',
    'add_extra': '其他 DB 未入 A 欄（加入）',
}


def expected_family(phase, extra_groups):
    if phase == 1 and extra_groups:
        raise SystemExit('phase 1 唔收 extra_groups：唔判')
    if phase == 2 and not extra_groups:
        raise SystemExit('phase 2 一定要指定 --extra-groups：唔判')
    if any(g not in VALID_EXTRA for g in extra_groups):
        raise SystemExit(f'唔識嘅 extra_groups：{extra_groups}')
    adds = (*ADD_PHASE1, *(f'add_{g}' for g in extra_groups))
    return (*DROP_ARMS, *adds), adds


def stat(r, a, b):
    """a 減 b；標準誤按開始日聚類；四段同 EXP-20261227-02。"""
    s = [x - y for x, y in zip(r['sums'][a], r['sums'][b])]
    n, k = sum(r['n']), len(s)
    m = sum(s) / n
    se = sqrt(sum((x - m * c) ** 2 for x, c in zip(s, r['n'])) * k / (k - 1)) / n
    parts = [sum(x for x, q in zip(s, r['part']) if q == j) / sum(c for c, q in zip(r['n'], r['part']) if q == j) for j in range(4)]
    return dict(delta=m, se=se, lo=m - 1.96 * se, hi=m + 1.96 * se, p=NormalDist().cdf(m / se), parts=parts)


def load(paths, ref, family):
    if not paths:
        raise SystemExit('冇輸入結果檔：唔判')
    docs = [json.loads(Path(p).read_text(encoding='utf-8')) for p in paths]
    got = [a for d in docs for a in d['job']['arms'][1:]]
    if sorted(got) != sorted(('A', *family)) or any(d['job']['arms'][0] != 'V' for d in docs):
        raise SystemExit('臂唔齊或者重複：唔判')
    one = docs[0]
    if one.get('rounds') not in GRID:
        raise SystemExit('樹數唔喺登記名單：唔判')
    for d in docs:
        if any(len(d['sums'].get(a, [])) != len(d['days']) for a in d['job']['arms']) or len(d['n']) != len(d['days']) or len(d['part']) != len(d['days']):
            raise SystemExit('每日總和或場數缺行：唔判')
        if (d['days'], d['n'], d['part'], d['sums']['V'], d['columns']['M'], d.get('rounds')) != \
                (one['days'], one['n'], one['part'], one['sums']['V'], one['columns']['M'], one.get('rounds')):
            raise SystemExit('幾張單唔係同一批場次、同一個底或者同一樹數：唔判')
        if abs(d['wiring_base_loss_6fold'] - BASE_6FOLD) > 1e-9:
            raise SystemExit('接線核對唔過（六折底同 -10 唔同）：唔判')

    merged = dict(
        one,
        sums={k: v for d in docs for k, v in d['sums'].items()},
        report={k: v for d in docs for k, v in d['report'].items()},
        columns={k: v for d in docs for k, v in d['columns'].items()},
        removed={k: v for d in docs for k, v in d.get('removed', {}).items()},
        added={k: v for d in docs for k, v in d.get('added', {}).items()},
        coverage={k: v for d in docs for k, v in d.get('coverage', {}).items()},
    )
    if (merged['days'], merged['n'], merged['part']) != (ref['days'], ref['n'], ref['part']):
        raise SystemExit('開始日／場數／四段同 EXP-20261227-02 唔一致：唔判')
    if merged['rounds'] != ref['rounds']['A']:
        raise SystemExit('樹數同 EXP-20261227-02 A 唔一致：唔判')
    if merged['columns']['A'] != ref['columns']['A']:
        raise SystemExit('A 欄位同 EXP-20261227-02 唔一致：唔判')
    for k in ('V', 'A'):
        diff = max(abs(x - y) for x, y in zip(merged['sums'][k], ref['sums'][k]))
        if diff > 1e-9:
            raise SystemExit(f'{k} 按日總和同 EXP-20261227-02 差 {diff:.2e}（>1e-9）：唔判')
    return merged


def judge(paths, ref, *, phase=1, extra_groups=()):
    family, adds = expected_family(phase, extra_groups)
    r = load(paths, ref, family)
    # 統一方向：負 = 嗰組因素有幫助
    st = {k: stat(r, 'A', k) if k.startswith('drop_') else stat(r, k, 'A') for k in family}
    adj = holm({k: st[k]['p'] for k in family})
    good = {k: st[k]['hi'] < 0 and adj[k] < .05 and sum(v < 0 for v in st[k]['parts']) >= 3 for k in family}
    new_good = [k for k in adds if good[k]]
    keep_good = [k for k in DROP_ARMS if good[k]]
    return dict(r=r, family=family, adds=adds, st=st, adj=adj, good=good, new_good=new_good, keep_good=keep_good)


def fmt_line(k, x, q, ok):
    tag = '✅' if ok else '❌'
    return f"{tag} {LABELS[k]} {x['delta']:+.5f} se={x['se']:.5f} [{x['lo']:+.5f},{x['hi']:+.5f}] 四段 {sum(v < 0 for v in x['parts'])}/4 負 校正 p={q:.2g}"


def main(args):
    ref_path = next((a[6:] for a in args if a.startswith('--ref=')), None)
    if not ref_path:
        raise SystemExit('要 --ref=<EXP-20261227-02 a/alone.json>')
    phase = int(next((a[8:] for a in args if a.startswith('--phase=')), '1'))
    extra_arg = next((a[15:] for a in args if a.startswith('--extra-groups=')), '')
    extra_groups = tuple(x.strip() for x in extra_arg.split(',') if x.strip())
    paths = [a for a in args if not a.startswith('--')]
    v = judge(paths, json.loads(Path(ref_path).read_text(encoding='utf-8')), phase=phase, extra_groups=extra_groups)
    r = v['r']
    rows = sum(r['n'])
    print(f"接線六折底 {r['wiring_base_loss_6fold']} 樹數 {r['rounds']} 場數 {rows} 開始日 {len(r['days'])} 家族分母 {len(v['family'])}")
    print(f"底 A log-loss {sum(r['sums']['A']) / rows:.5f}｜V log-loss {sum(r['sums']['V']) / rows:.5f}")
    print('（統一方向：負 = 嗰組有幫助；drop 計 A−drop_k，add 計 add_k−A）')
    for k in v['family']:
        print(fmt_line(k, v['st'][k], v['adj'][k], v['good'][k]))
        if k in r['coverage']:
            cov = ' '.join(f'{c}:{val:.1%}' for c, val in r['coverage'][k].items())
            print(f'   覆蓋：{cov}')
    print('底 A 有邊際貢獻（建議保留）：' + ('、'.join(LABELS[k] for k in v['keep_good']) or '冇'))
    print('新加因素值得再驗：' + ('、'.join(LABELS[k] for k in v['new_good']) or '冇'))
    if v['new_good']:
        names = '、'.join(k for k in v['new_good'])
        print(f'判決：值得再驗（{names}）')
    else:
        print('判決：FAIL')


if __name__ == '__main__':
    main(sys.argv[1:])
