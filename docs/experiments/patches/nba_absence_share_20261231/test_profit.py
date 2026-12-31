"""EXP-20261231-01 盈利尺（judge.py profit＋profit_run.py）測試；同 main／ablation 輸出唔變。
只用標準庫＋pytest（系統 Python 3.9 行得；profit_run 嘅 pandas／numpy 只喺 run() 入面 import）。
每個「停」至少一條：一定要 SystemExit 2（或者 Stop），而且輸出冇任何表現數字。"""
import ast
import csv
import gzip
import hashlib
import json
import os
import random
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build as B  # noqa: E402
import judge as J  # noqa: E402
import judge_sealed_ref as REF  # noqa: E402
import profit_run as R  # noqa: E402

SEALED_JUDGE = 'ff7949ca71be61ee7883624ddfb58ee93b9d45472a7454ca7717df6d8a602d12'     # 記錄「封存 sha256」judge.py
PERF = re.compile(r'ROI|模型＋市場|最後係數|命中 |實中|揀邊：|分層')
DAYS = [f'2026-10-{d}' for d in range(21, 29)] + ['2026-10-30', '2026-10-31'] + [f'2026-11-{d:02d}' for d in range(4, 10)]


# ── 夾具 ────────────────────────────────────────────────────────
def write_csv(path, cols, rows):
    with open(path, 'w', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, list(cols))
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with open(path, encoding='utf-8', newline='') as fh:
        rd = csv.DictReader(fh)
        return rd.fieldnames, list(rd)


def gen_rows(days, per_day=24, seed=7):
    rng = random.Random(seed)
    base, L, exp = [], [], []
    for d in days:
        for j in range(per_day):
            m = rng.uniform(.2, .8)
            q = min(max(m + rng.uniform(-.15, .15), .1), .9)
            y = int(rng.random() < m)
            r = dict(date=d, game=f'g{d}-{j // 6}', player=100 + j, stat=J.STATS[j % 4], line=float(j % 9) + .5,
                     over=round(.95 / q, 3), under=round(.95 / (1 - q), 3), y=y)
            base.append(dict(r, m=round(m, 4)))
            L.append(dict(r, m=round(min(max(m + rng.uniform(-.05, .05), .01), .99), 4)))
            exp.append(dict(r, name=f'P{j}', reason='ok', kout=25. if j % 2 else 3.))
    d0 = days[0]
    exp += [dict(date=d0, game=f'g{d0}-0', player='', name='Nobody', stat='PTS', line=4.5, over=1.9, under=1.9, y='', reason=c, kout='')
            for c in ('冇名單', '冇名單', '冇特徵', '冇賽果')]
    return base, L, exp


ORDER = ['manifest.json', 'pred27_base.npz', 'pred27_L.npz', 'lines_base.csv', 'lines_L.csv', 'expected.csv', 'run.json']


def stamp(fx, rows=None, status='ok'):
    """模擬 runner 行完：寫 run.json（輸出 sha），再按「輸入 → manifest → 預測 → 線 → 預期 → run.json」排時間。"""
    man = json.loads((fx.folder / 'manifest.json').read_text(encoding='utf-8'))
    rec = dict(status=status, manifest_sha256=fx.sha, feat_sha256=man['files']['feat']['sha256'], rows=rows or dict(base='h', L='h'),
               n_rows=10, outputs={f: J.file_sha(fx.folder / f) for f in J.PROFIT_OUT})
    (fx.folder / 'run.json').write_text(json.dumps(rec), encoding='utf-8')
    t0 = time.time() - 10000
    for p in list(fx.paths.values()) + list(fx.ledger.glob('*.jsonl')):
        os.utime(p, (t0, t0))
    for i, f in enumerate(ORDER):
        if (fx.folder / f).exists():
            os.utime(fx.folder / f, (t0 + 100 * (i + 1),) * 2)
    fx.t0 = t0


