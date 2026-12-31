"""EXP-20261231-01 真盤口盈利尺 runner（本機；venv Python，要 pandas／numpy／xgboost）。只報，唔做上線條件。

  profit_run.py seal <盈利尺夾> --list <list_2100_2027.csv> --feat <s27real/table/feat.2027.csv>
                     --model-base <final_base.pkl> --model-L <final_L.pkl> --box <player_box_2027.parquet> --ledger <帳本夾>
      夾一定要係新嘅（唔存在或者空）。寫 <夾>/manifest.json：五個資料輸入、EXP-48 predict.py／lines.py、本檔、judge.py、
      帳本 dev 窗逐日檔（悉尼 10-21 至 11-30，剔四個留底日；12 月同留底日唔讀）嘅 sha256，印出 manifest sha → 交獨立覆核登記。
  profit_run.py run <盈利尺夾> <manifest sha256>
      1. 核 manifest（同 judge.py 同一個函數）；夾入面除咗 manifest.json 乜都唔准有（唔准撈舊輸出）。
      2. 兩個 pkl 欄：L = base + L 25 欄（防掉轉）；特徵表一定係真名單版（有 L 欄、每行都有 21:00 名單、冇重複）。
      3. 同一份特徵表、同一個 python：predict.py → pred27_<臂>.npz；兩臂預測行逐行 = 特徵表行；lines.py dev → lines_<臂>.csv。
      4. 由帳本獨立計預期線（唔用 lines.py 程式）→ expected.csv：應該有嘅 dev 線同漏線原因；分層用嘅已知缺陣上場時間。
      5. 再核一次 manifest（行緊冇變）→ 最後先寫 run.json。
      任何一步唔啱：退出碼 2、唔寫 run.json；子程式輸出只入 <夾>/*.log，唔印任何表現數字。
  之後：/usr/bin/python3 judge.py profit <盈利尺夾> <manifest sha256>

預期線定義（獨立寫一次，要同 EXP-48 lines.py 嘅登記規則一樣）：每場第一份 production 賽前快照（剔 post_tip／tip_unknown／late_write），
報價 = 快照 odds_captured_at 或之前最後一份 ou_two_way 兩邊盤，冇就用嗰場第一份；線用 price_obs 嘅 ou_line（帳本 line 係向上取整，唔用）；
只收 .5 線、四項、兩邊價 > 1。之後逐條分：
  ok        = 球員對到（美國日 = 悉尼日 − 1，同名 key）、有上陣、冇作廢、嗰隊有 21:00 名單、特徵表有呢個球員
  冇名單     = 有上陣但嗰隊嗰日冇 21:00 名單（build.py --real-list 成場剔走）
  冇特徵     = 有名單但特徵表冇呢個球員（EXP-48 表本身冇呢行）
  冇賽果     = 冇上陣又冇非作廢結算，或者結算作廢
  撞名／有結算但對唔到球員 = 唔准（judge 會停）
已知缺陣上場時間（分層）：21:00 名單 status21 = Out 嘅隊友，按 build.py 主力定義（佢幫呢隊最近 10 次上陣、最少 3 次、平均 ≥ 12 分鐘，
而且最後一次上陣係幫呢隊）嘅平均上場時間合計；只用美國日之前嘅 box，唔睇今場或者賽後最終缺陣。
"""
import argparse
import csv
import hashlib
import json
import math
import os
import pickle
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build as B  # noqa: E402
import judge as J  # noqa: E402

ARMS = J.PROFIT_ARMS
STAT = {'pts': 'PTS', 'reb': 'REB', 'ast': 'AST', 'fg3m': 'FG3M', '3pm': 'FG3M', 'threes': 'FG3M', '3pt': 'FG3M'}
BOX_STAT = (('PTS', 'points'), ('REB', 'rebounds'), ('AST', 'assists'), ('FG3M', 'three_point_field_goals_made'))
BOX_COLS = ['game_date', 'athlete_id', 'athlete_display_name', 'team_id', 'minutes', 'points', 'rebounds', 'assists',
            'three_point_field_goals_made', 'season_type']


class Stop(Exception):
    pass


def key(n):
    """名 key：同 EXP-48 lines.py 一樣嘅正規化（登記定義）。"""
    n = unicodedata.normalize('NFKD', n).encode('ascii', 'ignore').decode().lower()
    n = ''.join(c for c in n if c.isalpha() or c == ' ').split()
    return ''.join(x for x in n if x not in ('jr', 'sr', 'ii', 'iii', 'iv'))


def num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.
    return x if math.isfinite(x) else 0.


