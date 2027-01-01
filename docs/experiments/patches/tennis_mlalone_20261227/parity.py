"""EXP-20261227-02 程式一致性核對，同埋 live 欄位覆蓋診斷。

    python3 parity.py TABLE FREEZE_OUT [--db DB] [--n 400] [--seed 20261228]
                      [--live-days 30] [--live-until YYYY-MM-DD] [--out REPORT] [--write-manifest]

replay 喺 Colab 計分窗抽場，用同一個今日唯讀 DB、同一套 as-of 規則，分別行訓練表
builder 同正式每日入口。最少 300 場砌到，逐欄一致，全部 |Δlogit| ≤ 1e-6 先過。
只證明程式一致，唔證明歷史時點。舊 CSV／Colab 嘅預測唔用嚟判呢個閘。
live 重砌近 N 日賽前預測嘅輸入，只報逐欄覆蓋率，診斷唔入閘。
"""
import argparse
import hashlib
import json
import math
import random
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from vs_production import (
    DB, HERE, MANIFEST, manifest_for, match_sides, num, read_rows, scoring_rows, verified_inputs, write_json,
)

sys.path.insert(0, str(HERE.parent / 'dimension_pair_20261224'))

TOL = 1e-6
MIN_ROWS = 300
SCOPE = '只證明程式一致，唔證明歷史時點'


def load_frozen(folder):
    man = json.loads((folder / 'manifest.json').read_bytes())
    blob = (folder / man['file']).read_bytes()
    if hashlib.sha256(blob).hexdigest() != man['sha256']:
        raise ValueError('凍結模型 sha256 同 manifest 唔一樣')
    model = json.loads(blob)
    from tennis_wc.model import ml_alone
    ml_alone._check(model, man)
    return model, man


def historical_pair(conn, mid):
    import tennis_official as T

    r = conn.execute('SELECT * FROM player_match_history WHERE id=?', (mid,)).fetchone()
    if r is None:
        return None
    a, b = r['player_id'], r['opponent_id']
    if a is None or b is None or a == b or r['history_status'] != 'ACTIVE':
        return None
    # 只重用原表嘅來源配對，唔砌全表。用相同日、同來源、同兩位球員嘅實際兩邊 metadata。
    candidates = [candidate for me, other in ((a, b), (b, a)) for candidate in conn.execute(
        """SELECT * FROM player_match_history
           WHERE player_id=? AND opponent_id=? AND match_date=? AND source_provider=?
             AND history_status='ACTIVE'""", (me, other, r['match_date'], r['source_provider']))]
    pairs, _ = T.base.paired([T.base.clean_history_row(x) for x in candidates])
    return next((pair for pair in pairs if min(p['id'] for p in pair) == mid), None)


def training_row(conn, pair):
    import tennis_official as T
    from tennis_wc.model.features import ml_inputs

    # dim_confirm build.tennis() 喺原表 row_for() 之後淨係換兩個 v2 欄。A 唔食 P。
    row = T.row_for(conn, pair)
    a, b = match_sides(row['match_id'], pair[0]['player_id'], pair[1]['player_id'])
    v2 = ml_inputs.v2_probabilities(conn, a, b, row['date'], row['surface'])
    if v2 is None:
        return None
    row['z_rating_surface'], row['z_rating_overall'] = map(ml_inputs._logit4, v2)
    return {k: ml_inputs._g7(v) if k.startswith('z_') else v for k, v in row.items()}


def daily_row(match, context, day):
    from tennis_wc.model import ml_alone
    from tennis_wc.model.features import feature_builder as F

    # 只喺驗證程式入面跳過 activation 查詢，等證據未齊嗰陣都可行同一個每日入口。
    with patch.object(ml_alone, 'active', return_value=True):
        return F._ml_alone_inputs(match, context, date.fromisoformat(day))


