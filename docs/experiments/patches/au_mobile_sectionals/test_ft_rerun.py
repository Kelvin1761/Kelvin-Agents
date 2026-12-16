import csv

import ft_rerun


def test_results_only_target_dates_and_valid_rows(tmp_path):
    path = tmp_path / 'results.csv'
    with path.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['Date', 'Track', 'Race', 'Horse', 'Pos', 'Distance'])
        writer.writerow(['2026-11-17', 'Scone', '6', 'A Horse', '2', '1200'])
        writer.writerow(['2026-12-16', 'Scone', '6', 'Future', '1', '1200'])
        writer.writerow(['2026-11-17', 'Scone', '6', 'Unplaced', '', '1200'])
    assert dict(ft_rerun.results(path)) == {('2026-11-17', 'scone', 6): {'ahorse': (2, 1200)}}


def test_coverage_and_race_auc(monkeypatch):
    monkeypatch.setattr(ft_rerun.ft, 'build', lambda runs: ({}, {}, {}))
    monkeypatch.setattr(ft_rerun.ft, 'horse_arms', lambda name, *args: {
        'H1': {'a': 4, 'b': 3, 'c': 2, 'd': 1}[name], 'H2': None, 'H': None})
    pages = [({'day': '2026-11-17', 'venue': 'Scone', 'race': 1},
              [{'name': n, 'runs': []} for n in 'abcd'])]
    results = {('2026-11-17', 'scone', 1): {n: (i, 1200) for i, n in enumerate('abcd', 1)}}
    out = ft_rerun.evaluate(pages, results)['<=1200']['arms']
    assert out['H1']['place_auc_ci'] == (1.0, 1.0, 1.0)
    assert (out['H1']['auc_races'], out['H1']['covered'], out['H1']['eligible']) == (1, 4, 4)
    assert out['H2']['coverage'] == 0