def make_profit(tmp, days=DAYS):
    src = tmp / 'in'
    src.mkdir()
    paths = {}
    for k in J.PROFIT_DATA:
        p = src / f'{k}.bin'
        p.write_bytes(f'fake {k}'.encode())
        paths[k] = str(p)
    led = tmp / 'ledger'
    led.mkdir()
    for d in days:
        (led / f'{d}.jsonl').write_text(json.dumps({'day': d}) + '\n', encoding='utf-8')
    (led / '2026-12-05.jsonl').write_text('{}\n', encoding='utf-8')      # 12 月、留底日：唔入 manifest、唔讀
    (led / '2026-11-02.jsonl').write_text('{}\n', encoding='utf-8')
    folder = tmp / 'profit'
    sha = R.seal(folder, paths, led)
    base, L, exp = gen_rows(days)
    write_csv(folder / 'lines_base.csv', J.LINE_COLS, base)
    write_csv(folder / 'lines_L.csv', J.LINE_COLS, L)
    write_csv(folder / 'expected.csv', J.EXP_COLS, exp)
    for a in J.PROFIT_ARMS:
        (folder / f'pred27_{a}.npz').write_bytes(f'npz {a}'.encode())
    fx = SimpleNamespace(folder=folder, sha=sha, paths=paths, ledger=led)
    stamp(fx)
    return fx


@pytest.fixture
def fx(tmp_path):
    return make_profit(tmp_path)


def stop(capsys, fx, *, sha=None, argv=None):
    with pytest.raises(SystemExit) as e:
        J.profit_mode(argv if argv is not None else [str(fx.folder), sha or fx.sha])
    out = capsys.readouterr().out
    assert e.value.code == 2
    assert not PERF.search(out), out
    assert '判決' not in out
    return out


def rewrite(fx, name, fn, restamp=True):
    cols, rows = read_csv(fx.folder / name)
    write_csv(fx.folder / name, cols, fn(rows))
    if restamp:
        stamp(fx)


# ── 正常 ────────────────────────────────────────────────────────
def test_happy_path_reports_strata(fx, capsys):
    J.profit_mode([str(fx.folder), fx.sha])
    out = capsys.readouterr().out
    assert out.rstrip().splitlines()[-1] == '判決：只報（盈利尺；賠率只喺本機）'
    assert '帳本預期但冇線（逐類）：冇名單 2、冇特徵 1、冇賽果 1' in out
    assert out.count('分層（只報') == 2
    for side in ('買細', '買大'):
        for lab in ('<20', '≥20'):
            assert out.count(f'{side}×已知缺陣 {lab} 分鐘：') == 2      # 兩臂各一行


def test_manifest_skips_december_and_hold_files(fx):
    man = json.loads((fx.folder / 'manifest.json').read_text(encoding='utf-8'))
    assert set(man['ledger']) == {f'{d}.jsonl' for d in DAYS}
    assert set(man['files']) == set(J.PROFIT_DATA) | set(J.PROFIT_CODE_PATH)


# ── 停：來源雜湊 ─────────────────────────────────────────────────
def test_usage_stops(fx, capsys):
    assert '用法' in stop(capsys, fx, argv=[str(fx.folder)])


def test_wrong_manifest_sha_stops(fx, capsys):
    assert 'manifest.json sha256' in stop(capsys, fx, sha='0' * 64)


def test_manifest_edited_stops(fx, capsys):
    with open(fx.folder / 'manifest.json', 'a', encoding='utf-8') as fh:
        fh.write(' ')
    assert 'manifest.json sha256' in stop(capsys, fx)


def test_missing_manifest_stops(fx, capsys):
    (fx.folder / 'manifest.json').unlink()
    assert '冇 manifest.json' in stop(capsys, fx)


@pytest.mark.parametrize('k', J.PROFIT_DATA)
def test_input_changed_stops(fx, capsys, k):
    Path(fx.paths[k]).write_bytes(b'changed')
    assert f'{k} 嘅 sha256' in stop(capsys, fx)


def test_input_missing_stops(fx, capsys):
    Path(fx.paths['model_L']).unlink()
    assert 'model_L' in stop(capsys, fx)


def test_ledger_day_changed_stops(fx, capsys):
    with open(fx.ledger / f'{DAYS[3]}.jsonl', 'a', encoding='utf-8') as fh:
        fh.write('{"late": 1}\n')
    assert f'帳本 {DAYS[3]}.jsonl sha256' in stop(capsys, fx)


