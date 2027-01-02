"""合成資料小測試（唔讀任何真帳本）。/usr/bin/python3 -m pytest -q -p no:cacheprovider <呢個檔>"""
import csv
import json
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decorr as D  # noqa: E402

DAYS = [f'2026-11-{d:02d}' for d in range(5, 21)]           # 16 日，全部唔係留底日


def rows_for(days=DAYS, per_day=30, seed=1):
    rng = random.Random(seed)
    out = []
    for d in days:
        for j in range(per_day):
            q = rng.uniform(.3, .7)
            out.append(dict(date=d, game=f'G{j // 10}', player=f'P{j}', stat='PTS', line='10.5',
                            over=f'{1 / (q * 1.05):.3f}', under=f'{1 / ((1 - q) * 1.05):.3f}',
                            m=f'{D.sg(D.lg(q) + rng.gauss(0, .4)):.4f}', y=str(int(rng.random() < q)), p_final=''))
    return out


def write(tmp_path, rows, name='lines.csv'):
    path = tmp_path / name
    with open(path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, list(D.COLS) + ['p_final'])
        w.writeheader()
        w.writerows(rows)
    return str(path)


def test_devig():
    assert D.devig(2.0, 2.0) == pytest.approx(.5)
    assert D.devig(1.8, 2.1) == pytest.approx((1 / 1.8) / (1 / 1.8 + 1 / 2.1))


def test_excluded_days_both_calendars():
    d, got = date(2026, 10, 21), set()
    while d <= date(2026, 11, 30):
        if D.excluded(d.isoformat()):
            got.add(d.isoformat())
        d += timedelta(days=1)
    assert got == {'2026-10-29', '2026-10-30', '2026-11-01', '2026-11-02', '2026-11-03', '2026-11-04'}


@pytest.mark.parametrize('day', ['2026-12-01', '2026-10-20', '2027-01-01'])
def test_outside_window_stops(tmp_path, day):
    rows = rows_for()
    rows.append(dict(rows[0], date=day, player='X'))
    with pytest.raises(D.Stop, match='窗外'):
        D.load(write(tmp_path, rows))


def test_holdout_dropped_before_other_checks(tmp_path):
    rows = rows_for()
    # 留底日嗰行連 y 都係壞嘅：應該喺核其他欄之前剔走，唔會停
    rows += [dict(rows[0], date=d, y='?') for d in ('2026-10-30', '2026-11-04', '2026-11-01')]
    got, dropped = D.load(write(tmp_path, rows))
    assert dict(dropped) == {'2026-10-30': 1, '2026-11-04': 1, '2026-11-01': 1}
    assert len(got) == len(DAYS) * 30


@pytest.mark.parametrize('field,value,msg', [
    ('y', '', '缺值'), ('m', 'nan', '有限數'), ('over', '1.0', '價唔啱'), ('line', '10', '.5 線'),
    ('stat', 'BLK', '項目'), ('y', '2', '0／1'), ('date', '2026/11/05', '日期'),
])
def test_bad_values_stop(tmp_path, field, value, msg):
    rows = rows_for()
    rows[5] = dict(rows[5], **{field: value})
    with pytest.raises(D.Stop, match=msg):
        D.load(write(tmp_path, rows))


def test_duplicate_key_stops(tmp_path):
    rows = rows_for()
    rows.append(dict(rows[3]))
    with pytest.raises(D.Stop, match='重複鍵'):
        D.load(write(tmp_path, rows))
    rows = rows_for()
    rows.append(dict(rows[3], game='OTHER'))                  # 同日同人同項同線，兩場
    with pytest.raises(D.Stop, match='重複鍵'):
        D.load(write(tmp_path, rows))


def test_loss_identity():
    rng = random.Random(2)
    for _ in range(200):
        t, q, r, g = rng.random(), rng.random(), rng.randint(0, 1), rng.choice(D.GAMMAS)
        rt = r - g / 2 * (q - r)
        assert (t - r) ** 2 + g * (t - r) * (q - r) == pytest.approx((t - rt) ** 2 - g * g * (q - r) ** 2 / 4)


def test_gamma0_fit_recovers_calibration():
    rng = random.Random(3)
    xs = [rng.gauss(0, 1) for _ in range(4000)]
    ys = [int(rng.random() < D.sg(.3 + .7 * x)) for x in xs]
    a, b = D.fit_layer(xs, [.5] * len(xs), ys, 0.0)
    assert a == pytest.approx(.3, abs=.15) and b == pytest.approx(.7, abs=.15)


def test_gamma_changes_fit():
    rng = random.Random(4)
    xs = [rng.gauss(0, 1) for _ in range(2000)]
    qs = [D.sg(x + rng.gauss(0, .5)) for x in xs]
    ys = [int(rng.random() < D.sg(x)) for x in xs]
    assert D.fit_layer(xs, qs, ys, 0.0) != pytest.approx(D.fit_layer(xs, qs, ys, 1.0), abs=1e-3)


