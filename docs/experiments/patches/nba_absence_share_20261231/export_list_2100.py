"""EXP-20261231-01：由正式 21:00 封存快照出真名單 csv，畀 build.py --real-list 用（本機；只讀，唔睇盤口、唔睇今場數據）。
用法：export_list_2100.py <player_box_2027.parquet> <out.csv> [快照 glob]
  快照 glob 預設 = known_list_2100.py 一樣：~/WongChoiData/Wong Choi NBA Analysis/2026-1*/_prediction_snapshots/2026*-21*/nba_game_data_*.json

讀法同 known_list_2100.py 一樣：
  - 檔名排序，每個 (資料夾日, 檔名) 只取第一份（21:00–21:59 最早嗰份）；冇 injuries dict 嘅跳過；
  - 美國日 = meta.date 轉 America/New_York；兩隊縮寫用同一個對照（SAS→SA 等）轉 hoopR 縮寫；後讀嘅檔蓋前面（同 known_list），蓋咗幾多次照印；
  - 兩隊傷停合埋，名用同一個 nk() 正規化；狀態 out|susp|doubt → Out，day|quest|prob → DTD，其餘／冇列 → none。
輸出每個有快照嘅 (美國日, 球隊)：該隊今季喺嗰日之前上過陣（分鐘 > 0）嘅每個球員一行（冇列 = none），
欄 date_us,team_id,team,athlete_id,status21,name。名單上嘅名對唔到之前上過陣嘅人（新人、對唔到名）唔寫，數量照印；
同隊同名兩個人就兩個都當 none，照印。box 只用嚟認人（名 → id）同「之前上過陣」，冇用今場或者之後嘅數據。
"""
import collections
import glob
import json
import os
import re
import sys
import unicodedata

import pandas as pd

GLOB = '~/WongChoiData/Wong Choi NBA Analysis/2026-1*/_prediction_snapshots/2026*-21*/nba_game_data_*.json'
ABBR = {'SAS': 'SA', 'GSW': 'GS', 'NOP': 'NO', 'NYK': 'NY', 'UTA': 'UTAH', 'WAS': 'WSH'}      # 同 known_list_2100.py


def nk(s):
    return re.sub(r'[^a-z]', '', re.sub(r'\b(jr|sr|ii|iii|iv)\b\.?', '', unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().lower()))


def status(v):
    v = str(v)
    return 'Out' if re.search('out|susp|doubt', v, re.I) else ('DTD' if re.search('day|quest|prob', v, re.I) else 'none')


def files(pattern):
    seen, out = set(), []
    for f in sorted(glob.glob(os.path.expanduser(pattern))):
        k = (f.split('/')[-4], f.split('/')[-1])
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


def main(box_path, out_path, pattern=GLOB):
    b = pd.read_parquet(box_path, columns=['game_id', 'game_date', 'athlete_id', 'athlete_display_name', 'team_id', 'team_abbreviation', 'minutes'])
    b['minutes'] = pd.to_numeric(b.minutes, errors='coerce').fillna(0)
    b['game_date'] = b.game_date.astype(str).str[:10]
    b = b[b.minutes > 0]
    tid = b.groupby('team_abbreviation').team_id.agg(lambda x: sorted(set(int(v) for v in x)))
    if (tid.map(len) != 1).any():
        raise SystemExit('同一縮寫對多過一個 team_id')
    tid = tid.map(lambda x: x[0]).to_dict()
    snaps, over, bad = {}, 0, 0
    fs = files(pattern)
    for f in fs:
        try:
            d = json.load(open(f, encoding='utf-8'))
        except Exception:
            bad += 1
            continue
        if not isinstance(d.get('injuries'), dict):
            continue
        day = pd.Timestamp(d['meta']['date']).tz_convert('America/New_York').strftime('%Y-%m-%d')
        inj = {nk(k): status(v) for tm in d['injuries'].values() if isinstance(tm, dict) for k, v in tm.items()}
        for side in ('away', 'home'):
            x = d['meta'][side]['abbr']
            key = (day, ABBR.get(x, x))
            over += key in snaps
            snaps[key] = inj
    print(f'21:00 快照 {len(fs)} 份（讀唔到 {bad}），(美國日, 球隊) {len(snaps)} 個，後讀蓋前 {over} 次')
    rows, C = [], collections.Counter()
    for (day, team), inj in sorted(snaps.items()):
        if team not in tid:
            C['縮寫對唔到 hoopR'] += 1
            continue
        past = b[(b.team_abbreviation == team) & (b.game_date < day)]
        ids = past.groupby('athlete_id').athlete_display_name.last()
        names = collections.Counter(nk(n) for n in ids)
        used = set()
        for aid, name in ids.items():
            k = nk(name)
            s = inj.get(k, 'none')
            if names[k] > 1:
                C['同隊同名，當 none'] += 1
                s = 'none'
            if k in inj:
                used.add(k)
            rows.append(dict(date_us=day, team_id=tid[team], team=team, athlete_id=int(aid), status21=s, name=name))
        team_names = set(nk(n) for n in b[b.team_abbreviation == team].athlete_display_name)
        C['名單上嘅名對唔到之前上過陣（唔寫）'] += sum(1 for k in inj if k in team_names and k not in used)
    out = pd.DataFrame(rows)
    out.to_csv(out_path, index=False)
    print(len(out), '行', out.date_us.min() if len(out) else '—', out.date_us.max() if len(out) else '—',
          dict(out.status21.value_counts()) if len(out) else {}, dict(C))


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
