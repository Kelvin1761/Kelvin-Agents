"""Retrieval checks use the repository's real experiment descriptions."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / '.agents/scripts/experiment_search.py'
SPEC = importlib.util.spec_from_file_location('experiment_search', SCRIPT)
searcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(searcher)


@pytest.mark.parametrize(('query', 'expected'), [
    ('泥地馬轉草地跑模型高估', {'EXP-20261117-09', 'EXP-20261117-06'}),
    ('上仗受阻塞車有藉口', {'EXP-20261119-06'}),
    ('連續兩次覆蓋唔到網球場地 Challenger', {'EXP-20261113-50'}),
])
def test_required_real_queries(query, expected):
    assert expected <= {result['id'] for result in searcher.search(query, limit=5)}


@pytest.mark.parametrize(('query', 'expected'), [
    ('大場次檔位分 walk forward', 'EXP-20261102-07'),
    ('HKJC 負磅方向調轉', 'EXP-20260904-09'),
    ('NBA 官方傷病排除名稱配對', 'EXP-20261023-02'),
    ('AU 上仗賠率 log loss', 'EXP-20261122-06'),
    ('HKJC 練馬師長休後紀錄', 'EXP-20261119-04'),
    ('NBA 官方傷停報告大細盤', 'EXP-20261127-02'),
    ('AU 個體化 pace figure 上線', 'EXP-20260831-05'),
])
def test_additional_real_queries(query, expected):
    assert expected in {result['id'] for result in searcher.search(query, limit=5)}


def test_cli_json_domain_and_limit():
    result = subprocess.run([sys.executable, str(SCRIPT), 'Challenger 場地', '--domain', 'tennis', '--json', '--limit', '3'],
                            check=True, capture_output=True, text=True, cwd=ROOT)
    records = json.loads(result.stdout)
    assert records and len(records) <= 3
    assert all(r['domain'] == 'Tennis' and set(r) == {'id', 'date', 'domain', 'verdict', 'summary', 'link', 'score'} for r in records)
    assert all((ROOT / r['link']).is_file() for r in records)


def test_unknown_query_and_domain():
    assert searcher.search('') == []
    assert searcher.search('anything', domain='nonexistent') == []
