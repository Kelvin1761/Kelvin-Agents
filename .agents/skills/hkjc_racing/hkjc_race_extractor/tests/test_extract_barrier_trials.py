import datetime as dt
import importlib.util
import json
from pathlib import Path
import sys

scripts = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(scripts))
spec = importlib.util.spec_from_file_location('extract_barrier_trials', scripts / 'extract_barrier_trials.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_incremental_empty_atomic(tmp_path, monkeypatch):
    path = tmp_path / 'trials.json'
    path.write_text(json.dumps({'trials':{}, 'scraped':['2026-01-01'], 'empty':[]}))
    calls = []
    monkeypatch.setattr(m, 'fetch_url', lambda url, **kw: calls.append(url) or '<html></html>')
    monkeypatch.setattr(m.time, 'sleep', lambda _: None)
    replaces = []
    replace = m.os.replace
    monkeypatch.setattr(m.os, 'replace', lambda a,b: (replaces.append((a,b)), replace(a,b)))
    m.update(path, today=dt.date(2026,1,3))
    result = json.loads(path.read_text())
    days = [(dt.date(2025,12,27) + dt.timedelta(days=i)).strftime('%Y/%m/%d') for i in range(8)]
    assert calls == [m.URL.format(d) for d in days]          # 最近 7 日重抓 + 新日子
    assert '2026-01-02' in result['empty'] and '2026-01-03' in result['empty']
    assert len(replaces) == len(days) and all(Path(x[0]).parent == path.parent for x in replaces)


PAGE = ('<table><tr><td>第 1 組</td></tr>'
        '<tr><td>好馬(A123)</td><td>x</td><td>x</td><td>x</td><td>x</td><td>SH</td><td>x</td><td>0.59.10</td><td>x</td></tr></table>')


def test_recent_empty_day_is_rechecked(tmp_path, monkeypatch):
    path = tmp_path / 'trials.json'
    path.write_text(json.dumps({'trials': {}, 'scraped': ['2026-01-09', '2026-01-10'], 'empty': ['2026-01-10']}))
    monkeypatch.setattr(m, 'fetch_url', lambda url, **kw: PAGE if url.endswith('2026/01/10') else '<html></html>')
    monkeypatch.setattr(m.time, 'sleep', lambda _: None)
    m.update(path, today=dt.date(2026, 1, 11))
    result = json.loads(path.read_text())
    assert '2026-01-10' not in result['empty']
    assert result['trials']['A123'][0][:9] == ['2026-01-10', 0.1, '', None, '', 59.1, 1, 1, '']


def test_v2_deduplicates_time_and_caps_margin():
    table = {'trials': {'A123': [['2026-01-01', 2]]}, 'scraped': [], 'empty': []}
    html = PAGE.replace('第 1 組', '第 1 組 - 草地 - 1000米').replace('SH', '20')
    m.add_day(table, '2026-01-02', html)
    m.add_day(table, '2026-01-02', html)
    assert table['schema'] == 3
    assert table['trials']['A123'][0] == ['2026-01-01', 2]
    assert table['trials']['A123'][1][:9] == ['2026-01-02', 15, '草地', 1000, '', 59.1, 1, 1, '']


def test_updates_comments_preserving_first_seen_and_missing_time():
    table = {'trials': {}, 'scraped': [], 'empty': []}
    page = ('<table><tr><td>第 1 組 - 草地 - 1000米</td></tr>'
            '<tr><td>好馬(A123)</td><td>x</td><td>x</td><td>x</td><td>x</td><td>SH</td><td>x</td><td>0.59.10</td><td>x</td><td></td></tr>'
            '<tr><td>好馬(B456)</td><td>x</td><td>x</td><td>x</td><td>x</td><td>2</td><td>x</td><td>--</td><td>x</td><td>後上</td></tr></table>')
    m.add_day(table, '2026-01-02', page)
    first = table['trials']['A123'][0][9]
    assert table['trials']['B456'][0][5:9] == [None, 2, 2, '後上']
    m.add_day(table, '2026-01-02', page.replace('<td></td>', '<td>走勢不俗</td>'))
    assert len(table['trials']['A123']) == 1
    assert table['trials']['A123'][0][8:10] == ['走勢不俗', first]
    before = json.dumps(table['trials'], ensure_ascii=False)
    m.add_day(table, '2026-01-02', '<html>error</html>')
    assert json.dumps(table['trials'], ensure_ascii=False) == before


def test_recent_legacy_day_is_upgraded(tmp_path, monkeypatch):
    path = tmp_path / 'trials.json'
    path.write_text(json.dumps({'trials': {'A123': [['2026-01-01', 0.1, '草地', 1000, '', 59.1]]},
                                'scraped': ['2026-01-30'], 'empty': []}))
    page = PAGE.replace('第 1 組', '第 1 組 - 草地 - 1000米')
    calls = []
    monkeypatch.setattr(m, 'fetch_url', lambda url, **kw: calls.append(url) or (page if url.endswith('2026/01/01') else '<html></html>'))
    monkeypatch.setattr(m.time, 'sleep', lambda _: None)
    m.update(path, today=dt.date(2026, 1, 31))
    records = json.loads(path.read_text())['trials']['A123']
    assert len(records) == 1 and records[0][:9] == ['2026-01-01', 0.1, '草地', 1000, '', 59.1, 1, 1, '']
    assert m.URL.format('2026/01/01') in calls


def test_archive_has_no_first_seen_and_two_column_upgrade():
    table = {'trials': {'A123': [['2026-01-01', .1]]}, 'scraped': [], 'empty': []}
    m.add_day(table, '2026-01-01', PAGE, live=False)
    m.add_day(table, '2026-01-01', PAGE, live=False)
    assert len(table['trials']['A123']) == 1
    assert table['trials']['A123'][0][9] is None


def test_window_priority_and_45_page_cap(tmp_path, monkeypatch):
    path = tmp_path / 'trials.json'
    path.write_text(json.dumps({'trials': {'A123': [['2026-01-01', 1]]}, 'scraped': ['2026-01-01'], 'empty': []}))
    calls = []
    monkeypatch.setattr(m, 'fetch_url', lambda url, **kw: calls.append(url) or '<html></html>')
    monkeypatch.setattr(m.time, 'sleep', lambda _: None)
    m.update(path, today=dt.date(2026, 2, 20))
    assert len(calls) == 45
    assert calls[0].endswith('2026/01/02') and calls[-1].endswith('2026/02/15')
