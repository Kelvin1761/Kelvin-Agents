"""EXP-20261222-32：draw_style SD 逐季重擬合，只畀原腳本睇 dev 賽果。
修訂 2：檔位由排位表攞、跑法用馬匹 ID＋嚴格早過今仗、大場按已評分匹數 —— 全部同 live `draw_style.adjustments` 一致，唔再經今仗名次配對。
用法：draw_style_wf.py <corpus/hk_dev_racing> <base.jsonl> <out_prefix> <work/data 目錄>"""
import re
import sys
from collections import defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
import hkjc_history_replay_pit as p  # noqa: E402
p.OLD_DIR = Path(sys.argv[1]) / '_research_old_season_results'
CARDS = Path(sys.argv[4]) / 'replay_dev'
df = p.old_season_rows('2024-08-01')
assert df['Date'].astype(str).str[:10].max() < '2024-08-01'
print('dev rows', len(df), df['Date'].astype(str).min(), df['Date'].astype(str).max())
p.load_all_rows_extended = lambda: df
HIST = defaultdict(list)                                                      # 馬匹 → [(賽日, 首段位置 ÷ 出賽數)]
d2 = df[df['Rank'].notna()].copy(); d2['d'] = d2['Date'].astype(str).str[:10]; d2 = d2.sort_values('d')
d2['F'] = d2.groupby(['d', 'RaceNo'])['Rank'].transform('count')
for r in d2.itertuples():
    rp = str(r.RunningPos or '').split()
    if rp and rp[0].isdigit() and r.F:
        HIST[str(r.HorseID).rsplit('_', 1)[-1]].append((r.d, round(int(rp[0]) / float(r.F), 4)))   # 取位同 run_style_table 一致
CARD, MISS = {}, [0, 0]
def card(x):
    k = (x['meeting'], x['race'])
    if k not in CARD:
        files = list((CARDS / x['meeting']).glob(f"* Race {x['race']} 排位表.md")); assert len(files) == 1, k
        out, cur = defaultdict(dict), None
        for line in files[0].read_text(encoding='utf-8').splitlines():
            if m := re.match(r'^馬號\s*:\s*(\d+)\s*$', line): cur = int(m.group(1))
            elif cur is not None and (m := re.match(r'^(HKJC馬匹ID|檔位)\s*:\s*(\S+)', line)): out[cur][m.group(1)] = m.group(2)
        CARD[k] = out
    return CARD[k]
def look(x, h):
    c = card(x).get(h['n'], {}); MISS[1] += 1
    if not str(c.get('檔位', '')).isdigit() or not c.get('HKJC馬匹ID'): MISS[0] += 1; return None
    past = [f for d, f in HIST[c['HKJC馬匹ID'].rsplit('_', 1)[-1]] if d < x['date']][-6:]
    return [(sum(past) / len(past) if len(past) >= 2 else None, int(c['檔位']))]
sys.argv = ['build.py', *sys.argv[2:4]]
src = (ROOT / 'docs/experiments/patches/hkjc_draw_style/build.py').read_text()
for a, b in (('2020 <= t < s', '2021 <= t < s'), ('if s >= 2021', 'if s >= 2022'),   # 基準冇 2019/20，格表順延一季
             ('F = sum(1 for h in x["horses"] if h["pos"])', 'F = len(x["horses"])'),
             ('i = info.get((x["date"], x["race"], h["pos"])) if h["pos"] else None', 'i = LOOK(x, h)')):
    assert src.count(a) == 1, a; src = src.replace(a, b)
exec(compile(src, 'hkjc_draw_style/build.py', 'exec'), {'__name__': '__main__', 'LOOK': look})
print('冇檔位／ID', *MISS)
