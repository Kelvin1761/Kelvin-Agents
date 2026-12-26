#!/usr/bin/env python3
"""維度線索確認共用計法：由 EXP-20261226-10 實驗夾（docs/experiments/patches/dim_confirm_20261226/）抽出，計法一字不改。

- `REMOTE`：Colab 確認程式 `dimension_confirm_remote.py`，同實驗夾 `remote.py` 逐字相同（測試核對）。
- `compose()`：接喺 `dimension_deep_remote.py` ＋該旺財 overlay 後面砌單檔（同實驗夾 `compose.py` 一樣）。
- `judge()`：線索集合由參數傳入，唔再寫死 17 條；其餘判法同實驗夾 `judge.py` 一樣。
- `holm()`：Holm 校正；同一族問題必須一齊傳入。

探索線索唔代表獨立確認；過確認都只係「要正式引擎重跑再問 Kelvin」，永遠唔改評分。

呢份檔會原封抄入 `colab_queue/judges/<單號>/judge.py` 做判官（研究供應封存），所以頂層只准 import 標準庫。
判官用法：dimension_confirm.py --clues='[[旺財,維度,問題]…]' --alt='{"旺財":"第二個底"}' [--missing=旺財:維度:問題] <confirm.json>…
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REMOTE = HERE / 'dimension_confirm_remote.py'
RACING = ('hkjc', 'au')
ALT = dict(au='aumix', nba='z_rate_alt')
NULLS = 200


def holm(p):
    """Holm 校正（同實驗夾 judge.py 一樣，多咗 p 值範圍檢查）。"""
    out, top = {}, 0.
    for i, (k, v) in enumerate(sorted(p.items(), key=lambda x: x[1])):
        if not 0 <= v <= 1:
            raise ValueError('p 值必須介乎 0 同 1')
        top = max(top, min(1., (len(p) - i) * v))
        out[k] = top
    return out


def body(path):
    return Path(path).read_text(encoding='utf-8').split("\nif __name__ == '__main__'")[0]


def compose(domain, job, shared=HERE):
    """單檔 Colab 程式：原計法 ＋ overlay ＋ JOB_CONFIRM ＋確認程式。job = dict(domain, clues, alt, nulls)。"""
    parts = [body(Path(shared) / 'dimension_deep_remote.py')]
    if domain != 'hkjc':
        parts.append(body(Path(shared) / f'dimension_deep_{domain}.py'))
    return '\n\n'.join([*parts, f'JOB_CONFIRM = json.loads({json.dumps(json.dumps(job))})', REMOTE.read_text(encoding='utf-8')])


def judge(docs, clues, missing=(), alt_bases=ALT):
    """clues = {(旺財, 維度, 問題)…}；missing = 做唔到嘅線索，照計入分母，p 當 1。alt_bases = {旺財: 第二個底}。"""
    clues = {tuple(k) for k in clues}
    main, alt, missing = {}, {}, {tuple(k) for k in missing}
    for d in docs:
        for r in d['results']:
            key, box = (d['domain'], r['dimension'], r['question']), main if r['base'] == 'main' else alt
            if key not in clues or key in box or key in missing or r['base'] not in ('main', alt_bases.get(d['domain'])) or (r['base'] == 'main' and r['nulls'] != NULLS):
                raise SystemExit(f'唔啱名單、重複或者對照次數唔夠：{key}')
            box[key] = r
    if set(main) | missing != clues or {k for k in main if k[0] in alt_bases} != set(alt):
        raise SystemExit(f'唔齊，唔判：欠 {sorted(clues - set(main) - missing)}')
    adj, rows = holm({k: max(main[k]['own']['p'], main[k]['net']['p']) if k in main else 1. for k in clues}), []
    for k, r in sorted(main.items(), key=lambda x: adj[x[0]]):
        fails = [name for name, ok in {
            '原問題範圍': r['own']['hi'] < 0, '對底淨得益範圍': r['net']['hi'] < 0, 'Holm': adj[k] < .05, '打亂對照': r['own']['fake_better'] <= .05,
            '時間分段': sum(v < 0 for v in r['parts']) >= 3,
            '賽馬護欄': k[0] not in RACING or (r['race']['auc_lo'] > -.0015 and r['race']['gold_pp'] > -1 and r['race']['good_pp'] > -1),
            '混合底': k[0] != 'au' or alt[k]['net']['delta'] < 0}.items() if not ok]
        rows.append((k, r, adj[k], fails))
    return rows, alt


def option(args, name, default=None):
    prefix = f'--{name}='
    found = [a[len(prefix):] for a in args if a.startswith(prefix)]
    if len(found) > 1:
        raise SystemExit(f'{prefix} 只可以俾一次')
    return found[0] if found else default


def main(args):
    clues = [tuple(k) for k in json.loads(option(args, 'clues') or 'null') or ()]
    if not clues:
        raise SystemExit('要用 --clues 傳入線索集合')
    alt_bases = json.loads(option(args, 'alt', json.dumps(ALT)))
    missing = [tuple(a[10:].split(':')) for a in args if a.startswith('--missing=')]
    paths = [p for p in args if not p.startswith('--')]
    rows, alt = judge([json.loads(Path(p).read_text(encoding='utf-8')) for p in paths], clues, missing, alt_bases)
    for k in missing:
        print(f"⚪ 未派 {' '.join(k)}（已開、未合資格或要另行設計；照計入家族 {len(clues)} 題）")
    for k, r, q, fails in rows:
        o, n = r['own'], r['net']
        print(f"{'🟡 批內過關・候選' if not fails else '❌ 放低'} {' '.join(k)}：原問題 {o['delta']:+.5f} [{o['lo']:+.5f},{o['hi']:+.5f}]；對底 {n['delta']:+.5f} [{n['lo']:+.5f},{n['hi']:+.5f}]；校正 p={q:.2g}"
              + (f"；護欄 AUC下界 {r['race']['auc_lo']:+.4f} Gold {r['race']['gold_pp']:+.2f} Good {r['race']['good_pp']:+.2f}" if 'race' in r else '')
              + (f"；另一個底 {alt[k]['net']['delta']:+.5f} [{alt[k]['net']['lo']:+.5f},{alt[k]['net']['hi']:+.5f}]" if k in alt else '') + (f"；唔過：{'、'.join(fails)}" if fails else ''))
    good = [k for k, _, _, f in rows if not f]
    print('判決：' + ('NEEDS（批內 Holm 過關只係候選，要總指揮判）' if good else 'FAIL'))
    print(f'家族 {len(clues)} 題，實際確認 {len(rows)} 條，未派 {len(missing)} 題；{len(rows)} 條確認：{len(good)} 條過（{"、".join(" ".join(k) for k in good) or "冇"}）。'
          + ('過咗都只係要正式引擎重跑再問 Kelvin；' if good else '') + '評分冇改，未證明贏市場。')


if __name__ == '__main__':
    main(sys.argv[1:])
