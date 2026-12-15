"""Safety checks for the existing dev pack; no full-history inputs are read."""
import importlib.util
import gzip
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('j1_pack', Path(__file__).with_name('pack.py'))
pack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pack)


def _record(day, race=1):
    # pack requires a fixed-size prefix containing the date and no newline.
    return json.dumps({'date': day, 'race': race, 'padding': 'x' * 100}) + '\n'


def test_pack_excludes_future_records_and_files(tmp_path, monkeypatch):
    results = tmp_path / 'source_results'
    results.mkdir()
    for day in ('2020-09-06', '2024-08-01'):
        (results / f'{day}.json').write_text(json.dumps({'1': {'racedate': day}}))
    replay = tmp_path / 'source.jsonl'
    replay.write_text(_record('2020-09-06') + _record('2024-08-01'))
    horses = tmp_path / 'horses.jsonl.gz'
    with gzip.open(horses, 'wt') as f:
        f.write(json.dumps({'horse_id': 'x_A123', 'snapshot': '2024-08-01',
                            'runs': [{'date': '06/09/2020'}, {'date': '01/08/2024'}]}) + '\n')
    out = tmp_path / 'dev'
    monkeypatch.setattr(pack, 'RESULTS', results)
    monkeypatch.setattr(pack, 'REPLAY', replay)
    monkeypatch.setattr(pack, 'HORSES', horses)
    monkeypatch.setattr(pack, 'OUT', out)
    monkeypatch.setattr(pack.os.path, 'ismount', lambda _: True)
    pack.main()
    assert [p.stem for p in (out / 'results').glob('*.json')] == ['2020-09-06']
    rows = [json.loads(line) for line in (out / 'dist_D1.jsonl').read_text().splitlines()]
    assert [row['date'] for row in rows] == ['2020-09-06']
    with gzip.open(out / 'horses.jsonl.gz', 'rt') as f:
        horse = json.loads(f.readline())
    assert horse == {'horse_id': 'x_A123', 'runs': [{'date': '06/09/2020', 'd': '2020-09-06'}]}
    manifest = json.loads((out / 'manifest.json').read_text())
    assert manifest['status'] == 'incomplete_missing_j1_features'


def test_pack_rejects_mismatched_result_date(tmp_path, monkeypatch):
    results = tmp_path / 'results'
    results.mkdir()
    (results / '2020-09-06.json').write_text(json.dumps({'1': {'racedate': '2024-08-01'}}))
    monkeypatch.setattr(pack, 'RESULTS', results)
    monkeypatch.setattr(pack, 'OUT', tmp_path / 'dev')
    monkeypatch.setattr(pack.os.path, 'ismount', lambda _: True)
    with pytest.raises(ValueError, match='dates do not match'):
        pack.main()


