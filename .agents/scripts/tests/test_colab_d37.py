"""D37 窄例外（EXP-20270102-24）：只有呢個編號、呢段日期、呢啲欄、登記咗嘅指紋先過；其他照拒。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_job as cj
import colab_queue as cq

TITLE = 'EXP-20270102-24 SpeedPro 混合歷史補計'
ODDS = [f'x_l{i}_odds' for i in range(1, 7)]


def real_columns():
    return json.loads(cj.TABICL_RESOURCE.read_text())['input_columns']


def test_columns_are_live_inputs_minus_kelvin_items():
    cols = real_columns()
    assert cj.D37_NEEDS_KELVIN == {*ODDS, 'raw'}
    assert set(cols) - cj.D37_COLUMNS == cj.D37_NEEDS_KELVIN   # 現役輸入確實有上仗賠率欄同 raw
    assert cj.D37_COLUMNS < set(cols)
    assert cj.D37_PRICE_APPROVED == cj.D37_NEEDS_KELVIN and len(cj.D37_PACK_SHA256) == len(cj.D37_SCRIPT_SHA256) == 1   # D40 批七欄；只認一份包、一份腳本


@pytest.fixture
def d37(tmp_path, monkeypatch):
    """假訓練表／雲端檔／script，指紋同批准照測試需要設；真常數唔郁。"""
    cols = real_columns()
    files = {}
    for i in range(3):
        files[f'features_{i}.csv'] = tmp_path / f'features_{i}.csv'
        files[f'features_{i}.csv'].write_text('date,pos\n2021-01-01,1\n')
    cloud = tmp_path / cj.D37_CLOUD_NAME
    cloud.write_text('print(1)\n')
    script = tmp_path / 'colab.py'
    script.write_text('print(2)\n')
    frozen = {'input_columns': cols, 'cloud_sha256': cj.inspect_file(cloud)['sha256'],
              'training_sha256': {n: cj.inspect_file(p)['sha256'] for n, p in files.items()}}
    monkeypatch.setattr(cj, '_d37_frozen', lambda: frozen)
    monkeypatch.setattr(cj, 'D37_SCRIPT_SHA256', frozenset({cj.inspect_file(script)['sha256']}))
    monkeypatch.setattr(cj, 'D37_PRICE_APPROVED', frozenset(cj.D37_NEEDS_KELVIN))   # 只為測試「批咗」嗰條路

    def pack(day='2026-11-20', header=None, cell='1.5', pin=True, num='3'):
        path = tmp_path / cj.D37_PACK_NAME
        header = header or cols
        row = [day if c == 'date' else num if c in ('race', 'n') else cell for c in header]
        path.write_text(','.join(header) + '\n' + ','.join(row) + '\n')
        if pin:
            monkeypatch.setattr(cj, 'D37_PACK_SHA256', frozenset({cj.inspect_file(path)['sha256']}))
        return path

    def job(path, **extra):
        return dict(script=str(script), input=[*map(str, files.values()), str(cloud), str(path)], **extra)
    return pack, job


@pytest.mark.parametrize('day', ['2026-10-14', '2026-12-20'])
def test_d37_pack_passes_only_when_everything_pinned(d37, day):
    pack, job = d37
    validated, _ = cq.validate_job(job(pack(day)), TITLE, 0, 1, 2)
    assert validated['title'] == TITLE


@pytest.mark.parametrize('title', ['EXP-20270102-11 混合', 'D37', 'x EXP-20270102-24', 'EXP-20270102-240 x'])
def test_other_experiment_gets_normal_date_guard(d37, title):
    pack, job = d37
    j = job(pack())
    assert cj.d37_job(j['script'], j['input'], title) is None     # 唔當 D37 單
    with pytest.raises(ValueError):
        cq.validate_job(j, title, 0, 1, 2)


def test_reserved_dates_rejected(d37):
    pack, job = d37
    with pytest.raises(ValueError, match='D37：日期喺 --holdout-dates'):
        cq.validate_job(job(pack('2026-11-20'), holdout_dates=['2026-11-20']), TITLE, 0, 1, 2)


def test_reserved_dates_rejected_in_training_tables(d37):
    pack, job = d37
    with pytest.raises(ValueError, match='D37：日期喺 --holdout-dates 入面（訓練表）'):
        cq.validate_job(job(pack(), holdout_dates=['2021-01-01']), TITLE, 0, 1, 2)


@pytest.mark.parametrize('num', ['0', '03', 'x'])
def test_race_and_horse_numbers_must_be_positive(d37, num):
    pack, job = d37
    with pytest.raises(ValueError, match='D37：場次'):
        cq.validate_job(job(pack(num=num)), TITLE, 0, 1, 2)


@pytest.mark.parametrize('day', ['2026-10-13', '2026-12-21', '2026-12-23', '2024-07-31', '2027-01-01'])
def test_other_dates_rejected(d37, day):
    pack, job = d37
    with pytest.raises(ValueError, match='D37：日期'):
        cq.validate_job(job(pack(day)), TITLE, 0, 1, 2)


def test_odds_columns_rejected_without_kelvin(d37, monkeypatch):
    pack, job = d37
    path = pack()
    monkeypatch.setattr(cj, 'D37_PRICE_APPROVED', frozenset())
    with pytest.raises(ValueError, match='未批欄：.*x_l1_odds'):
        cq.validate_job(job(path), TITLE, 0, 1, 2)
    monkeypatch.setattr(cj, 'D37_PRICE_APPROVED', frozenset(ODDS))     # 批咗賠率但未批 raw 都唔得
    with pytest.raises(ValueError, match='未批欄：raw'):
        cq.validate_job(job(path), TITLE, 0, 1, 2)


@pytest.mark.parametrize('extra', ['win_odds', 'x_l1_market', 'pos', 'owner'])
def test_approval_cannot_cover_other_price_or_result_columns(d37, monkeypatch, extra):
    pack, job = d37
    monkeypatch.setattr(cj, 'D37_PRICE_APPROVED', frozenset({*cj.D37_NEEDS_KELVIN, extra}))
    with pytest.raises(ValueError, match='批准名單'):
        cq.validate_job(job(pack()), TITLE, 0, 1, 2)


@pytest.mark.parametrize('change', ['extra', 'missing', 'order'])
def test_header_must_equal_live_inputs(d37, change):
    pack, job = d37
    cols = real_columns()
    header = {'extra': [*cols, 'win_odds'], 'missing': cols[:-1], 'order': [cols[1], cols[0], *cols[2:]]}[change]
    with pytest.raises(ValueError, match='包欄名'):
        cq.validate_job(job(pack(header=header)), TITLE, 0, 1, 2)


@pytest.mark.parametrize('cell', ['abc', 'inf', '2026-12-23'])
def test_cells_must_be_finite_numbers(d37, cell):
    pack, job = d37
    with pytest.raises(ValueError):
        cq.validate_job(job(pack(cell=cell)), TITLE, 0, 1, 2)


def test_unpinned_pack_or_script_rejected(d37, monkeypatch):
    pack, job = d37
    path = pack(pin=False)
    with pytest.raises(ValueError, match='包指紋'):
        cq.validate_job(job(path), TITLE, 0, 1, 2)
    pack()
    monkeypatch.setattr(cj, 'D37_SCRIPT_SHA256', frozenset())
    with pytest.raises(ValueError, match='script 指紋'):
        cq.validate_job(job(path), TITLE, 0, 1, 2)


@pytest.mark.parametrize('extra', [dict(domain='hkjc'), dict(hkjc_static_metadata=True)])
def test_no_extras(d37, extra):
    pack, job = d37
    with pytest.raises(ValueError):
        cq.validate_job(job(pack(), **extra), TITLE, 0, 1, 2)


def test_d37_job_itself_rejects_extras(d37):
    """上面 domain 喺 apply_domain 已經拋；呢度直接證 d37_job 自己都擋。"""
    pack, job = d37
    j = job(pack())
    with pytest.raises(ValueError, match='D37：唔准夾'):
        cj.d37_job(j['script'], j['input'], TITLE, extras=True)


def test_extra_or_renamed_input_rejected(d37, tmp_path):
    pack, job = d37
    j = job(pack())
    other = tmp_path / 'other.csv'
    other.write_text('date\n2021-01-01\n')
    with pytest.raises(ValueError, match='輸入要係'):
        cq.validate_job({**j, 'input': [*j['input'], str(other)]}, TITLE, 0, 1, 2)


def test_real_constants_fail_closed(tmp_path):
    """冇任何 monkeypatch：而家未登記嘅腳本一律拒。"""
    script = tmp_path / 'colab.py'
    script.write_text('print(1)\n')
    path = tmp_path / cj.D37_PACK_NAME
    path.write_text('date,n,race\n2026-11-20,1,1\n')
    with pytest.raises(ValueError, match='D37'):
        cj.d37_job(script, [path], TITLE)
