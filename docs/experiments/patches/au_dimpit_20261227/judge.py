"""判決（跑之前寫死）：judge.py [--skip=維度]… <dimpit.json>…
--skip = 功效預估 < 50% 唔開嘅維度；照計入 Holm 分母 3，p 當 1。pace_perf 一定當 1（等時點修正）。"""
import json, os, runpy, sys
from pathlib import Path
# 自動判決會將呢個檔抄去封存位置，所以共用程式由 WC_REPO_ROOT 搵
ROOT = Path(os.environ.get('WC_REPO_ROOT') or Path(__file__).resolve().parents[4])
holm = runpy.run_path(str(ROOT / 'docs/experiments/patches/dim_confirm_20261226/judge.py'))['holm']

FAMILY, RUN = ('stability', 'preparation', 'pace_perf'), ('stability', 'preparation')
GROUPS = dict(stability=('runs', 'upstat', 'prize'), preparation=('trial', 'runs', 'debut'))
NAME = dict(stability='近績穩定性', preparation='試閘備戰', pace_perf='速度考驗背景')


def pairs(d):
    return [('T0', 'T1'), ('A', 'T1'), ('A', 'T0'), *((f'T1-{g}', 'T1') for g in GROUPS[d]), *(('T0', f'T0+{g}') for g in GROUPS[d])]


def judge(docs, skip=()):
    R = {}
    for doc in docs:
        for x in doc['results']:
            k = (x['base'], x['dim'], x['baseline'], x['candidate'])
            if k in R or doc['job']['nnull'] != 200:
                raise SystemExit(f'重複或者洗牌次數唔啱：{k}')
            R[k] = x
    todo = [d for d in RUN if d not in skip]
    lack = [(b, d, *q) for d in todo for b in ('main', 'aumix') for q in pairs(d) if (b, d, *q) not in R]
    if lack:
        raise SystemExit(f'唔齊，唔判：{lack}')
    p = lambda *k: R[k]['p_dlogloss_ge0_boot']  # noqa: E731
    adj = holm({d: max(p('main', d, 'T0', 'T1'), p('main', d, 'A', 'T1')) if d in todo else 1. for d in FAMILY})
    out = {}
    for d in todo:
        fails = [n for n, ok in {
            '正式尺：加原始資料對唔加': R['main', d, 'T0', 'T1']['verdict'] == 'PASS',
            '正式尺：對純引擎底': R['main', d, 'A', 'T1']['verdict'] == 'PASS',
            'Holm': adj[d] < .05,
            '混合底方向': R['aumix', d, 'T0', 'T1']['dlogloss'][0] < 0 and R['aumix', d, 'A', 'T1']['dlogloss'][0] < 0}.items() if not ok]
        keep, how = [], None
        if not fails:                                       # 主判過咗先拆（gatekeeping）
            for kind, pair in (('拆走', lambda g: (f'T1-{g}', 'T1')), ('單加', lambda g: ('T0', f'T0+{g}'))):
                q = holm({g: p('main', d, *pair(g)) for g in GROUPS[d]})
                keep = [g for g in GROUPS[d] if R[('main', d, *pair(g))]['verdict'] == 'PASS' and q[g] < .05]
                if keep:
                    how = kind
                    break
            if not keep:
                fails = ['分唔開']
        out[d] = dict(holm=adj[d], fails=fails, keep=keep, how=how)
    return out, R


def main(args):
    skip = [a[7:] for a in args if a.startswith('--skip=')]
    out, R = judge([json.loads(Path(a).read_text(encoding='utf-8')) for a in args if not a.startswith('--')], skip)
    f = lambda r: '{:+.5f} [{:+.5f},{:+.5f}]'.format(*r['dlogloss'])  # noqa: E731
    print('⚪ 速度考驗背景：等時點修正，唔開（照計入分母，p=1）')
    for d in skip:
        print(f'⚪ {NAME[d]}：功效唔夠，唔開（照計入分母）')
    for d, v in out.items():
        a = R['main', d, 'A', 'T1']
        print(f"{'✅ 值得砌入引擎' if not v['fails'] else '❌ 放低'} {NAME[d]}：加原始資料 {f(R['main', d, 'T0', 'T1'])}；對純引擎底 {f(a)}"
              f"（AUC下界 {a['auc_delta'][1]:+.4f} Gold {a['gold_pp'][0]:+.2f} Good {a['good_pp'][0]:+.2f}）；混合底 {f(R['aumix', d, 'A', 'T1'])}（只睇方向）"
              f"；校正 p={v['holm']:.2g}" + (f"；留：{'、'.join(v['keep'])}（{v['how']}）" if v['keep'] else '')
              + (f"；唔過：{'、'.join(v['fails'])}" if v['fails'] else ''))
        print(f"   另報：樹模型重配底層分（純引擎底 → 唔加原始資料）{f(R['main', d, 'A', 'T0'])}，係重配功勞，唔計落候選")
    if sum(not v['fails'] and 'runs' in v['keep'] for v in out.values()) == 2:
        print('⚠️ 兩條都靠「休息日數／休後第幾仗」：同一個訊號，入引擎只入一次，掛喺校正 p 細啲嗰條')
    good = [NAME[d] for d, v in out.items() if not v['fails']]
    print('判決：', 'PASS（' + '、'.join(good) + '）' if good else 'FAIL（放低）')
    print('評分冇改；未過市場尺，未證明追近或者贏市場。')


if __name__ == '__main__':
    main(sys.argv[1:])
