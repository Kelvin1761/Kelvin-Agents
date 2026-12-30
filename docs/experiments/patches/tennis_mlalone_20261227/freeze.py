"""EXP-20261227-02 A 凍結上線模型（要 lightgbm==4.6.0；喺隔離 Python 跑，唔入生產）。

    python freeze.py <tennis2 表資料夾> <Colab a/alone.json> <輸出資料夾> [--walk-forward] [--manifest=<repo manifest>]
    python freeze.py <tennis2 表資料夾> <Colab a/alone.json> <輸出資料夾> --frozen-age [--db=<DB>] [--manifest=<repo manifest>]

- 程式 = prep.py 同一張 Colab 單（`prep.script(JOBS['a'])`），exec 唔行 __main__：prepare／setup／alone_inputs／booster／odd 全部同 Colab 一份。
- 參數 = Colab 揀咗嘅樹數（alone.json rounds['A']）＋ LGB；訓練段 = 全部有賽果嘅行（截止規則同按日重訓一樣：
  開始日早過預測日 14 日或以上；上線日 2026-12-28 對訓練表 ≤2025-12-31 全部符合，下面 assert）。
- 核對（任何一樣唔過就 SystemExit，唔出模型）：
  ① 欄同 Colab 一樣；② 正式 `ml_alone.features()` 用原始表逐行 == `alone_inputs()`（NaN 位置都一樣）；
  ③ 正式純 Python `ml_alone.score()` 對 LightGBM `odd()` 全部行 ≤1e-9（JSON 讀返之後再計一次）；
  ④ `--walk-forward`：本機照 Colab 按日重訓一次，每日 log-loss 總和對 alone.json sums['A']（≤1e-6），
     同時寫逐場 walk-forward 預測（Colab 冇出逐場表，呢份係本機重現、經每日總和核對過嘅代替品）。
- 輸出：tennis_ml_alone_A.json（模型，放資料根 models/，唔入 git）、manifest.json、frozen_pred.csv（凍結模型每行 logit，parity 用）、
  freeze_report.json；`--manifest=` 會將 manifest 寫入 repo（唔包 vs_production，嗰個由 vs_production.py 寫）。
- `--frozen-age` 每個計分曆年只訓練一次，1 月 1 日留同樣 14 日空隙；用同一批 v2 齊全嘅場次同 P 比。
  呢個模式只出年度考驗報告，有指定 manifest 就加 frozen_age 證據，保留原有模型同其他證據。
"""
import hashlib, importlib.util, json, sys
from contextlib import closing
from pathlib import Path

from vs_production import (
    DB, TOL_WF, day_parts, manifest_for, paired_stat, print_result, production_logits, read_rows,
    readonly, scoring_rows, verified_inputs, write_json,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
BASE_6FOLD = 0.6419944689441873
LIVE_FROM = '2026-12-28'
TOL_PY = 1e-9


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def engine():
    prep = module(HERE / 'prep.py', 'alone_prep_freeze')
    text = prep.script(prep.JOBS['a'])
    ns = {'__name__': 'alone_engine'}
    exec(compile(text, 'alone_engine', 'exec'), ns)
    return ns, hashlib.sha256(text.encode()).hexdigest()


def annual_predictions(ns, y, Z, diff, days, scoring, rounds):
    import numpy as np

    days = days.astype('datetime64[D]')
    score_year = days.astype('datetime64[Y]')
    logits, reports = {}, {}
    for year in np.unique(score_year[scoring]):
        jan1 = year.astype('datetime64[D]')
        cutoff = jan1 - np.timedelta64(14, 'D')
        train = np.isfinite(y) & (days <= cutoff)
        test = scoring & (score_year == year)
        if not train.any():
            raise ValueError(f'{year} 冇合資格訓練場次')
        model = ns['booster'](y, Z, diff, train, rounds)
        logits.update(zip(np.flatnonzero(test).tolist(), ns['odd'](model, Z[test], diff).tolist()))
        reports[str(year)] = dict(jan1=str(jan1), cutoff_inclusive=str(cutoff), train_rows=int(train.sum()),
                                  last_training_day=str(days[train].max()), first_score_day=str(days[test].min()),
                                  last_score_day=str(days[test].max()), scoring_rows=int(test.sum()),
                                  max_days_after_last_training=int((days[test].max() - days[train].max()) / np.timedelta64(1, 'D')))
        print(f'年度凍結 {year}：{reports[str(year)]}', flush=True)
    return logits, reports


def frozen_age(ns, raw, y, Z, diff, scoring_day, inputs, colab, report, input_sha, out, flags):
    rows = read_rows(inputs)
    cohort = scoring_rows(rows)
    parts = day_parts(cohort, colab)
    with closing(readonly(flags.get('--db', DB))) as conn:
        production, excluded = production_logits(conn, rows, cohort)
    manifest = Path(flags['--manifest']) if flags.get('--manifest') else None
    man = manifest_for(manifest, input_sha, report['colab_result_sha256']) if manifest else None
    if man and any(man[k] != report[k] for k in ('engine_script_sha256', 'rounds')):
        raise ValueError('年度凍結同正式候選嘅訓練程式或樹數唔一致')
    mask = raw.match_id.isin(cohort).to_numpy()
    logits, years = annual_predictions(ns, y, Z, diff, ns['START_DAY'], mask, report['rounds'])
    predicted = {int(raw.match_id.iloc[i]): z for i, z in logits.items()}
    result = paired_stat(rows, cohort, predicted, production, parts)
    _, validation = ns['selection_split'](y, scoring_day, min(parts))
    validation_to = str(ns['START_DAY'][validation].max().astype('datetime64[D]'))
    for year, detail in years.items():
        detail['paired_rows'] = sum(rows[m]['date'].startswith(year) for m in production)
    evidence = dict(result, **report, years=years, cohort_rows=len(cohort), excluded=excluded,
                    inputs_sha256=input_sha, round_selection_validation_to=validation_to,
                    ok=result['hi'] < 0, computed_by='freeze.py --frozen-age')
    if man:
        evidence['model_sha256'] = man['sha256']
    print_result('每年凍結 A − 現行 P', evidence)
    print('凍結過期考驗通過' if evidence['ok'] else '凍結過期考驗未過閘，A 未啟用', flush=True)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / 'frozen_age_report.json', evidence)
    if man:
        # 重新讀，保留同一模型剛寫入嘅其他證據。
        latest = manifest_for(manifest, input_sha, report['colab_result_sha256'])
        if latest['sha256'] != man['sha256']:
            raise ValueError('凍結過期考驗期間 repo 候選模型已變')
        latest['frozen_age'] = evidence
        write_json(manifest, latest)
    return evidence['ok']