def test_ledger_extra_or_missing_day_stops(fx, capsys):
    (fx.ledger / '2026-11-10.jsonl').write_text('{}\n', encoding='utf-8')
    assert '逐日檔同 manifest 唔夾' in stop(capsys, fx)
    (fx.ledger / '2026-11-10.jsonl').unlink()
    (fx.ledger / f'{DAYS[0]}.jsonl').unlink()
    assert '逐日檔同 manifest 唔夾' in stop(capsys, fx)


def test_ledger_bad_name_stops(fx, capsys):
    (fx.ledger / '2026-11-5.jsonl').write_text('{}\n', encoding='utf-8')
    assert '檔名' in stop(capsys, fx)


# ── 停：缺臂、run.json、舊輸出 ───────────────────────────────────
@pytest.mark.parametrize('f', ['lines_L.csv', 'lines_base.csv'])
def test_missing_arm_stops(fx, capsys, f):
    (fx.folder / f).unlink()
    assert 'lines 臂唔啱' in stop(capsys, fx)


def test_extra_arm_stops(fx, capsys):
    shutil.copyfile(fx.folder / 'lines_L.csv', fx.folder / 'lines_L1.csv')
    assert 'lines 臂唔啱' in stop(capsys, fx)


@pytest.mark.parametrize('f', ['pred27_L.npz', 'pred27_base.npz', 'expected.csv', 'run.json'])
def test_missing_output_stops(fx, capsys, f):
    (fx.folder / f).unlink()
    assert f'缺 {f}' in stop(capsys, fx)


def test_output_changed_after_run_stops(fx, capsys):
    with open(fx.folder / 'lines_L.csv', 'a', encoding='utf-8') as fh:
        fh.write('\n')
    assert 'run.json 記錄唔夾' in stop(capsys, fx)


@pytest.mark.parametrize('kw', [dict(rows=dict(base='a', L='b')), dict(status='failed')])
def test_run_record_not_ok_stops(fx, capsys, kw):
    stamp(fx, **kw)
    assert 'run.json 唔係' in stop(capsys, fx)


def test_run_record_other_manifest_stops(fx, capsys):
    rec = json.loads((fx.folder / 'run.json').read_text(encoding='utf-8'))
    rec['manifest_sha256'] = '1' * 64
    (fx.folder / 'run.json').write_text(json.dumps(rec), encoding='utf-8')
    assert 'run.json 唔係' in stop(capsys, fx)


def test_output_older_than_input_stops(fx, capsys):
    os.utime(fx.folder / 'lines_base.csv', (fx.t0 - 50,) * 2)
    assert '舊過輸入' in stop(capsys, fx)


def test_input_touched_after_run_stops(fx, capsys):
    t = time.time()
    os.utime(fx.paths['feat'], (t, t))                                   # 內容冇變但喺輸出之後改過
    assert '舊過輸入' in stop(capsys, fx)


def test_lines_older_than_pred_stops(fx, capsys):
    os.utime(fx.folder / 'lines_L.csv', (fx.t0 + 250,) * 2)              # 夾喺 pred27_base（200）同 pred27_L（300）之間
    assert 'lines_L.csv 舊過 pred27_L.npz' in stop(capsys, fx)


# ── 停：12 月、留底日、窗前、壞線 ─────────────────────────────────
@pytest.mark.parametrize('d,msg', [('2026-12-01', '12 月'), ('2026-11-01', '留底日'), ('2026-10-29', '留底日'), ('2026-10-20', '窗前')])
@pytest.mark.parametrize('name', ['lines_base.csv', 'lines_L.csv', 'expected.csv'])
def test_out_of_window_line_stops(fx, capsys, d, msg, name):
    rewrite(fx, name, lambda rows: rows + [dict(rows[0], date=d)])
    assert msg in stop(capsys, fx)


def test_december_missing_row_in_expected_stops(fx, capsys):
    rewrite(fx, 'expected.csv', lambda rows: rows + [dict(rows[-1], date='2026-12-02')])
    assert '12 月' in stop(capsys, fx)


def test_non_half_line_stops(fx, capsys):
    rewrite(fx, 'lines_base.csv', lambda rows: [dict(rows[0], line='11.0')] + rows[1:])
    assert '.5' in stop(capsys, fx)


