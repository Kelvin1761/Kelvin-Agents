"""EXP-20261227-02 A 對今日正式 v2 公式，逐場配對。

    python3 vs_production.py TABLE ALONE_JSON WALK_FORWARD_CSV [--db DB]
           [--ref TREE_JSON] [--write-manifest]

用 Colab 每日場數同 A 嘅 log-loss 總和核對逐場重訓結果。兩位球員有開波前 v2
先比較，並核對 v2 分同凍結表；缺 v2 時實際上兩邊都用舊式。P 用表內 z_rating_model。
冇賠率，用兩邊向 0.5 收縮 12% 做敏感度。兩次 95% CI 上界都 <0 先寫啟用證據。
"""
import argparse
import csv
import hashlib
import json
import math
import runpy
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
MANIFEST = ROOT / 'tennis-wong-choi/src/tennis_wc/model/resources/ml_alone_manifest.json'
DB = Path.home() / 'Antigravity-repo/tennis-wong-choi/tennis_wc.db'
TOL_WF = 1e-6
sys.path.insert(0, str(ROOT / 'tennis-wong-choi/src'))


def verified_inputs(table):
    sums = {p: h for h, p in (line.split('  ') for line in (HERE.parent / 'dim_confirm_20261226/SHA256SUMS').read_text().splitlines())}
    inputs = sorted(Path(table).glob('tennis.*.csv'))
    got = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    if not inputs or got != {k.split('/')[1]: v for k, v in sums.items() if k.startswith('tennis2/')}:
        raise ValueError('輸入表同 EXP-20261226-10／-11 唔一樣')
    return inputs, got


def csv_rows(paths):
    for path in paths:
        with Path(path).open(newline='') as f:
            yield from csv.DictReader(f)


def read_rows(inputs):
    rows = {}
    for r in csv_rows(inputs):
        mid = int(r['match_id'])
        if mid in rows:
            raise ValueError(f'重複場次 {mid}')
        rows[mid] = r
    return rows


def num(v):
    return float(v) if v not in (None, '') else math.nan


def loss(y, z):
    """標量 logaddexp(0, z) − y·z，同共用 losses()。"""
    return max(z, 0.) + math.log1p(math.exp(-abs(z))) - y * z


def shrink(z):
    # 有限極端 logit 都可以計，唔會 exp overflow。
    p = 1 / (1 + math.exp(-abs(z)))
    p = p if z >= 0 else 1 - p
    p = .5 + .88 * (p - .5)
    return math.log(p / (1 - p))


def scoring_rows(rows):
    """同 setup()/daily_folds()：開始日 dense rank，頭 40% 日子只訓練。"""
    dates = sorted({r['date'] for r in rows.values()})
    day = {d: i for i, d in enumerate(dates)}
    first = int((len(dates) - 1) * .4) + 1
    return {mid: day[r['date']] for mid, r in rows.items()
            if day[r['date']] >= first and math.isfinite(num(r['y']))}


def day_parts(cohort, colab):
    counts = Counter(cohort.values())
    if (sorted(counts) != colab['days'] or [counts[d] for d in colab['days']] != colab['n']
            or len(colab['part']) != len(counts) or set(colab['part']) != set(range(4))):
        raise ValueError('計分日／場數／分段同 Colab 唔一致')
    return dict(zip(colab['days'], colab['part']))


def verified_walk_forward(rows, cohort, path, colab):
    parts = day_parts(cohort, colab)
    preds = read_rows([path])
    if preds.keys() != cohort.keys():
        raise ValueError(f"逐場 A 場次唔一致（缺 {len(cohort.keys() - preds.keys())}、多 {len(preds.keys() - cohort.keys())}）")
    logits, daily = {}, {d: [] for d in colab['days']}
    for mid, r in preds.items():
        y, z = num(r['y']), num(r['z_walk_forward'])
        if r['date'] != rows[mid]['date'] or y not in (0, 1) or y != num(rows[mid]['y']) or not math.isfinite(z):
            raise ValueError(f'逐場 A 日期／賽果／預測無效，場次 {mid}')
        logits[mid] = z
        daily[cohort[mid]].append(loss(y, z))
    actual = [math.fsum(daily[d]) for d in colab['days']]
    expected = colab['sums']['A']
    if len(expected) != len(actual):
        raise ValueError('Colab 冇齊每日 A 總和')
    gap = max(abs(x - y) if math.isfinite(y) else math.inf for x, y in zip(actual, expected))
    if gap > TOL_WF:
        raise ValueError(f'逐場 A 對 Colab 每日總和最大差 {gap:g} 超過 {TOL_WF:g}')
    return logits, gap, parts


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)


def match_sides(mid, me, other):
    """原表按球員編號排，再用 match_id 指紋決定主體。"""
    a, b = sorted((me, other))
    return (b, a) if hashlib.sha256(str(mid).encode()).digest()[0] & 1 else (a, b)


def production_logits(conn, rows, cohort):
    from tennis_wc.model.features.ml_inputs import _g7, _logit4, v2_probabilities

    logits, excluded = {}, Counter()
    for mid in cohort:
        r = rows[mid]
        rec = conn.execute('SELECT player_id, opponent_id, won, match_date FROM player_match_history WHERE id=?', (mid,)).fetchone()
        if rec is None:
            raise ValueError(f'缺賽果紀錄，無法核對 v2，場次 {mid}')
        me, other, won, day = rec
        a, b = match_sides(mid, me, other)
        if day != r['date'] or a == b or won not in (0, 1) or (won if a == me else 1 - won) != num(r['y']):
            raise ValueError(f'賽果紀錄同凍結表矛盾，場次 {mid}')
        v2 = v2_probabilities(conn, a, b, day, r['surface'])
        if v2 is None:
            excluded['missing_v2'] += 1
            continue
        p, surface, overall = (num(r[c]) for c in ('z_rating_model', 'z_rating_surface', 'z_rating_overall'))
        if not all(map(math.isfinite, (p, surface, overall))):
            excluded['missing_table_v2_or_p'] += 1
            continue
        if tuple(_g7(_logit4(x)) for x in v2) != (surface, overall):
            raise ValueError(f'現有開波前 v2 分同凍結表矛盾，場次 {mid}')
        logits[mid] = p
    return logits, dict(excluded)