# ── 封存 ────────────────────────────────────────────────────────
def seal(folder, data, ledger):
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise Stop(f'{folder} 唔係空嘅，唔封存（要新夾）')
    if set(data) != set(J.PROFIT_DATA):
        raise Stop(f'資料輸入要齊 {J.PROFIT_DATA}')
    files = {}
    for k in J.PROFIT_DATA:
        p = Path(data[k]).resolve()
        if not p.is_file():
            raise Stop(f'{k} 唔存在：{p}')
        files[k] = dict(path=str(p), sha256=J.file_sha(p))
    for k, p in J.PROFIT_CODE_PATH.items():
        p = os.path.realpath(p)
        if not os.path.isfile(p):
            raise Stop(f'{k} 唔存在：{p}')
        files[k] = dict(path=p, sha256=J.file_sha(p))
    ldir = os.path.realpath(ledger)
    led = J.ledger_dev_files(ldir)
    if not led:
        raise Stop('帳本夾冇 dev 窗逐日檔')
    man = dict(exp='EXP-20261231-01', window=list(J.PROFIT_WINDOW), hold=sorted(J.HOLD), arms=list(ARMS), files=files,
               ledger_dir=ldir, ledger={n: J.file_sha(f) for n, f in sorted(led.items())})
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'manifest.json'
    path.write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    sha = J.file_sha(path)
    print(f'manifest：{path}\nsha256 {sha}（交覆核登記；run 同 judge 都要呢個值）\n帳本 dev 逐日檔 {len(led)} 個')
    return sha


# ── 檢查（純 Python，測試直接用）───────────────────────────────────
def fresh(folder):
    names = set(os.listdir(folder))
    if names != {'manifest.json'}:
        raise Stop(f'盈利尺夾除咗 manifest.json 仲有 {sorted(names - {"manifest.json"})[:5]}：唔准撈舊輸出，用新夾重新 seal')


# 只准用呢四份檔：feat 由 build.py 用 list 重砌過逐位一樣（12-31 總指揮核）；兩個模型 SHA 同 Colab nba-absence-final-20261231 完成紀錄一致。
# 要換檔就要重新核實再改呢度，唔准淨係重新 seal。
SOURCES = {
    'list': '13818c8e82525f74f563d91e72c731b89df38166c876f5a37f824ea4861972c6',
    'feat': 'b23c8bef79abc2ff167af0aaa9ef7f0bfd669d3afe330e30a4a7b8efd7985a42',
    'model_base': '9fc904668054f79317047bada1e81efb5df459e7642155e63b26c8848a363658',
    'model_L': '5ea8b5b5db052060f9b53ba3d1b57ba8ef497b409a882b02e831893a09fb43d6',
}


def check_sources(files):
    bad = sorted(k for k, v in SOURCES.items() if files[k]['sha256'] != v)
    if bad:
        raise Stop(f'{bad} 唔係核實過嗰份檔，唔行')


def check_models(cols_base, cols_L):
    L = set(B.L_COLS)
    if not L <= set(cols_L):
        raise Stop('final_L.pkl 唔齊 L 25 欄（掉轉咗或者唔係 L 模型）')
    if L & set(cols_base):
        raise Stop('final_base.pkl 有 L 欄（掉轉咗或者唔係 base 模型）')
    if set(cols_L) - L != set(cols_base):
        raise Stop('L 模型除咗 L 欄之外同 base 模型欄唔一樣')


def check_feat(ids, list_keys):
    """ids：[(美國日, team_id, game_id, player_id)]。真名單版表：每行都有嗰隊嗰日 21:00 名單、冇重複。"""
    if not ids:
        raise Stop('特徵表冇行')
    if len({(g, p) for _, _, g, p in ids}) != len(ids) or len({(d, p) for d, _, _, p in ids}) != len(ids):
        raise Stop('特徵表有重複 (game_id, player_id) 或者 (日子, player_id)')
    n = sum((d, t) not in list_keys for d, t, _, _ in ids)
    if n:
        raise Stop(f'特徵表有 {n} 行冇 21:00 名單：唔係同一份真名單版表')