def test_duplicate_line_stops(fx, capsys):
    rewrite(fx, 'lines_L.csv', lambda rows: rows + [rows[0]])
    assert '重複線' in stop(capsys, fx)


# ── 停：預期線集合 ───────────────────────────────────────────────
@pytest.mark.parametrize('reason', ['撞名（同日同名多過一個）', '有結算但對唔到球員', ''])
def test_disallowed_missing_reason_stops(fx, capsys, reason):
    rewrite(fx, 'expected.csv', lambda rows: rows + [dict(rows[-1], reason=reason)])
    assert '唔准嘅漏線類別' in stop(capsys, fx)


def test_one_arm_missing_line_stops(fx, capsys):
    rewrite(fx, 'lines_L.csv', lambda rows: rows[:-1])                   # 一臂寫漏最後一行
    assert '線集合唔一樣' in stop(capsys, fx)


def test_both_arms_missing_same_line_stops(fx, capsys):
    """兩臂一樣都唔當齊：同時漏同一條線，帳本預期有 → 停。"""
    rewrite(fx, 'lines_base.csv', lambda rows: rows[:-1], restamp=False)
    rewrite(fx, 'lines_L.csv', lambda rows: rows[:-1])
    out = stop(capsys, fx)
    assert '線集合唔一樣' in out and '漏 1、多 0' in out


def test_both_arms_extra_line_stops(fx, capsys):
    extra = lambda rows: rows + [dict(rows[0], player='999')]           # noqa: E731
    rewrite(fx, 'lines_base.csv', extra, restamp=False)
    rewrite(fx, 'lines_L.csv', extra)
    assert '漏 0、多 1' in stop(capsys, fx)


@pytest.mark.parametrize('col,val', [('y', None), ('over', '9.9')])
def test_value_differs_from_ledger_stops(fx, capsys, col, val):
    def flip(rows):
        r = dict(rows[0])
        r[col] = val if val is not None else str(1 - int(r['y']))
        return [r] + rows[1:]
    rewrite(fx, 'lines_base.csv', flip, restamp=False)
    rewrite(fx, 'lines_L.csv', flip)
    assert '價或者結果同帳本唔一樣' in stop(capsys, fx)


def test_too_few_days_stops(tmp_path, capsys):
    fx = make_profit(tmp_path, days=DAYS[:8])
    assert '日子唔夠' in stop(capsys, fx)


def test_compute_error_prints_no_numbers(fx, capsys, monkeypatch):
    real, n = J.fit, [0]

    def bad(X, y):
        n[0] += 1
        if n[0] > 8:                                                     # 市場同 base 已經計完、放咗入暫存先爆
            raise ZeroDivisionError('test')
        return real(X, y)
    monkeypatch.setattr(J, 'fit', bad)
    assert '計算出錯' in stop(capsys, fx)


# ── runner：純 Python 部分 ───────────────────────────────────────
def price(**kw):
    return dict(dict(row_type='price_obs', price_source='ou_two_way', side='over', price=1.9, complement_price=2.0, game_tag='G1',
                     player='A', market='pts'), **kw)


def test_quotes_use_ou_line_and_first_snapshot():
    rows = [dict(row_type='model_obs', snapshot_role='production', odds_captured_at='2026-11-04T10:00', recorded_at='2026-11-04T10:01',
                 game_tag='G1', snapshot_id='s2', player='A', market='pts', line=11),
            dict(row_type='model_obs', snapshot_role='production', odds_captured_at='2026-11-04T08:00', recorded_at='2026-11-04T08:01',
                 game_tag='G1', snapshot_id='s1', player='A', market='pts', line=11),
            price(captured_at='2026-11-04T07:00', ou_line=10.5, line=11),                 # 帳本 line 向上取整；真線係 ou_line
            price(captured_at='2026-11-04T09:00', ou_line=12.5, line=13),                 # 快照之後：唔用
            price(captured_at='2026-11-04T07:30', ou_line=20.5, line=21, post_tip=True),  # 開波後：剔
            dict(row_type='model_obs', snapshot_role='production', odds_captured_at='x', recorded_at='y', game_tag='G2')]
    cands, act, nosnap = R.quotes_for_day(rows)
    assert cands == [('G1', 'A', 'pts', 10.5, 1.9, 2.0)] and nosnap == 1


