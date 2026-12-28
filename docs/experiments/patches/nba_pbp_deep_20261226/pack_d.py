"""打包：底 129 欄＋指定組新欄＋y，砌成 ≤20 個 CSV.gz。pack_d.py <table> <新資料夾> <聚合夾> <組>…
十九欄一次過放唔落 Colab 上限（每單 20 個檔、每檔解壓後 ≤10 MiB），所以分兩包：shotq＋mate、rot；每包都有齊底。
放唔落就停，唔會好似舊 pack.py 咁截走最舊季；冇 stat 欄（train_d.py 唔用）。數字格式照舊 pack.py。"""
import gzip, sys
from pathlib import Path
import pandas as pd
from deepfeat import GROUPS, NEW, verify_features
from deep import locked

CAP, FILES = 10_400_000, 20                                  # colab_job 敏感掃描每檔上限 10,485,760 bytes，留位
YEARS = tuple(range(2013, 2027))
LABELS = ['MIN', 'PTS', 'REB', 'AST', 'FG3M']


def season(table, y, drop):
    f, l = pd.read_csv(table / f'feat.{y}.csv').drop(columns=drop), pd.read_csv(table / f'label.{y}.csv')
    w = l.pivot(index=['game_id', 'player_id'], columns='stat', values='y')[LABELS]
    if f.duplicated(['game_id', 'player_id']).any() or len(w) != len(f):
        raise ValueError(f'{y} 特徵同答案對唔齊')
    f = f.merge(w.reset_index(), on=['game_id', 'player_id'], how='left', validate='1:1')
    f['y'] = f[LABELS].astype(int).astype(str).agg('|'.join, axis=1)
    f = f.drop(columns=LABELS)
    exact = [c for c in f if c.startswith(('z_rate_s_', 'z_rate_k_')) or c == 'z_minutes_s']
    for c in f.select_dtypes('float'):
        f[c] = f[c].map(('%.5g' if c in exact else '%.3g').__mod__)
    return f.to_csv(index=False).split('\n', 1)


def pack(table, out, arms, agg):
    with locked(agg, False):
        return _pack(table, out, arms, agg)


def _pack(table, out, arms, agg):
    assert arms and set(arms) <= set(GROUPS), arms
    drop = [c for c in NEW if not any(c in GROUPS[a] for a in arms)]
    years = sorted((int(p.name.split('.')[1]) for p in table.glob('feat.*.csv')), reverse=True)
    missing = sorted(set(YEARS) - set(years))
    if missing:
        raise ValueError(f'缺少特徵季：{missing}')
    if set(years) != set(YEARS):
        raise ValueError(f'特徵季不符：{years}')
    heads, rows = set(), []
    for y in years:                                          # 新 → 舊
        verify_features(agg, table, y)
        head, body = season(table, y, drop)
        heads.add(head); rows += body.splitlines()
    assert len(heads) == 1, '各季欄名唔同'
    head = heads.pop()
    files, cur, size = [], [], len(head) + 1
    for r in rows:
        if cur and size + len(r) + 1 > CAP:
            files.append(cur); cur, size = [], len(head) + 1
        cur.append(r); size += len(r) + 1
    files.append(cur)
    total = sum(len(r) + 1 for r in rows) + len(files) * (len(head) + 1)
    if len(files) > FILES:
        raise SystemExit(f'{"＋".join(arms)}：{len(rows)} 行 {total:,} bytes 要 {len(files)} 個檔，超過 {FILES} 個；唔截季，停')
    out.mkdir(parents=True)                                  # 一定要新資料夾，唔准混入舊檔
    for i, c in enumerate(files):
        raw = ('\n'.join([head, *c]) + '\n').encode('utf-8')
        if len(raw) > 10 * 1024 * 1024:
            raise SystemExit(f'{"＋".join(arms)} 第 {i:02d} 檔解壓後 {len(raw):,} bytes 超過 10 MiB 上限；唔截季唔減精度，停')
        with gzip.GzipFile(out / f'nba.{i:02d}.csv.gz', 'wb', mtime=0) as g:
            g.write(raw)
    print('＋'.join(arms), len(files), '個檔', len(rows), '行', head.count(',') + 1, '欄', f'{total:,} bytes', '季', years[-1], '至', years[0], flush=True)
    return files


if __name__ == '__main__':
    pack(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[4:], Path(sys.argv[3]))
