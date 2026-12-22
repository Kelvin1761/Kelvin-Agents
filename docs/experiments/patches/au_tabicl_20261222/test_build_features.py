from collections import Counter
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('au_build', Path(__file__).with_name('build_features.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_future_entries_cannot_change_prior_features(monkeypatch):
    entries = [{'date': '2026-08-04'}, {'date': '2026-08-05'}, {'date': '2026-08-06'}, {'date': None}]
    monkeypatch.setattr(mod, '_parse_formguide_entries', lambda *args: entries)
    count = Counter()
    assert mod.history('', '', '2026-08-05', count) == [entries[0]]
    assert count['excluded_nonprior_or_undated'] == 3


def test_feature_columns_have_no_market_or_result_fields():
    for column in mod.COLUMNS:
        assert not any(x in column for x in ('odds', 'market', 'price', 'sp_', 'result', 'finish_pos'))