def test_quote_without_ou_line_stops():
    rows = [dict(row_type='model_obs', snapshot_role='production', odds_captured_at='t', recorded_at='t', game_tag='G1'),
            price(captured_at='t', line=11)]
    with pytest.raises(R.Stop, match='ou_line'):
        R.quotes_for_day(rows)


def test_classify_categories():
    day, us = '2026-11-05', '2026-11-04'

    def st(p):
        return dict(PTS=p, REB=5, AST=3, FG3M=1)
    who = {(us, 'alpha'): [(1, 10, st(20))], (us, 'beta'): [(2, 10, st(8))], (us, 'gamma'): [(3, 20, st(8))],
           (us, 'dup'): [(4, 10, st(1)), (5, 10, st(1))], (us, 'delta'): [(6, 10, st(30))]}
    c = [('G', 'Alpha', 'pts', 10.5, 1.9, 1.9), ('G', 'Alpha', 'pts', 10.5, 2.0, 1.8), ('G', 'Beta', 'pts', 4.5, 1.9, 1.9),
         ('G', 'Gamma', 'pts', 4.5, 1.9, 1.9), ('G', 'Dup', 'pts', 4.5, 1.9, 1.9), ('G', 'Ghost', 'pts', 4.5, 1.9, 1.9),
         ('G', 'Zed', 'pts', 4.5, 1.9, 1.9), ('G', 'Delta', 'pts', 4.5, 1.9, 1.9), ('G', 'Alpha', 'pra', 30.5, 1.9, 1.9),
         ('G', 'Alpha', 'reb', 5.0, 1.9, 1.9), ('G', 'Alpha', 'ast', 2.5, 1.0, 1.9)]
    act = {('G', 'alpha', 'pts'): (9, 'loss'), ('G', 'ghost', 'pts'): (5, 'win'), ('G', 'delta', 'pts'): (None, 'void')}
    ok, miss, skip = R.classify(day, c, act, who, {(us, 10)}, {(us, 1), (us, 6)}, lambda u, t, p: 7.)
    assert [(r['player'], r['y'], r['over'], r['kout']) for r in ok] == [(1, 0, 1.9, 7.)]     # 結算 9 蓋 box 20；同線第一份為準
    assert sorted(r['reason'] for r in miss) == sorted(['冇特徵', '冇名單', '撞名（同日同名多過一個）', '有結算但對唔到球員', '冇賽果', '冇賽果'])
    assert skip == Counter({'唔識嘅項目': 1, '唔係 .5 線': 1, '壞價': 1})
    with pytest.raises(R.Stop, match='冇 21:00 名單'):
        R.classify(day, c, act, who, {(us, 10)}, {(us, 1), (us, 3)}, lambda u, t, p: 0.)


def test_known_out_uses_2100_list_and_prior_games_only():
    us = '2026-11-01'

    def run_of(lo, hi, team, m):
        return [(f'2026-10-{d:02d}', team, m) for d in range(lo, hi)]
    apps = {2: run_of(21, 26, 10, 25.) + [(us, 10, 40.), ('2026-11-02', 10, 48.)],   # 今日同之後嘅上陣唔計；今日其實有打都照計（名單 Out）
            3: run_of(21, 26, 10, 30.),                                              # DTD：唔計
            4: run_of(21, 23, 10, 30.),                                              # 得 2 次：唔係主力
            5: run_of(21, 25, 10, 30.) + [('2026-10-28', 20, 30.)],                  # 轉咗會
            6: run_of(21, 26, 10, 11.),                                              # 平均 < 12 分鐘
            1: run_of(21, 26, 10, 35.),                                              # 本人
            8: run_of(21, 26, 10, 30.),                                              # 冇列：今場就算缺陣都唔計（唔用賽後）
            9: run_of(1, 3, 10, 50.) + run_of(3, 13, 10, 20.)}                       # 最近 10 次平均 20
    status = {1: 'Out', 2: 'Out', 3: 'DTD', 4: 'Out', 5: 'Out', 6: 'Out', 8: 'none', 9: 'Out'}
    assert R.known_out(us, 10, 1, status, apps) == pytest.approx(45.)


