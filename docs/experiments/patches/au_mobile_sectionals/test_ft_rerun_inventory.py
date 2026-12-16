import gzip
import json

import pytest

import ft_rerun_inventory as inventory


def write_page(root, directory, day):
    folder = root / directory
    folder.mkdir(exist_ok=True)
    page = {'day': day, 'runners': [{'name': 'Horse', 'runs': [
        {'date': '2026-11-16'}, {'date': '2026-11-17'},
        {'date': '2026-11-18'}, {'unparsed': True}]}]}
    with gzip.open(folder / '123.json.gz', 'wt') as fh:
        json.dump(page, fh)


def test_filters_current_and_future_runs_and_old_pages(tmp_path):
    write_page(tmp_path, '2026-11-16', '2026-11-16')
    write_page(tmp_path, '2026-11-17', '2026-11-17')
    pages = inventory.load_pages(tmp_path)
    assert len(pages) == 1
    assert pages[0][1][0]['runs'] == [{'date': '2026-11-16'}]


def test_rejects_page_date_mismatch(tmp_path):
    write_page(tmp_path, '2026-11-17', '2026-11-18')
    with pytest.raises(ValueError, match='Invalid page date'):
        inventory.load_pages(tmp_path)