def test_forward_uses_only_earlier_days(tmp_path):
    rows, _ = D.load(write(tmp_path, rows_for()))
    ys = [r['y'] for r in rows]
    judged, idx, T, _ = D.forward(rows, ys)
    last = judged[-1]
    ys2 = [1 - y if rows[i]['d'] == last else y for i, y in enumerate(ys)]
    _, _, T2, _ = D.forward(rows, ys2)
    for g in D.ARMS:
        assert [T[g][i] for i in idx[last]] == [T2[g][i] for i in idx[last]]
    ys3 = [1 - y if rows[i]['d'] == judged[0] else y for i, y in enumerate(ys)]
    _, _, T3, _ = D.forward(rows, ys3)
    assert [T[0.0][i] for i in idx[last]] != [T3[0.0][i] for i in idx[last]]


def test_pick_one_per_player_game():
    rows = [dict(g='G', pl='A', o=2.5, u=1.5), dict(g='G', pl='A', o=3.0, u=1.4), dict(g='G', pl='B', o=1.9, u=1.9)]
    t = [.5, .5, .5]
    bets = D.pick(rows, [0, 1, 2], t)
    assert bets == [(1, 1, 3.0)]                               # A 揀 EV 最高嗰條；B EV < 2% 唔落


def test_power_never_uses_real_outcomes(tmp_path):
    base = rows_for()
    flipped = [dict(r, y=str(1 - int(r['y']))) for r in base]
    r1, d1 = D.load(write(tmp_path, base, 'a.csv'))
    r2, d2 = D.load(write(tmp_path, flipped, 'b.csv'))
    a, b = D.power(r1, 3), D.power(r2, 3)
    assert a == b
    for g in D.GAMMAS:
        assert tuple(a[g]) == D.POWER_KEYS                     # 只有 SE、功效、零注次數
    # 輸入 sha256 行（檔唔同）以外，文字輸出一模一樣；呢度兩邊傳同一個 sha，所以成份輸出要相同
    assert D.power_text(r1, d1, 'x', 3)[0] == D.power_text(r2, d2, 'x', 3)[0]


SHA_X = 'ab' * 32
_HD = r"'2026-(?:10-29|10-30|11-01|11-02|11-03|11-04)': \d+"   # 只准留底日做 key、行數做值
POWER_LINE_RE = [
    r'輸入 sha256 [0-9a-f]{64}',
    r'\d+ 條線、\d+ 日（判決日 \d+，頭 10 日只擬合）；剔留底日 \{(?:' + _HD + '(?:, ' + _HD + r')*)?\}',
    r'模擬 \d+ 次（y ~ 去水市場），seed 20270102；家族 z = 2\.241（兩個 γ，97\.5% 雙邊）',
    re.escape(D.CONTAM),
    r'γ=(0\.5|1) 對 γ=0：每注回報差 SE (inf|\d+\.\d{4})(（統計量退化，功效當 0）)?，偵測 \+5% 功效 \d+\.\d%；'
    r'兩模型 log-loss 差 SE (inf|\d+\.\d{5})(（統計量退化，功效當 0）)?，偵測 ±0\.0005 功效 \d+\.\d%(；\d+ 次模擬有臂零注)?',
    r'建議：(停（每注回報差功效最高 \d+\.\d% < 50%），唔跑 judge；退出碼 3|可以跑 judge（每注回報差功效最高 \d+\.\d%）)',
]


def test_power_text_only_whitelisted_lines(tmp_path):
    base = rows_for()
    base += [dict(base[0], date=d) for d in ('2026-10-30', '2026-11-04')]   # 令剔留底日嗰欄唔係空
    rows, dropped = D.load(write(tmp_path, base))
    text, _ = D.power_text(rows, dropped, SHA_X, 3)
    assert len(text) == 7 and text[-1].startswith('建議：')
    assert "{'2026-10-30': 1, '2026-11-04': 1}" in text[1]

    def ok(line):
        return any(re.fullmatch(p, line) for p in POWER_LINE_RE)

    for line in text:                                          # 每行都要完全符合白名單格式
        assert ok(line), line
    # 反證：多咗任何數字都會唔過
    head = text[1].split('；剔留底日')[0] + '；剔留底日 '
    bad = [line + ' 123' for line in text] + [
        text[0] + '0', text[0][:-2] + ' 平均注數 123',
        head + '{平均注數: 123}', head + "{'平均注數': 123}",
        text[1].replace('{', "{'平均注數': 123, "), text[1].replace('}', ", '2026-11-05': 123}"),
    ]
    for line in bad:
        assert not ok(line), line