def test_box_index_filters():
    recs = [('2026-10-21', 1, 'A B', 10, 30, 10, 5, 3, 1, 2), ('2026-10-21', 2, 'C', 10, 0, 0, 0, 0, 0, 2),
            ('2026-10-15', 1, 'A B', 10, 20, 0, 0, 0, 0, 1), ('2026-11-30', 1, 'A B', 10, 20, 0, 0, 0, 0, 2)]
    who, apps = R.box_index(recs, '2026-10-20', '2026-11-30')
    assert list(who) == [('2026-10-21', 'ab')] and who['2026-10-21', 'ab'][0][2]['PTS'] == 10
    assert apps == {1: [('2026-10-21', 10, 30.), ('2026-11-30', 10, 20.)]}           # 季前賽同 0 分鐘唔計


def test_model_columns_swapped_stops():
    base = ['z_a', 'z_b']
    R.check_models(base, base + B.L_COLS)
    for b, l in ((base + B.L_COLS, base), (base, base + B.L_COLS[:-1]), (base, ['z_c'] + B.L_COLS)):
        with pytest.raises(R.Stop):
            R.check_models(b, l)


def test_feat_must_be_real_list_table():
    ids = [('2026-11-04', 10, 1, 7), ('2026-11-04', 10, 1, 8)]
    R.check_feat(ids, {('2026-11-04', 10)})
    with pytest.raises(R.Stop, match='冇 21:00 名單'):
        R.check_feat(ids + [('2026-11-05', 20, 2, 9)], {('2026-11-04', 10)})
    with pytest.raises(R.Stop, match='重複'):
        R.check_feat(ids + [ids[0]], {('2026-11-04', 10)})
    with pytest.raises(R.Stop):
        R.check_feat([], set())


def test_pred_rows_must_match_feat():
    want = [('2026-11-04', 1, 7), ('2026-11-04', 1, 8)]
    R.check_pred('L', want, list(want))
    for got in (want[:1], want[::-1], [want[0], ('2026-11-04', 1, 9)]):
        with pytest.raises(R.Stop):
            R.check_pred('L', want, got)
    assert R.rows_digest(want) == R.rows_digest(list(want)) != R.rows_digest(want[::-1])


def test_failed_step_stops(tmp_path):
    bad = tmp_path / 'bad.py'
    bad.write_text('import sys; print("x"); sys.exit(3)\n', encoding='utf-8')
    with pytest.raises(R.Stop, match='退出碼 3'):
        R.run_step([sys.executable, bad], tmp_path / 'bad.log')
    assert (tmp_path / 'bad.log').read_text(encoding='utf-8').strip() == 'x'


def test_run_needs_fresh_folder(fx):
    with pytest.raises(R.Stop, match='舊輸出'):
        R.fresh(fx.folder)


def test_seal_refuses_used_folder(fx):
    with pytest.raises(R.Stop):
        R.seal(fx.folder, fx.paths, fx.ledger)


def test_runner_cli_stop_exits_nonzero(fx, capsys):
    with pytest.raises(SystemExit) as e:
        R.main(['run', str(fx.folder), '0' * 64])
    assert e.value.code == 2


# ── main／ablation：程式同輸出同封存版逐字一樣 ──────────────────────
def test_reference_copy_is_sealed_judge():
    """judge_sealed_ref.py = 封存版 judge.py（記錄「封存 sha256」ff7949ca…）。呢條紅 = 副本唔係逐字封存版，下面兩條唔可信。"""
    assert J.file_sha(HERE / 'judge_sealed_ref.py') == SEALED_JUDGE


def named(path):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    out = {}
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out[n.name] = ast.dump(n)
        elif isinstance(n, ast.Assign):
            out[ast.dump(n.targets[0])] = ast.dump(n)
        elif isinstance(n, ast.If):
            out['__main__'] = ast.dump(n)
    return ast.get_docstring(tree), out


def test_main_and_ablation_code_unchanged():
    doc0, ref = named(HERE / 'judge_sealed_ref.py')
    doc1, new = named(HERE / 'judge.py')
    assert doc0 == doc1                                                  # 用法錯會印 __doc__
    for k, v in ref.items():
        if k != 'profit_mode':
            assert new.get(k) == v, k


