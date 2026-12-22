"""EXP-20261222-32：draw_style SD 逐季重擬合，只畀原腳本睇 dev 賽果。用法：draw_style_wf.py <corpus/hk_dev_racing> <base.jsonl> <out_prefix>"""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
import hkjc_history_replay_pit as p  # noqa: E402
p.OLD_DIR = Path(sys.argv[1]) / '_research_old_season_results'
def dev_rows():
    df = p.old_season_rows('2024-08-01')
    assert df['Date'].astype(str).str[:10].max() < '2024-08-01'
    print('dev rows', len(df), df['Date'].astype(str).min(), df['Date'].astype(str).max())
    return df
p.load_all_rows_extended = dev_rows
sys.argv = ['build.py', *sys.argv[2:]]
src = (ROOT / 'docs/experiments/patches/hkjc_draw_style/build.py').read_text()
for a, b in (('2020 <= t < s', '2021 <= t < s'), ('if s >= 2021', 'if s >= 2022')):   # 基準冇 2019/20，格表順延一季
    assert src.count(a) == 1; src = src.replace(a, b)
exec(compile(src, 'hkjc_draw_style/build.py', 'exec'), {'__name__': '__main__'})