def test_zero_variance_is_not_full_power(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(D, 'diffs', lambda S: {g: (0.0, 0.0) for g in D.GAMMAS})   # 三臂永遠揀同一注
    path = write(tmp_path, rows_for())
    rows, _ = D.load(path)
    res = D.power(rows, 3)
    for g in D.GAMMAS:
        assert res[g]['power_roi'] == 0.0 and res[g]['power_ll'] == 0.0
    assert D.main(['power', '--lines', path, '--sims', '20']) == 3
    out = capsys.readouterr().out.splitlines()
    assert '統計量退化' in out[4] and out[-1].startswith('建議：停')


def write_ledger(tmp_path, no_snap=(), no_price=(), no_day=None):
    """G0 每日只有快照之後嘅報價（較後報價）；G1、G2 有快照前報價。no_* 用嚟整缺證據。
    另加一個壞嘅 12 月檔，證明窗外唔讀。"""
    led = tmp_path / 'ledger'
    led.mkdir()
    for d in DAYS:
        if d == no_day:
            continue
        recs = [dict(row_type='model_obs', snapshot_role='production', game_tag=g, recorded_at=f'{d}T10:01:00Z',
                     odds_captured_at=f'{d}T10:00:00Z', snapshot_id='s', player='A', market='pts', line=10)
                for g in ('G0', 'G1', 'G2') if g not in no_snap]
        recs += [dict(row_type='price_obs', price_source='ou_two_way', side='over', price=1.9, complement_price=1.9,
                      game_tag=g, captured_at=f'{d}T{h}', player='A', market='pts', ou_line=10.5)
                 for g, h in (('G0', '19:30:00Z'), ('G1', '09:00:00Z'), ('G1', '19:30:00Z'), ('G2', '09:00:00Z'))
                 if g not in no_price]
        recs.append(dict(row_type='settlement', game_tag='G0', player='A', market='pts', actual=3, outcome='under'))
        (led / f'{d}.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in recs), encoding='utf-8')
    (led / '2026-12-05.jsonl').write_text('唔係 JSON\n', encoding='utf-8')
    return str(led)


NEED = {(d, g) for d in DAYS for g in ('G0', 'G1', 'G2')}      # rows_for() 嘅場


def test_late_games(tmp_path):
    late, n = D.late_games(write_ledger(tmp_path), NEED)
    assert late == {(d, 'G0') for d in DAYS} and n == len(DAYS)


@pytest.mark.parametrize('kw', [dict(no_day=DAYS[3]), dict(no_snap=('G2',)), dict(no_price=('G2',))])
def test_missing_evidence_stops(tmp_path, kw, capsys):
    led = write_ledger(tmp_path, **kw)
    with pytest.raises(D.Stop, match='證據'):
        D.late_games(led, NEED)
    assert D.main(['judge', '--lines', write(tmp_path, rows_for()), '--ledger', led]) == 2
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1 and out[0].startswith('停：') and '證據' in out[0]


def test_judge_runs(tmp_path):
    rows, dropped = D.load(write(tmp_path, rows_for()))
    text, verdicts = D.judge_text(rows, dropped, 'x', write_ledger(tmp_path))
    assert text[-1].startswith('判決：') and set(verdicts) == set(D.GAMMAS)
    assert text[1] == D.CONTAM
    sens = [x for x in text if x.startswith('敏感度')]
    assert len(sens) == 1 and f'剔走 {len(DAYS)} 場' in sens[0] and f'（{len(DAYS) * 10} 條線，其中判決日 {6 * 10} 條' in sens[0]
    assert any(x.startswith('  敏感度 γ=') for x in text)
    assert not any('→' in x for x in text if x.startswith('  敏感度'))   # 敏感度唔出判決


def test_main_stop_exit_code(tmp_path, capsys):
    rows = rows_for()
    rows.append(dict(rows[0], date='2026-12-05', player='Z'))
    assert D.main(['judge', '--lines', write(tmp_path, rows), '--ledger', str(tmp_path)]) == 2
    assert capsys.readouterr().out.startswith('停：')


def test_main_io_and_field_errors_exit_2(tmp_path, capsys):
    assert D.main(['power', '--lines', str(tmp_path / 'missing.csv')]) == 2        # FileNotFoundError
    led = tmp_path / 'bad'
    led.mkdir()
    rec = dict(row_type='model_obs', snapshot_role='production', recorded_at='t', odds_captured_at='t')  # 缺 game_tag
    (led / f'{DAYS[0]}.jsonl').write_text(json.dumps(rec) + '\n', encoding='utf-8')
    assert D.main(['judge', '--lines', write(tmp_path, rows_for()), '--ledger', str(led)]) == 2   # KeyError
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2 and out[0].startswith('停：FileNotFoundError') and out[1].startswith('停：KeyError')
