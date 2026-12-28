"""用亂數細表將 train_d.py（兩單 up_a／up_b，SMOKE=1 CPU）→ judge5.py --smoke 完整走一次。
用法：smoke_train_judge.py [--work <暫存資料夾>] [--python <python 路徑>]"""
import argparse, gzip, os, shutil, subprocess, sys, tempfile
from pathlib import Path
import numpy as np, pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import deepfeat  # noqa: E402

PB_SHOT = ['z_rate_pb_' + k for k in ('rim', 'mid', 'three', 'asd', 'trans', 'putb')]
PB_CHANCE = ['z_rate_pb_' + k for k in ('ast', 'tmpct', 'drc', 'orc', 'dchm')] + ['z_usage_pb_load']
PB_ROT = ['z_minutes_pb_' + k for k in ('ng', 'ngshare', 'q1', 'first', 'stints', 'close')]
PB_OPP = ['z_opp_pb_' + k for k in ('rim', 'three', 'asd', 'drc', 'orc')]
S_COLS = ['z_minutes_s'] + [f'z_rate_s_{k}' for k in ('pts', 'reb', 'ast', 'fg3m')] + [f'z_rate_k_{k}' for k in ('pts', 'reb', 'ast', 'fg3m')]
DUMMY_BASE = [f'z_rate_syn_{i:02d}' for i in range(102 - len(S_COLS))]
BASE_Z = S_COLS + DUMMY_BASE
PB_Z = PB_SHOT + PB_CHANCE + PB_ROT + PB_OPP
assert len(BASE_Z) == 102 and len(PB_Z) == 23

BIN_MINS = np.array([2, 8, 12, 16, 19.5, 22.5, 25.5, 28.5, 31.5, 34.5, 37.5, 42])   # 覆蓋 train_d.EDGES 全部 12 格


def make_synthetic(seed=47):
    rng = np.random.default_rng(seed)
    rows = []
    # 覆蓋 2023–2026（T=2026 時 tr=2023,2024；va=2025；te=2026）
    for yr, days in ((2023, 6), (2024, 6), (2025, 10), (2026, 6)):
        for d in range(days):
            day = f'{yr}-01-{d + 1:02d}'
            for i in range(24):
                m = int(round(BIN_MINS[i % len(BIN_MINS)]))
                z_min = float(np.clip(m + rng.normal(0, 2.5), 15.0, 44.0))
                mu_pts = float(np.clip(z_min * rng.uniform(.4, .8), 2.0, 35.0))
                mu_reb = float(np.clip(z_min * rng.uniform(.1, .35), .8, 14.0))
                mu_ast = float(np.clip(z_min * rng.uniform(.08, .28), .6, 11.0))
                mu_fg3 = float(np.clip(z_min * rng.uniform(.03, .14), .3, 6.0))
                r = dict(game_id=yr * 1000 + d * 10 + (i // 12), date=day, player_id=100 + i, team_id=1 + (i // 12))
                r['z_minutes_s'] = z_min
                for k, mu in (('pts', mu_pts), ('reb', mu_reb), ('ast', mu_ast), ('fg3m', mu_fg3)):
                    r[f'z_rate_s_{k}'] = mu
                    r[f'z_rate_k_{k}'] = 4.0
                for c in DUMMY_BASE + PB_Z + deepfeat.NEW:
                    r[c] = float(rng.normal(0, 1))
                pts = int(rng.poisson(mu_pts))
                reb = int(rng.poisson(mu_reb))
                ast = int(rng.poisson(mu_ast))
                fg3 = int(rng.poisson(mu_fg3))
                r['y'] = f'{m}|{pts}|{reb}|{ast}|{fg3}'
                rows.append(r)
    return pd.DataFrame(rows)


def write_pack(df, out_dir, arms):
    out_dir.mkdir(parents=True, exist_ok=True)
    keep_new = [c for a in arms for c in deepfeat.GROUPS[a]]
    cols = ['game_id', 'date', 'player_id', 'team_id', *BASE_Z, *PB_Z, *keep_new, 'y']
    with gzip.GzipFile(out_dir / 'nba.00.csv.gz', 'wb', mtime=0) as g:
        g.write(df[cols].to_csv(index=False).encode('utf-8'))


def run_step(cmd, env, label):
    print(f'--- {label} ---', flush=True)
    res = subprocess.run(cmd, env=env, text=True, capture_output=True)
    if res.stdout:
        print(res.stdout, end='', flush=True)
    if res.stderr:
        print(res.stderr, end='', file=sys.stderr, flush=True)
    if res.returncode != 0:
        raise SystemExit(f'{label} 失敗（exit {res.returncode}）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', type=Path, default=None)
    ap.add_argument('--python', default=sys.executable)
    args = ap.parse_args()
    owned = args.work is None
    work = Path(tempfile.mkdtemp(prefix='smoke_pbpdeep_')) if owned else args.work
    work.mkdir(parents=True, exist_ok=True)
    try:
        df = make_synthetic()
        dir_a, dir_b = work / 'up_a', work / 'up_b'
        write_pack(df, dir_a, ('shotq', 'mate'))
        write_pack(df, dir_b, ('rot',))
        base_env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'SMOKE': '1', 'XDEV': 'cpu'}
        run_step([args.python, str(HERE / 'train_d.py')], {**base_env, 'NBA_ROOT': str(dir_a)}, 'train_d up_a (shotq+mate)')
        run_step([args.python, str(HERE / 'train_d.py')], {**base_env, 'NBA_ROOT': str(dir_b)}, 'train_d up_b (rot)')
        pred_a = dir_a / 'pred.shotq_mate.csv.gz'
        pred_b = dir_b / 'pred.rot.csv.gz'
        assert pred_a.exists() and pred_b.exists(), '缺預測輸出檔'
        run_step([args.python, str(HERE / 'judge5.py'), str(pred_a), str(pred_b), '--smoke'], base_env, 'judge5 --smoke')
        print('亂數細表煙測完成：train_d (up_a, up_b) → judge5 --smoke', flush=True)
    finally:
        if owned:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
