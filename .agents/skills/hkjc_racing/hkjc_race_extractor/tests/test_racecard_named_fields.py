from pathlib import Path
import sys

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from extract_racecard import racecard_named_fields


def test_real_racecard_hidden_columns():
    html = (Path(__file__).parent / 'fixtures' / 'racecard_20260304_r3.html').read_text(encoding='utf-8')
    table = BeautifulSoup(html, 'html.parser').find('table')
    fields = racecard_named_fields(table, table.tbody.find('tr'))
    assert fields['國際評分'] == '-'
    assert fields['評分（港分）'] == '58'
    assert '進口類別' in fields


def test_headers_control_column_order():
    html = '<table><thead><tr><th>進口類別</th><th>評分</th><th>國際評分</th></tr></thead><tbody><tr><td>VIS</td><td>125</td><td>120</td></tr></tbody></table>'
    table = BeautifulSoup(html, 'html.parser').table
    assert racecard_named_fields(table, table.tbody.tr) == {
        '進口類別': 'VIS', '評分（港分）': '125', '國際評分': '120'}


def test_real_20261213_international_ratings():
    from pathlib import Path
    from bs4 import BeautifulSoup
    html = (Path(__file__).parent / 'fixtures' / 'racecard_20261213_r4.html').read_text(encoding='utf-8')
    table = BeautifulSoup(html, 'html.parser').find('table', class_='draggable')
    rows = table.find('tbody').find_all('tr')
    fields = racecard_named_fields(table, rows[0])
    assert fields['國際評分'] == '121'
