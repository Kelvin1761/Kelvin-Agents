"""只讀對數與容量報告：剔場率、乾淨 129 欄底表新舊行差、up_a／up_b 兩包大細、守門欄位／禁日快檢，以及 train_d/judge5 清單行。
用法：report_pbpdeep.py --work <nba-pbpdeep 工作夾> [--old-base <舊 129 欄夾（只讀）>]"""
import argparse, gzip, hashlib, sys
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import deep  # noqa: E402

YEARS = tuple(range(2013, 2027))
TEST_YEARS = (2022, 2023, 2024, 2025, 2026)
MAX_FILE_BYTES = 10 * 1024 * 1024


def sha256_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def report_exclusions(agg):
    print('=== 1. 逐季剔場率（games.<y>.csv，2011–2026） ===')
    for y in range(2011, 2027):
        p = agg / f'games.{y}.csv'
        if not p.exists():
            print(f'{y}: 缺 {p}')
            continue
        L = pd.read_csv(p)
        reg = L[(L.season_type.isna() | (L.season_type == deep.REGULAR)) & ~L.reason.isin(deep.NONREG)]
        bad = reg[reg.status != 'ok']
        po = L[L.season_type == deep.PLAYOFF]
        po_bad = po[po.status != 'ok']
        rate = len(bad) / len(reg) if len(reg) else 1.
        po_rate = len(po_bad) / len(po) if len(po) else 0.
        why = L[L.status != 'ok'].reason.value_counts().to_dict()
        print(f'{y}: 總 {len(L)} ok {(L.status == "ok").sum()} | 常規賽剔 {len(bad)}/{len(reg)} ({rate:.2%}) | 季後賽剔 {len(po_bad)}/{len(po)} ({po_rate:.2%}) | 原因 {why}')


def report_base_diff(base129, old_base):
    print('\n=== 2. 底表新舊行數對比（2013–2026） ===')
    tot_new = tot_old = 0
    rows_map = {}
    min_d, max_d = None, None
    for y in YEARS:
        nf = pd.read_csv(base129 / f'feat.{y}.csv', usecols=['game_id', 'date'])
        n_new, g_new = len(nf), nf.game_id.nunique()
        tot_new += n_new
        if y in TEST_YEARS:
            rows_map[y] = n_new
        dmin, dmax = str(nf.date.min()), str(nf.date.max())
        min_d = dmin if min_d is None else min(min_d, dmin)
        max_d = dmax if max_d is None else max(max_d, dmax)
        if old_base and (old_base / f'feat.{y}.csv').exists():
            of = pd.read_csv(old_base / f'feat.{y}.csv', usecols=['game_id', 'date'])
            n_old, g_old = len(of), of.game_id.nunique()
            tot_old += n_old
            print(f'{y}: 新 {n_new} 行/{g_new} 場 | 舊 {n_old} 行/{g_old} 場 | 差 {n_new - n_old:+d} 行 ({g_new - g_old:+d} 場)')
        else:
            print(f'{y}: 新 {n_new} 行/{g_new} 場 | {dmin}..{dmax}')
    if old_base and tot_old:
        print(f'合計: 新 {tot_new} | 舊 {tot_old} | 差 {tot_new - tot_old:+d} 行')
    else:
        print(f'合計: 新 {tot_new} 行 ({min_d} .. {max_d})')
    return tot_new, min_d, max_d, rows_map


def report_pack(pack_dir, name):
    print(f'\n=== 3. 上載包 {name}（{pack_dir}） ===')
    if not pack_dir.exists():
        print('（資料夾唔存在，未打包）')
        return
    files = sorted(pack_dir.glob('nba.*.csv.gz'))
    if not files:
        print('（冇 nba.*.csv.gz）')
        return
    tot_gz = tot_raw = max_raw = tot_rows = 0
    cols, dmin, dmax = None, None, None
    bad_cols, bad_dates = set(), 0
    for f in files:
        gz = f.stat().st_size
        tot_gz += gz
        with gzip.open(f, 'rb') as s:
            raw = s.read()
        raw_len = len(raw)
        tot_raw += raw_len
        max_raw = max(max_raw, raw_len)
        df = pd.read_csv(f)
        tot_rows += len(df)
        cols = df.shape[1] if cols is None else cols
        assert df.shape[1] == cols, f'{f.name} 欄數唔一致'
        bad_cols |= set(df.columns) & deep.BANNED
        bad_dates += int((~deep.allowed(df.date)).sum())
        dmin = str(df.date.min()) if dmin is None else min(dmin, str(df.date.min()))
        dmax = str(df.date.max()) if dmax is None else max(dmax, str(df.date.max()))
        flag = ' [超 10 MiB!]' if raw_len > MAX_FILE_BYTES else ''
        print(f'  {f.name}: gz {gz:,} B | raw {raw_len:,} B{flag} | {len(df)} 行 | sha256 {sha256_file(f)[:16]}…')
    print(f'  小計: {len(files)} 檔 (上限 20) | {tot_rows} 行 | {cols} 欄 | {dmin}..{dmax} | gz {tot_gz:,} B | raw {tot_raw:,} B | 最大單檔 raw {max_raw:,} B (上限 {MAX_FILE_BYTES:,} B)')
    print(f'  快檢: 禁欄={sorted(bad_cols)} | 禁日行數={bad_dates}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True, type=Path)
    ap.add_argument('--old-base', type=Path, default=None)
    args = ap.parse_args()
    report_exclusions(args.work / 'agg')
    tot_new, min_d, max_d, rows_map = report_base_diff(args.work / 'base129', args.old_base)
    report_pack(args.work / 'up_a', 'up_a (shotq+mate)')
    report_pack(args.work / 'up_b', 'up_b (rot)')
    print('\n=== 4. 封存前更新清單（供核實後寫入 train_d.py / judge5.py） ===')
    print(f"train_d.py: ({tot_new}, 130 + sum(SIZE[a] for a in ARMS), '{min_d}', '{max_d}')")
    print(f'judge5.py:  ROWS = {rows_map}')


if __name__ == '__main__':
    main()