def check_list_features(feat, status, box):
    """用封存 box 同名單重算 L；build.py 原輸出以五位有效數字保存。"""
    import pandas as pd
    box = Path(box).resolve()
    if box.name != 'player_box_2027.parquet' or box.parent.name != 'player':
        raise Stop('player_box 路徑唔符合 build.py 資料結構')
    keys = set(zip(feat.game_id.astype(int), feat.player_id.astype(int)))
    frame = B.load(box.parent.parent, 2027, 2027)
    rebuilt = pd.DataFrame(B.run(B.to_days(frame), 2027, keys, status))
    if rebuilt.empty or len(rebuilt) != len(feat):
        raise Stop('重算名單特徵行數唔齊')
    cols = ['game_id', 'player_id', 'date', 'team_id']
    joined = feat[cols + B.L_COLS].merge(rebuilt[cols + B.L_COLS], on=cols, how='outer',
                                         validate='1:1', indicator=True, suffixes=('_old', '_new'))
    if len(joined) != len(feat) or (joined._merge != 'both').any():
        raise Stop('重算名單特徵行對唔齊')
    for c in B.L_COLS:
        for old, new in zip(joined[c + '_old'], joined[c + '_new']):
            if not math.isfinite(float(old)) or not math.isfinite(float(new)) or float(old) != float(format(float(new), '.5g')):
                raise Stop(f'特徵 {c} 同指定名單重算結果唔夾')


def check_pred(arm, want, got):
    if len(want) != len(got) or any(a != b for a, b in zip(want, got)):
        raise Stop(f'{arm} 預測行同特徵表唔係同一批行（或者次序唔同）')


def rows_digest(ids):
    return hashlib.sha256('\n'.join(f'{d},{g},{p}' for d, g, p in ids).encode()).hexdigest()


def run_step(cmd, log):
    with open(log, 'w', encoding='utf-8') as fh:
        r = subprocess.run([str(c) for c in cmd], stdout=fh, stderr=subprocess.STDOUT)
    if r.returncode:
        raise Stop(f'{Path(str(cmd[1])).name} 失敗（退出碼 {r.returncode}），睇 {log}')


def read_list(path):
    """真 21:00 名單 → {(美國日, team_id): {athlete_id: Out/DTD/none}}。"""
    out = defaultdict(dict)
    with open(path, encoding='utf-8', newline='') as fh:
        rd = csv.DictReader(fh)
        if {'date_us', 'team_id', 'athlete_id', 'status21'} - set(rd.fieldnames or []):
            raise Stop('名單 csv 欄唔齊')
        for r in rd:
            if r['status21'] not in B.STATUSES:
                raise Stop(f'名單狀態唔啱：{r["status21"]!r}')
            k, a = (r['date_us'][:10], int(r['team_id'])), int(r['athlete_id'])
            if a in out[k]:
                raise Stop('名單同一日同一隊同一球員多過一行')
            out[k][a] = r['status21']
    if not out:
        raise Stop('名單係空嘅')
    return dict(out)


def box_index(recs, lo_us, hi_us):
    """recs：(game_date, athlete_id, 名, team_id, minutes, PTS, REB, AST, FG3M, season_type)。
    who ：美國日 [lo_us, hi_us) 有上陣（分鐘 > 0）{(美國日, 名 key): [(athlete_id, team_id, 數據)]}（同 lines.py 對名，冇睇 season_type）；
    apps：常規／季後賽有上陣 {athlete_id: [(美國日, team_id, 分鐘)]}，時間順（已知缺陣分層用，只會攞美國日之前）。"""
    who, apps = defaultdict(list), defaultdict(list)
    for d, a, n, t, m, p, r, s, f, st in recs:
        d, m = str(d)[:10], num(m)
        if m <= 0:
            continue
        if lo_us <= d < hi_us:
            who[d, key(str(n))].append((int(a), int(t), dict(PTS=num(p), REB=num(r), AST=num(s), FG3M=num(f))))
        if num(st) in (2, 3):
            apps[int(a)].append((d, int(t), m))
    for v in apps.values():
        v.sort(key=lambda x: x[0])
    return dict(who), dict(apps)


def known_out(us, team, pid, status, apps):
    """已知缺陣上場時間：21:00 名單 Out 嘅主力隊友平時上場時間合計（主力定義同 build.py）。只用美國日 us 之前嘅上陣；
    唔理佢今場最後有冇打（賽後最終缺陣唔用）。status = 嗰隊嗰日名單 {athlete_id: 狀態}。"""
    tot = 0.
    for a, s in status.items():
        if s != 'Out' or a == pid:
            continue
        xs = [x for x in apps.get(a, ()) if x[0] < us]
        if not xs or xs[-1][1] != team:                    # 冇打過，或者最後一次係幫第二隊（轉咗會）
            continue
        mine = [m for _, t, m in xs if t == team][-B.WINDOW:]
        if len(mine) < B.REG_APPS or sum(mine) / len(mine) < B.REG_MIN:
            continue
        tot += sum(mine) / len(mine)
    return tot