def paired_stat(rows, cohort, candidate, production, parts, *, sensitivity=False):
    daily = {}
    for mid, p in production.items():
        a, y = candidate[mid], num(rows[mid]['y'])
        if not math.isfinite(a):
            raise ValueError(f'缺有效 A 計分，場次 {mid}')
        cell = daily.setdefault(cohort[mid], ([], []))
        cell[0].append(loss(y, shrink(a) if sensitivity else a))
        cell[1].append(loss(y, shrink(p) if sensitivity else p))
    days = sorted(daily)
    n = [len(daily[d][0]) for d in days]
    segment = [parts[d] for d in days]
    if set(segment) != set(range(4)):
        raise ValueError('配對後冇齊四段計分')
    sums = {'A': [math.fsum(daily[d][0]) for d in days], 'P': [math.fsum(daily[d][1]) for d in days]}
    stat = runpy.run_path(str(HERE / 'judge.py'))['stat']
    try:
        result = stat(dict(sums=sums, n=n, part=segment), 'A', 'P')
    except ZeroDivisionError:
        # 四段同場數已核對；只剩 judge.stat 嘅 p 值會除以零（例如 A、P 完全相同）。
        delta = sum(a - p for a, p in zip(sums['A'], sums['P'])) / sum(n)
        result = dict(delta=delta, se=0., lo=delta, hi=delta, p=0. if delta < 0 else (1. if delta > 0 else .5), parts=[delta] * 4)
    return dict(result, rows=sum(n), days=len(days), a_loss=sum(sums['A']) / sum(n), p_loss=sum(sums['P']) / sum(n))


def manifest_for(path, input_sha, colab_sha):
    man = json.loads(path.read_text(encoding='utf-8'))
    if (not man.get('sha256') or man.get('inputs_sha256') != input_sha
            or man.get('colab_result_sha256') != colab_sha):
        raise ValueError('repo manifest 嘅模型／訓練表／Colab 指紋未齊或唔同')
    return man


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=1, allow_nan=False) + '\n', encoding='utf-8')


def print_result(label, st):
    print(f"{label}：{st['rows']} 場／{st['days']} 日，A {st['a_loss']:.6f}，P {st['p_loss']:.6f}，"
          f"Δ {st['delta']:+.8f} 95% CI [{st['lo']:+.8f}, {st['hi']:+.8f}]，"
          f"四段 {[round(d, 8) for d in st['parts']]}", flush=True)


def main(args):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('table', type=Path)
    parser.add_argument('colab', type=Path)
    parser.add_argument('walk_forward', type=Path)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--ref', type=Path)
    parser.add_argument('--write-manifest', action='store_true')
    opts = parser.parse_args(args)
    inputs, input_sha = verified_inputs(opts.table)
    blob = opts.colab.read_bytes()
    colab, colab_sha = json.loads(blob), hashlib.sha256(blob).hexdigest()
    rows = read_rows(inputs)
    cohort = scoring_rows(rows)
    predictions, gap, parts = verified_walk_forward(rows, cohort, opts.walk_forward, colab)
    if opts.ref:
        ref = json.loads(opts.ref.read_bytes())
        expected = ref['base_loss'] - ref['report']['stale']['delta']
        actual = math.fsum(loss(num(rows[m]['y']), num(rows[m]['z_rating_model'])) for m in cohort) / len(cohort)
        if ref['rows'] != len(cohort) or not math.isclose(actual, expected, rel_tol=0, abs_tol=1e-9):
            raise ValueError('全批 P 平均 log-loss 同 -11 主單唔一致')
    with closing(readonly(opts.db)) as conn:
        production, excluded = production_logits(conn, rows, cohort)
    raw = paired_stat(rows, cohort, predictions, production, parts)
    shrunk = paired_stat(rows, cohort, predictions, production, parts, sensitivity=True)
    good = raw['hi'] < 0 and shrunk['hi'] < 0
    print(f'原批 {len(cohort)} 場，剔除 {len(cohort) - len(production)} 場 {excluded}；逐日 A 總和最大差 {gap:.4g}')
    print_result('逐場 A − 現行 P', raw)
    print_result('兩邊向 0.5 收縮 12%', shrunk)
    print('兩個比較通過' if good else '比較未過閘，A 未啟用')
    if opts.write_manifest:
        man = manifest_for(MANIFEST, input_sha, colab_sha)
        pred_sha = hashlib.sha256(opts.walk_forward.read_bytes()).hexdigest()
        man.setdefault('checks', {})['walk_forward'] = dict(
            ok=True, max_day_sum_gap=gap, rows=len(cohort), days=len(parts),
            colab_result_sha256=colab_sha, predictions_sha256=pred_sha)
        if good:
            man['vs_production'] = dict(raw, shrink_12pct=shrunk, cohort_rows=len(cohort), excluded=excluded,
                                        colab_result_sha256=colab_sha, inputs_sha256=input_sha,
                                        walk_forward_sha256=pred_sha, computed_by='vs_production.py')
        else:
            man.pop('vs_production', None)
        write_json(MANIFEST, man)
    return good


if __name__ == '__main__':
    sys.exit(0 if main(sys.argv[1:]) else 1)