def replay(conn, rows, model, n, seed):
    from tennis_wc.model import ml_alone
    from tennis_wc.model.features import ml_inputs
    from tennis_wc.model.features.round_labels import normalise_round

    pool = scoring_rows(rows)
    sample = sorted(random.Random(seed).sample(list(pool), min(n, len(pool))))
    columns = (*[c for c in ml_inputs.EDGE_COLUMNS if c != 'z_rating_model'], 'date', 'tour', 'tier', 'surface')
    report = dict(sampled=len(sample), rows=0, score_ok=0, max_logit_gap=None, missing=Counter(), column_mismatch=Counter(),
                  examples=defaultdict(list), seed=seed, requested=n, scope=SCOPE)
    trace = hashlib.sha256()
    for i, mid in enumerate(sample, 1):
        # 每場兩條路徑睇住同一個 SQLite 讀取快照，完場即刻放手。
        conn.execute('SAVEPOINT compare_features')
        try:
            pair = historical_pair(conn, mid)
            original = rows[mid]
            if pair is None:
                report['missing']['缺有效賽果配對'] += 1
                continue
            a, b = match_sides(mid, pair[0]['player_id'], pair[1]['player_id'])
            p = next(p for p in pair if p['player_id'] == a)
            if (p['match_date'] != original['date'] or num(original['y']) != p['won']):
                report['missing']['賽果配對同封存表矛盾'] += 1
                continue
            if not str(p.get('surface') or '').strip():
                report['missing']['缺場地'] += 1
                continue
            built = daily_row(dict(player_a_id=a, player_b_id=b, tour=p['tour'], round=p['round']),
                              dict(surface=p.get('surface'), level=p.get('tournament_level'),
                                   round=normalise_round(p['round']), format=p.get('format')), original['date'])
            training = training_row(conn, pair)
            issue = (built or {}).get('missing')
            if not built or issue or training is None:
                if training is None and issue == '冇開波前 v2 評分':
                    report['missing'][issue] += 1
                else:
                    report['missing']['兩條路徑可用性矛盾'] += 1
                    report['examples']['availability'].append(dict(
                        match_id=mid, daily=issue or bool(built), training=training is not None))
                continue
        finally:
            conn.execute('RELEASE compare_features')
        report['rows'] += 1
        za = ml_alone.score(ml_alone.features(built, model), model)
        zb = ml_alone.score(ml_alone.features(training, model), model)
        for c in columns:
            x, y = built.get(c), training.get(c)
            if c in built and c in training and (x == y or
                    (isinstance(x, float) and isinstance(y, float) and math.isnan(x) and math.isnan(y))):
                continue
            report['column_mismatch'][c] += 1
            if len(report['examples'][c]) < 3:
                example = [v if not isinstance(v, float) or math.isfinite(v) else str(v) for v in (x, y)]
                report['examples'][c].append(dict(match_id=mid, daily=example[0], training=example[1]))
        gap = abs(za - zb)
        if math.isfinite(gap):
            report['max_logit_gap'] = max(report['max_logit_gap'] or 0., gap)
            report['score_ok'] += gap <= TOL
        # 對比報告指紋包括每場輸入同兩個 logit，可用相同 DB 重跑核對。
        trace.update(json.dumps([mid, built, training, za, zb], sort_keys=True).encode() + b'\n')
        if i % 50 == 0:
            print(f"程式一致性 {i}/{len(sample)}，砌到 {report['rows']}", flush=True)
    report['replay_sha256'] = trace.hexdigest()
    report['ok'] = (report['rows'] >= MIN_ROWS and report['score_ok'] == report['rows']
                    and not report['column_mismatch'] and not report['missing']['賽果配對同封存表矛盾']
                    and not report['missing']['兩條路徑可用性矛盾'])
    return report


def coverage(rows, columns):
    """按巡迴賽報每個模型欄嘅原始資料覆蓋，補 0 之前計。"""
    context = {'x_hv': 'tier', 'x_awt': 'tour', 'x_dist': 'surface'}
    cells = defaultdict(lambda: [0, Counter()])
    for r in rows:
        cell = cells[r['tour']]
        cell[0] += 1
        for c in columns:
            if c in context:
                present = bool(r.get(context[c]))
            elif c == 'm_rating':
                present = all(math.isfinite(num(r.get(k))) for k in ('z_rating_surface', 'z_rating_overall'))
            else:
                raw = f'z_{c[2:]}_edge' if c.startswith('m_') else c
                present = math.isfinite(num(r.get(raw)))
            cell[1][c] += present
    return {tour: {c: counts[c] / n for c in columns} | {'n': n} for tour, (n, counts) in cells.items()}


def recorded_before(created, start):
    first, last = (datetime.fromisoformat(s.replace('Z', '+00:00')) for s in (created, start))
    return first.tzinfo is not None and last.tzinfo is not None and first < last


def witnessed_round(conn, fx, context, priced_at):
    """Recover a lost draw label only from the same witnessed input, before assembly and pricing."""
    from tennis_wc.model.features.round_labels import normalise_round

    point = context.get('round') or {}
    label = point.get('value') or 'UNKNOWN'
    prov = point.get('provenance') or {}
    if label != 'UNKNOWN' or not prov.get('raw_response_id') or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fixture_observations'").fetchone():
        return label
    rounds = set()
    for (blob,) in conn.execute("""SELECT fixture_json FROM fixture_observations
            WHERE match_id=? AND raw_response_id=? AND observation_kind IN ('CREATED','REFRESH')
              AND julianday(observed_at)<min(julianday(?),julianday(?))""",
            (fx['id'], prov['raw_response_id'], prov.get('calculated_at'), priced_at)):
        observed = json.loads(blob)
        if any(fx.get(k) is None or observed.get(k) != fx[k] for k in ('player_a_id','player_b_id','match_date')):
            return label
        raw = observed.get('round')
        if normalise_round(raw) != label:
            return label
        rounds.add(raw)
    return rounds.pop() if len(rounds) == 1 else label