def quotes_for_day(rows):
    """一日帳本 → (候選報價 [(場, 名, 項目, ou_line, over 價, under 價)], 結算 {(場, 名 key, 項目): (actual, outcome)}, 冇報價場數)。"""
    snap, quote, act = {}, defaultdict(dict), {}
    for r in rows:
        kind = r.get('row_type')
        if kind == 'settlement':
            act[r['game_tag'], key(r['player']), r['market']] = (r.get('actual'), r.get('outcome'))
            continue
        if r.get('post_tip') or r.get('tip_unknown') or r.get('late_write'):
            continue
        if kind == 'model_obs' and r.get('snapshot_role') == 'production' and r.get('odds_captured_at'):
            g = r['game_tag']
            if g not in snap or r['recorded_at'] < snap[g][0]:
                snap[g] = (r['recorded_at'], r['odds_captured_at'])
        elif (kind == 'price_obs' and r.get('price_source') == 'ou_two_way' and r.get('side') == 'over'
              and r.get('price') and r.get('complement_price')):
            if r.get('ou_line') is None:
                raise Stop(f'price_obs 冇 ou_line（{r.get("game_tag")} {r.get("player")} {r.get("market")}）：唔准用向上取整嘅 line')
            quote[r['game_tag'], r['captured_at']][r['player'], r['market'], float(r['ou_line'])] = (float(r['price']), float(r['complement_price']))
    cands, nosnap = [], 0
    for g, (_, cap) in sorted(snap.items()):
        times = sorted(c for x, c in quote if x == g)
        if not times:
            nosnap += 1
            continue
        q = quote[g, max((c for c in times if c <= cap), default=times[0])]
        cands += [(g, name, m, line, o, u) for (name, m, line), (o, u) in q.items()]
    return cands, act, nosnap


def classify(day, cands, act, who, list_keys, feat_keys, kout):
    """→ (ok 行, 漏線行, 唔入預期嘅候選計數)。kout(美國日, team_id, player_id) → 已知缺陣上場時間。"""
    us = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    ok, miss, skip = {}, {}, Counter()
    for g, name, m, line, o, u in cands:
        if m not in STAT:
            skip['唔識嘅項目'] += 1
            continue
        if line % 1 != .5:
            skip['唔係 .5 線'] += 1
            continue
        if not (o > 1 and u > 1):
            skip['壞價'] += 1
            continue
        s, k = STAT[m], key(name)
        b = who.get((us, k), [])
        actual, outcome = act.get((g, k, m), (None, None))
        pid = st = tid = None
        if len(b) > 1:
            why = '撞名（同日同名多過一個）'
        elif not b:
            why = '有結算但對唔到球員' if outcome not in (None, 'void') else '冇賽果'
        else:
            pid, tid, st = b[0]
            if outcome == 'void':
                why = '冇賽果'
            elif (us, tid) not in list_keys:
                if (us, pid) in feat_keys:
                    raise Stop(f'特徵表有 {us} {pid} 但嗰隊冇 21:00 名單：唔係同一份真名單版表')
                why = '冇名單'
            elif (us, pid) not in feat_keys:
                why = '冇特徵'
            else:
                why = 'ok'
        row = dict(date=day, game=g, player='' if pid is None else pid, name=name, stat=s, line=line, over=o, under=u, y='', reason=why, kout='')
        if why != 'ok':
            miss.setdefault((day, g, k, s, line), row)
            continue
        kk = (day, g, pid, s, line)
        if kk in ok:                                           # 同一條線第一份為準（同 lines.py drop_duplicates）
            continue
        yv = float(actual) if actual is not None else st[s]    # 有結算 actual 用結算，冇就用 box（同 lines.py）
        ok[kk] = (k, dict(row, y=int(yv > line), kout=round(kout(us, tid, pid), 4)))
    names = {(d, g, k, s, l) for (d, g, _, s, l), (k, _) in ok.items()}
    return [r for _, r in ok.values()], [r for n, r in miss.items() if n not in names], skip


def write_expected(path, rows):
    with open(path, 'w', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, J.EXP_COLS)
        w.writeheader()
        for r in rows:
            w.writerow({k: repr(v) if isinstance(v, float) else v for k, v in r.items()})


