"""只讀比較同一條線的新模型、S4 和 S；只接受已開封的 2026 年 dev 盤。"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'nba_mix_20261226'))
import mix_data as mix


def compare(path):
    # 兩次都經同一日期閘；S 不在原有 load_legs 必填欄，另外核對。
    raw = mix.read_csv(path, mix.LEGS + ('p_s',))
    if any(r['exclude_reason'] for r in raw):
        raise mix.InputError('剔除時點未核實：拒絕含 exclude_reason 嘅資料')
    data, counts = mix.load_legs([(path, 'dev')])
    if counts['賽前剔走']:
        raise mix.InputError('剔除時點未核實：拒絕含 exclude_reason 嘅資料')
    by_key = {}
    for r in raw:
        if r['exclude_reason']:
            continue
        key = (r['date'], r['game'], r['player'], r['stat'], float(r['line']))
        if not r['p_s']:
            by_key[key] = np.nan
            continue
        try:
            p = float(r['p_s'])
        except ValueError:
            raise mix.InputError('缺少或者壞咗 p_s') from None
        if not np.isfinite(p) or not 0 < p < 1:
            raise mix.InputError('p_s 超出範圍')
        by_key[key] = p
    mask = data['outcome'] != 'void'
    if not mask.any():
        raise mix.InputError('冇已結算盤口')
    s = np.array([by_key[tuple(data[c][i] for c in mix.KEY)] for i in range(len(data['date']))])[mask]
    y, new, s4, day = (data[c][mask] for c in ('y', 'p_new', 'p_s4', 'date'))

    def loss(p):
        return -y * np.log(p) - (1 - y) * np.log1p(-p)

    has_s = np.isfinite(s)
    if not has_s.any():
        raise mix.InputError('冇可比較嘅 S')
    return {'counts': counts, 'vs_s4': mix.boot(day, loss(new) - loss(s4)),
            'vs_s': mix.boot(day[has_s], (loss(new)[has_s] + y[has_s] * np.log(s[has_s]) + (1 - y[has_s]) * np.log1p(-s[has_s])))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dev_csv')
    args = parser.parse_args()
    print(json.dumps(compare(args.dev_csv), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