def live(conn, rows, model, days, until):
    since = (date.fromisoformat(until) - timedelta(days=days - 1)).isoformat()
    preds = conn.execute("""SELECT p.match_id, p.created_at, p.pricing_json, m.tour
        FROM matches m JOIN predictions p ON p.id=(
          SELECT p2.id FROM predictions p2 WHERE p2.match_id=m.id
            AND julianday(p2.created_at) < julianday(m.start_time_utc) ORDER BY p2.id DESC LIMIT 1)
        WHERE m.match_date BETWEEN ? AND ? ORDER BY m.id""", (since, until)).fetchall()
    reasons, built = Counter(), []
    for p in preds:
        try:
            payload = json.loads(p['pricing_json'])
            fx = payload['fixture_at_prediction']
            context = payload['feature_snapshot']['match_context']
            if (fx['id'] != p['match_id'] or not since <= fx['match_date'] <= until
                    or not recorded_before(p['created_at'], fx['start_time_utc'])):
                reasons['封存場次／時間不符'] += 1
                continue
            raw = witnessed_round(conn, fx, context, p['created_at'])
            row = daily_row({**fx, 'round': raw}, context, fx['match_date'])
        except (AttributeError, KeyError, TypeError, ValueError):
            reasons['缺有效封存特徵／時間'] += 1
            continue
        if not row or row.get('missing'):
            reasons[(row or {}).get('missing', '冇砌輸入')] += 1
        else:
            # 診斷唔依賴 A 有冇資格啟用，砌到嘅輸入都計埋覆蓋分母。
            reasons['砌到'] += 1
            built.append(row)
    train = coverage((r for r in rows.values() if r['date'].startswith('2025-')), model['columns'])
    now = coverage(built, model['columns'])
    totals = Counter(p['tour'] for p in preds)
    comparable = now.keys() & train.keys()
    flags = [dict(tour=t, column=c, live=now[t][c], train=train[t][c]) for t in sorted(comparable) for c in model['columns']
             if abs(now[t][c] - train[t][c]) > .05]
    for tour in totals.keys() - now.keys():
        now[tour] = dict.fromkeys(model['columns']) | {'n': 0}
    return dict(scope='診斷・只報覆蓋率', since=since, until=until, predictions=len(preds), built=len(built), reasons=dict(reasons),
                predicted_by_tour=dict(totals), coverage_live=now, coverage_train_2025=train,
                coverage_comparisons=len(comparable) * len(model['columns']), coverage_flags_over_5pp=flags)


def main(args):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('table', type=Path)
    parser.add_argument('frozen', type=Path)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--n', type=int, default=400)
    parser.add_argument('--seed', type=int, default=20261228)
    parser.add_argument('--live-days', type=int)
    parser.add_argument('--live-until')
    parser.add_argument('--out', type=Path)
    parser.add_argument('--write-manifest', action='store_true')
    opts = parser.parse_args(args)
    if opts.n < MIN_ROWS or (opts.live_days is not None and opts.live_days <= 0):
        parser.error('replay 最少 300 場，live 日數要大於零')
    import tennis_official as T
    inputs, input_sha = verified_inputs(opts.table)
    rows = read_rows(inputs)
    model, frozen = load_frozen(opts.frozen)
    if frozen['inputs_sha256'] != input_sha:
        raise ValueError('凍結模型同訓練表指紋唔同')
    conn = T.Conn(opts.db)
    with closing(conn.raw):
        T.patch(conn)
        evidence = dict(replay(conn, rows, model, opts.n, opts.seed), model_sha256=frozen['sha256'],
                        colab_result_sha256=frozen['colab_result_sha256'], inputs_sha256=input_sha, computed_by='parity.py')
        rep = {'replay': evidence}
        print(f"{SCOPE}。抽 {evidence['sampled']} 場，砌到 {evidence['rows']}，"
              f"|Δlogit| ≤ {TOL:g} 有 {evidence['score_ok']} 場，最大差 {evidence['max_logit_gap']}；"
              f"逐欄矛盾 {dict(evidence['column_mismatch'])}；未砌到 {dict(evidence['missing'])}")
        if opts.write_manifest:
            man = manifest_for(MANIFEST, input_sha, evidence['colab_result_sha256'])
            if man['sha256'] != evidence['model_sha256']:
                raise ValueError('parity 嘅模型 SHA 同 repo manifest 唔同')
            man['parity'] = evidence
            write_json(MANIFEST, man)
        if opts.live_days:
            until = opts.live_until or (date.today() - timedelta(days=1)).isoformat()
            live_report = live(conn, rows, model, opts.live_days, until)
            rep['live'] = live_report
            print(f"{live_report['scope']}，{live_report['since']} 至 {until}："
                  f"{live_report['predictions']} 場，{live_report['reasons']}，"
                  f"可比覆蓋欄 {live_report['coverage_comparisons']}，差 >5pp {len(live_report['coverage_flags_over_5pp'])} 項")
            for tour, values in sorted(live_report['coverage_live'].items()):
                print(f"  {tour}（砌到 {values['n']}／{live_report['predicted_by_tour'].get(tour, 0)} 場）",
                      ' '.join(f'{c}={v:.1%}' for c, v in values.items() if c != 'n') if values['n'] else '覆蓋率無分母')
    if opts.out:
        write_json(opts.out, rep)
    return evidence['ok']


if __name__ == '__main__':
    sys.exit(0 if main(sys.argv[1:]) else 1)