# ── 執行 ────────────────────────────────────────────────────────
def run(folder, want):
    folder = Path(folder)
    man = J.profit_manifest(str(folder), want)
    fresh(folder)
    check_sources(man['files'])
    import numpy as np
    import pandas as pd
    F ={k: v['path'] for k, v in man['files'].items()}
    cols = {}
    for a in ARMS:
        with open(F[f'model_{a}'], 'rb') as fh:
            cols[a] = list(pickle.load(fh)['columns'])
    check_models(cols['base'], cols['L'])
    status = read_list(F['list'])
    if set(B.L_COLS) - set(pd.read_csv(F['feat'], nrows=0).columns):
        raise Stop('特徵表冇齊 L 欄：唔係真名單版 feat.2027.csv')
    feat = pd.read_csv(F['feat'], usecols=['game_id', 'date', 'player_id', 'team_id', *B.L_COLS])
    ids = list(zip(feat.date.astype(str), feat.team_id.astype(int).tolist(), feat.game_id.astype(int).tolist(), feat.player_id.astype(int).tolist()))
    check_feat(ids, set(status))
    check_list_features(feat, status, F['player_box'])
    want_rows = [(d, g, p) for d, _, g, p in ids]
    digest = {}
    for a in ARMS:
        npz, out = folder / f'pred27_{a}.npz', folder / f'lines_{a}.csv'
        run_step([sys.executable, F['predict_py'], F['feat'], F[f'model_{a}'], npz], folder / f'pred27_{a}.log')
        z = np.load(npz)
        got = list(zip(z['date'].astype(str).tolist(), z['game_id'].astype(int).tolist(), z['player_id'].astype(int).tolist()))
        check_pred(a, want_rows, got)
        digest[a] = rows_digest(got)
        run_step([sys.executable, F['lines_py'], npz, F['player_box'], man['ledger_dir'], out, 'dev'], folder / f'lines_{a}.log')
        if not out.is_file():
            raise Stop(f'lines.py 冇出 {out.name}')
    if digest['base'] != digest['L']:
        raise Stop('base 同 L 預測唔係同一批行')
    bx = pd.read_parquet(F['player_box'], columns=BOX_COLS)
    lo = (date.fromisoformat(J.PROFIT_WINDOW[0]) - timedelta(days=1)).isoformat()
    who, apps = box_index(zip(*(bx[c].tolist() for c in BOX_COLS)), lo, J.PROFIT_WINDOW[1])
    feat_keys = {(d, p) for d, _, _, p in ids}

    def kout(us, team, pid):
        return known_out(us, team, pid, status.get((us, team), {}), apps)
    okr, miss, skip, nosnap = [], [], Counter(), 0
    for name, path in sorted(J.ledger_dev_files(man['ledger_dir']).items()):
        with open(path, encoding='utf-8') as fh:
            cands, act, ns = quotes_for_day(json.loads(t) for t in fh if t.strip())
        a, b, c = classify(name[:-6], cands, act, who, set(status), feat_keys, kout)
        okr += a
        miss += b
        skip.update(c)
        nosnap += ns
    write_expected(folder / 'expected.csv', okr + miss)
    cats = Counter(r['reason'] for r in miss)
    print(f'帳本預期 dev 線 {len(okr)} 條；漏線逐類 {dict(cats)}；唔入預期 {dict(skip)}；快照冇兩邊盤 {nosnap} 場')
    bad = {c: n for c, n in cats.items() if c not in J.MISSING_OK}
    if bad:
        raise Stop(f'有唔准嘅漏線類別 {bad}（睇 expected.csv）')
    if not okr:
        raise Stop('帳本預期線係零')
    J.profit_manifest(str(folder), want)                       # 行完再核一次：行緊輸入冇變
    rec = dict(status='ok', manifest_sha256=str(want).strip().lower(), feat_sha256=man['files']['feat']['sha256'], rows=digest,
               n_rows=len(ids), outputs={f: J.file_sha(folder / f) for f in J.PROFIT_OUT},
               expected=dict(ok=len(okr), missing=dict(cats), skipped=dict(skip), no_quote_games=nosnap),
               python=sys.executable, finished_at=datetime.now(timezone.utc).isoformat())
    tmp = folder / 'run.json.tmp'
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    os.replace(tmp, folder / 'run.json')
    print(f'完成：{len(ids)} 行特徵、兩臂同一批行；下一步 /usr/bin/python3 {HERE / "judge.py"} profit {folder} {rec["manifest_sha256"]}')


def main(argv=None):
    ap = argparse.ArgumentParser(description='EXP-20261231-01 盈利尺 runner')
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('seal')
    s.add_argument('folder')
    for opt in ('--list', '--feat', '--model-base', '--model-L', '--box', '--ledger'):
        s.add_argument(opt, required=True)
    r = sub.add_parser('run')
    r.add_argument('folder')
    r.add_argument('sha')
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'seal':
            seal(a.folder, dict(list=a.list, feat=a.feat, model_base=a.model_base, model_L=a.model_L, player_box=a.box), a.ledger)
        else:
            run(a.folder, a.sha)
    except Stop as e:
        print(f'停：{e}')
        sys.exit(2)


if __name__ == '__main__':
    main(sys.argv[1:])