def write_pred(path, arms, n=3):
    cols = ['game_id', 'date', 'player_id', 'season', 'stat', 'y', 'MIN', 'l0', 'l1', 'l2', *J.FLAGS]
    cols += [f'{k}_{a}' for a in arms for k in ('p0', 'p1', 'p2', 'mu', 'nll', 'em')]
    with gzip.open(path, 'wt', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        for T in range(2022, 2027):
            for g in range(n):
                flags = {f: str((g + i) % 2) for i, f in enumerate(J.FLAGS)}
                for s in J.STATS:
                    def u(tag):
                        return int(hashlib.sha256(f'{T}|{g}|{s}|{tag}'.encode()).hexdigest()[:8], 16) / 2 ** 32
                    r = dict(game_id=str(T * 10 + g), date=f'{T}-01-{3 * g + 1:02d}', player_id=str(5 + g), season=str(T), stat=s,
                             y=str(int(u('y') * 15)), MIN=str(20 + g), l0='4', l1='8', l2='12', **flags)
                    for a in arms:
                        for j in range(3):
                            r[f'p{j}_{a}'] = f'{u(a + str(j)):.4f}'
                        r[f'mu_{a}'], r[f'nll_{a}'], r[f'em_{a}'] = f'{15 * u(a + "mu"):.3f}', f'{1 + u(a + "nll"):.4f}', f'{20 + 10 * u(a + "em"):.3f}'
                    w.writerow(r)


@pytest.mark.parametrize('mode', ['main', 'main_smoke', 'main_bad', 'ablation', 'ablation_p1', 'ablation_bad'])
def test_main_ablation_output_unchanged(tmp_path, capsys, monkeypatch, mode):
    p1, p2, s1, s2 = tmp_path / 'p1.csv.gz', tmp_path / 'p2.csv.gz', tmp_path / 's1.json', tmp_path / 's2.json'
    write_pred(p1, J.P1_ARMS)
    write_pred(p2, J.P2_ARMS)
    s1.write_text(json.dumps(dict(part='p1', device='cpu', xgboost='2.0.3', seconds=1800)), encoding='utf-8')
    s2.write_text(json.dumps(dict(part='p2', device='cpu', xgboost='2.0.3', seconds=3600)), encoding='utf-8')
    fn, argv = dict(main=('main_mode', [p1, s1]), main_smoke=('main_mode', [p1, s1, '--smoke']), main_bad=('main_mode', [p1, s2]),
                    ablation=('ablation_mode', [p2, s2]), ablation_p1=('ablation_mode', [p2, s2, p1, s1]),
                    ablation_bad=('ablation_mode', [p2, s2, p1, s2]))[mode]
    outs = []
    for mod in (REF, J):
        monkeypatch.setattr(mod, 'EXPECT', {T: 3 for T in range(2022, 2027)})
        code = None
        try:
            getattr(mod, fn)([str(x) for x in argv])
        except SystemExit as e:
            code = e.code
        outs.append((code, capsys.readouterr().out))
    assert outs[0] == outs[1]
    assert outs[0][1].strip()
    assert (outs[0][0] == 2) == mode.endswith('_bad')


def test_real_list_features_recomputed_from_same_list(monkeypatch):
    import pandas as pd
    row = dict(game_id=1, date='2026-11-04', team_id=10, player_id=7, **{c: 0.0 for c in B.L_COLS})
    monkeypatch.setattr(B, 'load', lambda *a: pd.DataFrame())
    monkeypatch.setattr(B, 'to_days', lambda f: [])
    def built(days, year, keys, real):
        x = dict(row)
        x['z_minutes_lvac'] = 26.037 if real[('2026-11-04', 10)][8] == 'Out' else 14.062
        return [x]
    monkeypatch.setattr(B, 'run', built)
    row['z_minutes_lvac'] = 26.037
    frame = pd.DataFrame([row])
    R.check_list_features(frame, {('2026-11-04', 10): {8: 'Out'}}, '/x/player/player_box_2027.parquet')
    with pytest.raises(R.Stop, match='名單'):
        R.check_list_features(frame, {('2026-11-04', 10): {8: 'none'}}, '/x/player/player_box_2027.parquet')


@pytest.mark.parametrize('name', sorted(R.SOURCES))
def test_run_stops_on_unverified_source(name):
    files = {k: {'sha256': v} for k, v in R.SOURCES.items()}
    R.check_sources(files)
    files[name] = {'sha256': '0' * 64}
    with pytest.raises(R.Stop):
        R.check_sources(files)


def test_run_checks_sources_before_reading_models():
    import inspect
    body = inspect.getsource(R.run)
    assert body.index('check_sources(') < body.index('pickle.load')


def test_runner_executes_and_seals_outputs(tmp_path, monkeypatch):
    import pickle
    import numpy as np
    import pandas as pd
    src = tmp_path / 'src'
    (src / 'player').mkdir(parents=True)
    box = src / 'player' / 'player_box_2027.parquet'
    box.write_bytes(b'box')
    listing = src / 'list.csv'
    write_csv(listing, ['date_us', 'team_id', 'athlete_id', 'status21'], [dict(date_us='2026-11-04', team_id=10, athlete_id=7, status21='none')])
    feat = src / 'feat.csv'
    row = dict(game_id=1, date='2026-11-04', team_id=10, player_id=7, **{c: 0. for c in B.L_COLS})
    write_csv(feat, row.keys(), [row])
    models = {}
    for arm, cols in [('base', ['z_a']), ('L', ['z_a'] + B.L_COLS)]:
        models[arm] = src / (arm + '.pkl')
        models[arm].write_bytes(pickle.dumps({'columns': cols}))
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    (ledger / '2026-11-05.jsonl').write_text('{}\n')
    folder = tmp_path / 'out'
    sha = R.seal(folder, dict(list=listing, feat=feat, model_base=models['base'], model_L=models['L'], player_box=box), ledger)
    monkeypatch.setattr(R, 'SOURCES', {k: J.file_sha(p) for k, p in dict(list=listing, feat=feat, model_base=models['base'], model_L=models['L']).items()})
    monkeypatch.setattr(B, 'load', lambda *a: pd.DataFrame())
    monkeypatch.setattr(B, 'to_days', lambda f: [])
    monkeypatch.setattr(B, 'run', lambda days, year, keys, real: [row])
    monkeypatch.setattr(pd, 'read_parquet', lambda *a, **kw: pd.DataFrame(columns=R.BOX_COLS))
    def step(cmd, log):
        Path(log).write_text('ok')
        if 'predict_py' in str(cmd[1]) or Path(cmd[1]).name == 'predict.py':
            np.savez(cmd[-1], date=np.array(['2026-11-04']), game_id=np.array([1]), player_id=np.array([7]))
        else:
            Path(cmd[-2]).write_text('lines\n')
    monkeypatch.setattr(R, 'run_step', step)
    monkeypatch.setattr(R, 'classify', lambda *a: ([dict(date='2026-11-05', game='g', player=7, name='A', stat='PTS', line=1.5, over=1.9, under=1.9, y=1, reason='ok', kout=0.)], [], Counter()))
    R.run(folder, sha)
    rec = json.loads((folder / 'run.json').read_text())
    assert rec['status'] == 'ok' and rec['rows']['base'] == rec['rows']['L']
    assert all(rec['outputs'][f] == J.file_sha(folder / f) for f in J.PROFIT_OUT)
    with pytest.raises(R.Stop, match='舊輸出'):
        R.run(folder, sha)


def test_invalid_and_duplicate_list_stop(tmp_path):
    p = tmp_path / 'list.csv'
    cols = ['date_us', 'team_id', 'athlete_id', 'status21']
    row = dict(date_us='2026-11-04', team_id=10, athlete_id=7, status21='bad')
    write_csv(p, cols, [row])
    with pytest.raises(R.Stop, match='狀態'):
        R.read_list(p)
    row['status21'] = 'Out'
    write_csv(p, cols, [row, row])
    with pytest.raises(R.Stop, match='多過一行'):
        R.read_list(p)


def test_profit_probability_out_of_range_stops(fx, capsys):
    rewrite(fx, 'lines_base.csv', lambda rows: [dict(rows[0], m='1.1')] + rows[1:])
    assert '機率越界' in stop(capsys, fx)


def test_empty_expected_stops(fx, capsys):
    rewrite(fx, 'expected.csv', lambda rows: [])
    assert '預期線係零' in stop(capsys, fx)
