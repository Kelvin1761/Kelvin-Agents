import gzip
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dividends', ROOT / 'scripts/hkjc_exotic_dividends.py')
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


def fixture(key):
    return (ROOT / 'tests/fixtures' / f'dividends_{key}.html').read_text(encoding='utf-8')


def test_real_dividend_table_rowspans():
    pools = d.parse_html(fixture('2019-09-01_1'))
    assert pools['QIN'] == [{'combination': '3,4', 'dividend_hkd_per_10': 52.5, 'raw_dividend': '52.50'}]
    assert [(x['combination'], x['dividend_hkd_per_10']) for x in pools['QPL']] == [('3,4', 23), ('3,7', 55), ('4,7', 129)]
    assert pools['TCE'][0]['combination'] == '3,4,7'
    assert pools['TRI'][0]['dividend_hkd_per_10'] == 210
    assert len(pools['PLA']) == 3


def test_real_tt_and_consolation():
    pools = d.parse_html(fixture('2022-11-23_6'))
    assert pools['TT'][0]['dividend_hkd_per_10'] == 955324
    assert pools['TT_CONSOLATION'][0]['combination'] == '2,3,5/1,2,10/任何組合'
    assert pools['TT_CONSOLATION'][0]['dividend_hkd_per_10'] == 1347


def test_missing_and_invalid_are_separate(tmp_path):
    manifest = tmp_path / 'dev.jsonl'
    manifest.write_text('\n'.join(json.dumps({'date': '2022-11-23', 'race': n}) for n in (6, 7, 8)), encoding='utf-8')
    with gzip.open(tmp_path / '2022-11-23_6.html.gz', 'wt', encoding='utf-8') as f:
        f.write(fixture('2022-11-23_6'))
    with gzip.open(tmp_path / '2022-11-23_7.html.gz', 'wt', encoding='utf-8') as f:
        f.write('no table')
    result, report = d.build(manifest, tmp_path)
    assert list(result['races']) == ['2022-11-23_6']
    assert report['missing_html'] == ['2022-11-23_8']
    assert list(report['parse_errors']) == ['2022-11-23_7']
    assert report['seasons']['2022-2023']['expected'] == 3
    with pytest.raises(ValueError):
        d.parse_html('no table')
