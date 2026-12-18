import gzip
import importlib.util
import json
from pathlib import Path


def test_build_filters_withdrawals_and_ambiguous_profiles(tmp_path):
    script = Path(__file__).resolve().parents[3] / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts/hkjc_pit_sections_build.py'
    spec = importlib.util.spec_from_file_location('rating_history_build', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / 'horses.jsonl.gz'
    rows = [
        {'horse_id': 'HK_2020_A123', 'runs': [{'date': '01/11/2026', 'pos': '2', 'rating': '40'}, {'date': '02/11/2026', 'pos': 'WV', 'rating': '39'}, {'date': 'invalid', 'pos': '1'}]},
        {'horse_id': 'HK_2020_B123', 'runs': [{'date': '01/11/2026', 'pos': '2'}, {'date': '01/11/2026', 'pos': '3'}]},
        {'horse_id': 'A123', 'runs': []},
        {'horse_id': 'HK_2020_C123', 'runs': []},
        {'horse_id': 'HK_2020_C123', 'runs': []},
    ]
    with gzip.open(source, 'wt', encoding='utf-8') as stream:
        for row in rows:
            stream.write(json.dumps(row) + '\n')
    table = module.rating_history_table(source)
    assert set(table['horses']) == {'HK_2020_A123', 'HK_2020_B123'}
    assert len(table['horses']['HK_2020_B123']) == 2
    assert [r['date'] for r in table['horses']['HK_2020_A123']] == ['2026-11-01']
