"""EXP-20261223-13：同一把 v5.2 尺、同一批重抽，另印 97.5% 雙邊區間上界（兩候選 Holm）。
用法：ci975.py <O.jsonl> <候選.jsonl>；逐日總和由比較器自己計，冇重寫 log-loss。"""
import runpy, sys
from pathlib import Path
import numpy as np
P = Path(__file__).resolve().parents[4] / '.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py'
real, seen = np.percentile, []
def spy(a, q, *x, **k):
    v = np.asarray(a)
    if q == 97.5 and v.ndim == 1 and v.size >= 1000 and not seen:   # 第一個就係 bs_l（pass1）
        seen.append(v.copy())
    return real(a, q, *x, **k)
np.percentile = spy
sys.argv = [str(P), sys.argv[1], sys.argv[2], '--window', 'dev', '--null', '100']
g = runpy.run_path(str(P), run_name='__main__')
b = seen[0]
print('重抽', b.size, '均值', round(b.mean(), 6), 'sd', round(b.std(), 6))
print('95% 上界', f'{real(b, 97.5):+.6f}', '｜97.5% 區間上界', f'{real(b, 98.75):+.6f}', '｜單尾 p', (b >= 0).mean())
