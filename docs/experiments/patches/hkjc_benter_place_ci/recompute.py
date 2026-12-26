"""只讀重算：HKJC Benter 入位 forward 嘅 95% 下界，舊分位對登記分位（第九輪 3-forward 第 2 項）。

EXP-20261217-01 登記「單側 95% 下界」；舊程式攞排序後第 50 個（2.5%），登記講嘅係第 100 個（5%）；
Kelvin 2026-12-26 批准，正式程式已改用第 100 個。
唔判決、唔寫檔。未夠 60 日只報日數，唔印下界，免得提早偷睇。
用法：python3 docs/experiments/patches/hkjc_benter_place_ci/recompute.py [--root HKJC 資料夾]
"""
import argparse
import hashlib
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SINCE, MINIMUM = '2026-12-26', 60


def bounds(groups):
    """同正式程式一樣嘅 seed、抽法；→ (舊 samples[49], 登記單側 samples[99])。"""
    rng = random.Random(20261216)
    samples = []
    for _ in range(2000):
        sample = [groups[rng.randrange(len(groups))] for _ in groups]
        samples.append(sum(map(sum, sample)) / sum(map(len, sample)))
    samples.sort()
    return samples[49], samples[99]


def synthetic():
    """工作單嘅合成例：60 日每日一場，20 日 0、20 日 +0.0018、20 日 -0.001。"""
    return [[0.0]] * 20 + [[0.0018]] * 20 + [[-0.001]] * 20


def verified_days(root):
    """正式 evaluate 核實過嘅場次（用摘要對返），逐日 ΔLL。"""
    sys.path[:0] = [str(REPO), str(REPO / '.agents/skills/hkjc_racing/hkjc_daily_auto')]
    import hkjc_benter_place_forward as forward
    got = forward.evaluate(root, SINCE, MINIMUM)
    rows = forward.stage._read_records(Path(root) / 'HKJC_Benter_Stage2.jsonl')
    key = lambda r: (r.get('date'), r.get('venue'), str(r.get('race')))  # noqa: E731
    results = {key(r): r for r in rows if r.get('kind') == 'place_result'}
    days = defaultdict(list)
    for seal in (r for r in rows if r.get('kind') == 'place_seal' and key(r) in results):
        digest = hashlib.sha256(json.dumps([seal, results[key(seal)]], sort_keys=True, ensure_ascii=False,
                                           separators=(',', ':')).encode()).hexdigest()
        if digest in got['evidence'].get(seal['date'], []):
            placed = {str(x['no']) for x in results[key(seal)]['placed']}
            days[seal['date']].append(sum(
                math.log(x['p'] / x['pi']) if str(x['no']) in placed else math.log1p(-x['p']) - math.log1p(-x['pi'])
                for x in seal['runners']) / len(seal['runners']))
    return got, days


def main(argv=None):
    from_root = argparse.ArgumentParser(description=__doc__)
    from_root.add_argument('--root', type=Path)
    args = from_root.parse_args(argv)
    print('合成例：舊 %+.8f，登記單側 %+.8f' % bounds(synthetic()))
    if args.root is None:
        sys.path.insert(0, str(REPO))
        from wongchoi_paths import HK_RACING
        args.root = HK_RACING
    got, days = verified_days(args.root)
    print(f"正式帳：{got['count']}/{MINIMUM} 日，{sum(map(len, days.values()))} 場，拒絕 {len(got['rejected_evidence'])} 場 {got.get('error', '')}")
    if len(days) >= MINIMUM and not got['rejected_evidence'] and not got.get('error'):
        print('首 60 日：舊 %+.8f，登記單側 %+.8f' % bounds([days[d] for d in sorted(days)[:MINIMUM]]))
    else:
        print('未夠數或者證據有異常，唔計下界')


if __name__ == '__main__':
    sys.exit(main())