def freeze_payload(ns, raw, y, Z, diff, names, tr, rounds, filled):
    """Serialize the fixed A fit. Shared by the original freeze and the December refreeze."""
    import json
    import lightgbm as lgb
    m = ns['booster'](y, Z, diff, tr, rounds)
    info = m.dump_model()['tree_info']

    def nodes(n):
        yield n
        for k in ('left_child', 'right_child'):
            if k in n:
                yield from nodes(n[k])
    if len(info) != rounds or not all(n.get('decision_type', '<=') == '<=' for x in info for n in nodes(x['tree_structure'])):
        raise SystemExit('樹數唔啱或者有唔支援嘅分裂')
    model = dict(experiment='EXP-20261227-02', arm='A', columns=names, diff=dict(zip(names, map(bool, diff))), filled=filled,
                 rounds=rounds, tours=sorted(raw.tour.astype(str).unique()), tiers=sorted(raw.tier.fillna('').astype(str).unique()),
                 train_date_from=str(raw.date[tr].min()), train_date_to=str(raw.date[tr].max()), train_rows=int(tr.sum()),
                 cutoff_rule='全部有賽果嘅行；開始日早過預測日 14 日或以上（同按日重訓 daily_folds）', lightgbm=lgb.__version__, params=ns['LGB'],
                 trees=[x['tree_structure'] for x in info])
    blob = json.dumps(model, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return blob, ns['odd'](m, Z, diff)


def main(args):
    flags = {a.split('=')[0]: (a.split('=', 1)[1] if '=' in a else True) for a in args if a.startswith('--')}
    table, colab_path, out = (Path(a) for a in [a for a in args if not a.startswith('--')][:3])
    import numpy as np
    import pandas as pd
    sys.path.insert(0, str(ROOT / 'tennis-wong-choi/src'))
    from tennis_wc.model import ml_alone

    inputs, input_sha = verified_inputs(table)
    colab_blob = Path(colab_path).read_bytes()
    colab = json.loads(colab_blob)
    if 'A' not in colab['job']['arms'] or abs(colab['wiring_base_loss_6fold'] - BASE_6FOLD) > 1e-9:
        raise SystemExit('alone.json 唔係 A 嗰張單或者接線核對唔過')
    ns, script_sha = engine()
    rounds = int(colab['rounds']['A'])
    if rounds not in ns['GRID']:
        raise SystemExit('樹數唔喺登記名單')
    raw = pd.concat([pd.read_csv(f) for f in inputs], ignore_index=True)       # 同 main_alone 一樣讀法
    t = ns['prepare'](raw)
    s = ns['setup'](t)
    y, Z, diff, names = ns['alone_inputs'](raw, s)
    if colab['columns']['A'] != dict(zip(names, map(bool, diff))):
        raise SystemExit('欄同 Colab A 唔一樣')
    report = dict(rounds=rounds, engine_script_sha256=script_sha, colab_result_sha256=hashlib.sha256(colab_blob).hexdigest())

    if flags.get('--frozen-age'):
        return frozen_age(ns, raw, y, Z, diff, s['day'], inputs, colab, report, input_sha, out, flags)

    if flags.get('--walk-forward'):
        z = ns['alone'](y, Z, diff, s['folds'], rounds)
        ok, yr = np.isfinite(z), raw.y.to_numpy(float)
        d = s['day'][ok]
        days = np.unique(d)
        idx = np.searchsorted(days, d)
        sums = np.bincount(idx, ns['losses'](yr[ok], z[ok]))
        if days.tolist() != colab['days'] or np.bincount(idx).tolist() != colab['n']:
            raise SystemExit('按日重訓嘅場次同 Colab 唔一樣')
        gap = float(np.abs(sums - np.array(colab['sums']['A'])).max())
        report['walk_forward'] = dict(max_day_sum_gap=gap, rows=int(ok.sum()), days=len(days), ok=gap <= TOL_WF)
        out.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(dict(match_id=raw.match_id[ok], date=raw.date[ok], y=yr[ok], z_walk_forward=z[ok])).to_csv(
            out / 'walk_forward_pred.csv', index=False, float_format='%.17g')
        print('按日重訓對 Colab：每日 log-loss 總和最大差', gap, '（≤1e-6 先算重現到）', flush=True)
        if gap > TOL_WF:
            print('⚠️ 本機重訓同 Colab 唔逐位一樣（多數係 LightGBM 版本／平台）；凍結模型照出，但要喺報告講明，或者改喺 Colab 跑呢個腳本', flush=True)

    tr = np.isfinite(y)
    start_day = ns['START_DAY']
    if not (start_day[tr].max() < np.datetime64(LIVE_FROM) - np.timedelta64(13, 'D')):
        raise SystemExit('訓練段有開始日唔夠早過上線日 14 日')
    blob, lgb_z = freeze_payload(ns, raw, y, Z, diff, names, tr, rounds, [*s['fill'], 'z_serve_edge'])
    model_back = model = json.loads(blob)
    py_z = np.array([ml_alone.score(list(row), model_back) for row in Z])
    report['python_vs_lightgbm'] = float(np.abs(py_z - lgb_z).max())
    feats = np.array([ml_alone.features(r, model_back) for r in raw.to_dict('records')], float)
    report['features_vs_alone_inputs_equal'] = bool(np.array_equal(feats, Z, equal_nan=True))
    print('純 Python 對 LightGBM 最大差', report['python_vs_lightgbm'], '；features() 同 alone_inputs() 一模一樣', report['features_vs_alone_inputs_equal'], flush=True)
    if report['python_vs_lightgbm'] > TOL_PY or not report['features_vs_alone_inputs_equal']:
        raise SystemExit('純 Python 計法同 Colab／LightGBM 對唔上：唔出模型')

    out.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(blob).hexdigest()
    if 'walk_forward' in report:
        report['walk_forward']['colab_result_sha256'] = report['colab_result_sha256']
    (out / 'tennis_ml_alone_A.json').write_bytes(blob)
    pd.DataFrame(dict(match_id=raw.match_id, date=raw.date, z_frozen=lgb_z)).to_csv(out / 'frozen_pred.csv', index=False, float_format='%.17g')
    manifest = dict(experiment='EXP-20261227-02', arm='A', file='tennis_ml_alone_A.json', sha256=sha, rounds=rounds, columns=names,
                    filled=model['filled'], tours=model['tours'], tiers=model['tiers'], train_date_from=model['train_date_from'],
                    train_date_to=model['train_date_to'], train_rows=model['train_rows'], cutoff_rule=model['cutoff_rule'],
                    lightgbm=model['lightgbm'], inputs_sha256=input_sha, colab_result_sha256=report['colab_result_sha256'],
                    engine_script_sha256=script_sha, checks={k: report[k] for k in ('python_vs_lightgbm', 'features_vs_alone_inputs_equal', 'walk_forward') if k in report})
    text = json.dumps(manifest, ensure_ascii=False, indent=1) + '\n'
    (out / 'manifest.json').write_text(text, encoding='utf-8')
    (out / 'freeze_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    if flags.get('--manifest'):
        Path(flags['--manifest']).write_text(text, encoding='utf-8')
    print('sha256', sha, '樹數', rounds, '訓練', model['train_date_from'], '至', model['train_date_to'], model['train_rows'], '行')
    print('DONE')


if __name__ == '__main__':
    sys.exit(1 if main(sys.argv[1:]) is False else 0)
